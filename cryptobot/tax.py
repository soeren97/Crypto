"""After-tax view of the backtest, and realised gains from the live trade log.

An estimate under the rules set in `tax` in the config, not tax advice. The default
rules follow skat.dk's guidance for a private person trading crypto in Denmark
(checked December 2026):

* every sale is a realisation, cost basis by FIFO, in DKK;
* a swap of one crypto asset for another is a sale of the one given up. skat.dk does
  not name USDT; `quote_is_asset` treats it as ordinary crypto (an inference), so
  buying a coin with USDT is also a sale of USDT, whose DKK value moves with the dollar;
* gains are personal income (skat.dk: taxed "op til 53 %"); a loss is a deduction
  worth about 26 % (assuming enough other income to use it); gains and losses are
  reported gross, so a loss on one sale does not reduce the gain on another. The one
  exception (`netting = "runs"`): sales of a coin bought in one go from a zero holding,
  with no purchase of it between the sales, are netted within the same year.

With `entity = "company"` the account is an ApS instead (settings under `company`):
22 % corporate tax (skat.dk); gains and losses on all sales netted within the year and
a net loss carried forward (an inference from the general rule that a company's income
is taxed as a whole - skat.dk's crypto guidance covers private persons only); running
costs withdrawn day by day and deducted; tax paid in November of the next year (the
restskat date); and at the end the profit paid out as dividends, taxed as share income
(27 % up to the yearly threshold, 42 % above; 2026: 79,400 kr. for one person).

What it does not model: the top-tax ceiling and your other income (the marginal rate is
a setting), any threshold on the rubrik 58 deduction, tax on interest, and the fact
that paying tax out of the account means selling a slice of the holdings (itself
a sale). Tax is taken out of the account on a payment date and later returns are
scaled down by the same share, as if the strategy had run on the smaller account.
"""
from __future__ import annotations

import csv
import io
import sys
import time
import urllib.request
from collections import deque
from datetime import date
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from .config import DATA_DIR

ECB_URL = ("https://data-api.ecb.europa.eu/service/data/EXR/D.USD{extra}.EUR.SP00.A"
           "?format=csvdata&startPeriod={start}&detail=dataonly")


# --- exchange rates ---------------------------------------------------------

def _download_ecb(currency: str, start: str) -> pd.Series:
    extra = "" if currency == "EUR" else f"+{currency}"
    url = ECB_URL.format(extra=extra, start=start)
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "python-urllib"})
            text = urllib.request.urlopen(req, timeout=60).read().decode()
            break
        except Exception as e:  # the ECB API answers 503 now and then
            last = e
            time.sleep(2 * (attempt + 1))
    else:
        raise RuntimeError(f"could not download exchange rates from the ECB ({last})")
    df = pd.read_csv(io.StringIO(text))
    wide = df.pivot(index="TIME_PERIOD", columns="CURRENCY", values="OBS_VALUE")
    wide.index = pd.to_datetime(wide.index)
    per_eur = wide[currency] if currency != "EUR" else 1.0
    return (per_eur / wide["USD"]).rename(f"USD{currency}").dropna()


def load_fx(currency: str, start="2017-01-01", end=None, update: bool = True) -> pd.Series:
    """Home currency per US dollar, every calendar day (ECB reference rates, carried
    over weekends and holidays). USDT is valued as one dollar."""
    days = pd.date_range(start, end or pd.Timestamp.today().normalize(), freq="D")
    if currency == "USD":
        return pd.Series(1.0, index=days)
    path = DATA_DIR / f"fx_USD{currency}.csv"
    cached = None
    if path.exists():
        cached = pd.read_csv(path, index_col=0, parse_dates=True).iloc[:, 0]
    stale = cached is None or cached.index[0] > pd.Timestamp(start) or cached.index[-1] < days[-1] - pd.Timedelta(days=4)
    if update and stale:
        cached = _download_ecb(currency, str(pd.Timestamp(start).date()))
        path.parent.mkdir(parents=True, exist_ok=True)
        cached.to_frame().to_csv(path)
    if cached is None:
        raise RuntimeError(f"no cached USD/{currency} rates; run without --offline once")
    return cached.reindex(cached.index.union(days)).ffill().bfill().reindex(days)


