"""Short trend-following in bear markets: standalone research simulation (NOT part of the bot).

When the bot's BTC market filter is off, hold a volatility-targeted SHORT in USDT-M perpetuals in a
separate isolated pool beside the spot trend method. This breaks the bot's "spot only, long only,
cannot go below zero" guarantee, so it lives here, not in cryptobot/. See short_trend.md.

Usage (from the repository root):
  python research/experiments/short_trend_sim.py --fetch [BTCUSDT ETHUSDT]   # download futures data
  python research/experiments/short_trend_sim.py                            # run the study

Futures data goes to C:\\Code\\Misc\\Crypto\\data\\futures_short\\ (gitignored). Spot data and the
trend method's walk-forward equity come from the shared harness (read-only, never updates data).
"""
from __future__ import annotations

import importlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
HARNESS_DIR = str(__import__("pathlib").Path(__file__).resolve().parent)  # research/experiments/harness.py
FUT_DIR = Path(r"C:\Code\Misc\Crypto\data\futures_short")
OUT_JSON = Path(__file__).resolve().parent / "short_trend.json"

# ---- declared settings (see short_trend.md; fixed before the first run) ---------------------
TARGET_VOL = 0.40      # pool volatility target, annualised
CAP = 1.0              # max short notional per unit of pool equity
BAND = 0.25            # resize only if >25% off target (as the bot)
MMR = 0.025            # maintenance margin, share of notional
MARGIN_FLAG = 0.50     # "needed more margin": equity < 50% of notional at the mark high
COST = 0.0015          # per side: bot fee 0.1% + slippage 0.05% (conservative for futures)
POOL_SIZES = (0.10, 0.20, 0.30)
WF_START, WF_END = "2020-03-04", "2026-12-02"
WHIPLASH = {"2023H1": ("2023-01-01", "2023-06-30"), "2025": ("2025-01-01", "2025-12-31"),
            "2022": ("2022-01-01", "2022-12-31")}

# =============================================================================================
# Download
# =============================================================================================
FAPI = "https://fapi.binance.com"
DAY_MS = 86_400_000
START_MS = 1_567_296_000_000  # 2019-09-01


