"""The unattended trader: wakes up, reads new closed candles, lets the Engine decide, trades.

State (cash, holdings, risk state, equity history) lives in state/<mode>.json and
is rewritten atomically after every step, so the bot can be stopped and restarted
at any time.
"""
from __future__ import annotations

import csv
import json
import logging
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from .broker import make_broker
from .config import STATE_DIR, active_params, write_json_atomic
from .data import load_panel
from .optimize import fit
from .strategy import Engine, compute_signals, return_window

log = logging.getLogger("cryptobot")


def setup_logging() -> None:
    if log.handlers:
        return
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    for handler in (logging.StreamHandler(), logging.FileHandler(STATE_DIR / "bot.log", encoding="utf-8")):
        handler.setFormatter(fmt)
        log.addHandler(handler)
    log.setLevel(logging.INFO)


def state_path(mode: str):
    return STATE_DIR / f"{mode}.json"


def load_state(cfg: dict) -> dict:
    path = state_path(cfg["live"]["mode"])
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "mode": cfg["live"]["mode"],
        "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "initial_capital": float(cfg["initial_capital"]),
        "cash": float(cfg["initial_capital"]),
        "units": {},
        "engine": {},
        "last_candle": None,
        "history": [],
    }


class Trader:
    def __init__(self, cfg: dict):
        setup_logging()
        self.cfg = cfg
        self.mode = cfg["live"]["mode"]
        self.broker = make_broker(cfg)
        self.state = load_state(cfg)
        self.clock = lambda: pd.Timestamp.now(tz="UTC").tz_localize(None)
        self.trading: set = set()
        if not state_path(self.mode).exists() and self.mode == "live":
            have = self.broker.available_cash()
            if have is not None and have < self.state["cash"]:
                raise SystemExit(f"Exchange has {have:.2f} {cfg['live']['trade_quote']} free but initial_capital is {self.state['cash']:.2f}. Lower initial_capital in config.json.")

    # -- helpers ---------------------------------------------------------------
    def _save(self) -> None:
        write_json_atomic(state_path(self.mode), self.state)

    def _log_fills(self, fills, coins) -> None:
        if not fills:
            return
        path = STATE_DIR / "trades.csv"
        new = not path.exists()
        with path.open("a", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["time_utc", "mode", "coin", "side", "quantity", "price", "fee"])
            for i, qty, px, fee in fills:
                w.writerow([datetime.now(timezone.utc).isoformat(timespec="seconds"), self.mode, coins[i], "buy" if qty > 0 else "sell", abs(qty), px, fee])
                log.info("%s %s %.8f @ %.6f (fee %.4f)", "BUY " if qty > 0 else "SELL", coins[i], abs(qty), px, fee)

    def _maybe_refit(self, panel) -> None:
        params, model = active_params(self.cfg)
        every = int(self.cfg["live"]["refit_days"])
        if model is None:
            log.info("no fitted model yet - calibrating on history")
            fit(panel, self.cfg, verbose=False)
        elif every > 0:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(model["fitted_at"])).days
            if age >= every:
                log.info("model is %d days old - recalibrating", age)
                new = fit(panel, self.cfg, verbose=False)["model"]["params"]
                log.info("parameters now %s", new)

    def _now_prices(self, coins, fallback: np.ndarray) -> np.ndarray:
        # Ask only for coins that still trade: a delisted symbol would make the whole request fail.
        asking = [c for c in coins if c in self.trading]
        try:
            live = self.broker.prices(asking) if asking else {}
        except Exception as e:
            log.warning("could not fetch current prices (%s); using last close", e)
            live = {}
        return np.array([live.get(c, fallback[i]) for i, c in enumerate(coins)], dtype=float)

    # -- one cycle ---------------------------------------------------------------
    def run_once(self) -> dict:
        cfg, st = self.cfg, self.state
        panel = load_panel(cfg, update=True)
        self._maybe_refit(panel)
        params, _ = active_params(cfg)
        close = panel["close"]
        coins, dates = list(close.columns), close.index
        engine = Engine(coins, params, cfg["risk"], st["initial_capital"])
        engine.load_dict(st.get("engine", {}))
        units = np.array([float(st["units"].get(c, 0.0)) for c in coins])
        cash = float(st["cash"])
        last_close = close.ffill().iloc[-1].to_numpy()
        latest = dates[-1]
        self.trading = set(close.columns[close.iloc[-3:].notna().any().to_numpy()])
        stale = (self.clock() - latest).days > 2
        if stale:
            log.warning("newest candle is %s - market data looks stale; not opening new positions", latest.date())

        seen = pd.Timestamp(st["last_candle"]) if st["last_candle"] else None
        todo = [latest] if seen is None else list(dates[dates > seen])
        fills = []
        action = "wait"
        if todo and not stale:
            signals = compute_signals(panel, params, cfg["risk"], cfg["regime_coin"])
            tradable = self.broker.tradable(coins)
            filled_close = close.ffill()
            # Paper mode credits the assumed idle-cash interest, like the backtest does.
            # Live mode never does: real cash is whatever the exchange account holds.
            daily_interest = float(cfg.get("cash_yield", 0.0)) / 365.0 if self.mode == "paper" else 0.0
            for d in todo:
                is_last = d == todo[-1]
                cash += cash * daily_interest
                px = self._now_prices(coins, last_close) if is_last else filled_close.loc[d].to_numpy()
                val = np.where(units > 0, units * np.nan_to_num(px), 0.0)
                equity = cash + val.sum()
                cur_w = val / equity if equity > 0 else np.zeros(len(coins))
                tw, mask = engine.decide(
                    close.loc[d].to_numpy(), signals["score"].loc[d].to_numpy(),
                    signals["strength"].loc[d].to_numpy() * tradable, signals["vol"].loc[d].to_numpy(),
                    cur_w, equity, enforce_halt=True,
                    ret_window=return_window(signals["ret"], dates.get_loc(d), cfg["risk"]))
                if is_last:  # only the newest decision is traded; older ones just update risk state
                    cash, units, fills = self.broker.execute(cash, units, px, tw, mask, coins)
            st["last_candle"] = str(latest.date())
            action = "halted" if engine.halted else "paused" if engine.cooldown > 0 else "rebalanced"
        else:
            # Between candles: watch the loss limits with live prices and get out if one is hit.
            px = self._now_prices(coins, last_close)
            equity = cash + float(np.nansum(np.where(units > 0, units * px, 0.0)))
            status = engine.check_limits(equity, enforce_halt=True)
            if status != "ok" and units.sum() > 0:
                log.warning("loss limit reached intraday (%s) - selling all positions", status)
                cash, units, fills = self.broker.execute(cash, units, px, np.zeros(len(coins)), np.ones(len(coins), dtype=bool), coins)
                action = "emergency_exit"

        px = self._now_prices(coins, last_close)
        equity = cash + float(np.nansum(np.where(units > 0, units * px, 0.0)))
        self._log_fills(fills, coins)
        st["cash"] = cash
        st["units"] = {c: float(u) for c, u in zip(coins, units) if u > 0}
        st["engine"] = engine.to_dict()
        st["params"] = params
        st["equity"] = equity
        st["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if action in ("rebalanced", "paused", "halted"):
            st["history"].append({"date": st["last_candle"], "equity": equity})
        self._save()
        if action != "wait":
            log.info("%s | equity %.2f | cash %.2f | positions %s", action, equity, cash,
                     {c: round(u * p / equity, 3) for c, u, p in zip(coins, units, px) if u > 0} or "none")
        if engine.halted:
            log.error("TRADING HALTED: %s. Review, then run `python -m cryptobot resume` to continue.", engine.halt_reason)
        return {"action": action, "equity": equity, "cash": cash, "fills": len(fills), "halted": engine.halted}

    def run_forever(self) -> None:
        minutes = float(self.cfg["live"]["poll_minutes"])
        log.info("cryptobot started in %s mode; checking every %.0f minutes (Ctrl+C to stop)", self.mode.upper(), minutes)
        while True:
            try:
                self.run_once()
            except KeyboardInterrupt:
                raise
            except Exception:
                log.exception("cycle failed; will retry next cycle")
            try:
                time.sleep(minutes * 60)
            except KeyboardInterrupt:
                log.info("stopped by user")
                return


def status(cfg: dict) -> None:
    path = state_path(cfg["live"]["mode"])
    if not path.exists():
        print(f"No {cfg['live']['mode']} trading state yet. Start with: python -m cryptobot run")
        return
    st = json.loads(path.read_text(encoding="utf-8"))
    eq, start = st.get("equity", st["cash"]), st["initial_capital"]
    eng = st.get("engine", {})
    print(f"Mode            {st['mode']}")
    print(f"Started         {st['started']}   last candle processed: {st['last_candle']}   updated: {st.get('updated')}")
    print(f"Equity          {eq:,.2f}  ({eq / start - 1:+.2%} since start at {start:,.2f})")
    print(f"Cash            {st['cash']:,.2f}")
    print(f"Holdings        {st['units'] or 'none'}")
    print(f"All-time high   {eng.get('hwm', start):,.2f}   breaker pauses so far: {eng.get('breaker_trips', 0)}   pause days left: {eng.get('cooldown', 0)}")
    print(f"Parameters      {st.get('params')}")
    if eng.get("halted"):
        print(f"HALTED          {eng.get('halt_reason')}  -> `python -m cryptobot resume` to continue")


def resume(cfg: dict) -> None:
    """Clears a hard halt. Loss limits are re-based to the current equity."""
    path = state_path(cfg["live"]["mode"])
    if not path.exists():
        print("Nothing to resume.")
        return
    st = json.loads(path.read_text(encoding="utf-8"))
    eq = float(st.get("equity", st["cash"]))
    st["engine"].update({"halted": False, "halt_reason": "", "cooldown": 0, "hwm": eq, "breaker_peak": eq})
    st["initial_capital"] = eq
    write_json_atomic(path, st)
    print(f"Halt cleared. Loss limits now measured from current equity {eq:,.2f} (floor {cfg['risk']['capital_floor'] * eq:,.2f}).")
