"""The unattended trader: wakes up, reads new closed candles, lets the Engine decide, trades.

State (cash, holdings, risk state, equity history, journal of orders in flight)
lives in state/<mode>.json and is rewritten atomically after every order and at
the end of every cycle, so the bot can be stopped and restarted at any time.

With tranches (`tranches.count` K > 1) the state holds one *book* per tranche under
"books" ({"0": ..., "8": ..., "16": ...}): each is exactly the single-copy state
(cash, holdings, risk state, journal) at 1/K of the capital, deciding on its own daily
candle (closing at 00, 08 or 16 UTC), with its own loss limits, as in the backtest
(tranches.run_tranches). The equity history is the sum of the books.
"""
from __future__ import annotations

import csv
import json
import logging
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import alerts
from .broker import make_broker
from .config import MODEL_PATH, STATE_DIR, active_params, write_json_atomic

# fee_value: all fees valued in the quote currency; fee_detail: "COIN:amount;..." as charged
TRADE_LOG_COLUMNS = ["time_utc", "mode", "coin", "side", "quantity", "price", "quote", "quote_amount",
                     "fee_value", "fee_detail", "order_id", "client_order_id"]
from .data import load_method_panels, load_panel
from .optimize import fit
from .runlock import AlreadyRunning, RunLock
from .strategy import Engine, _windows, compute_signals, impact_factors, return_window
from .tranches import tranche_hours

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


def run_lock() -> RunLock:
    """Held by `run` (for its whole life) and `resume`, so only one of them touches the state at a time."""
    return RunLock(STATE_DIR / "run.lock")


def state_path(mode: str):
    return STATE_DIR / f"{mode}.json"


def _new_book(capital: float) -> dict:
    return {"initial_capital": capital, "original_capital": capital, "cash": capital, "units": {},
            "engine": {}, "last_candle": None, "pending_orders": []}


def load_state(cfg: dict) -> dict:
    path = state_path(cfg["live"]["mode"])
    hours = tranche_hours(cfg)
    if path.exists():
        st = json.loads(path.read_text(encoding="utf-8"))
        have = sorted(int(h) for h in st["books"]) if "books" in st else [0]
        if have != hours:
            raise SystemExit(
                f"{path} was written for decision hour(s) {have} UTC but the config trades {hours} "
                f"(tranches.count). Close the positions of the old setup, rename the file "
                f"(e.g. {path.stem}-old.json) and start again.")
    else:
        capital = float(cfg["initial_capital"])
        st = {
            "mode": cfg["live"]["mode"],
            "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "initial_capital": capital,
            "history": [],
        }
        if hours == [0]:
            st.update({"cash": capital, "units": {}, "engine": {}, "last_candle": None})
        else:
            st["books"] = {str(h): _new_book(capital / len(hours)) for h in hours}
    # initial_capital is what the capital floor is measured from; original_capital never changes.
    st.setdefault("original_capital", st["initial_capital"])
    st.setdefault("failed_cycles", 0)
    for _, book in state_books(st):
        book.setdefault("original_capital", book["initial_capital"])
        book.setdefault("pending_orders", [])
    return st


def state_books(st: dict) -> list[tuple[int, dict]]:
    """(hour, book) pairs: the state itself for a single copy, else each tranche's book."""
    if "books" in st:
        return [(int(h), st["books"][h]) for h in sorted(st["books"], key=int)]
    return [(0, st)]


def book_equity(book: dict) -> float:
    return float(book.get("equity", book["cash"]))


def refit_gate(model: dict, cfg: dict) -> tuple[bool, str]:
    """Whether a freshly calibrated model may replace the current one."""
    gate = cfg["live"].get("refit_gate", {})
    m = model["walk_forward"]["oos_metrics"]
    problems = []
    if m["sharpe"] < float(gate.get("min_oos_sharpe", float("-inf"))):
        problems.append(f"walk-forward Sharpe {m['sharpe']:.2f} below {gate['min_oos_sharpe']}")
    if m["max_drawdown"] > float(gate.get("max_oos_drawdown", float("inf"))):
        problems.append(f"walk-forward worst drawdown {m['max_drawdown']:.1%} above {gate['max_oos_drawdown']:.0%}")
    if m["cagr"] < float(gate.get("min_oos_cagr", float("-inf"))):
        problems.append(f"walk-forward growth {m['cagr']:.1%}/yr below {gate['min_oos_cagr']:.0%}")
    return not problems, "; ".join(problems) or "passed"


