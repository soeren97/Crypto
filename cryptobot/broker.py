"""Order execution: a simulated paper broker (default) and a real exchange broker via ccxt.

Both are long-only spot: they can only sell coins the bot holds and only buy with
cash the bot has, so the account cannot go below zero or into debt.

The live broker has NOT been exercised against a real exchange account. Run
`python -m cryptobot live-check` first and start with a small budget.

Live safety rules:

* Every order is written to a journal (state "pending_orders", with its own client
  order id) *before* it is sent, and the ledger is saved after every fill. If the
  process dies mid-order, the next cycle looks the order up on the exchange and
  books what actually filled instead of trading the same decision again.
* Orders are limit orders that fill immediately or are cancelled (IOC), never more
  than `live.max_slippage` beyond the last price (`emergency_max_slippage` for
  emergency exits). Whatever does not fill inside that cap stays unfilled.
* Fees are booked in whatever currency the exchange charged (e.g. BNB with the
  fee discount): from the bot's own holding of that coin if it has one, otherwise
  charged to the bot's cash at the coin's current price.
* At the start of every cycle the ledger is capped at the real account balances.
  The exchange is an upper bound, not the ledger: the bot only owns part of the
  account, so a larger real balance is left alone.
"""
from __future__ import annotations

import logging
import os
import time
import uuid
from datetime import datetime, timezone

import numpy as np

from .data import latest_prices
from .strategy import rebalance

log = logging.getLogger("cryptobot")

FINAL = ("closed", "canceled", "cancelled", "expired", "rejected")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _refused(e: Exception) -> bool:
    """True when the exchange answered and turned the order down (ccxt ExchangeError:
    bad symbol, filter, insufficient funds...), as opposed to no answer (NetworkError,
    timeouts), where the order may well have gone through. Matched by class name so
    the check works without importing ccxt."""
    names = {k.__name__ for k in type(e).__mro__}
    return "ExchangeError" in names and "DuplicateOrderId" not in names


class PaperBroker:
    """Fills at the current public market price with the configured fee and slippage."""

    mode = "paper"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.quote = cfg["data_quote"]
        self.problems: list[str] = []

    def tradable(self, coins: list[str]) -> np.ndarray:
        return np.ones(len(coins), dtype=bool)

    def prices(self, coins: list[str]) -> dict[str, float]:
        return latest_prices(coins, self.quote)

    def available_cash(self) -> float | None:
        return None

    def resolve_pending(self, st: dict) -> tuple[list[str], list]:
        return [], []

    def reconcile(self, st: dict) -> list[str]:
        return []

    def execute(self, cash, units, px, tw, mask, coins, *, impact=None, **_):
        c = self.cfg["costs"]
        return rebalance(cash, units, px, tw, mask, c["fee"], c["slippage"], self.cfg["live"]["min_order_value"], impact=impact)


