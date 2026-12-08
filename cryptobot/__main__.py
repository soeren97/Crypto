"""Command line: python -m cryptobot <command>"""
from __future__ import annotations

import argparse
import sys

from .config import MODEL_PATH, active_params, load_config


def cmd_fetch(cfg, args):
    from .data import convert_cache, load_method_panels
    convert_cache(cfg, verbose=True)  # old CSV caches get a pickle (the CSVs stay)
    print("Updating price history...")
    load_method_panels(cfg, update=True, verbose=True, workers=8)


def cmd_fit(cfg, args):
    from .data import load_method_panels
    from .optimize import fit
    panel = load_method_panels(cfg, update=not args.offline)
    print("Calibrating on history (first run takes about a minute)...")
    out = fit(panel, cfg)
    m, o = out["model"], out["model"]["walk_forward"]["oos_metrics"]
    print(f"\nChosen parameters: {m['params']}")
    print(f"Walk-forward check ({o['start']} -> {o['end']}, parameters always chosen before the period they traded):")
    print(f"  growth {o['cagr']:.1%}/yr | worst drawdown {o['max_drawdown']:.1%} | Sharpe {o['sharpe']:.2f} | winning active months {o['positive_active_months']:.0%}")
    print(f"Saved to {MODEL_PATH}")


def cmd_backtest(cfg, args):
    from .backtest import buy_and_hold
    from .data import load_method_panels
    from .metrics import compute_metrics, trade_stats
    from .tranches import base_panel, run_method
    panel = load_method_panels(cfg, update=not args.offline)
    params, model = active_params(cfg)
    res = run_method(panel, params, cfg, enforce_halt=args.enforce_halt)
    m, t = compute_metrics(res.equity), trade_stats(res.trades)
    b = compute_metrics(buy_and_hold(base_panel(panel), cfg, [cfg["regime_coin"]]))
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