def history_needed(cfg: dict, params: dict) -> int:
    """Days of candles the newest decision depends on: the longest window of the signals, the
    risk rules and the universe ranking. Older candles cannot change it."""
    risk = cfg["risk"]
    vol = int(risk["vol_window"])
    return max(max(_windows(params["trend_window"])), max(_windows(params["regime_window"])),
               max(_windows(params["mom_window"])) + vol,  # momentum is scaled by the volatility of its start day
               vol + 1, int(risk["min_history_days"]), int(risk.get("corr_window", 90)) + 1,
               int(cfg.get("universe_volume_days", 90)), 30)  # 30: the turnover median in compute_signals


def history_start(cfg: dict, params: dict, books, now: pd.Timestamp) -> pd.Timestamp | None:
    """First day of candles the trader loads (live.history_days before the oldest day a book
    still has to process), or None for the whole history (history_days 0)."""
    days = int(cfg["live"].get("history_days", 0))
    if days <= 0:
        return None
    need = history_needed(cfg, params)
    if days < need + 30:  # a setting error must not stop the loss limits: load everything instead
        log.warning("live.history_days is %d, but the signals need %d days of candles plus some slack for "
                    "missing days; loading the whole history (use at least %d, or 0)", days, need, need + 30)
        return None
    # a book that missed days replays them all, and each needs its own full window before it
    seen = [pd.Timestamp(b["last_candle"]) for _, b in books if b.get("last_candle")]
    anchor = min(seen + [now.normalize()])
    return anchor - pd.Timedelta(days=days)


def missing_holdings(panels: dict, books) -> list[str]:
    """Coins a book holds (or has orders in flight for) that have no candle in its panel."""
    out = []
    for h, book in books:
        close = panels[h]["close"]
        held = set(book["units"]) | {o.get("coin") for o in book.get("pending_orders", []) if isinstance(o, dict)}
        out += [f"{c} ({int(h):02d}:00)" for c in sorted(c for c in held if c)
                if c not in close.columns or not close[c].notna().any()]
    return out


def without_unconfirmed_days(panel: dict[str, pd.DataFrame], regime_coin: str) -> dict[str, pd.DataFrame]:
    """Drops the newest day(s) while the regime coin's candle for them is not in yet.

    If BTC's update fails, or arrives later than the other coins', the newest row has every coin but
    BTC. Treated as a closed day, the market filter would read "off" for want of a price, the whole
    book would be sold, and the day marked as done. Instead the day waits until BTC's candle is in;
    meanwhile the loss limits are still watched with live prices. A long outage shows up as stale data.
    Only trailing days are dropped: gaps further back are history, the same for trader and backtest.
    """
    have = panel["close"][regime_coin].notna().to_numpy()
    if not len(have) or have[-1] or not have.any():
        return panel
    last = panel["close"].index[np.flatnonzero(have)[-1]]
    log.warning("no %s candle yet for %s; waiting before treating it as a closed day",
                regime_coin, ", ".join(str(d.date()) for d in panel["close"].index[panel["close"].index > last]))
    return {k: v.loc[:last] for k, v in panel.items()}