# --- FIFO -------------------------------------------------------------------

class Ledger:
    """FIFO lots per asset, cost in the home currency. Every sale becomes one row."""

    def __init__(self):
        self.lots: dict[str, deque] = {}
        self.rows: list = []
        self.runs: dict[str, list] = {}   # asset -> [purchases so far, last purchase was from a zero holding]

    def acquire(self, when, asset: str, qty: float, cost: float) -> None:
        if qty > 0:
            q = self.lots.setdefault(asset, deque())
            held = sum(l[0] for l in q)
            run = self.runs.setdefault(asset, [0, False])
            run[0] += 1                      # any purchase ends the sales that could be netted
            run[1] = held <= 1e-9 * max(qty, 1.0)
            q.append([qty, cost / qty])

    def dispose(self, when, asset: str, qty: float, proceeds: float) -> None:
        if qty <= 0:
            return
        lots, left, cost = self.lots.get(asset, deque()), qty, 0.0
        while left > 1e-12 and lots:
            take = min(left, lots[0][0])
            cost += take * lots[0][1]
            lots[0][0] -= take
            left -= take
            if lots[0][0] <= 1e-12:
                lots.popleft()
        # rounding dust is ignored; a real shortfall is booked at cost 0 (skat.dk's rule
        # for holdings whose purchase is not documented) and flagged
        unmatched = left if left > 1e-9 * max(qty, 1.0) else 0.0
        run, from_zero = self.runs.get(asset, [0, False])
        self.rows.append((pd.Timestamp(when), asset, qty, proceeds, cost, proceeds - cost, unmatched, run, from_zero))

    def holdings(self) -> dict[str, tuple[float, float]]:
        """asset -> (quantity, total home-currency cost) still held."""
        return {a: (sum(l[0] for l in q), sum(l[0] * l[1] for l in q)) for a, q in self.lots.items() if q}

    def disposals(self) -> pd.DataFrame:
        return pd.DataFrame(self.rows, columns=["date", "asset", "qty", "proceeds", "cost", "gain", "unmatched",
                                                "run", "nettable"])


def apply_netting(disp: pd.DataFrame, netting: str) -> pd.DataFrame:
    """With netting "runs", the sales skat.dk lets you net become one row each: same
    coin, bought from a zero holding with no purchase between the sales, same year."""
    if netting != "runs" or disp.empty:
        return disp
    ok = disp["nettable"].astype(bool)
    keep = disp[~ok]
    g = disp[ok].assign(year=disp["date"].dt.year).groupby(["asset", "run", "year"], sort=False)
    netted = g.agg(date=("date", "last"), qty=("qty", "sum"), proceeds=("proceeds", "sum"), cost=("cost", "sum"),
                   gain=("gain", "sum"), unmatched=("unmatched", "sum"), nettable=("nettable", "first")).reset_index()
    netted = netted.drop(columns="year")[disp.columns]
    return pd.concat([keep, netted]).sort_values("date", kind="stable").reset_index(drop=True)