def cmd_tax(cfg, args):
    import copy

    import pandas as pd

    from .config import REPORT_DIR, STATE_DIR, active_params, write_json_atomic
    from .data import load_method_panels
    from .tax import after_tax, backtest_with_fills, book_fills, cagr, effective_rules, load_fx, read_trade_log
    from .tranches import base_panel
    tax_cfg = copy.deepcopy(cfg["tax"])
    if args.gain_rate is not None:
        tax_cfg["gain_rate"] = args.gain_rate
    if args.entity:
        tax_cfg["entity"] = args.entity
    if args.running_cost is not None:
        tax_cfg["company"]["running_cost"] = args.running_cost
    if args.payout_years is not None:
        tax_cfg["company"]["payout_years"] = args.payout_years
    rules = effective_rules(tax_cfg)
    company = tax_cfg["entity"] == "company"
    cur, quote = rules["currency"], cfg["data_quote"]
    c = tax_cfg["company"]
    if company:
        print(f"ESTIMATE under the rules in config 'tax' - not tax advice. As a company: {c['rate']:.0%} corporate tax, "
              f"gains and losses netted per year, losses carried forward, running costs {c['running_cost']:,.0f} {cur}/yr, "
              f"profit paid out over {c['payout_years']} year(s) at {c['dividend_rates'][0]:.0%}/{c['dividend_rates'][1]:.0%}.")
    else:
        print("ESTIMATE under the rules in config 'tax' - not tax advice. As a private person: "
              f"gains {rules['gain_rate']:.0%}, losses deducted at {rules['loss_rate']:.0%}, netting '{rules['netting']}', "
              f"{quote} {'counted as crypto' if rules['quote_is_asset'] else 'treated as money'}.")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    if args.trades:
        path = STATE_DIR / "trades.csv" if args.trades == "default" else args.trades
        quote = cfg["live"]["trade_quote"]
        fills = read_trade_log(path, quote)
        if fills.empty:
            print(f"{path}: no trades")
            return 0
        fills["date"] = fills["date"].dt.tz_localize(None) if fills["date"].dt.tz is not None else fills["date"]
        fx = load_fx(cur, start=str((fills["date"].iloc[0] - pd.Timedelta(days=10)).date()), update=not args.offline)
        opening = cfg["initial_capital"] if args.opening_cash is None else args.opening_cash
        led = book_fills(fills, fx, quote, rules["quote_is_asset"], opening_cash=opening)
        d = led.disposals()
        d["year"] = d["date"].dt.year
        by = d.groupby("year").agg(sales=("gain", "size"), gains=("gain", lambda g: g[g > 0].sum()),
                                  losses=("gain", lambda g: -g[g < 0].sum()), undocumented=("unmatched", "sum"))
        print(f"\nRealised from {path} ({len(fills)} fills, FIFO, {cur}; opening {quote} {opening:,.2f} "
              "assumed bought on the first trade day):")
        print(by.to_string(float_format=lambda v: f"{v:,.2f}" if abs(v) < 1e-9 or abs(v) >= 1 else f"{v:.6g}"))
        missing = d[d["unmatched"] > 0].groupby("asset")["unmatched"].sum()
        if len(missing):
            print("Sold without a purchase in this log (booked at cost 0 - add the purchase records, e.g. fee BNB "
                  "bought outside the bot): " + ", ".join(f"{q:.8g} {a}" for a, q in missing.items()))
        out = REPORT_DIR / "tax_disposals_live.csv"
        d.to_csv(out, index=False)
        print(f"Every sale: {out}")
        return 0

    panel = load_method_panels(cfg, update=not args.offline)
    params, _ = active_params(cfg)
    res, fills = backtest_with_fills(panel, params, cfg)
    eq = res.equity
    fx = load_fx(cur, start=str((eq.index[0] - pd.Timedelta(days=10)).date()), end=eq.index[-1], update=not args.offline)
    last = base_panel(panel)["close"].ffill().iloc[-1].to_dict()
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    base = after_tax(eq, fills, fx, rules, quote=quote, final_prices=last)
    t = base["table"]
    print(f"\nBacktest {eq.index[0].date()} -> {eq.index[-1].date()} ({years:.1f} years): {len(fills)} orders, "
          f"{len(res.trades)} holding periods, {len(base['ledger'].rows)} taxable sales "
          f"({int((fills['qty'] < 0).sum())} coin sales + {quote} spent on each buy), "
          f"{int(t['disposals'].sum())} after netting '{rules['netting']}'")
    print(f"Turnover {res.traded_value / years / eq.mean():.1f}x average equity a year\n")
    print(f"Per year ({cur}, tax scaled to the after-tax account; negative tax = deduction):")
    print(t.to_string(float_format=lambda v: f"{v:,.0f}"))

    def line(name, r):
        s0 = r["start"]
        return (f"  {name:<44} kept {cagr(s0, r['end_kept'], years):6.1%}/yr   "
                f"sold at end {cagr(s0, r['end_liquidated'], years):6.1%}/yr   "
                f"(end {r['end_kept']:,.0f} / {r['end_liquidated']:,.0f} {cur})")
    print(f"\nGrowth per year (start {base['start']:,.0f} {cur}):")
    print(f"  {'before tax, USD':<44} {cagr(eq.iloc[0], eq.iloc[-1], years):6.1%}/yr")
    print(f"  {'before tax, ' + cur:<44} {cagr(base['start'], base['end_pre_tax'], years):6.1%}/yr   "
          f"(end {base['end_pre_tax']:,.0f} {cur})")
    print(line("after tax, configured rules", base))
    if company:
        print(f"  {'  ...then all profit paid out as dividends':<44} {cagr(base['start'], base['end_paid_out'], years):6.1%}/yr"
              f"   (end {base['end_paid_out']:,.0f} {cur}; running costs {base['running_costs']:,.0f})")
        scenarios = []
    else:
        scenarios = [(f"gains taxed at {gr:.0%} instead", dict(rules, gain_rate=gr))
                     for gr in (0.37, 0.45) if abs(gr - rules["gain_rate"]) > 1e-9]
        scenarios += [
            ("every sale on its own (no netting exception)", dict(rules, netting="none")),
            (f"if gains/losses netted per year at {rules['gain_rate']:.0%}", dict(rules, netting="year", carry_forward=True)),
            (f"if {quote} were treated as money", dict(rules, quote_is_asset=False)),
            (f"mark-to-market, {rules['mtm_rate']:.0%} assumed, losses carried", dict(rules, regime="mark_to_market")),
        ]
    keys = ("start", "end_pre_tax", "end_kept", "end_liquidated", "end_paid_out", "running_costs", "unpaid", "liquidation_tax")
    out = {"rules": rules, "years": years, "orders": len(fills), "holding_periods": len(res.trades),
           "configured": {k: base[k] for k in keys},
           "per_year": t.reset_index(names="year").to_dict("records"), "scenarios": {}}
    for name, r in scenarios:
        x = after_tax(eq, fills, fx, r, quote=quote, final_prices=last)
        print(line(name, x))
        out["scenarios"][name] = {k: x[k] for k in keys}

    # private person vs company, everything sold at the end and, for the company, paid out
    print(f"\nPrivate person vs company (everything sold at the end; company profit paid out over "
          f"{c['payout_years']} year(s), {c['dividend_threshold']:,.0f} {cur} in the {c['dividend_rates'][0]:.0%} band):")
    compare = [("private, gains " + f"{tax_cfg['gain_rate']:.0%}", dict(tax_cfg, entity="private"))]
    for gr in (0.37,):
        if abs(gr - tax_cfg["gain_rate"]) > 1e-9:
            compare.append((f"private, gains {gr:.0%}", dict(tax_cfg, entity="private", gain_rate=gr)))
    for cost in sorted({0.0, float(c["running_cost"]), 2.0 * float(c["running_cost"])}):
        compare.append((f"company, running costs {cost:,.0f}/yr", dict(tax_cfg, entity="company", company=dict(c, running_cost=cost))))
    out["private_vs_company"] = {}
    for name, tc in compare:
        x = after_tax(eq, fills, fx, effective_rules(tc), quote=quote, final_prices=last)
        inside = f"inside {cagr(x['start'], x['end_liquidated'], years):6.1%}/yr, " if tc["entity"] == "company" else " " * 21
        print(f"  {name:<34} {inside}in your hands {cagr(x['start'], x['end_paid_out'], years):6.1%}/yr "
              f"(end {x['end_paid_out']:,.0f} {cur})")
        out["private_vs_company"][name] = {k: x[k] for k in keys}
    print(f"  Company figures assume gains and losses net inside the company (inferred, not stated by skat.dk) "
          f"and cost {cur} {c['running_cost']:,.0f}/yr unless shown otherwise.")
    if base["unmatched"] > 0:
        print(f"\nWARNING: {base['unmatched']:.6f} units sold without a matching purchase (booked at cost 0)")
    print("\n'kept' = holdings not sold at the end, tax already owed subtracted; 'sold at end' = everything sold on the last day.")
    print(f"Tax leaves the account in month {rules['pay_month']} of the next year; later growth is scaled down by the same share.")
    write_json_atomic(REPORT_DIR / "tax.json", out)
    base["disposals"].to_csv(REPORT_DIR / "tax_disposals_backtest.csv", index=False)
    print(f"Saved {REPORT_DIR / 'tax.json'} and every simulated sale in {REPORT_DIR / 'tax_disposals_backtest.csv'}")


