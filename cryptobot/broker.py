"""Order execution: a simulated paper broker (default) and a real exchange broker via ccxt.

Both are long-only spot: they can only sell coins the bot holds and only buy with
cash the bot has, so the account cannot go below zero or into debt.

The live broker has NOT been exercised against a real exchange account. Run
`python -m cryptobot live-check` first and start with a small budget.
"""
from __future__ import annotations

import logging
import os
import time

import numpy as np

from .data import latest_prices
from .strategy import rebalance

log = logging.getLogger("cryptobot")


class PaperBroker:
    """Fills at the current public market price with the configured fee and slippage."""

    mode = "paper"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.quote = cfg["data_quote"]

    def tradable(self, coins: list[str]) -> np.ndarray:
        return np.ones(len(coins), dtype=bool)

    def prices(self, coins: list[str]) -> dict[str, float]:
        return latest_prices(coins, self.quote)

    def available_cash(self) -> float | None:
        return None

    def execute(self, cash, units, px, tw, mask, coins):
        c = self.cfg["costs"]
        return rebalance(cash, units, px, tw, mask, c["fee"], c["slippage"], self.cfg["live"]["min_order_value"])


class LiveBroker:
    """Places real market orders. Keys are read from environment variables only."""

    mode = "live"

    def __init__(self, cfg: dict, require_confirmation: bool = True):
        try:
            import ccxt  # type: ignore
        except ImportError as e:
            raise SystemExit("Live mode needs the ccxt package: pip install ccxt") from e
        key, secret = os.environ.get("CRYPTOBOT_API_KEY"), os.environ.get("CRYPTOBOT_API_SECRET")
        if not key or not secret:
            raise SystemExit("Live mode needs CRYPTOBOT_API_KEY and CRYPTOBOT_API_SECRET set as environment variables.")
        if require_confirmation and os.environ.get("CRYPTOBOT_CONFIRM_LIVE", "").lower() != "yes":
            raise SystemExit("Live trading uses real money. Set environment variable CRYPTOBOT_CONFIRM_LIVE=yes to allow it.")
        live = cfg["live"]
        opts = {"apiKey": key, "secret": secret, "enableRateLimit": True}
        if os.environ.get("CRYPTOBOT_API_PASSWORD"):
            opts["password"] = os.environ["CRYPTOBOT_API_PASSWORD"]
        self.cfg = cfg
        self.quote = live["trade_quote"]
        self.ex = getattr(ccxt, live["exchange"])(opts)
        self.markets = self.ex.load_markets()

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

    def _settle(self, order: dict, symbol: str) -> dict:
        for _ in range(10):
            if order.get("status") == "closed" and order.get("filled"):
                break
            time.sleep(1)
            order = self.ex.fetch_order(order["id"], symbol)
        return order

    def execute(self, cash, units, px, tw, mask, coins):
        c = self.cfg["costs"]
        min_order = float(self.cfg["live"]["min_order_value"])
        _, _, plan = rebalance(cash, units, px, tw, mask, c["fee"], c["slippage"], min_order)
        units = units.copy()
        free = self.free_balances()
        fills = []
        for i, qty, _, _ in plan:  # plan lists sells before buys
            coin, symbol = coins[i], self.symbol(coins[i])
            market = self.markets.get(symbol)
            if market is None:
                continue
            try:
                if qty < 0:
                    amount = min(-qty, float(free.get(coin, 0.0) or 0.0))
                    amount = float(self.ex.amount_to_precision(symbol, amount))
                    floor_cost = (market.get("limits", {}).get("cost", {}) or {}).get("min") or 0.0
                    if amount <= 0 or amount * px[i] < floor_cost:
                        log.warning("skip sell %s: %.8f is below the exchange minimum", coin, amount)
                        continue
                    order = self._settle(self.ex.create_order(symbol, "market", "sell", amount), symbol)
                else:
                    spend = min(qty * px[i], cash * 0.995, float(self.ex.fetch_balance().get("free", {}).get(self.quote, 0.0) or 0.0) * 0.995)
                    if spend < min_order:
                        continue
                    if self.ex.has.get("createMarketBuyOrderWithCost"):
                        order = self.ex.create_market_buy_order_with_cost(symbol, float(self.ex.cost_to_precision(symbol, spend)))
                    else:
                        order = self.ex.create_order(symbol, "market", "buy", float(self.ex.amount_to_precision(symbol, spend / px[i])))
                    order = self._settle(order, symbol)
            except Exception:
                log.exception("order for %s failed; portfolio left unchanged for this coin", coin)
                continue
            filled = float(order.get("filled") or 0.0)
            if filled <= 0:
                continue
            avg = float(order.get("average") or order.get("price") or px[i])
            cost = float(order.get("cost") or filled * avg)
            fees = order.get("fees") or ([order["fee"]] if order.get("fee") else [])
            base_fee = sum(float(f.get("cost") or 0.0) for f in fees if f.get("currency") == coin)
            quote_fee = sum(float(f.get("cost") or 0.0) for f in fees if f.get("currency") == self.quote)
            if qty < 0:
                units[i] = max(units[i] - filled, 0.0)
                cash += cost - quote_fee
                fills.append((i, -filled, avg, quote_fee))
            else:
                units[i] += filled - base_fee
                cash -= cost + quote_fee
                fills.append((i, filled - base_fee, avg, quote_fee + base_fee * avg))
        return max(cash, 0.0), units, fills


def make_broker(cfg: dict):
    return LiveBroker(cfg) if cfg["live"]["mode"] == "live" else PaperBroker(cfg)