def book_fills(fills: pd.DataFrame, fx: pd.Series, quote: str = "USDT", quote_is_asset: bool = True,
               opening_cash: float = 0.0, opening_date=None, ledger: Ledger | None = None) -> Ledger:
    """Books trades into a FIFO ledger in the home currency.

    `fills` columns: date, coin, qty (signed, + = bought), price (in quote), fee (value
    in quote) and optionally fee_asset / fee_qty when the fee was paid in a third coin
    (e.g. BNB), which is then a sale of that coin as well. Quote amounts are converted
    at the day's rate. With `quote_is_asset`, the quote coin itself (USDT) has lots too,
    so spending it is a sale and receiving it a purchase."""
    led = ledger or Ledger()
    rate = lambda d: float(fx.asof(pd.Timestamp(d).tz_localize(None).normalize()))  # noqa: E731
    if opening_cash > 0 and quote_is_asset:
        d = opening_date if opening_date is not None else fills["date"].iloc[0]
        led.acquire(d, quote, opening_cash, opening_cash * rate(d))
    has_fee_asset = "fee_asset" in fills.columns
    for row in fills.itertuples(index=False):
        r = rate(row.date)
        gross = abs(row.qty) * row.price
        third = has_fee_asset and isinstance(row.fee_asset, str) and row.fee_asset not in ("", quote, row.coin)
        if third:  # fee paid in another coin: a sale of that coin at the fee's value
            led.dispose(row.date, row.fee_asset, float(row.fee_qty), row.fee * r)
        if row.qty > 0:
            quote_out = gross + (0.0 if third else row.fee)
            led.acquire(row.date, row.coin, row.qty, (gross + row.fee) * r)
            if quote_is_asset:
                led.dispose(row.date, quote, quote_out, quote_out * r)
        elif row.qty < 0:
            quote_in = gross - (0.0 if third else row.fee)
            led.dispose(row.date, row.coin, -row.qty, (gross - row.fee) * r)
            if quote_is_asset:
                led.acquire(row.date, quote, quote_in, quote_in * r)
    return led


# --- tax per year -----------------------------------------------------------

def effective_rules(tax: dict) -> dict:
    """The rules to apply: the private settings as they are, or the company preset."""
    if tax.get("entity", "private") != "company":
        return dict(tax, running_cost=0.0)
    c = tax["company"]
    return dict(tax, regime="realisation", gain_rate=float(c["rate"]), loss_rate=float(c["rate"]), netting="year",
                carry_forward=True, pay_month=int(c["pay_month"]), running_cost=float(c["running_cost"]))


def dividend_tax(profit: float, company: dict) -> float:
    """Share-income tax on paying `profit` out in equal parts over `payout_years` years
    (thresholds held at today's level; growth while paying out ignored)."""
    if profit <= 0:
        return 0.0
    n = max(int(company.get("payout_years", 1)), 1)
    low, high = company["dividend_rates"]
    thr = float(company["dividend_threshold"])
    per = profit / n
    return n * (low * min(per, thr) + high * max(per - thr, 0.0))


def year_tax(gains: float, losses: float, rules: dict, loss_bank: float = 0.0) -> tuple[float, float]:
    """Tax for one year from gross gains and gross losses (both >= 0, home currency).
    Returns (tax, loss carried to next year). Negative tax = deduction value."""
    regime = rules.get("regime", "realisation")
    if regime == "mark_to_market" or rules.get("netting", "none") == "year":
        rate = float(rules["mtm_rate"] if regime == "mark_to_market" else rules["gain_rate"])
        carry = rules.get("mtm_carry_forward", True) if regime == "mark_to_market" else rules.get("carry_forward", False)
        net = gains - losses - loss_bank
        if net >= 0:
            return rate * net, 0.0
        if carry:
            return 0.0, -net
        return -float(rules["loss_rate"]) * (losses - gains), 0.0  # loss part beyond gains deducted at the loss rate
    return float(rules["gain_rate"]) * gains - float(rules["loss_rate"]) * losses, 0.0


def _pay_dates(index: pd.DatetimeIndex, years, month: int) -> dict:
    out = {}
    for y in years:
        due = pd.Timestamp(date(y + 1, month, 1))
        pos = index.searchsorted(due)
        out[y] = index[pos] if pos < len(index) else None
    return out


