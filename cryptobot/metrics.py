"""Performance statistics for an equity curve (daily values, crypto trades 365 days/year)."""
from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np
import pandas as pd

ANN = 365


def drawdown(equity: pd.Series) -> pd.Series:
    return 1.0 - equity / equity.cummax()


def objective(returns: np.ndarray) -> float:
    """What calibration maximises: growth per unit of drawdown pain ("Ulcer performance index").

    Rewards a curve that climbs steadily and penalises deep or long drawdowns,
    so a lucky spike followed by a slump scores worse than slow consistent gains.
    """
    if len(returns) < 2:
        return 0.0
    eq = np.cumprod(1.0 + returns)
    years = len(returns) / ANN
    cagr = eq[-1] ** (1.0 / years) - 1.0 if eq[-1] > 0 else -1.0
    dd = 1.0 - eq / np.maximum.accumulate(eq)
    ulcer = math.sqrt(float(np.mean(dd ** 2)))
    if cagr <= 0:
        return float(cagr)
    return float(cagr / max(ulcer, 0.02))


def monthly_returns(equity: pd.Series) -> pd.Series:
    m = equity.resample("ME").last()
    first = pd.Series([equity.iloc[0]], index=[equity.index[0] - pd.Timedelta(days=1)])
    return pd.concat([first, m]).pct_change().iloc[1:]


def yearly_returns(equity: pd.Series) -> pd.Series:
    y = equity.resample("YE").last()
    first = pd.Series([equity.iloc[0]], index=[equity.index[0] - pd.Timedelta(days=1)])
    out = pd.concat([first, y]).pct_change().iloc[1:]
    out.index = out.index.year
    return out


def compute_metrics(equity: pd.Series) -> dict:
    equity = equity.dropna()
    r = equity.pct_change().dropna()
    days = max((equity.index[-1] - equity.index[0]).days, 1)
    years = days / 365.25
    total = equity.iloc[-1] / equity.iloc[0] - 1.0
    cagr = (1.0 + total) ** (1.0 / years) - 1.0 if total > -1 else -1.0
    sd = float(r.std()) if len(r) > 1 else 0.0
    vol = sd * math.sqrt(ANN)
    sharpe = float(r.mean()) / sd * math.sqrt(ANN) if sd > 0 else 0.0
    downside = float(np.sqrt(np.mean(np.minimum(r, 0.0) ** 2))) if len(r) else 0.0
    sortino = float(r.mean()) / downside * math.sqrt(ANN) if downside > 0 else 0.0
    dd = drawdown(equity)
    max_dd = float(dd.max())
    ulcer = math.sqrt(float((dd ** 2).mean()))
    # longest stretch below a previous high
    under = (dd > 1e-9).to_numpy()
    longest = cur = 0
    for u in under:
        cur = cur + 1 if u else 0
        longest = max(longest, cur)
    m = monthly_returns(equity)
    active = m[m.abs() > 1e-9]
    # how close log-equity is to a straight line (1.0 = perfectly steady compounding)
    x = np.arange(len(equity))
    y = np.log(equity.to_numpy())
    r2 = float(np.corrcoef(x, y)[0, 1] ** 2) if len(equity) > 2 and y.std() > 0 else 0.0
    slope_up = bool(len(equity) > 2 and np.polyfit(x, y, 1)[0] > 0)
    t_stat = float(r.mean()) / (sd / math.sqrt(len(r))) if sd > 0 else 0.0
    return {
        "start": str(equity.index[0].date()),
        "end": str(equity.index[-1].date()),
        "years": years,
        "total_return": float(total),
        "cagr": float(cagr),
        "volatility": vol,
        "sharpe": sharpe,
        "sortino": sortino,
        "max_drawdown": max_dd,
        "ulcer_index": ulcer,
        "upi": float(cagr / max(ulcer, 0.02)) if cagr > 0 else float(cagr),
        "calmar": float(cagr / max_dd) if max_dd > 0 else 0.0,
        "longest_underwater_days": int(longest),
        "months": int(len(m)),
        "positive_months": float((m > 1e-9).mean()) if len(m) else 0.0,
        "positive_active_months": float((active > 0).mean()) if len(active) else 0.0,
        "flat_months": float(1.0 - len(active) / len(m)) if len(m) else 0.0,
        "best_month": float(m.max()) if len(m) else 0.0,
        "worst_month": float(m.min()) if len(m) else 0.0,
        "worst_day": float(r.min()) if len(r) else 0.0,
        "trend_r2": r2 if slope_up else 0.0,
        "t_stat": t_stat,
    }