class LiveBroker:
    """Places real orders. Keys are read from environment variables only.

    `exchange` lets tests pass a stand-in for the ccxt exchange object.
    """

    mode = "live"

    def __init__(self, cfg: dict, require_confirmation: bool = True, exchange=None):
        live = cfg["live"]
        self.cfg = cfg
        self.quote = live["trade_quote"]
        self.problems: list[str] = []
        self.sleep = time.sleep
        if exchange is None:
            try:
                import ccxt  # type: ignore
            except ImportError as e:
                raise SystemExit("Live mode needs the ccxt package: pip install ccxt") from e
            key, secret = os.environ.get("CRYPTOBOT_API_KEY"), os.environ.get("CRYPTOBOT_API_SECRET")
            if not key or not secret:
                raise SystemExit("Live mode needs CRYPTOBOT_API_KEY and CRYPTOBOT_API_SECRET set as environment variables.")
            if require_confirmation and os.environ.get("CRYPTOBOT_CONFIRM_LIVE", "").lower() != "yes":
                raise SystemExit("Live trading uses real money. Set environment variable CRYPTOBOT_CONFIRM_LIVE=yes to allow it.")
            opts = {"apiKey": key, "secret": secret, "enableRateLimit": True}
            if os.environ.get("CRYPTOBOT_API_PASSWORD"):
                opts["password"] = os.environ["CRYPTOBOT_API_PASSWORD"]
            exchange = getattr(ccxt, live["exchange"])(opts)
        self.ex = exchange
        self.markets = self.ex.load_markets()

    # -- market data -------------------------------------------------------------
    def symbol(self, coin: str) -> str:
        return f"{coin}/{self.quote}"

    def tradable(self, coins: list[str]) -> np.ndarray:
        return np.array([self.symbol(c) in self.markets and self.markets[self.symbol(c)].get("active", True) is not False for c in coins])

    def prices(self, coins: list[str]) -> dict[str, float]:
        symbols = [self.symbol(c) for c in coins if self.symbol(c) in self.markets]
        tickers = self.ex.fetch_tickers(symbols)
        return {s.split("/")[0]: float(t["last"]) for s, t in tickers.items() if t.get("last")}

    def free_balances(self) -> dict:
        return self.ex.fetch_balance().get("free", {})

    def available_cash(self) -> float | None:
        return float(self.free_balances().get(self.quote, 0.0) or 0.0)

    def _price_of(self, coin: str, known: dict) -> float | None:
        if coin == self.quote:
            return 1.0
        if coin in known:
            return known[coin]
        try:
            p = float(self.ex.fetch_ticker(self.symbol(coin))["last"])
        except Exception:
            log.exception("could not price %s to value a fee", coin)
            return None
        known[coin] = p
        return p

    # -- start of cycle: unfinished orders and ledger check ----------------------
    def _lookup(self, rec: dict):
        """The order behind a journal entry: the order dict, "absent" if the exchange
        does not know it, or None if the exchange could not be asked."""
        try:
            order = self.ex.fetch_order(rec.get("order_id"), rec["symbol"], {"clientOrderId": rec["cid"]})
        except Exception as e:
            if type(e).__name__ == "OrderNotFound":
                return "absent"
            log.warning("could not look up order %s (%s)", rec["cid"], e)
            return None
        return self._settle(order, rec["symbol"])

    def resolve_pending(self, st: dict) -> tuple[list[str], list]:
        """Books journal entries left by an interrupted cycle. Mutates st; returns (notes, fills)."""
        notes, fills = [], []
        held = {c: float(u) for c, u in st["units"].items()}
        cash = float(st["cash"])
        known: dict = {}
        for rec in list(st["pending_orders"]):
            order = self._lookup(rec)
            if order is None:
                notes.append(f"{rec['side']} {rec['coin']} (order {rec['cid']}) could not be checked; trading stays blocked until it can")
                continue
            if order == "absent":
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(rec["time"])).total_seconds()
                if age < 120:  # too recent to be sure it never arrived
                    notes.append(f"{rec['side']} {rec['coin']} (order {rec['cid']}) not visible on the exchange yet; will check again")
                    continue
                st["pending_orders"].remove(rec)
                notes.append(f"{rec['side']} {rec['coin']} (order {rec['cid']}) never reached the exchange; dropped from the journal")
                continue
            cash, fill = self._book(order, rec, cash, held, known)
            st["pending_orders"].remove(rec)
            filled = float(order.get("filled") or 0.0)
            notes.append(f"{rec['side']} {rec['coin']} from an interrupted cycle had filled {filled:.8f} of {rec['amount']:.8f}; ledger updated")
            if fill:
                fills.append((rec["coin"], *fill))
        st["cash"] = max(cash, 0.0)
        st["units"] = {c: u for c, u in held.items() if u > 0}
        return notes, fills

    def reconcile(self, st: dict) -> list[str]:
        """Caps the ledger at the real account balances. Mutates st; returns notes."""
        total = self.ex.fetch_balance().get("total", {}) or {}
        notes = []
        for coin, u in list(st["units"].items()):
            real = float(total.get(coin) or 0.0)
            if u > real * (1 + 1e-6) + 1e-12:
                notes.append(f"ledger holds {u:.8f} {coin} but the account has {real:.8f}; ledger lowered to match")
                if real > 0:
                    st["units"][coin] = real
                else:
                    del st["units"][coin]
        real_cash = float(total.get(self.quote) or 0.0)
        if st["cash"] > real_cash * (1 + 1e-6) + 0.01:
            notes.append(f"ledger cash {st['cash']:.2f} {self.quote} but the account has {real_cash:.2f}; ledger lowered to match")
            st["cash"] = real_cash
        return notes

    # -- orders ------------------------------------------------------------------
    def _settle(self, order: dict, symbol: str) -> dict:
        """Waits for a final status, cancels any unfilled rest, and keeps the fees from
        the creation response (Binance's order lookup does not return them)."""
        created = order
        for _ in range(10):
            if order.get("status") in FINAL:
                break
            self.sleep(1)
            order = self.ex.fetch_order(order["id"], symbol)
        if order.get("status") not in FINAL:
            try:
                self.ex.cancel_order(order["id"], symbol)
            except Exception:
                log.exception("could not cancel the unfilled rest of order %s", order.get("id"))
            order = self.ex.fetch_order(order["id"], symbol)
        if not (order.get("fees") or order.get("fee")) and (created.get("fees") or created.get("fee")):
            order = dict(order, fees=created.get("fees") or [created["fee"]])
        return order

    def _fees(self, order: dict, rec: dict, cost: float) -> list[tuple[str, float]]:
        raw = order.get("fees") or ([order["fee"]] if order.get("fee") else [])
        if not raw and order.get("id") is not None:
            try:
                for t in self.ex.fetch_order_trades(order["id"], rec["symbol"]):
                    raw += t.get("fees") or ([t["fee"]] if t.get("fee") else [])
            except Exception as e:
                log.warning("could not fetch fills of order %s for its fees (%s)", order.get("id"), e)
        fees = [(f.get("currency"), float(f.get("cost") or 0.0)) for f in raw if f and f.get("currency")]
        fees = [(c, a) for c, a in fees if a > 0]
        if not fees and not raw:
            guess = cost * float(self.cfg["costs"]["fee"])
            log.warning("exchange reported no fee for %s %s; booking the assumed %.4f %s", rec["side"], rec["coin"], guess, self.quote)
            fees = [(self.quote, guess)]
        return fees

    def _book(self, order: dict, rec: dict, cash: float, held: dict, known: dict):
        """Applies one order's fill and fees to (cash, held).
        Returns (cash, (signed_qty, avg, fee_value, details) | None); details are kept for the trade log."""
        coin = rec["coin"]
        filled = float(order.get("filled") or 0.0)
        if filled <= 0:
            return cash, None
        avg = float(order.get("average") or order.get("price") or rec["ref_price"])
        cost = float(order.get("cost") or filled * avg)
        before = held.get(coin, 0.0)
        if rec["side"] == "sell":
            held[coin] = max(before - filled, 0.0)
            cash += cost
        else:
            held[coin] = before + filled
            cash -= cost
        fee_value = 0.0
        paid = self._fees(order, rec, cost)
        for cur, amount in paid:
            price = self._price_of(cur, known)
            if cur == self.quote:
                cash -= amount
            elif held.get(cur, 0.0) > 0:
                held[cur] = max(held[cur] - amount, 0.0)  # the exchange takes it from the coin the bot holds
            elif price:
                cash -= amount * price                     # paid from coins outside the bot's ledger: charge its value
            else:
                self.problems.append(f"fee of {amount} {cur} on {rec['side']} {coin} could not be valued and was not booked")
                continue
            fee_value += amount * (price or 0.0)
        ts = order.get("lastTradeTimestamp") or order.get("timestamp")
        details = {
            "time": datetime.fromtimestamp(ts / 1000, timezone.utc).isoformat(timespec="seconds") if ts else None,
            "quote": self.quote, "quote_amount": cost,
            "fee_detail": ";".join(f"{c}:{a:.12g}" for c, a in paid),
            "order_id": order.get("id") or rec.get("order_id"), "client_order_id": rec.get("cid"),
        }
        return cash, (held[coin] - before, avg, fee_value, details)

    def execute(self, cash, units, px, tw, mask, coins, *, pending: list | None = None, checkpoint=None, emergency: bool = False,
                impact=None):
        """Trades toward target weights. `pending` is the journal list kept in the state
        file and `checkpoint(cash, units)` saves the state; both are called around every order."""
        self.problems = []
        pending = [] if pending is None else pending
        checkpoint = checkpoint or (lambda c, u: None)
        c, live = self.cfg["costs"], self.cfg["live"]
        min_order = float(live["min_order_value"])
        cap = float(live["emergency_max_slippage"] if emergency else live["max_slippage"])
        _, _, plan = rebalance(cash, units, px, tw, mask, c["fee"], c["slippage"], min_order, impact=impact)
        held = {coin: float(u) for coin, u in zip(coins, units)}
        known = {coin: float(p) for coin, p in zip(coins, px) if np.isfinite(p) and p > 0}
        as_array = lambda: np.array([held[coin] for coin in coins])  # noqa: E731
        free = self.free_balances()
        fills = []
        for i, qty, _, _ in plan:  # plan lists sells before buys
            coin, symbol = coins[i], self.symbol(coins[i])
            market = self.markets.get(symbol)
            if market is None:
                continue
            ref = float(px[i])
            floor_cost = (market.get("limits", {}).get("cost", {}) or {}).get("min") or 0.0
            if qty < 0:
                side, limit = "sell", ref * (1.0 - cap)
                amount = float(self.ex.amount_to_precision(symbol, min(-qty, held[coin], float(free.get(coin, 0.0) or 0.0))))
                if amount <= 0 or amount * ref < floor_cost:
                    log.warning("skip sell %s: %.8f is below the exchange minimum", coin, amount)
                    continue
            else:
                side, limit = "buy", ref * (1.0 + cap)
                budget = min(cash, float(self.free_balances().get(self.quote, 0.0) or 0.0)) * 0.995
                spend = min(qty * ref, budget)
                if spend < max(min_order, floor_cost):
                    continue
                # sized at the last price, but never more than the cash can pay at the cap
                amount = float(self.ex.amount_to_precision(symbol, min(spend / ref, budget / limit)))
                if amount <= 0:
                    continue
            limit = float(self.ex.price_to_precision(symbol, limit))
            rec = {"cid": "cb" + uuid.uuid4().hex[:30], "coin": coin, "symbol": symbol, "side": side,
                   "amount": amount, "limit": limit, "ref_price": ref, "time": _now()}
            pending.append(rec)
            checkpoint(cash, as_array())  # journal is on disk before the order leaves
            try:
                order = self.ex.create_order(symbol, "limit", side, amount, limit, {"clientOrderId": rec["cid"], "timeInForce": "IOC"})
                rec["order_id"] = order.get("id")
                order = self._settle(order, symbol)
            except Exception as e:
                if rec.get("order_id") is None and _refused(e):
                    log.warning("exchange refused %s %s: %s", side, coin, e)
                    self.problems.append(f"{side} {coin} refused by the exchange ({type(e).__name__}: {e}); other coins still traded")
                    pending.remove(rec)
                    checkpoint(cash, as_array())
                    continue
                log.exception("order for %s failed or its outcome is unknown", coin)
                order = self._lookup(rec)  # a timeout does not mean the order did not fill
                if not isinstance(order, dict):
                    self.problems.append(f"{side} {coin}: outcome unknown ({type(e).__name__}: {e}); "
                                         "no further orders this cycle, it will be checked at the start of the next one")
                    checkpoint(cash, as_array())
                    break
            cash, fill = self._book(order, rec, cash, held, known)
            pending.remove(rec)
            checkpoint(cash, as_array())
            if fill:
                fills.append((i, *fill))
            filled = float(order.get("filled") or 0.0)
            if filled < amount * 0.999:
                msg = f"{side} {coin}: {filled:.8f} of {amount:.8f} filled within the {cap:.1%} price cap"
                log.warning(msg)
                if emergency:
                    self.problems.append("emergency exit incomplete - " + msg + "; will retry next cycle")
        return max(cash, 0.0), as_array(), fills


def make_broker(cfg: dict):
    return LiveBroker(cfg) if cfg["live"]["mode"] == "live" else PaperBroker(cfg)