def after_tax(equity_usd: pd.Series, fills: pd.DataFrame, fx: pd.Series, rules: dict, *, quote: str = "USDT",
              final_prices: dict | None = None) -> dict:
    """Runs the tax rules along a backtest. Returns the after-tax equity curve (home
    currency, after tax paid so far), a per-year table and end values."""
    idx = equity_usd.index
    rate = fx.reindex(idx.tz_localize(None).normalize() if idx.tz is not None else idx.normalize()).to_numpy()
    E = equity_usd.to_numpy() * rate
    start_cash = float(equity_usd.iloc[0])
    quote_is_asset = bool(rules.get("quote_is_asset", True))
    regime = rules.get("regime", "realisation")

    led = book_fills(fills, fx, quote, quote_is_asset, opening_cash=start_cash, opening_date=idx[0])
    disp = apply_netting(led.disposals(), rules.get("netting", "none"))
    day = pd.DatetimeIndex(disp["date"]).normalize() if len(disp) else pd.DatetimeIndex([])
    norm_idx = idx.normalize()
    pos = norm_idx.searchsorted(day) if len(disp) else np.array([], dtype=int)
    g = disp["gain"].to_numpy() if len(disp) else np.array([])
    gain_day = np.bincount(pos, weights=np.clip(g, 0, None), minlength=len(idx)) if len(g) else np.zeros(len(idx))
    loss_day = np.bincount(pos, weights=np.clip(-g, 0, None), minlength=len(idx)) if len(g) else np.zeros(len(idx))
    n_day = np.bincount(pos, minlength=len(idx)) if len(g) else np.zeros(len(idx), dtype=int)

    years = sorted(set(norm_idx.year))
    pay_on = _pay_dates(norm_idx, years, int(rules.get("pay_month", 7)))
    pay_at = {d: y for y, d in pay_on.items() if d is not None}
    m = 1.0
    mult = np.ones(len(idx))
    acc = {y: [0.0, 0.0, 0] for y in years}     # scaled gross gains, gross losses, disposals
    due, carried, loss_bank = {}, {}, 0.0
    paid = {}
    cost_day = float(rules.get("running_cost", 0.0)) / 365.0
    costs = 0.0
    for t in range(len(idx)):
        d = norm_idx[t]
        if d in pay_at:                          # pay last year's bill out of the account
            y = pay_at[d]
            bill = due.get(y, 0.0)
            value = E[t - 1] * m if t else E[t] * m
            m = max(m * (1.0 - bill / value), 0.0) if value > 0 else m
            paid[y] = (d, bill)
        y = d.year
        if regime == "mark_to_market":
            if t:
                change = m * (E[t] - E[t - 1])
                acc[y][0 if change > 0 else 1] += abs(change)
        else:
            acc[y][0] += m * gain_day[t]
            acc[y][1] += m * loss_day[t]
            acc[y][2] += int(n_day[t])
        if cost_day and t and E[t] * m > cost_day:   # running costs leave the account and are deductible
            m *= 1.0 - cost_day / (E[t] * m)
            acc[y][1] += cost_day
            costs += cost_day
        mult[t] = m
        last_day_of_year = t == len(idx) - 1 or norm_idx[t + 1].year != y
        if last_day_of_year:
            tax, loss_bank = year_tax(acc[y][0], acc[y][1], rules, loss_bank)
            due[y], carried[y] = tax, loss_bank

    after = pd.Series(E * mult, index=idx, name="after_tax")
    unpaid = sum(due[y] for y in years if y not in paid)

    # selling everything on the last day: one more set of sales in the last year
    liq_tax = 0.0
    if regime != "mark_to_market" and final_prices is not None:
        r_end = float(rate[-1])
        end_led = Ledger()
        for asset, (qty, cost) in led.holdings().items():
            px = 1.0 if asset == quote else final_prices.get(asset)
            if px is None or not np.isfinite(px) or qty <= 0:
                continue
            end_led.acquire(idx[-1], asset, qty, cost)
            end_led.dispose(idx[-1], asset, qty, qty * px * r_end)
        eg = end_led.disposals()["gain"].to_numpy() * m
        y = years[-1]
        before, _ = year_tax(acc[y][0], acc[y][1], rules, carried.get(y - 1, 0.0) if y - 1 in carried else 0.0)
        after_liq, _ = year_tax(acc[y][0] + eg[eg > 0].sum(), acc[y][1] - eg[eg < 0].sum(), rules,
                                carried.get(y - 1, 0.0) if y - 1 in carried else 0.0)
        liq_tax = after_liq - before

    table = pd.DataFrame({
        "disposals": [acc[y][2] for y in years],
        "gains": [acc[y][0] for y in years],
        "losses": [acc[y][1] for y in years],
        "tax": [due[y] for y in years],
        "paid_on": [str(paid[y][0].date()) if y in paid else "not yet due" for y in years],
    }, index=years)
    end_kept = float(after.iloc[-1] - unpaid)
    end_liq = end_kept - liq_tax
    company = rules.get("company") if rules.get("entity") == "company" else None
    paid_out = end_liq - dividend_tax(end_liq - float(E[0]), company) if company else end_liq
    return {
        "curve": after, "table": table, "disposals": disp, "ledger": led,
        "start": float(E[0]), "end_pre_tax": float(E[-1]), "end_kept": end_kept,
        "end_liquidated": end_liq, "end_paid_out": paid_out, "running_costs": costs,
        "unpaid": unpaid, "liquidation_tax": liq_tax,
        "unmatched": float(disp["unmatched"].sum()) if len(disp) else 0.0,
    }