def cmd_analyze(cfg, args):
    from .analysis import analyze, print_summary
    from .data import load_method_panels
    from .report import build_report
    panel = load_method_panels(cfg, update=not args.offline)
    out = analyze(panel, cfg)
    print_summary(out["result"])
    path = build_report(out)
    print(f"Full report: {path}")


def cmd_run(cfg, args):
    from .trader import AlreadyRunning, Trader, log, run_lock, setup_logging
    setup_logging()
    try:
        lock = run_lock().acquire()
    except AlreadyRunning as e:
        # Expected now and then under Task Scheduler when a cycle (e.g. a recalibration) runs long.
        log.warning("another cryptobot run is active (%s); not starting a second one", e)
        return 3
    try:
        trader = Trader(cfg)
        if args.once:
            out = trader.run_cycle()
            print(out if out is not None else "cycle failed - see state/bot.log")
            return 0 if out is not None else 1
        trader.run_forever()
    finally:
        lock.release()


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
    from .data import load_method_panels
    from .research import freeze, load_freeze
    from .tranches import base_panel
    old = load_freeze()
    # with tranches: the last day label that has closed for every tranche (common_end)
    panel = base_panel(load_method_panels(cfg, update=False))
    rec = freeze(cfg, str(panel["close"].index[-1].date()))
    if old:
        print(f"Replaced the freeze of {old['frozen_at'][:10]} (holdout from {old['holdout_start']}).")
    print(f"Method frozen (fingerprint {rec['fingerprint']}). Walk-forward results after {rec['holdout_start']} are the unseen test.")
    print("Changing the strategy code or any result-affecting setting voids it; `analyze` will say so.")


def cmd_live_check(cfg, args):
    """Read-only connectivity test for live mode. Places no orders."""
    from .broker import LiveBroker
    broker = LiveBroker(cfg, require_confirmation=False)
    import ccxt  # type: ignore  # LiveBroker has already checked it is installed
    print(f"ccxt {ccxt.__version__} - pin this exact version in requirements.txt before trading live "
          "(the order lookup and fee handling depend on its field names)")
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
    "tax": (cmd_tax, "estimate after-tax results of the backtest, or realised gains from the trade log (--trades)"),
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
        if name in ("fit", "backtest", "analyze", "tax"):
            p.add_argument("--offline", action="store_true", help="use cached price data only")
        if name == "backtest":
            p.add_argument("--enforce-halt", action="store_true", help="stop the simulation where the live bot would hard-halt")
        if name == "tax":
            p.add_argument("--gain-rate", type=float, help="your marginal tax rate on gains (overrides config)")
            p.add_argument("--trades", nargs="?", const="default", help="realised gains from a trade log (default state/trades.csv)")
            p.add_argument("--opening-cash", type=float, help="with --trades: quote balance held before the first trade")
            p.add_argument("--entity", choices=["private", "company"], help="tax as a private person or an ApS (overrides config)")
            p.add_argument("--running-cost", type=float, help="company: yearly running costs in the home currency")
            p.add_argument("--payout-years", type=int, help="company: years over which the profit is paid out as dividends")
        if name == "run":
            p.add_argument("--once", action="store_true", help="run a single cycle and exit (for Task Scheduler / cron)")
        if name == "resume":
            p.add_argument("--rebase", action="store_true", help="also move the capital floor down to the current equity")
    args = parser.parse_args(argv)
    cfg = load_config()
    return COMMANDS[args.command][0](cfg, args) or 0


if __name__ == "__main__":
    sys.exit(main())
