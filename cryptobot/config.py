"""Configuration: built-in defaults, overridden by config.json, plus the fitted model.json."""
from __future__ import annotations

import copy
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
MODEL_PATH = ROOT / "model.json"
DATA_DIR = ROOT / "data"
STATE_DIR = ROOT / "state"
REPORT_DIR = ROOT / "reports"

DEFAULTS: dict = {
    # --- market data -------------------------------------------------------
    "data_quote": "USDT",          # pairs used for history + signals (longest history)
    "regime_coin": "BTC",
    "universe": ["BTC", "ETH", "BNB", "SOL", "XRP", "ADA", "DOGE", "AVAX", "LINK", "LTC", "DOT", "TRX"],
    # "fixed": trade the `universe` list above. "dynamic": each day, trade the
    # `universe_size` most-traded coins (median volume over `universe_volume_days`)
    # out of every coin that was ever among the `candidate_rank` most traded,
    # delisted ones included (built by `python -m cryptobot universe`). The audit
    # always runs the other mode too, to show how much survivorship bias matters.
    "universe_mode": "fixed",
    "universe_size": 12,
    "universe_volume_days": 90,
    "candidate_rank": 30,
    "start_date": "2017-08-17",
    "initial_capital": 10000.0,
    # --- trading costs assumed in backtests and paper trading ---------------
    # slippage: fixed part (half the bid-ask spread of a liquid coin).
    # impact: square-root market impact on top, slippage + impact x daily volatility x
    # sqrt(order value / typical daily turnover), so it grows with the order size and
    # is larger for volatile, thinly traded coins. 0 = flat slippage only.
    "costs": {"fee": 0.001, "slippage": 0.0005, "impact": 1.0},
    # Assumed yearly interest on cash the strategy is not using (0.03 = 3%). The bot
    # does NOT arrange this: only set it if you really earn it on the idle balance.
    # It is credited in backtests, the audit and paper trading, never in live mode.
    "cash_yield": 0.0,
    # --- risk limits (set by you, never optimised) --------------------------
    "risk": {
        "target_vol": 0.20,            # annualised portfolio volatility at full conviction with all top_k slots filled
        "sizing": "correlation",       # "correlation": size the basket using how the coins move together;
                                       # "independent": treat them as perfectly correlated (old behaviour, ~half the risk)
        "corr_window": 90,             # days of returns used to estimate correlations
        "max_weight": 0.25,            # max share of equity in one coin
        "max_exposure": 0.90,          # max share of equity invested (rest stays cash)
        "rebalance_band": 0.25,        # only resize a position if it is off by >25% of its target
        "vol_window": 30,
        "min_history_days": 200,       # coin must have this much history before it can be bought
        "min_quote_volume": 5_000_000, # median daily volume (quote currency) required
        "min_strength": 0.25,          # ensemble: share of settings that must agree before a coin is held
        "keep_buffer": 2,              # a held coin is kept while ranked within top_k + buffer
        "stop_cooldown_days": 10,      # days a coin is blocked after its trailing stop fires
        "breaker_drawdown": 0.12,      # go to cash if equity falls this far below its recent peak
        "breaker_cooldown_days": 14,   # ...and stay in cash this long
        "halt_drawdown": 0.25,         # stop trading entirely (manual resume) at this loss from all-time high
        "capital_floor": 0.80,         # stop trading entirely if equity <= 80% of starting capital
    },
    # --- strategy parameters: defaults, replaced by model.json after `fit` ---
    # A window given as a list is an ensemble: the rule is run with every listed
    # window and the answers are averaged (see strategy.compute_signals).
    "params": {
        "trend_window": [30, 50, 100, 150, 200],
        "mom_window": [20, 30, 60, 90, 120],
        "regime_window": [50, 100, 150, 200],
        "top_k": 5,
        "trail_stop": 0.2,
    },
    # --- search space for calibration on historical data --------------------
    # Each entry lists the alternatives to try. The windows have a single
    # alternative (the whole ensemble), so only basket size and stop distance are
    # tuned. The audit showed that tuning individual windows added nothing out of
    # sample, while averaging across them did.
    "grid": {
        "trend_window": [[30, 50, 100, 150, 200]],
        "mom_window": [[20, 30, 60, 90, 120]],
        "regime_window": [[50, 100, 150, 200]],
        "top_k": [5, 8, 12],
        "trail_stop": [0.0, 0.2, 0.3],
    },
    # --- research bookkeeping (see cryptobot/research.py) ---------------------
    "research": {
        # Method variants tried before research/trials.jsonl existed. Counted so the
        # significance test knows how many shots were taken: 2 designs (single windows
        # vs ensemble), 13 dip-buying variants, 18 funding-trade variants (3 sizes x
        # 2 rules x 3 coin sets) and 8 sizing/stop variants measured on 3 Dec 2026.
        "prior_trials": 41,
    },
    "warmup_days": 200,
    "walk_forward": {"min_train_days": 730, "test_days": 180, "anchored": True, "train_days": 1095},
    # --- unattended trader ---------------------------------------------------
    "live": {
        "mode": "paper",               # "paper" or "live"
        "exchange": "binance",         # any ccxt exchange id (live mode only)
        "trade_quote": "USDT",         # quote currency orders are placed in (e.g. USDC or EUR)
        "poll_minutes": 30,
        "refit_days": 90,              # recalibrate the model this often (0 = never)
        # A recalibrated model replaces model.json only if its walk-forward check
        # clears these bars; otherwise the old parameters stay and an alert is raised.
        "refit_gate": {"min_oos_sharpe": 0.8, "max_oos_drawdown": 0.25, "min_oos_cagr": 0.0},
        "min_order_value": 10.0,
        # Live orders are limit orders that fill immediately or not at all (IOC), at
        # most this far beyond the last price. Emergency exits accept a wider gap.
        "max_slippage": 0.01,
        "emergency_max_slippage": 0.05,
        "alert_after_failures": 3,     # alert after this many failed cycles in a row (0 = never)
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: Path | None = None) -> dict:
    path = path or CONFIG_PATH
    cfg = copy.deepcopy(DEFAULTS)
    if path.exists():
        cfg = _deep_merge(cfg, json.loads(path.read_text(encoding="utf-8")))
    return cfg


def load_model() -> dict | None:
    if MODEL_PATH.exists():
        return json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    return None


def active_params(cfg: dict) -> tuple[dict, dict | None]:
    """Strategy parameters in use: the fitted model if present, else config defaults."""
    model = load_model()
    if model and "params" in model:
        return dict(model["params"]), model
    return dict(cfg["params"]), None


def write_json_atomic(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, default=str), encoding="utf-8")
    for attempt in range(20):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            # Windows: a virus scanner or indexer may hold the file for a moment.
            if attempt == 19:
                raise
            time.sleep(0.05 * (attempt + 1))