def backtest_with_fills(panel, params, cfg):
    """Runs the backtest and returns (result, fills). Every order is captured from
    outside: backtest.py is part of the method fingerprint (research.py), and logging
    orders for tax is not a change to the method, so that file is left as it is."""
    from . import backtest as bt
    real, rows = bt.rebalance, []

    def spy(*a, **k):
        out = real(*a, **k)
        caller = sys._getframe(1).f_locals          # run_backtest's loop: day index t, dates, coins
        day, coins = caller["dates"][caller["t"]], caller["coins"]
        rows.extend((day, coins[i], qty, px, paid) for i, qty, px, paid in out[2])
        return out

    from .tranches import run_method  # tranches: one run_backtest per copy, all captured here

    with mock.patch.object(bt, "rebalance", spy):
        res = run_method(panel, params, cfg)
    if len(rows) != res.n_orders:
        raise RuntimeError(f"captured {len(rows)} orders, backtest counted {res.n_orders}; backtest.py changed?")
    return res, pd.DataFrame(rows, columns=["date", "coin", "qty", "price", "fee"])


def cagr(start: float, end: float, years: float) -> float:
    return (end / start) ** (1.0 / years) - 1.0 if start > 0 and end > 0 and years > 0 else float("nan")


# --- live trade log ---------------------------------------------------------

def read_trade_log(path: Path, quote: str) -> pd.DataFrame:
    """trades.csv -> fills frame for book_fills. Older logs without fee details are
    read as paying the fee in the quote currency."""
    rows = []
    with Path(path).open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            qty = float(r["quantity"]) * (1 if r["side"] == "buy" else -1)
            fee = float(r.get("fee_value") or r.get("fee") or 0.0)
            fee_asset, fee_qty = "", 0.0
            for part in filter(None, (r.get("fee_detail") or "").split(";")):
                cur, amt = part.split(":")
                if cur not in (r.get("quote") or quote, r["coin"]):
                    fee_asset, fee_qty = cur, fee_qty + float(amt)
            rows.append((pd.Timestamp(r["time_utc"]), r["coin"], qty, float(r["price"]), fee, fee_asset, fee_qty,
                         r.get("mode", "")))
    df = pd.DataFrame(rows, columns=["date", "coin", "qty", "price", "fee", "fee_asset", "fee_qty", "mode"])
    return df.sort_values("date", kind="stable").reset_index(drop=True)
