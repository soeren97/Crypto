"""Command line: python -m cryptobot <command>"""
from __future__ import annotations

import argparse
import sys

from .config import MODEL_PATH, active_params, load_config


def cmd_fetch(cfg, args):
    from .data import load_panel
    print("Updating price history...")
    load_panel(cfg, update=True, verbose=True)


def cmd_fit(cfg, args):
    from .data import load_panel
    from .optimize import fit
    panel = load_panel(cfg, update=not args.offline)
    print("Calibrating on history (first run takes about a minute)...")
    out = fit(panel, cfg)
    m, o = out["model"], out["model"]["walk_forward"]["oos_metrics"]
    print(f"\nChosen parameters: {m['params']}")
    print(f"Walk-forward check ({o['start']} -> {o['end']}, parameters always chosen before the period they traded):")
    print(f"  growth {o['cagr']:.1%}/yr | worst drawdown {o['max_drawdown']:.1%} | Sharpe {o['sharpe']:.2f} | winning active months {o['positive_active_months']:.0%}")
    print(f"Saved to {MODEL_PATH}")


def cmd_backtest(cfg, args):
    from .backtest import buy_and_hold, run_backtest
    from .data import load_panel
    from .metrics import compute_metrics, trade_stats
    panel = load_panel(cfg, update=not args.offline)
    params, model = active_params(cfg)
    res = run_backtest(panel, params, cfg, enforce_halt=args.enforce_halt)
    m, t = compute_metrics(res.equity), trade_stats(res.trades)
    b = compute_metrics(buy_and_hold(panel, cfg, [cfg["regime_coin"]]))
    print(f"Parameters ({'fitted model' if model else 'defaults'}): {params}")
    print(f"Period {m['start']} -> {m['end']}  ({m['years']:.1f} years)   NOTE: in-sample for fitted parameters; see `analyze` for the honest view")
    print(f"  final equity      {res.equity.iloc[-1]:,.0f} from {cfg['initial_capital']:,.0f}")
    print(f"  growth per year   {m['cagr']:.1%}      (BTC buy & hold {b['cagr']:.1%})")
    print(f"  worst drawdown    {m['max_drawdown']:.1%}      (BTC buy & hold {b['max_drawdown']:.1%})")
    print(f"  Sharpe / Sortino  {m['sharpe']:.2f} / {m['sortino']:.2f}")
    print(f"  winning months    {m['positive_active_months']:.0%} of active months; {m['flat_months']:.0%} of months in cash")
    print(f"  worst month       {m['worst_month']:.1%}   longest time below a high: {m['longest_underwater_days']} days")
    print(f"  trades            {t['n_trades']} (win rate {t['win_rate']:.0%}, profit factor {t['profit_factor']:.2f}, avg hold {t['avg_hold_days']:.0f} days)")
    print(f"  fees paid         {res.fees:,.0f}   breaker pauses: {res.breaker_trips}   days past hard-halt limit: {len(res.halt_dates)}")


def cmd_analyze(cfg, args):
    from .analysis import analyze, print_summary
    from .data import load_panel
    from .report import build_report
    panel = load_panel(cfg, update=not args.offline)
    out = analyze(panel, cfg)
    print_summary(out["result"])
    path = build_report(out)
    print(f"Full report: {path}")


def cmd_run(cfg, args):
    from .trader import Trader
    trader = Trader(cfg)
    if args.once:
        out = trader.run_cycle()
        print(out if out is not None else "cycle failed - see state/bot.log")
        return 0 if out is not None else 1
    trader.run_forever()


def cmd_status(cfg, args):
    from .trader import status
    status(cfg)


def cmd_resume(cfg, args):
    from .trader import resume
    return resume(cfg, rebase=args.rebase)


def cmd_universe(cfg, args):
    from .universe import build_candidates
    build_candidates(cfg)


def cmd_freeze(cfg, args):
    from .data import load_panel
    from .research import freeze, load_freeze
    old = load_freeze()
    panel = load_panel(cfg, update=False)
    rec = freeze(cfg, str(panel["close"].index[-1].date()))
    if old:
        print(f"Replaced the freeze of {old['frozen_at'][:10]} (holdout from {old['holdout_start']}).")
    print(f"Method frozen (fingerprint {rec['fingerprint']}). Walk-forward results after {rec['holdout_start']} are the unseen test.")
    print("Changing the strategy code or any result-affecting setting voids it; `analyze` will say so.")


def cmd_live_check(cfg, args):
    """Read-only connectivity test for live mode. Places no orders."""
    from .broker import LiveBroker
    broker = LiveBroker(cfg, require_confirmation=False)
    quote = cfg["live"]["trade_quote"]
    print(f"Connected to {cfg['live']['exchange']}. Free {quote}: {broker.available_cash():,.2f} (bot budget: {cfg['initial_capital']:,.2f})")
    ok = broker.tradable(cfg["universe"])
    for coin, good in zip(cfg["universe"], ok):
        market = broker.markets.get(broker.symbol(coin), {})
        min_cost = (market.get("limits", {}).get("cost", {}) or {}).get("min")
        print(f"  {broker.symbol(coin):<12} {'tradable' if good else 'NOT AVAILABLE - will be skipped'}   min order: {min_cost}")


COMMANDS = {
    "fetch": (cmd_fetch, "download / update price history"),
    "fit": (cmd_fit, "calibrate parameters on history with walk-forward validation"),
    "backtest": (cmd_backtest, "simulate the current parameters over the full history"),
    "analyze": (cmd_analyze, "score the method, list its problems, write reports/report.html"),
    "run": (cmd_run, "start the unattended trader (paper mode unless configured otherwise)"),
    "status": (cmd_status, "show the trader's current account and risk state"),
    "resume": (cmd_resume, "clear a hard halt after you have reviewed it"),
    "live-check": (cmd_live_check, "read-only test of exchange keys and markets for live mode"),
    "universe": (cmd_universe, "download every coin Binance ever listed and build the point-in-time candidate list"),
    "freeze": (cmd_freeze, "mark the method as final; later data becomes an unseen test"),
}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="cryptobot", description="Rule-based crypto trend trader with built-in self-audit.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, (_, help_text) in COMMANDS.items():
        p = sub.add_parser(name, help=help_text)
        if name in ("fit", "backtest", "analyze"):
            p.add_argument("--offline", action="store_true", help="use cached price data only")
        if name == "backtest":
            p.add_argument("--enforce-halt", action="store_true", help="stop the simulation where the live bot would hard-halt")
        if name == "run":
            p.add_argument("--once", action="store_true", help="run a single cycle and exit (for Task Scheduler / cron)")
        if name == "resume":
            p.add_argument("--rebase", action="store_true", help="also move the capital floor down to the current equity")
    args = parser.parse_args(argv)
    cfg = load_config()
    return COMMANDS[args.command][0](cfg, args) or 0


if __name__ == "__main__":
    sys.exit(main())