def trade_stats(trades: pd.DataFrame | None) -> dict:
    if trades is None or trades.empty:
        return {"n_trades": 0, "win_rate": 0.0, "profit_factor": 0.0, "avg_hold_days": 0.0}
    wins = trades.loc[trades.pnl > 0, "pnl"].sum()
    losses = -trades.loc[trades.pnl <= 0, "pnl"].sum()
    hold = (pd.to_datetime(trades["exit"]) - pd.to_datetime(trades["entry"])).dt.days
    return {
        "n_trades": int(len(trades)),
        "win_rate": float((trades.pnl > 0).mean()),
        "profit_factor": float(wins / losses) if losses > 0 else float("inf"),
        "avg_hold_days": float(hold.mean()),
        "avg_win": float(trades.loc[trades.pnl > 0, "pnl"].mean()) if (trades.pnl > 0).any() else 0.0,
        "avg_loss": float(trades.loc[trades.pnl <= 0, "pnl"].mean()) if (trades.pnl <= 0).any() else 0.0,
    }


def deflated_sharpe(returns: np.ndarray, n_trials: int) -> dict:
    """Probability that the true Sharpe ratio is above zero, after allowing for the
    best of `n_trials` attempts being picked (Bailey & Lopez de Prado, 2014).

    Under "no skill", the best of N tries still shows a positive Sharpe ratio by
    luck; that expected maximum is the bar to clear. Fat tails and skew widen the
    uncertainty. 0.95 or more = convincing; 0.5 = a coin flip.
    """
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    t = len(r)
    sd = float(r.std(ddof=1)) if t > 2 else 0.0
    if sd <= 0:
        return {"dsr": 0.0, "psr": 0.0, "sharpe_bar": 0.0, "n_trials": int(n_trials)}
    sr = float(r.mean()) / sd                     # daily, not annualised
    z = (r - r.mean()) / sd
    skew, kurt = float(np.mean(z ** 3)), float(np.mean(z ** 4))
    nd = NormalDist()
    n = max(int(n_trials), 1)
    gamma = 0.5772156649
    if n > 1:
        expected_max = (1 - gamma) * nd.inv_cdf(1 - 1 / n) + gamma * nd.inv_cdf(1 - 1 / (n * math.e))
    else:
        expected_max = 0.0
    bar = expected_max * math.sqrt(1.0 / (t - 1))  # spread of Sharpe estimates when there is no skill
    denom = math.sqrt(max(1 - skew * sr + (kurt - 1) / 4 * sr ** 2, 1e-12))
    psr = nd.cdf(sr * math.sqrt(t - 1) / denom)
    dsr = nd.cdf((sr - bar) * math.sqrt(t - 1) / denom)
    return {"dsr": float(dsr), "psr": float(psr), "sharpe_bar": float(bar * math.sqrt(ANN)), "n_trials": n}


def bootstrap_band(returns: np.ndarray, horizon: int, sims: int = 4000, block: int = 20, seed: int = 11) -> np.ndarray:
    """Total returns over `horizon` days from history resampled in blocks (what the past says to expect)."""
    r = np.asarray(returns, dtype=float)
    n = len(r)
    horizon = max(int(horizon), 1)
    if n < block * 3:
        return np.array([])
    rng = np.random.default_rng(seed)
    n_blocks = math.ceil(horizon / block)
    starts = rng.integers(0, n - block, size=(sims, n_blocks))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(sims, -1)[:, :horizon]
    return np.prod(1.0 + r[idx], axis=1) - 1.0
