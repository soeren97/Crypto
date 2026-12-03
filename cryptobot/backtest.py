"""Day-by-day simulation of the strategy on historical candles.

Timeline per day t: orders decided at yesterday's close fill at today's open
(with slippage and fees), the portfolio is valued at today's close, then the
Engine decides tomorrow's orders using only data up to today's close.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .strategy import Engine, compute_signals, impact_factors, rebalance, return_window


@dataclass
class BacktestResult:
    equity: pd.Series
    weights: pd.DataFrame | None = None
    trades: pd.DataFrame | None = None        # completed (and still-open) holding periods
    fees: float = 0.0
    traded_value: float = 0.0
    n_orders: int = 0
    breaker_trips: int = 0
    halt_dates: list = field(default_factory=list)  # days a hard limit was breached

    @property
    def returns(self) -> pd.Series:
        return self.equity.pct_change().fillna(0.0)


def run_backtest(panel: dict[str, pd.DataFrame], params: dict, cfg: dict, *, signals: dict | None = None,
                 record: bool = True, exec_delay: int = 0, cost_mult: float = 1.0,
                 risk_override: dict | None = None, enforce_halt: bool = False,
                 start_date=None, cash_yield: float | None = None) -> BacktestResult:
    risk = dict(cfg["risk"], **(risk_override or {}))
    fee = cfg["costs"]["fee"] * cost_mult
    slip = cfg["costs"]["slippage"] * cost_mult
    impact_coef = float(cfg["costs"].get("impact", 0.0)) * cost_mult
    capital = float(cfg["initial_capital"])
    daily_interest = float(cfg.get("cash_yield", 0.0) if cash_yield is None else cash_yield) / 365.0
    close_df = panel["close"]
    coins = list(close_df.columns)
    dates = close_df.index
    if signals is None:
        signals = compute_signals(panel, params, risk, cfg["regime_coin"])

    O = panel["open"].to_numpy()
    C = close_df.to_numpy()
    S = signals["score"].to_numpy()
    V = signals["vol"].to_numpy()
    E = signals["strength"].to_numpy()
    R = signals["ret"].to_numpy()
    # for impact, a coin whose data stopped keeps its last known volatility and turnover (past data only)
    Vi, Ai = signals["vol"].ffill().to_numpy(), signals["adv"].ffill().to_numpy()
    T, n = C.shape
    start = min(int(cfg["warmup_days"]), T - 1)
    if start_date is not None:
        start = min(max(start, int(dates.searchsorted(pd.Timestamp(start_date)))), T - 1)

    engine = Engine(coins, params, risk, capital)
    cash = capital
    units = np.zeros(n)
    last_px = np.full(n, np.nan)
    queue: list = []  # decisions waiting to be executed
    equity = np.full(T, capital)
    weights = np.zeros((T, n)) if record else None
    fees_total = traded = 0.0
    n_orders = 0
    halt_dates = []
    # per-coin holding-period bookkeeping
    cost_basis = np.zeros(n)
    proceeds = np.zeros(n)
    entry_date: list = [None] * n
    trades = []

    for t in range(start, T):
        if queue and queue[0][0] <= t:
            _, tw, mask, k = queue.pop(0)
            px = np.where(np.isfinite(O[t]), O[t], last_px)
            cash, units, fills = rebalance(cash, units, px, tw, mask, fee, slip, impact=k)
            for i, qty, exec_px, paid in fills:
                fees_total += paid
                traded += abs(qty) * exec_px
                n_orders += 1
                if not record:
                    continue
                if qty > 0:
                    if entry_date[i] is None:
                        entry_date[i] = dates[t]
                    cost_basis[i] += qty * exec_px + paid
                else:
                    proceeds[i] += -qty * exec_px - paid
                    if units[i] <= 0:
                        trades.append((coins[i], entry_date[i], dates[t], cost_basis[i], proceeds[i] - cost_basis[i], False))
                        cost_basis[i] = proceeds[i] = 0.0
                        entry_date[i] = None
        cash += cash * daily_interest  # assumed interest on idle cash (0 unless cash_yield is set)
        last_px = np.where(np.isfinite(C[t]), C[t], last_px)
        val = np.where(units > 0, units * np.nan_to_num(last_px), 0.0)
        eq = cash + val.sum()
        equity[t] = eq
        cur_w = val / eq if eq > 0 else np.zeros(n)
        if record:
            weights[t] = cur_w
        tw, mask = engine.decide(C[t], S[t], E[t], V[t], cur_w, eq, enforce_halt=enforce_halt,
                                 ret_window=return_window(R, t, risk))
        if engine.halt_hit:
            halt_dates.append(dates[t])
        # impact uses volatility and turnover known at the decision, not at the fill
        queue.append((t + 1 + exec_delay, tw, mask, impact_factors(Vi[t], Ai[t], impact_coef)))

    idx = dates[start:]
    result = BacktestResult(
        equity=pd.Series(equity[start:], index=idx, name="equity"),
        fees=fees_total, traded_value=traded, n_orders=n_orders,
        breaker_trips=engine.breaker_trips, halt_dates=halt_dates,
    )
    if record:
        for i in range(n):  # value still-open positions at the last close
            if units[i] > 0:
                trades.append((coins[i], entry_date[i], dates[-1], cost_basis[i],
                               proceeds[i] + units[i] * last_px[i] - cost_basis[i], True))
        result.weights = pd.DataFrame(weights[start:], index=idx, columns=coins)
        result.trades = pd.DataFrame(trades, columns=["coin", "entry", "exit", "cost", "pnl", "open"])
    return result


def buy_and_hold(panel: dict[str, pd.DataFrame], cfg: dict, coins: list[str] | None = None) -> pd.Series:
    """Benchmark: equal-weight buy and hold (daily rebalanced), no costs."""
    start = int(cfg["warmup_days"])
    close = panel["close"] if coins is None else panel["close"][coins]
    r = close.pct_change(fill_method=None).iloc[start:].mean(axis=1, skipna=True).fillna(0.0)
    r.iloc[0] = 0.0
    return float(cfg["initial_capital"]) * (1.0 + r).cumprod()
