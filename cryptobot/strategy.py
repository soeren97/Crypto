"""The trading rules. Plain arithmetic on past prices - no machine learning.

Two pieces:

* compute_signals(): for every day and coin, a momentum score and an "eligible"
  flag, each computed only from candles up to and including that day.
* Engine: turns one day's signals into target portfolio weights and owns all the
  path-dependent risk state (trailing stops, drawdown circuit breaker, hard halt).

The backtester and the live trader both call the same Engine, so what is tested
is what runs.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def compute_signals(panel: dict[str, pd.DataFrame], params: dict, risk: dict, regime_coin: str = "BTC") -> dict[str, pd.DataFrame]:
    close = panel["close"]
    ret = close.pct_change(fill_method=None)
    vw = int(risk["vol_window"])
    vol = ret.rolling(vw, min_periods=vw).std() * math.sqrt(365)

    # Each window may be one number or a list. A list means "ensemble": run the rule
    # with every listed window and average the answers, so positions scale in and
    # out gradually instead of flipping on one arbitrary threshold.
    tws, mws, rws = _windows(params["trend_window"]), _windows(params["mom_window"]), _windows(params["regime_window"])

    # Share of trend windows for which the coin trades above its moving average.
    trend = sum((close > close.rolling(w, min_periods=w).mean()).astype(float) for w in tws) / len(tws)
    # Risk-adjusted momentum: past return measured in units of the coin's own volatility.
    scores = [(close / close.shift(w) - 1.0) / (vol * math.sqrt(w / 365)) for w in mws]
    score = sum(scores) / len(scores)
    mom = sum((s > 0).astype(float) for s in scores) / len(scores)
    # Market-wide "risk on" dial: share of windows for which BTC is above its average.
    btc = close[regime_coin]
    regime = sum((btc > btc.rolling(w, min_periods=w).mean()).astype(float) for w in rws) / len(rws)

    has_history = close.notna().cumsum() >= int(risk["min_history_days"])
    adv = panel["quote_volume"].rolling(30, min_periods=30).median()  # typical daily turnover in the quote currency
    liquid = adv >= float(risk["min_quote_volume"])
    allowed = has_history & liquid
    if "member" in panel:  # dynamic universe: only coins that are in it on that day
        allowed &= panel["member"].reindex_like(close).fillna(False).astype(bool)

    # Conviction 0..1 = share of all window combinations that say "hold this coin".
    strength = (trend * mom).mul(regime, axis=0).where(allowed, 0.0).where(score.notna(), 0.0).fillna(0.0)
    eligible = strength >= float(risk.get("min_strength", 0.25))
    return {"score": score, "vol": vol, "eligible": eligible, "strength": strength.where(eligible, 0.0),
            "regime": regime, "ret": ret, "adv": adv}


def impact_factors(vol, adv, coef: float) -> np.ndarray:
    """Per-coin factor k for square-root market impact: an order of value Q (quote
    currency) pays slippage + k * sqrt(Q) on top of the price, with
    k = coef * daily volatility / sqrt(typical daily turnover).

    So a coin that is twice as volatile, or an order four times larger relative to
    the coin's turnover, costs twice as much impact. coef = 0 gives the old flat
    slippage. Callers forward-fill volatility and turnover, so a coin whose data
    stopped keeps its last known factor; anything still unknown gets the largest
    known factor of the day, the cautious choice."""
    with np.errstate(invalid="ignore", divide="ignore"):
        k = float(coef) * (np.asarray(vol, dtype=float) / math.sqrt(365)) / np.sqrt(np.asarray(adv, dtype=float))
    finite = np.isfinite(k)
    return np.where(finite, k, k[finite].max() if finite.any() else 0.0)


def return_window(ret: pd.DataFrame | np.ndarray, t: int, risk: dict) -> np.ndarray:
    """The daily returns the Engine uses to estimate correlations on day t (rows up to and including t)."""
    arr = ret.to_numpy() if isinstance(ret, pd.DataFrame) else ret
    w = int(risk.get("corr_window", 90))
    return arr[max(0, t + 1 - w): t + 1]


def correlation(window: np.ndarray) -> np.ndarray:
    """Correlation matrix of the columns of `window`; unknown pairs count as perfectly correlated (cautious)."""
    m = window.shape[1]
    if window.shape[0] < 20 or m < 2:
        return np.ones((m, m))
    x = np.nan_to_num(window, nan=0.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        c = np.corrcoef(x, rowvar=False)
    c = np.where(np.isfinite(c), c, 1.0)
    np.fill_diagonal(c, 1.0)
    return np.clip(c, -1.0, 1.0)


def _windows(value) -> list[int]:
    return [int(v) for v in value] if isinstance(value, (list, tuple)) else [int(value)]


class Engine:
    """Decides target weights for the next trading session and tracks risk state."""

    def __init__(self, coins: list[str], params: dict, risk: dict, initial_capital: float):
        self.coins = list(coins)
        self.n = len(coins)
        self.params = params
        self.risk = risk
        self.initial_capital = float(initial_capital)
        self.floor = float(risk["capital_floor"]) * self.initial_capital
        self.hwm = self.initial_capital            # all-time high of equity
        self.breaker_peak = self.initial_capital   # recent high, reset after each breaker pause
        self.cooldown = 0                          # days left in a breaker pause
        self.breaker_trips = 0
        self.halted = False
        self.halt_reason = ""
        self.halt_hit = False                      # last decide() breached a hard limit (even if not enforced)
        self.peak_px = np.full(self.n, np.nan)     # highest close since each position was opened
        self.stop_cd = np.zeros(self.n, dtype=int) # days each coin stays blocked after a stop-out

    # -- hard and soft portfolio limits -------------------------------------
    def check_limits(self, equity: float, enforce_halt: bool = True) -> str:
        """Updates peaks and returns 'ok', 'breaker' or 'halt' for the given equity."""
        self.hwm = max(self.hwm, equity)
        dd_all_time = 1.0 - equity / self.hwm
        self.halt_hit = equity <= self.floor or dd_all_time >= self.risk["halt_drawdown"]
        if self.halt_hit and enforce_halt and not self.halted:
            self.halted = True
            self.halt_reason = (
                f"equity {equity:.2f} at or below capital floor {self.floor:.2f}"
                if equity <= self.floor
                else f"drawdown {dd_all_time:.1%} from all-time high exceeded {self.risk['halt_drawdown']:.0%}"
            )
        if self.halted:
            return "halt"
        if self.cooldown > 0:
            return "breaker"
        self.breaker_peak = max(self.breaker_peak, equity)
        if 1.0 - equity / self.breaker_peak >= self.risk["breaker_drawdown"]:
            self.cooldown = int(self.risk["breaker_cooldown_days"])
            self.breaker_trips += 1
            return "breaker"
        return "ok"

    # -- daily decision -------------------------------------------------------
    def decide(self, close, score, eligible, vol, cur_w, equity: float, enforce_halt: bool = True,
               ret_window: np.ndarray | None = None):
        """Called once per closed daily candle.

        `ret_window` holds recent daily returns (rows = days, columns = coins) for
        estimating how the coins move together; without it, sizing assumes they
        move in lockstep (the cautious extreme).

        Returns (target_weights, trade_mask). Coins where trade_mask is False are
        left untouched; this keeps small drifts from generating fee-burning trades.
        """
        n = self.n
        everything = np.ones(n, dtype=bool)
        in_pause = self.cooldown > 0
        status = self.check_limits(equity, enforce_halt)
        if status != "ok":
            if status == "breaker" and in_pause:
                self.cooldown -= 1
                if self.cooldown == 0:
                    self.breaker_peak = equity  # resume with a fresh reference point
            self.peak_px[:] = np.nan
            return np.zeros(n), everything

        held = cur_w > 1e-6
        self.peak_px = np.where(held, np.fmax(self.peak_px, close), np.nan)
        self.stop_cd = np.maximum(self.stop_cd - 1, 0)
        trail = float(self.params["trail_stop"])
        if trail > 0:
            stopped = held & (close < self.peak_px * (1.0 - trail))
            self.stop_cd[stopped] = int(self.risk["stop_cooldown_days"])

        strength = np.asarray(eligible, dtype=float)  # conviction 0..1 (plain True/False also works)
        ok = (strength > 0) & (self.stop_cd == 0) & np.isfinite(score) & np.isfinite(vol) & (vol > 0)
        k = int(self.params["top_k"])
        ranked = np.argsort(-np.where(ok, score, -np.inf), kind="stable")
        rank = np.empty(n, dtype=int)
        rank[ranked] = np.arange(n)

        selected = held & ok & (rank < k + int(self.risk["keep_buffer"]))
        slots = k - int(selected.sum())
        for i in ranked:
            if slots <= 0 or not ok[i]:
                break
            if not selected[i]:
                selected[i] = True
                slots -= 1

        # Volatility targeting: each of the k slots gets an equal share of the risk
        # budget, so calm coins get more capital and wild ones less. Unfilled slots
        # stay in cash. With correlation sizing the selected coins are scaled together
        # so that, at full conviction, their combined volatility is
        # target_vol x (filled slots / k) given how they have actually moved together.
        # Without it, the coins are treated as perfectly correlated, which leaves the
        # portfolio well below target_vol.
        tw = np.zeros(n)
        idx = np.nonzero(selected)[0]
        base = (self.risk["target_vol"] / k) / vol[idx]
        if len(idx) > 1 and ret_window is not None and self.risk.get("sizing", "correlation") == "correlation":
            corr = correlation(ret_window[:, idx])
            base *= len(idx) / math.sqrt(max(float(corr.sum()), 1e-12))
            base = np.minimum(base, (self.risk["target_vol"] / k) / vol[idx] * math.sqrt(len(idx)))
        tw[idx] = np.minimum(self.risk["max_weight"], base) * strength[idx]
        total = tw.sum()
        if total > self.risk["max_exposure"]:
            tw *= self.risk["max_exposure"] / total

        mask = selected | held
        resize = selected & held
        small = resize & (np.abs(tw - cur_w) < np.maximum(0.01, self.risk["rebalance_band"] * tw))
        tw[small] = cur_w[small]
        mask[small] = False
        return tw, mask

    # -- persistence (live trader) --------------------------------------------
    def to_dict(self) -> dict:
        return {
            "hwm": self.hwm,
            "breaker_peak": self.breaker_peak,
            "cooldown": self.cooldown,
            "breaker_trips": self.breaker_trips,
            "halted": self.halted,
            "halt_reason": self.halt_reason,
            "peak_px": {c: (None if np.isnan(p) else float(p)) for c, p in zip(self.coins, self.peak_px)},
            "stop_cd": {c: int(v) for c, v in zip(self.coins, self.stop_cd)},
        }

    def load_dict(self, d: dict) -> None:
        self.hwm = float(d.get("hwm", self.hwm))
        self.breaker_peak = float(d.get("breaker_peak", self.breaker_peak))
        self.cooldown = int(d.get("cooldown", 0))
        self.breaker_trips = int(d.get("breaker_trips", 0))
        self.halted = bool(d.get("halted", False))
        self.halt_reason = d.get("halt_reason", "")
        for i, c in enumerate(self.coins):
            p = d.get("peak_px", {}).get(c)
            self.peak_px[i] = np.nan if p is None else float(p)
            self.stop_cd[i] = int(d.get("stop_cd", {}).get(c, 0))


def rebalance(cash: float, units: np.ndarray, px: np.ndarray, tw: np.ndarray, mask: np.ndarray,
              fee: float, slip: float, min_order: float = 0.0, impact: np.ndarray | None = None):
    """Moves a long-only spot portfolio toward target weights at prices `px`.

    Sells first, then buys with whatever cash is actually available, so cash can
    never go below zero and nothing is ever borrowed or shorted.
    Slippage on an order of value Q in coin i is slip + impact[i] * sqrt(Q)
    (see impact_factors); without `impact` it is the flat `slip`.
    Returns (cash, units, fills) where fills = [(coin_index, signed_qty, exec_price, fee_paid)].
    """
    units = units.copy()
    tradable = np.isfinite(px) & (px > 0)
    val = np.where(tradable, units * np.where(tradable, px, 0.0), 0.0)
    equity = cash + val.sum()
    delta = np.where(mask & tradable, tw * equity - val, 0.0)
    k = np.zeros(len(px)) if impact is None else np.nan_to_num(np.asarray(impact, dtype=float))
    slip_for = lambda i, value: min(slip + k[i] * math.sqrt(max(value, 0.0)), 0.5)  # noqa: E731
    fills = []

    for i in np.nonzero(delta < 0)[0]:
        qty = units[i] if tw[i] <= 0 else min(units[i], -delta[i] / px[i])
        if qty <= 0 or (qty * px[i] < min_order and tw[i] > 0):
            continue
        exec_px = px[i] * (1.0 - slip_for(i, qty * px[i]))
        paid_fee = qty * exec_px * fee
        cash += qty * exec_px - paid_fee
        units[i] -= qty
        if tw[i] <= 0:
            units[i] = 0.0
        fills.append((int(i), -float(qty), float(exec_px), float(paid_fee)))

    buys = np.nonzero(delta > 0)[0]
    if len(buys):
        # cash needed at the slippage of the full-size orders; scaled-down orders slip less, so this is a safe bound
        need = float(sum(delta[i] * (1.0 + slip_for(i, delta[i])) for i in buys)) * (1.0 + fee)
        scale = 1.0 if need <= cash else max(cash, 0.0) / need
        for i in buys:
            spend = delta[i] * scale
            if spend <= 0 or spend < min_order:
                continue
            exec_px = px[i] * (1.0 + slip_for(i, spend))
            qty = spend / px[i]
            paid_fee = qty * exec_px * fee
            cost = qty * exec_px + paid_fee
            if cost > cash:  # floating-point guard
                qty *= cash / cost
                paid_fee = qty * exec_px * fee
                cost = cash
            cash -= cost
            units[i] += qty
            fills.append((int(i), float(qty), float(exec_px), float(paid_fee)))
    return cash, units, fills