def _get(path: str, params: dict, retries: int = 4):
    query = urllib.parse.urlencode(params)
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(f"{FAPI}{path}?{query}", headers={"User-Agent": "research-client/1.0"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                out = json.loads(resp.read())
            time.sleep(0.2)
            return out
        except urllib.error.HTTPError as e:
            if e.code == 400:
                raise RuntimeError(f"{path} {params}: HTTP 400 {e.read()[:200]!r}") from e
            last = e
        except Exception as e:  # network trouble: back off and retry
            last = e
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"could not reach {FAPI}{path}: {last!r}")


def _atomic_csv(df: pd.DataFrame, path: Path) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    df.to_csv(tmp, index=False)
    os.replace(tmp, path)


def _fetch_klines(path: str, symbol: str) -> pd.DataFrame:
    rows, start = [], START_MS
    now_ms = int(time.time() * 1000)
    while True:
        batch = _get(path, {"symbol": symbol, "interval": "1d", "startTime": start, "limit": 1500})
        if not batch:
            break
        rows.extend(batch)
        nxt = int(batch[-1][0]) + DAY_MS
        if nxt >= now_ms or len(batch) < 2:
            break
        start = nxt
    df = pd.DataFrame([r[:6] + [r[6]] for r in rows],
                      columns=["open_time", "open", "high", "low", "close", "volume", "close_time"])
    df = df.drop_duplicates("open_time").sort_values("open_time")
    df = df[df["close_time"].astype("int64") < now_ms]  # closed candles only
    df.insert(0, "date", pd.to_datetime(df["open_time"], unit="ms").dt.strftime("%Y-%m-%d"))
    return df.drop(columns=["close_time"])


def _fetch_funding(symbol: str) -> pd.DataFrame:
    rows, start = [], START_MS
    while True:
        batch = _get("/fapi/v1/fundingRate", {"symbol": symbol, "startTime": start, "limit": 1000})
        if not batch:
            break
        rows.extend(batch)
        if len(batch) < 1000:
            break
        start = int(batch[-1]["fundingTime"]) + 1
    df = pd.DataFrame(rows)[["fundingTime", "fundingRate"]].drop_duplicates("fundingTime").sort_values("fundingTime")
    df.insert(0, "time", pd.to_datetime(df["fundingTime"], unit="ms").dt.strftime("%Y-%m-%d %H:%M:%S"))
    return df


def fetch(symbols: list[str]) -> None:
    FUT_DIR.mkdir(parents=True, exist_ok=True)
    for sym in symbols:
        k = _fetch_klines("/fapi/v1/klines", sym)
        _atomic_csv(k, FUT_DIR / f"{sym}_klines_1d.csv")
        m = _fetch_klines("/fapi/v1/markPriceKlines", sym)
        _atomic_csv(m, FUT_DIR / f"{sym}_mark_1d.csv")
        f = _fetch_funding(sym)
        _atomic_csv(f, FUT_DIR / f"{sym}_funding.csv")
        print(f"{sym}: klines {len(k)} ({k['date'].iloc[0]}..{k['date'].iloc[-1]}), mark {len(m)} "
              f"({m['date'].iloc[0]}..), funding {len(f)} ({f['time'].iloc[0]}..{f['time'].iloc[-1]})", flush=True)


# =============================================================================================
# Futures data -> daily arrays
# =============================================================================================
def load_futures(coin: str, index: pd.DatetimeIndex, spot_high: pd.Series) -> dict:
    sym = f"{coin}USDT"
    k = pd.read_csv(FUT_DIR / f"{sym}_klines_1d.csv", parse_dates=["date"]).set_index("date")
    m = pd.read_csv(FUT_DIR / f"{sym}_mark_1d.csv", parse_dates=["date"]).set_index("date")
    f = pd.read_csv(FUT_DIR / f"{sym}_funding.csv")
    k, m = k.reindex(index), m.reindex(index)
    mark_high = m["high"].copy()
    missing_mark = mark_high.isna() & k["open"].notna()
    mark_high[missing_mark] = spot_high.reindex(index)[missing_mark] * 1.01  # fallback, as the funding study

    # Funding: the print at time T is charged on the position held at T. Prints in (D-1 00:00, D 00:00]
    # are settled at the step for day D, i.e. on the units held before day D's open trade.
    # Price for the notional: close of D-1 for the 00:00 print, mid of the D-1 candle otherwise.
    ts = pd.to_datetime(f["fundingTime"], unit="ms").dt.floor("s")
    step = ts.dt.ceil("D")
    is_midnight = ts == ts.dt.floor("D")
    prev = step - pd.Timedelta(days=1)
    close_prev = k["close"].reindex(prev.values).to_numpy()
    mid_prev = ((k["open"] + k["close"]) / 2).reindex(prev.values).to_numpy()
    px = np.where(is_midnight.to_numpy(), close_prev, mid_prev)
    fund = pd.DataFrame({"step": step.values, "rate": f["fundingRate"].astype(float).values,
                         "rate_px": f["fundingRate"].astype(float).values * px})
    fund = fund[fund["step"] <= index[-1]]
    g = fund.groupby("step")
    rate_px = g["rate_px"].sum().reindex(index).fillna(0.0)   # sum of rate x price, per unit short
    rate_sum = g["rate"].sum().reindex(index).fillna(0.0)
    return {"open": k["open"].to_numpy(float), "close": k["close"].to_numpy(float),
            "mark_high": mark_high.to_numpy(float), "rate_px": rate_px.to_numpy(float),
            "rate_sum": rate_sum.to_numpy(float), "missing_mark_days": int(missing_mark.sum()),
            "funding_prints": int(len(fund))}


# =============================================================================================
# Pool simulation
# =============================================================================================
def simulate(weights: pd.DataFrame, fut: dict, cost: float, start: str, end: str,
             funding: bool = True, band: float = BAND) -> dict:
    """weights: index = dates, columns = coins, short notional / pool equity decided at that close.
    The pool starts flat with equity 1 at the close of the day before `start`."""
    coins = list(weights.columns)
    idx = weights.index
    i0 = idx.get_indexer([pd.Timestamp(start)])[0]
    i1 = idx.get_indexer([pd.Timestamp(end)])[0]
    assert i0 > 0 and i1 >= i0, (start, end)
    W = weights.to_numpy(float)
    O = np.column_stack([fut[c]["open"] for c in coins])
    C = np.column_stack([fut[c]["close"] for c in coins])
    H = np.column_stack([fut[c]["mark_high"] for c in coins])
    F = np.column_stack([fut[c]["rate_px"] for c in coins])
    assert not np.isnan(O[i0:i1 + 1]).any() and not np.isnan(C[i0 - 1:i1 + 1]).any() and not np.isnan(H[i0:i1 + 1]).any()

    nc = len(coins)
    q = np.zeros(nc)          # units short (>= 0)
    cash = 1.0                # margin balance incl. short-sale proceeds
    dead = False
    rows = []
    prev_eq = 1.0
    for t in range(i0, i1 + 1):
        fund_cash = cost_cash = 0.0
        trades = entries = 0
        eq_high_ratio = np.nan
        liq = margin_flag = False
        if not dead:
            # (1) funding on the units held overnight
            if funding:
                fund_cash = float(np.sum(q * F[t]))
                cash += fund_cash
            # (2) rebalance at the open to the weight decided at the previous close
            eq_open = cash - float(np.sum(q * O[t]))
            target = np.where(np.isnan(W[t - 1]), 0.0, W[t - 1]) * max(eq_open, 0.0) / O[t]
            for i in range(nc):
                if target[i] <= 0 and q[i] > 0:
                    d = -q[i]
                elif q[i] == 0 and target[i] > 0:
                    d = target[i]
                    entries += 1
                elif target[i] > 0 and abs(q[i] - target[i]) > band * target[i]:
                    d = target[i] - q[i]
                else:
                    continue
                cash += d * O[t, i]               # selling more short adds proceeds; covering spends
                c = abs(d) * O[t, i] * cost
                cash -= c
                cost_cash += c
                q[i] += d
                trades += 1
            # (3) liquidation check at the mark high (all coins at their highs at once: conservative)
            notional_h = float(np.sum(q * H[t]))
            intraday_low_eq = cash - notional_h
            if notional_h > 0:
                eq_h = cash - notional_h
                eq_high_ratio = eq_h / notional_h
                if eq_h <= MMR * notional_h:
                    liq, dead = True, True
                    q[:] = 0.0
                    cash = 0.0
                    intraday_low_eq = 0.0
                elif eq_high_ratio < MARGIN_FLAG:
                    margin_flag = True
        else:
            intraday_low_eq = 0.0
        # (4) mark at the close
        eq = cash - float(np.sum(q * C[t]))
        rows.append({"date": idx[t], "equity": eq, "funding": fund_cash, "costs": cost_cash,
                     "price_pnl": eq - prev_eq - fund_cash + cost_cash, "trades": trades, "entries": entries,
                     "gross": float(np.sum(q * C[t])) / eq if eq > 0 else 0.0,
                     "intraday_drop": intraday_low_eq / prev_eq - 1.0 if prev_eq > 0 else 0.0,
                     "eq_notional_at_high": eq_high_ratio, "liquidated": liq, "margin_flag": margin_flag})
        prev_eq = eq
    df = pd.DataFrame(rows).set_index("date")
    start_row = pd.DataFrame([{"equity": 1.0}], index=[idx[i0 - 1]])
    return {"daily": df, "equity": pd.concat([start_row[["equity"]], df[["equity"]]])["equity"]}


# =============================================================================================
# Reporting helpers
# =============================================================================================
def summ(h, eq: pd.Series) -> dict:
    eq = eq.astype(float)
    m = h.metrics.compute_metrics(eq)
    yr = h.metrics.yearly_returns(eq)
    d = {k: round(float(m[k]), 4) for k in ("cagr", "volatility", "sharpe", "max_drawdown", "longest_underwater_days")}
    d["start"], d["end"] = str(eq.index[0].date()), str(eq.index[-1].date())
    d["years"] = {int(k): round(float(v), 4) for k, v in yr.items()}
    return d


def pool_stats(sim: dict, start_eq: float = 1.0) -> dict:
    d = sim["daily"]
    r = sim["equity"].pct_change().dropna()
    short_days = (d["gross"] > 0).mean()
    out = {
        "liquidations": int(d["liquidated"].sum()),
        "margin_flag_days": int(d["margin_flag"].sum()),
        "min_equity_over_notional_at_mark_high": None if d["eq_notional_at_high"].isna().all()
        else round(float(d["eq_notional_at_high"].min()), 3),
        "worst_day_close_to_close": round(float(r.min()), 4),
        "worst_day_close_to_close_date": str(r.idxmin().date()),
        "worst_intraday_to_mark_high": round(float(d["intraday_drop"].min()), 4),
        "worst_intraday_date": str(d["intraday_drop"].idxmin().date()),
        "share_of_days_short": round(float(short_days), 3),
        "avg_gross_when_short": round(float(d.loc[d["gross"] > 0, "gross"].mean()), 3) if short_days > 0 else 0.0,
        "entries": int(d["entries"].sum()),
        "trades": int(d["trades"].sum()),
        "total_funding": round(float(d["funding"].sum()), 4),
        "total_costs": round(float(d["costs"].sum()), 4),
        "total_price_pnl": round(float(d["price_pnl"].sum()), 4),
    }
    return out


def window_breakdown(sim: dict, a: str, b: str) -> dict:
    d = sim["daily"].loc[a:b]
    eq = sim["equity"]
    before = eq.loc[:pd.Timestamp(a) - pd.Timedelta(days=1)]
    e0 = float(before.iloc[-1]) if len(before) else 1.0
    e1 = float(eq.loc[:b].iloc[-1])
    return {"return": round(e1 / e0 - 1.0, 4),
            "price_pnl_pct_start": round(float(d["price_pnl"].sum()) / e0, 4),
            "funding_pct_start": round(float(d["funding"].sum()) / e0, 4),
            "costs_pct_start": round(-float(d["costs"].sum()) / e0, 4),
            "entries": int(d["entries"].sum()), "trades": int(d["trades"].sum()),
            "share_of_days_short": round(float((d["gross"] > 0).mean()), 3)}


def combine(spot: pd.Series, pool: pd.Series, p: float, annual: bool = False) -> pd.Series:
    """(1-p) x spot + p x pool, both normalised to 1 at spot's first date. annual=True moves money
    back to the p/(1-p) split on the first day of each year (refilling the pool after losses)."""
    s = spot / spot.iloc[0]
    q = pool.reindex(spot.index).ffill()
    q = q / q.iloc[0]
    if not annual:
        return (1 - p) * s + p * q
    out = []
    a_s, a_q = 1 - p, p
    s_base, q_base = s.iloc[0], q.iloc[0]
    year = s.index[0].year
    for dt in s.index:
        if dt.year != year:  # transfer at the previous close
            total = out[-1]
            year = dt.year
            a_s, a_q = (1 - p) * total, p * total
            s_base, q_base = s_prev, q_prev
            if q_base <= 0:
                q_base = None
        qg = (q.loc[dt] / q_base) if q_base else 1.0
        out.append(a_s * s.loc[dt] / s_base + a_q * qg)
        s_prev, q_prev = s.loc[dt], q.loc[dt]
    return pd.Series(out, index=s.index)


# =============================================================================================
# Study
# =============================================================================================
def main() -> None:
    sys.path.insert(0, HARNESS_DIR)
    import harness
    h = harness.setup(str(ROOT))
    strategy = importlib.import_module("cryptobot.strategy")
    cfg = h.cfg()
    panel = h.panel(cfg)
    close = panel["close"]
    idx = close.index

    # --- the long side: trend method walk-forward equity (the honest number) ------------------
    fit = h.optimize.fit(panel, cfg, verbose=False, save=False, use_cache=False)
    spot_eq = fit["wf"]["oos_equity"]
    base = summ(h, spot_eq)
    print(f"[baseline WF] cagr {base['cagr']:.1%} sharpe {base['sharpe']:.2f} dd {base['max_drawdown']:.1%} "
          f"{base['start']}..{base['end']} years {base['years']}", flush=True)

    # --- signals: same regime ensemble as the bot (regime windows are not tuned by fit) -------
    sig = strategy.compute_signals(panel, cfg["params"], cfg["risk"])
    regime = sig["regime"]
    vol = sig["vol"]
    for c in ("BTC", "ETH"):
        assert c in close.columns, c
    lev = {c: np.minimum(CAP, TARGET_VOL / vol[c]) for c in ("BTC", "ETH")}
    off = (1.0 - regime)
    variants = {
        "A_btc_scaled": pd.DataFrame({"BTC": off * lev["BTC"]}),
        "B_btc_binary": pd.DataFrame({"BTC": (regime == 0).astype(float) * lev["BTC"]}),
        "C_btc_eth_scaled": pd.DataFrame({"BTC": 0.5 * off * lev["BTC"], "ETH": 0.5 * off * lev["ETH"]}),
    }
    for v in variants.values():
        v[v.isna()] = 0.0

    fut = {c: load_futures(c, idx, panel["high"][c]) for c in ("BTC", "ETH")}
    i0 = idx.get_indexer([pd.Timestamp(WF_START)])[0]
    i1 = idx.get_indexer([pd.Timestamp(WF_END)])[0]
    for c in fut:
        assert not np.isnan(fut[c]["open"][i0 - 1:i1 + 1]).any(), f"{c}: futures dates do not cover WF period"
        # date alignment: same-day futures vs spot close must agree far better than a one-day shift would
        spot_c = close[c].to_numpy(float)[i0:i1 + 1]
        same = np.abs(fut[c]["close"][i0:i1 + 1] / spot_c - 1)
        shifted = np.abs(fut[c]["close"][i0 - 1:i1] / spot_c - 1)
        print(f"[align] {c}: |futures/spot close - 1| same day median {np.median(same):.5f} max {same.max():.4f}; "
              f"shifted one day median {np.median(shifted):.5f}", flush=True)
        assert np.median(same) < 0.2 * np.median(shifted) and same.max() < 0.05, f"{c}: futures/spot dates misaligned"
        print(f"[data] {c}: missing mark days in WF window "
              f"{int(np.isnan(pd.read_csv(FUT_DIR / f'{c}USDT_mark_1d.csv', parse_dates=['date']).set_index('date')['high'].reindex(idx[i0:i1 + 1])).sum())}, "
              f"funding prints {fut[c]['funding_prints']}", flush=True)

    # --- sanity: always 1x short, no costs/funding, band 0 vs inverse of daily-rebalanced futures --
    always = pd.DataFrame({"BTC": pd.Series(1.0, index=idx)})
    s0 = simulate(always, fut, 0.0, WF_START, WF_END, funding=False, band=0.0)
    o, cl = fut["BTC"]["open"], fut["BTC"]["close"]
    # re-sized to 1x at each open: equity grows by (2 - O_t/O_t-1) open to open, then (2 - C_t/O_t) to the close
    oo = np.concatenate([[1.0], 2 - o[i0 + 1:i1 + 1] / o[i0:i1]])
    ref = np.cumprod(oo) * (2 - cl[i0:i1 + 1] / o[i0:i1 + 1])
    sanity_err = float(np.max(np.abs(s0["daily"]["equity"].to_numpy() / ref - 1)))
    print(f"[sanity] always-short vs analytic inverse: max rel err {sanity_err:.2e}; "
          f"final {s0['daily']['equity'].iloc[-1]:.3f} vs BTC futures x{cl[i1] / cl[i0 - 1]:.2f}", flush=True)
    assert sanity_err < 1e-9

    results = {"declared": {"target_vol": TARGET_VOL, "cap": CAP, "band": BAND, "mmr": MMR,
                            "margin_flag_equity_over_notional": MARGIN_FLAG, "cost_per_side": COST,
                            "pool_sizes": POOL_SIZES, "wf_period": [WF_START, WF_END],
                            "variants": {"A_btc_scaled": "(1-regime)*min(1,0.40/vol_BTC)",
                                         "B_btc_binary": "1[regime=0]*min(1,0.40/vol_BTC)",
                                         "C_btc_eth_scaled": "per coin 0.5*(1-regime)*min(1,0.40/vol_coin)"}},
               "variants_run": len(variants),
               "baseline_walk_forward": base,
               "sanity_always_short_max_rel_err": sanity_err,
               "btc_buy_hold_years": summ(h, close["BTC"].loc[WF_START:WF_END])["years"],
               "dilution": {f"{int(p * 100)}%": summ(h, combine(spot_eq, pd.Series(1.0, index=spot_eq.index), p))
                            for p in POOL_SIZES},
               "variants": {}}

    for name, w in variants.items():
        res = {}
        for cm in (1.0, 2.0):
            sim = simulate(w.reindex(idx).fillna(0.0), fut, COST * cm, WF_START, WF_END)
            pool = sim["equity"]
            r = {"pool": summ(h, pool),  # from equity 1 at the close of the day before WF_START
                 "pool_stats": pool_stats(sim),
                 "windows": {k: window_breakdown(sim, a, b) for k, (a, b) in WHIPLASH.items()},
                 "combined": {}, "combined_annual_transfer": {}}
            for p in POOL_SIZES:
                r["combined"][f"{int(p * 100)}%"] = summ(h, combine(spot_eq, pool, p))
                r["combined_annual_transfer"][f"{int(p * 100)}%"] = summ(h, combine(spot_eq, pool, p, annual=True))
            res[f"cost_x{cm:g}"] = r
            pp = r["pool"]
            print(f"[{name} costs x{cm:g}] pool cagr {pp['cagr']:.1%} sharpe {pp['sharpe']:.2f} dd {pp['max_drawdown']:.1%} "
                  f"years {pp['years']} | liq {r['pool_stats']['liquidations']} margin-days {r['pool_stats']['margin_flag_days']} "
                  f"worst day {r['pool_stats']['worst_day_close_to_close']:.1%}", flush=True)
            for p in POOL_SIZES:
                c = r["combined"][f"{int(p * 100)}%"]
                print(f"    combined {int(p * 100)}%: cagr {c['cagr']:.1%} sharpe {c['sharpe']:.2f} dd {c['max_drawdown']:.1%} "
                      f"years {c['years']}", flush=True)
        results["variants"][name] = res

    OUT_JSON.write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    print(f"wrote {OUT_JSON}", flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--fetch":
        fetch(sys.argv[2:] or ["BTCUSDT", "ETHUSDT"])
    else:
        main()