def not_yet_closed_dropped(panel: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """A tranche's panel shares the date index of the 00:00 candles, so until its own hour has
    passed its newest row is empty (no coin has a close). That is a day still open, not a missing
    BTC candle: drop it quietly."""
    have = panel["close"].notna().any(axis=1).to_numpy()
    if not len(have) or have[-1] or not have.any():
        return panel
    last = panel["close"].index[np.flatnonzero(have)[-1]]
    return {k: v.loc[:last] for k, v in panel.items()}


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
            if have is not None and have < sum(b["cash"] for _, b in state_books(self.state)):
                raise SystemExit(f"Exchange has {have:.2f} {cfg['live']['trade_quote']} free but initial_capital is {self.state['initial_capital']:.2f}. Lower initial_capital in config.json.")

    # -- helpers ---------------------------------------------------------------
    def _save(self) -> None:
        write_json_atomic(state_path(self.mode), self.state)

    def _alert(self, level: str, title: str, detail: str = "") -> None:
        alerts.send(level, title, detail, mode=self.mode, directory=STATE_DIR)

    def _checkpoint(self, book, coins):
        """Saves cash and holdings after every order (used by the live broker)."""
        def save(cash, units):
            book["cash"] = float(cash)
            book["units"] = {c: float(u) for c, u in zip(coins, units) if u > 0}
            self._save()
        return save

    def _log_fills(self, fills, coins) -> None:
        self._log_trades([(coins[f[0]], *f[1:]) for f in fills])

    def _log_trades(self, rows) -> None:
        """Appends fills to state/trades.csv with what a tax return needs: the fill time
        from the exchange, the quote amount, every fee in the coin it was paid in (a fee
        paid in BNB is a sale of BNB), and the exchange's order id to match its statements."""
        if not rows:
            return
        path = STATE_DIR / "trades.csv"
        if path.exists():
            with path.open(newline="", encoding="utf-8") as fh:
                header = next(csv.reader(fh), [])
            if header != TRADE_LOG_COLUMNS:  # older layout: keep it as it is, start a new file
                stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
                path.rename(path.with_name(f"trades-old-{stamp}.csv"))
        new = not path.exists()
        quote = self.cfg["live"]["trade_quote"]
        with path.open("a", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(TRADE_LOG_COLUMNS)
            for coin, qty, px, fee, *extra in rows:
                d = extra[0] if extra else {}
                w.writerow([d.get("time") or datetime.now(timezone.utc).isoformat(timespec="seconds"), self.mode, coin,
                            "buy" if qty > 0 else "sell", abs(qty), px, d.get("quote", quote),
                            d.get("quote_amount", abs(qty) * px), fee, d.get("fee_detail", f"{quote}:{fee:.12g}" if fee else ""),
                            d.get("order_id") or "", d.get("client_order_id") or ""])
                log.info("%s %s %.8f @ %.6f (fee %.4f)", "BUY " if qty > 0 else "SELL", coin, abs(qty), px, fee)

    def _report_broker_problems(self) -> None:
        for p in getattr(self.broker, "problems", []):
            self._alert("warning", "Order problem", p)

    def _sync_with_exchange(self) -> None:
        """Live only: books orders an interrupted cycle left behind, then caps the ledger at real balances.
        With tranches the books share one exchange account: their sum is what is checked."""
        books = [b for _, b in state_books(self.state)]
        for book in books:
            if book["pending_orders"]:
                notes, fills = self.broker.resolve_pending(book)
                self._save()
                self._log_trades(fills)
                self._report_broker_problems()
                for n in notes:
                    self._alert("warning", "Order from an interrupted cycle", n)
        left = sum(len(b["pending_orders"]) for b in books)
        if left:
            raise RuntimeError(f"{left} order(s) from an earlier cycle could not be checked; not trading until they can")
        if len(books) == 1:
            notes = self.broker.reconcile(books[0])
        else:
            merged = {"cash": sum(float(b["cash"]) for b in books), "units": {}}
            for b in books:
                for c, u in b["units"].items():
                    merged["units"][c] = merged["units"].get(c, 0.0) + float(u)
            before = {"cash": merged["cash"], "units": dict(merged["units"])}
            notes = self.broker.reconcile(merged)
            if notes:  # lower every book in proportion to its share
                for b in books:
                    if before["cash"] > 0:
                        b["cash"] = float(b["cash"]) * merged["cash"] / before["cash"]
                    for c in list(b["units"]):
                        f = merged["units"].get(c, 0.0) / before["units"][c] if before["units"][c] > 0 else 0.0
                        if f < 1.0:
                            if f > 0:
                                b["units"][c] = float(b["units"][c]) * f
                            else:
                                del b["units"][c]
        if notes:
            self._save()
            for n in notes:
                self._alert("critical", "Ledger was above the exchange balance", n)

    def _refit_reason(self) -> str | None:
        """Why the model should be recalibrated this cycle, or None. Asked before the candles are
        loaded, because a recalibration needs the whole history."""
        _, model = active_params(self.cfg)
        every = int(self.cfg["live"]["refit_days"])
        now = datetime.now(timezone.utc)
        # A rejected attempt counts as an attempt, or the bot would refit every cycle.
        tried = datetime.fromisoformat(self.state["refit_attempted"]) if self.state.get("refit_attempted") else None
        if model is None:
            if tried and (now - tried).days < 1:  # running on default parameters: retry daily
                return None
            return "no fitted model yet"
        if every > 0:
            last = max(datetime.fromisoformat(model["fitted_at"]), tried) if tried else datetime.fromisoformat(model["fitted_at"])
            age = (now - last).days
            return f"model is {age} days old" if age >= every else None
        return None

    def _maybe_refit(self, panel, reason: str | None = "ask") -> None:
        """`panel` must hold the whole history whenever a recalibration is due (`reason`, by
        default asked here)."""
        if reason == "ask":
            reason = self._refit_reason()
        if reason is None:
            return
        _, model = active_params(self.cfg)
        now = datetime.now(timezone.utc)
        log.info("%s - recalibrating", reason)
        new = fit(panel, self.cfg, verbose=False, save=False)["model"]
        self.state["refit_attempted"] = now.isoformat(timespec="seconds")  # only once fit finished: a crash retries next cycle
        self._save()
        ok, why = refit_gate(new, self.cfg)
        if ok:
            write_json_atomic(MODEL_PATH, new)
            log.info("recalibrated parameters accepted (%s): %s", why, new["params"])
            if model and new["params"] != model["params"]:
                self._alert("info", "Strategy parameters changed", f"{model['params']} -> {new['params']}")
        else:
            write_json_atomic(STATE_DIR / "model_rejected.json", new)
            self._alert("warning", "Recalibration rejected", f"{why}. Keeping {'current' if model else 'default'} parameters; "
                        f"candidate saved to state/model_rejected.json for review.")

    def _now_prices(self, coins, fallback: np.ndarray) -> np.ndarray:
        # Ask only for coins that still trade: a delisted symbol would make the whole request fail.
        asking = [c for c in coins if c in self.trading]
        try:
            live = self.broker.prices(asking) if asking else {}
        except Exception as e:
            log.warning("could not fetch current prices (%s); using last close", e)
            live = {}
        return np.array([live.get(c, fallback[i]) for i, c in enumerate(coins)], dtype=float)

    def _intraday_limits(self, engine, equity: float) -> str:
        """Loss limits between daily candles ("ok", "breaker" or "halt"); peaks are left alone.

        live.intraday_limits:
          "halt" (default) - only the hard halt and the capital floor are checked between
                   candles; the circuit breaker acts on daily closes, exactly as in the backtest
                   (research/experiments/breaker-match.md: identical results on all history, with
                   a last-resort brake for an extreme day);
          "all"  - the breaker is checked between candles too (stricter than what is tested:
                   about 1 point a year at 00:00 in history, but a fall spread over a day is
                   cut sooner);
          "none" - nothing between candles: exactly the backtest.
        Written here rather than in strategy.py so that the choice does not change the
        tested method (research.METHOD_FILES)."""
        rule = self.cfg["live"].get("intraday_limits", "halt")
        if rule == "none":
            return "halt" if engine.halted else "ok"
        if rule == "all":
            peaks = (engine.hwm, engine.breaker_peak)
            status = engine.check_limits(equity, enforce_halt=True)
            engine.hwm, engine.breaker_peak = peaks
            return status
        if rule != "halt":
            raise ValueError(f"live.intraday_limits must be 'halt', 'all' or 'none', not {rule!r}")
        if not engine.halted:
            dd = 1.0 - equity / max(engine.hwm, equity) if equity > 0 else 1.0
            if equity <= engine.floor or dd >= engine.risk["halt_drawdown"]:
                engine.halted = True
                engine.halt_reason = (f"equity {equity:.2f} at or below capital floor {engine.floor:.2f}"
                                      if equity <= engine.floor
                                      else f"drawdown {dd:.1%} from all-time high exceeded {engine.risk['halt_drawdown']:.0%} (between candles)")
        if engine.halted:
            return "halt"
        # in a breaker pause everything was sold at the daily close; anything left (a partial
        # fill) is sold now, as before
        return "breaker" if engine.cooldown > 0 else "ok"

    # -- one cycle ---------------------------------------------------------------
    def run_cycle(self) -> dict | None:
        """run_once, but a failure is counted in the state file (so it also works under
        Task Scheduler with `run --once`) and raises an alert after repeated failures.
        A successful cycle on fresh market data pings CRYPTOBOT_HEARTBEAT_URL, if set, so an
        outside service can warn when the pings stop (bot stopped, PC asleep, data feed dead)."""
        try:
            out = self.run_once()
            if not out.get("stale"):
                alerts.heartbeat()
            return out
        except KeyboardInterrupt:
            raise
        except Exception as e:
            log.exception("cycle failed; will retry next cycle")
            self.state = load_state(self.cfg)  # last durable copy: fills are saved as they happen
            n = int(self.state.get("failed_cycles", 0)) + 1
            self.state["failed_cycles"] = n
            self.state["last_error"] = f"{type(e).__name__}: {e}"[:500]
            self._save()
            limit = int(self.cfg["live"].get("alert_after_failures", 3))
            if limit > 0 and n >= limit and (n - limit) % limit == 0:
                self._alert("critical", f"{n} cycles in a row failed", self.state["last_error"])
            return None

    def _load_panels(self, since) -> dict:
        """{hour: panel} of candles from `since` on (None: the whole history), updated first."""
        cfg, regime = self.cfg, self.cfg["regime_coin"]
        if tranche_hours(cfg) == [0]:
            return {0: without_unconfirmed_days(load_panel(cfg, update=True, since=since), regime)}
        # each tranche acts on its own newest closed day (no common end, unlike a backtest)
        raw = load_method_panels(cfg, update=True, common_end=False, since=since)
        return {h: without_unconfirmed_days(p if h == 0 else not_yet_closed_dropped(p), regime) for h, p in raw.items()}

    def run_once(self) -> dict:
        cfg, st = self.cfg, self.state
        hours = tranche_hours(cfg)
        # Only recent candles are loaded (live.history_days), which keeps memory low; the newest
        # decisions are the same as on the whole history (tests/test_recent_history.py). A
        # recalibration needs the whole history, so on that cycle everything is loaded.
        refit = self._refit_reason()
        since = None if refit else history_start(cfg, active_params(cfg)[0], state_books(st), self.clock())
        panels = self._load_panels(since)
        self._sync_with_exchange()
        if since is not None:
            missing = missing_holdings(panels, state_books(st))
            if missing:  # cannot happen while the bot runs daily: a held coin always has recent candles
                log.warning("no recent candles for held coin(s) %s; loading the whole history", ", ".join(missing))
                panels = self._load_panels(None)
        if hours == [0]:
            self._maybe_refit(panels[0], refit)
        else:  # calibration sees every tranche over the same days, as `fit` does
            end = min(p["close"].index[-1] for p in panels.values())
            self._maybe_refit({h: {k: v.loc[:end] for k, v in p.items()} for h, p in panels.items()}, refit)
        params, _ = active_params(cfg)
        books = state_books(st)
        many = len(books) > 1
        outs = {h: self._run_book(h, book, panels[h], params, many) for h, book in books}

        equity = sum(o["equity"] for o in outs.values())
        st["params"] = params
        st["equity"] = equity
        st["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if st.get("failed_cycles"):
            log.info("cycle succeeded after %d failed one(s)", st["failed_cycles"])
        st["failed_cycles"] = 0
        st.pop("last_error", None)
        # The history is one value per day, taken when the 00:00 UTC copy processes its day
        # (with tranches: the sum of all books at that moment, as the backtest marks them).
        first = outs[min(outs)]
        if first["action"] in ("rebalanced", "paused", "halted"):
            day = books[0][1]["last_candle"]
            if not st["history"] or st["history"][-1]["date"] != day or not many:
                st["history"].append({"date": day, "equity": equity})
        self._save()
        for h, o in outs.items():
            self._after_book(h, o, many)
        actions = [o["action"] for o in outs.values()]
        action = next((a for a in ("emergency_exit", "halted", "paused", "rebalanced") if a in actions), "wait")
        out = {"action": action, "equity": equity, "cash": sum(o["cash"] for o in outs.values()),
               "fills": sum(o["fills"] for o in outs.values()), "halted": any(o["halted"] for o in outs.values()),
               "stale": any(o["stale"] for o in outs.values())}
        if many:
            out["books"] = {h: o["action"] for h, o in outs.items()}
        return out

    def _run_book(self, hour: int, book: dict, panel: dict, params: dict, many: bool) -> dict:
        """One book (the whole account without tranches): trades a newly closed day of its own
        candles, or between candles watches its loss limits. Mutates `book`."""
        cfg = self.cfg
        tag = f"[{hour:02d}:00] " if many else ""
        close = panel["close"]
        coins, dates = list(close.columns), close.index
        engine = Engine(coins, params, cfg["risk"], book["initial_capital"])
        engine.load_dict(book.get("engine", {}))
        was_halted, trips_before = engine.halted, engine.breaker_trips
        units = np.array([float(book["units"].get(c, 0.0)) for c in coins])
        cash = float(book["cash"])
        last_close = close.ffill().iloc[-1].to_numpy()
        latest = dates[-1]
        self.trading = set(close.columns[close.iloc[-3:].notna().any().to_numpy()])
        stale = (self.clock() - latest).days > 2
        if stale:
            log.warning("%snewest candle is %s - market data looks stale; not opening new positions", tag, latest.date())

        seen = pd.Timestamp(book["last_candle"]) if book["last_candle"] else None
        todo = [latest] if seen is None else list(dates[dates > seen])
        fills = []
        action = "wait"
        save_each_order = dict(pending=book["pending_orders"], checkpoint=self._checkpoint(book, coins))
        impact_coef = float(cfg["costs"].get("impact", 0.0))
        # same inputs as the backtest: a coin whose data stopped keeps its last known volatility and turnover
        impact_on = lambda sig, d: impact_factors(sig["vol"].ffill().loc[d].to_numpy(), sig["adv"].ffill().loc[d].to_numpy(), impact_coef)  # noqa: E731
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
                    cash, units, fills = self.broker.execute(cash, units, px, tw, mask, coins, impact=impact_on(signals, d), **save_each_order)
                    self._report_broker_problems()
            book["last_candle"] = str(latest.date())
            action = "halted" if engine.halted else "paused" if engine.cooldown > 0 else "rebalanced"
        else:
            # Between candles: watch the loss limits with live prices and get out if one is hit.
            # Peaks only move on daily candles, as in the backtest; an intraday high must
            # not raise the reference the drawdown limits are measured from.
            px = self._now_prices(coins, last_close)
            equity = cash + float(np.nansum(np.where(units > 0, units * px, 0.0)))
            status = self._intraday_limits(engine, equity)
            # Leftover dust below the minimum order size cannot be sold; ignore it here or
            # every poll during a pause or halt would be an "emergency exit" that sells nothing.
            sellable = (units > 0) & (np.nan_to_num(units * px) >= max(float(cfg["live"]["min_order_value"]), 1e-9))
            if status != "ok" and sellable.any():
                log.warning("%sloss limit reached intraday (%s) - selling all positions", tag, status)
                impact = impact_on(compute_signals(panel, params, cfg["risk"], cfg["regime_coin"]), latest)
                cash, units, fills = self.broker.execute(cash, units, px, np.zeros(len(coins)), np.ones(len(coins), dtype=bool),
                                                         coins, emergency=True, impact=impact, **save_each_order)
                self._report_broker_problems()
                action = "emergency_exit"

        px = self._now_prices(coins, last_close)
        equity = cash + float(np.nansum(np.where(units > 0, units * px, 0.0)))
        self._log_fills(fills, coins)
        book["cash"] = cash
        book["units"] = {c: float(u) for c, u in zip(coins, units) if u > 0}
        book["engine"] = engine.to_dict()
        book["equity"] = equity
        if action != "wait":
            log.info("%s%s | equity %.2f | cash %.2f | positions %s", tag, action, equity, cash,
                     {c: round(u * p / equity, 3) for c, u, p in zip(coins, units, px) if u > 0} or "none")
        return {"action": action, "equity": equity, "cash": cash, "fills": len(fills), "halted": engine.halted,
                "stale": stale, "was_halted": was_halted, "new_trips": engine.breaker_trips > trips_before,
                "halt_reason": engine.halt_reason, "cooldown": engine.cooldown, "units": dict(book["units"])}

    def _after_book(self, hour: int, o: dict, many: bool) -> None:
        """Alerts and log lines for one book, after the state is saved."""
        where = f" (tranche {hour:02d}:00 UTC)" if many else ""
        if o["halted"] and not o["was_halted"]:
            self._alert("critical", "Trading halted", f"{o['halt_reason']}{where}. Everything sold; review, then run `python -m cryptobot resume`.")
        elif o["new_trips"]:
            self._alert("warning", "Circuit breaker tripped", f"equity {o['equity']:,.2f}{where}; in cash for {o['cooldown']} days")
        if o["action"] == "emergency_exit":
            self._alert("critical", "Emergency exit", f"loss limit hit intraday{where}; equity {o['equity']:,.2f}, positions left {o['units'] or 'none'}")
        if o["halted"]:
            log.error("TRADING HALTED%s: %s. Review, then run `python -m cryptobot resume` to continue.", where, o["halt_reason"])

    def run_forever(self) -> None:
        minutes = float(self.cfg["live"]["poll_minutes"])
        log.info("cryptobot started in %s mode; checking every %.0f minutes (Ctrl+C to stop)", self.mode.upper(), minutes)
        while True:
            self.run_cycle()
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
    st = load_state(cfg)
    if "books" in st:
        return _status_books(cfg, st)
    eq, start, orig = st.get("equity", st["cash"]), st["initial_capital"], st["original_capital"]
    eng = st.get("engine", {})
    print(f"Mode            {st['mode']}")
    print(f"Started         {st['started']}   last candle processed: {st['last_candle']}   updated: {st.get('updated')}")
    print(f"Equity          {eq:,.2f}  ({eq / orig - 1:+.2%} since start at {orig:,.2f})")
    print(f"Capital floor   {cfg['risk']['capital_floor'] * start:,.2f}" + (f"  (re-based to {start:,.2f}; original {orig:,.2f})" if start != orig else ""))
    print(f"Cash            {st['cash']:,.2f}")
    print(f"Holdings        {st['units'] or 'none'}")
    print(f"All-time high   {eng.get('hwm', start):,.2f}   breaker pauses so far: {eng.get('breaker_trips', 0)}   pause days left: {eng.get('cooldown', 0)}")
    print(f"Parameters      {st.get('params')}")
    if st.get("updated"):
        age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(st["updated"])).total_seconds() / 3600
        if age_h > max(3 * float(cfg["live"]["poll_minutes"]) / 60, 3):
            print(f"NOT RUNNING?    last successful cycle {age_h:.1f} hours ago")
    if st["pending_orders"]:
        print(f"UNCHECKED       {len(st['pending_orders'])} order(s) from an interrupted cycle; the next run checks them first")
    if st["failed_cycles"]:
        print(f"FAILING         {st['failed_cycles']} cycle(s) in a row; last error: {st.get('last_error')}")
    if eng.get("halted"):
        print(f"HALTED          {eng.get('halt_reason')}  -> `python -m cryptobot resume` to continue")


def _status_books(cfg: dict, st: dict) -> None:
    books = state_books(st)
    eq, orig = float(st.get("equity", sum(book_equity(b) for _, b in books))), float(st["original_capital"])
    print(f"Mode            {st['mode']}   tranches: {', '.join(f'{h:02d}:00' for h, _ in books)} UTC")
    print(f"Started         {st['started']}   updated: {st.get('updated')}")
    print(f"Equity          {eq:,.2f}  ({eq / orig - 1:+.2%} since start at {orig:,.2f})")
    print(f"Parameters      {st.get('params')}")
    for h, b in books:
        e, eng = book_equity(b), b.get("engine", {})
        floor = cfg["risk"]["capital_floor"] * float(b["initial_capital"])
        flags = []
        if eng.get("halted"):
            flags.append(f"HALTED: {eng.get('halt_reason')}")
        if eng.get("cooldown"):
            flags.append(f"breaker pause, {eng['cooldown']} days left")
        if b["pending_orders"]:
            flags.append(f"{len(b['pending_orders'])} UNCHECKED order(s)")
        print(f"  {h:02d}:00 UTC     equity {e:,.2f}  cash {b['cash']:,.2f}  last candle {b['last_candle']}  "
              f"floor {floor:,.2f}  all-time high {eng.get('hwm', b['initial_capital']):,.2f}  "
              f"breaker pauses {eng.get('breaker_trips', 0)}" + (f"  [{'; '.join(flags)}]" if flags else ""))
        print(f"               holdings {b['units'] or 'none'}")
    if st.get("updated"):
        age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(st["updated"])).total_seconds() / 3600
        if age_h > max(3 * float(cfg["live"]["poll_minutes"]) / 60, 3):
            print(f"NOT RUNNING?    last successful cycle {age_h:.1f} hours ago")
    if st["failed_cycles"]:
        print(f"FAILING         {st['failed_cycles']} cycle(s) in a row; last error: {st.get('last_error')}")
    if any(b.get("engine", {}).get("halted") for _, b in books):
        print("A halted tranche stays in cash until `python -m cryptobot resume`; the others keep trading.")


def resume(cfg: dict, rebase: bool = False) -> int:
    """Clears a hard halt. Drawdown limits restart from current equity; the capital floor
    stays where it is unless `rebase` is given, which moves it and says what that costs.
    Refused while the bot runs: its next save would put the halt back."""
    try:
        with run_lock():
            return _resume(cfg, rebase)
    except AlreadyRunning as e:
        print(f"The bot is running ({e}). Stop it first (and pause the scheduled task, if you use one); "
              "otherwise its next save would undo the resume.")
        return 1


def _resume(cfg: dict, rebase: bool) -> int:
    """With tranches, only the halted books are resumed; each is checked against its own floor
    first, and nothing changes unless every one of them can be resumed."""
    path = state_path(cfg["live"]["mode"])
    if not path.exists():
        print("Nothing to resume.")
        return 0
    st = load_state(cfg)
    books = state_books(st)
    many = len(books) > 1
    if many:
        books = [(h, b) for h, b in books if b.get("engine", {}).get("halted")]
        if not books:
            print("No tranche is halted; nothing to resume.")
            return 0
    frac = float(cfg["risk"]["capital_floor"])
    plans = []
    for h, book in books:
        tag = f"Tranche {h:02d}:00 UTC: " if many else ""
        eq = book_equity(book)
        base, orig = float(book["initial_capital"]), float(book["original_capital"])
        floor = frac * base
        if not rebase and eq <= floor:
            print(f"{tag}Equity {eq:,.2f} is at or below the capital floor {floor:,.2f} ({frac:.0%} of {base:,.2f}); "
                  "resuming would halt again on the next check.")
            print(f"To continue with a lower floor run `python -m cryptobot resume --rebase`. The floor would become "
                  f"{frac * eq:,.2f}, which is {frac * eq / orig:.0%} of the original {orig:,.2f} "
                  f"(loss so far {eq / orig - 1:+.1%}).")
            return 1
        plans.append((tag, book, eq, base, orig, floor))
    for tag, book, eq, base, orig, floor in plans:
        book["engine"].update({"halted": False, "halt_reason": "", "cooldown": 0, "hwm": eq, "breaker_peak": eq})
        if rebase:
            book["initial_capital"] = eq
            book.setdefault("rebases", []).append({"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "from": base, "to": eq})
            print(f"{tag}Halt cleared and capital floor RE-BASED to {frac * eq:,.2f} ({frac:.0%} of {eq:,.2f}). "
                  f"That is {frac * eq / orig:.0%} of the original {orig:,.2f}; loss so far {eq / orig - 1:+.1%}.")
        else:
            print(f"{tag}Halt cleared. Drawdown limits now measured from current equity {eq:,.2f}; "
                  f"capital floor unchanged at {floor:,.2f} ({floor / orig:.0%} of the original {orig:,.2f}).")
    write_json_atomic(path, st)
    return 0
