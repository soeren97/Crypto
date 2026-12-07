"""Self-contained HTML report for the analysis (no external assets; works offline)."""
from __future__ import annotations

import html
import json
from pathlib import Path

import pandas as pd

from .config import REPORT_DIR

SEV_ICON = {"critical": "&#10006;", "serious": "&#9650;", "warning": "&#9679;", "info": "&#8505;"}
SCORE_LABEL = {
    "growth": "Growth", "steadiness": "Steadiness", "risk_control": "Risk control",
    "robustness": "Robustness", "luck_independence": "Independence from luck", "overfitting": "Overfitting",
    "predictive_power": "Predictive power",
}
SCORE_HELP = {
    "growth": "Out-of-sample growth per year",
    "steadiness": "Winning months, straightness of the curve, time spent below a previous high",
    "risk_control": "Drawdown depth, worst month, chance of a losing year",
    "robustness": "Holds up out of sample, with other parameters, higher costs and late fills",
    "luck_independence": "Not reliant on a few days, one coin, one year; not fading",
    "overfitting": "Still beats the best result luck would give after counting every method variant tried (deflated Sharpe); falls as more are tried",
    "predictive_power": "Whether the score and buy filter actually forecast returns",
}


def _pct(v, digits=1):
    return "–" if v is None or v != v else f"{v * 100:.{digits}f}%"


def _e(s) -> str:
    return html.escape(str(s))


def _series_points(s: pd.Series, base: float | None = None) -> list:
    base = base or 1.0
    return [[d.strftime("%Y-%m-%d"), round(float(v) / base, 4)] for d, v in s.items()]


def _monthly_table(monthly: pd.Series) -> str:
    by_year: dict[int, dict[int, float]] = {}
    for d, v in monthly.items():
        by_year.setdefault(d.year, {})[d.month] = float(v)
    head = "".join(f"<th>{m}</th>" for m in ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])
    rows = []
    for year in sorted(by_year):
        cells = []
        for m in range(1, 13):
            v = by_year[year].get(m)
            if v is None:
                cells.append("<td></td>")
                continue
            strength = min(abs(v) / 0.12, 1.0) * 70
            pole = "var(--pos)" if v > 0 else "var(--neg)"
            style = f"background:color-mix(in srgb, {pole} {strength:.0f}%, var(--neutral))"
            cells.append(f'<td class="heat" style="{style}" title="{year}-{m:02d}: {v * 100:+.2f}%">{v * 100:+.1f}</td>')
        total = 1.0
        for v in by_year[year].values():
            total *= 1.0 + v
        rows.append(f"<tr><th>{year}</th>{''.join(cells)}<td class='num strong'>{(total - 1) * 100:+.1f}%</td></tr>")
    return f"<table class='heatmap'><thead><tr><th></th>{head}<th>Year</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"


def build_report(analysis: dict, path: Path | None = None) -> Path:
    r, s = analysis["result"], analysis["series"]
    o, f = r["out_of_sample"], r["full_history"]
    btc = r["benchmarks"]["btc_oos"]
    oos_eq, btc_eq = s["oos_equity"], s["btc_equity"].loc[s["oos_equity"].index[0]:]
    chart_data = {
        "equity": [
            {"name": "Strategy (walk-forward)", "color": "var(--series-1)", "points": _series_points(oos_eq, oos_eq.iloc[0] / 100)},
            {"name": "BTC buy & hold", "color": "var(--series-2)", "points": _series_points(btc_eq, btc_eq.iloc[0] / 100)},
        ],
        "drawdown": [
            {"name": "Strategy (walk-forward)", "color": "var(--series-1)", "points": _series_points(-s["oos_drawdown"] * 100)},
            {"name": "BTC buy & hold", "color": "var(--series-2)", "points": _series_points(-s["btc_drawdown"] * 100)},
        ],
    }

    alt_eq = s.get("alt_universe_equity")
    if alt_eq is not None and len(alt_eq) == len(oos_eq):
        label = "Point-in-time universe" if r["universe_mode"] == "fixed" else "Today's fixed coin list"
        chart_data["equity"].insert(1, {"name": f"{label} (walk-forward)", "color": "var(--series-3)",
                                        "points": _series_points(alt_eq, alt_eq.iloc[0] / 100)})

    tiles = [
        ("Growth per year", _pct(o["cagr"]), f"BTC buy &amp; hold: {_pct(btc['cagr'])}"),
        ("Worst drawdown", _pct(o["max_drawdown"]), f"BTC buy &amp; hold: {_pct(btc['max_drawdown'])}"),
        ("Sharpe ratio", f"{o['sharpe']:.2f}", f"BTC buy &amp; hold: {btc['sharpe']:.2f}"),
        ("Winning months", _pct(o["positive_active_months"], 0), f"of months with a position; {_pct(o['flat_months'], 0)} of months fully in cash"),
        ("Longest time below a high", f"{o['longest_underwater_days']} days", f"worst month {_pct(o['worst_month'])}"),
        ("Chance of a losing year", _pct(r["monte_carlo"].get("p_loss_1y"), 0), f"resampled history; 5th-percentile year {_pct(r['monte_carlo'].get('p5_return_1y'))}"),
    ]
    tiles_html = "".join(f"<div class='tile'><div class='tile-label'>{a}</div><div class='tile-value'>{b}</div><div class='tile-note'>{c}</div></div>" for a, b, c in tiles)

    meters = "".join(
        f"<div class='meter-row' title='{_e(SCORE_HELP[k])}'><div class='meter-name'>{SCORE_LABEL[k]}<span>{_e(SCORE_HELP[k])}</span></div>"
        f"<div class='meter-track'><div class='meter-fill' style='width:{v:.0f}%'></div></div><div class='meter-val'>{v:.0f}</div></div>"
        for k, v in r["scores"].items()
    )

    counts = {sev: sum(1 for i in r["issues"] if i["severity"] == sev) for sev in SEV_ICON}
    issue_rows = "".join(
        f"<div class='issue'><div class='sev sev-{i['severity']}'><span class='sev-icon'>{SEV_ICON[i['severity']]}</span>{i['severity'].capitalize()}</div>"
        f"<div><div class='issue-title'>{_e(i['title'])}</div><div class='issue-detail'>{_e(i['detail'])}</div>"
        + (f"<div class='issue-fix'>What to do: {_e(i['suggestion'])}</div>" if i["suggestion"] else "") + "</div></div>"
        for i in r["issues"]
    )

    def table(headers, rows, num_from=1):
        th = "".join(f"<th class='{'num' if n >= num_from else ''}'>{h}</th>" for n, h in enumerate(headers))
        body = "".join("<tr>" + "".join(f"<td class='{'num' if n >= num_from else ''}'>{c}</td>" for n, c in enumerate(row)) + "</tr>" for row in rows)
        return f"<table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"

    compare = table(
        ["", "Walk-forward (honest)", "Current parameters, full history", "BTC buy &amp; hold"],
        [
            ["Period", f"{o['start']} → {o['end']}", f"{f['start']} → {f['end']}", f"{btc['start']} → {btc['end']}"],
            ["Growth per year", _pct(o["cagr"]), _pct(f["cagr"]), _pct(btc["cagr"])],
            ["Volatility per year", _pct(o["volatility"]), _pct(f["volatility"]), _pct(btc["volatility"])],
            ["Worst drawdown", _pct(o["max_drawdown"]), _pct(f["max_drawdown"]), _pct(btc["max_drawdown"])],
            ["Sharpe / Sortino", f"{o['sharpe']:.2f} / {o['sortino']:.2f}", f"{f['sharpe']:.2f} / {f['sortino']:.2f}", f"{btc['sharpe']:.2f} / {btc['sortino']:.2f}"],
            ["Best / worst month", f"{_pct(o['best_month'])} / {_pct(o['worst_month'])}", f"{_pct(f['best_month'])} / {_pct(f['worst_month'])}", f"{_pct(btc['best_month'])} / {_pct(btc['worst_month'])}"],
            ["Longest time below a high", f"{o['longest_underwater_days']} days", f"{f['longest_underwater_days']} days", f"{btc['longest_underwater_days']} days"],
            ["t-statistic of daily returns", f"{o['t_stat']:.2f}", f"{f['t_stat']:.2f}", f"{btc['t_stat']:.2f}"],
        ],
    )
    yr, yb = r["yearly_returns"], r["yearly_returns_btc"]
    yearly = table(["Year", "Strategy (walk-forward)", "BTC buy &amp; hold"], [[y, _pct(yr[y]), _pct(yb.get(y))] for y in yr])
    stress = table(["Scenario", "Growth per year", "Worst drawdown", "Sharpe"],
                   [[_e(x["label"]), _pct(x["cagr"]), _pct(x["max_drawdown"]), f"{x['sharpe']:.2f}"] for x in r["stress_tests"]])
    folds = table(
        ["Tested on (unseen)", "Parameters chosen beforehand", "Return", "Rank among all settings"],
        [[f"{x['test_start']} → {x['test_end']}", _e(", ".join(f"{k}={v}" for k, v in x["params"].items())), _pct(x["test_return"]), _pct(x["test_percentile"], 0)] for x in r["walk_forward_folds"]],
        num_from=2,
    )
    coins = table(["Coin", "Profit / loss", "Listed since"], [[c, f"{v:+,.0f}", r["universe_listed"].get(c, "")] for c, v in r["coin_pnl"].items()])
    t, c, st, mc, sp, ex = r["trade_stats"], r["costs"], r["stability"], r["monte_carlo"], r["signal_power"], r["exposure"]
    facts = table(["Diagnostic", "Value"], [
        ["Trades (holding periods)", f"{t['n_trades']}"],
        ["Win rate / profit factor", f"{_pct(t['win_rate'], 0)} / {t['profit_factor']:.2f}"],
        ["Average holding time", f"{t['avg_hold_days']:.0f} days"],
        ["Orders placed / fees paid", f"{c['orders']} / {c['fees_paid']:,.0f}"],
        ["Turnover per year", f"{c['turnover_per_year']:.1f}× equity"],
        ["Average share of capital invested", _pct(ex["average"])],
        ["Days with any position", _pct(ex["share_of_days_invested"], 0)],
        ["Circuit-breaker pauses", f"{c['breaker_trips']}"],
        ["Out-of-sample vs fitted objective", _pct(st["oos_vs_train"], 0)],
        ["Neighbouring parameters vs chosen", _pct(st["neighbour_ratio"], 0)],
        ["Parameter settings that were profitable", _pct(st["grid_share_profitable"], 0)],
        ["Share of growth from 10 best days", _pct(r["concentration"]["top10_days_share"], 0)],
        ["Growth per year without best 3 months", _pct(r["concentration"]["cagr_without_best_3_months"])],
        ["Score vs next-week return (rank correlation)", f"{sp['mean_ic']:.3f} (t = {sp['ic_t_stat']:.2f})"],
        ["Next-week return when buyable / when not", f"{_pct(sp['fwd_return_when_buyable'], 2)} / {_pct(sp['fwd_return_when_not'], 2)}"],
        ["Simulated year: 5th pct / median / 95th pct", f"{_pct(mc.get('p5_return_1y'))} / {_pct(mc.get('median_return_1y'))} / {_pct(mc.get('p95_return_1y'))}"],
        ["Simulated year: chance of hitting the hard halt", _pct(mc.get("p_halt_1y"))],
    ])
    drift = r.get("live_drift")
    drift_html = ""
    if drift and drift.get("enough"):
        band = (f" History says the middle 90% of such periods return {_pct(drift['expected_p5'])} to {_pct(drift['expected_p95'])}; "
                f"this one ranks at the {_pct(drift['percentile'], 0)} point." if "percentile" in drift else "")
        drift_html = f"<p class='note'>Running bot ({_e(drift['mode'])}, {drift['days']} days): actual {_pct(drift['live_return'])} vs backtest for the same days {_pct(drift['backtest_return'])}.{band}</p>"

    rs = r["research"]
    ds, tr, ho = rs["deflated_sharpe"], rs["trials"], rs["holdout"]
    if not ho["frozen"]:
        ho_text = "Not frozen: every past day has been seen while designing. Run <code>python -m cryptobot freeze</code> when the design is final."
    elif not ho["valid"]:
        ho_text = f"Void: the method changed after the freeze of {_e(ho['frozen_at'][:10])}. Freeze again to restart it."
    elif ho.get("days", 0) < 1:
        ho_text = f"Frozen; the unseen test starts after {_e(ho['holdout_start'])} (no new days yet)."
    else:
        ho_text = (f"Since {_e(ho['holdout_start'])} ({ho['days']} days): {_pct(ho['return'])}. History says the middle 90% of such periods return "
                   f"{_pct(ho['expected_p5'])} to {_pct(ho['expected_p95'])}; this ranks at the {_pct(ho['percentile'], 0)} point.")
    research_tbl = table(["Check", "Value"], [
        ["Method variants tried", f"{tr['total']} ({tr['prior']} before the log began, {tr['logged']} logged in research/trials.jsonl)"],
        ["Sharpe ratio the best of that many would show by luck", f"{ds['sharpe_bar']:.2f}"],
        ["Chance the walk-forward Sharpe is real after that (deflated Sharpe)", _pct(ds["dsr"], 0)],
        ["Same, ignoring how many variants were tried", _pct(ds["psr"], 0)],
        ["Unseen test (holdout)", ho_text],
        ["Method fingerprint", _e(rs["fingerprint"])],
    ])
    uc = r.get("universe_comparison")
    if uc:
        here = "Today's fixed coin list" if r["universe_mode"] == "fixed" else "Point-in-time universe"
        other = "Point-in-time universe (delisted coins included)" if uc["mode"] == "dynamic" else "Today's fixed coin list"
        universe_tbl = table(["Coins chosen by", "Growth per year", "Worst drawdown", "Sharpe"], [
            [f"{here} (in use)", _pct(o["cagr"]), _pct(o["max_drawdown"]), f"{o['sharpe']:.2f}"],
            [f"{other}, {uc['coins']} candidates", _pct(uc["cagr"]), _pct(uc["max_drawdown"]), f"{uc['sharpe']:.2f}"],
        ])
    else:
        universe_tbl = "<p class='note'>Not measured yet: run <code>python -m cryptobot universe</code> once.</p>"
    ct = r["crash_tests"]
    crash_tbl = table(["Injected crash", "Protections", "Average loss", "Worst loss"], [
        [{"slow": "Every coin: 6 days of −8% (−39%)", "single": "Largest holding only: 6 days of −8%", "gap": "Every coin: one day of −35%"}[x["shape"]],
         _e(x["label"]), _pct(x["avg_loss"]), _pct(x["worst_loss"])]
        for x in ct["rows"]], num_from=2)
    crash_note = ("Injected on " + ", ".join(f"{d} ({_pct(e, 0)} invested)" for d, e in zip(ct["dates"], ct["exposure"]))
                  + ", the days the strategy held the most. Loss = largest fall in equity over the following 60 days.")

    params = ", ".join(f"{k} = {v}" for k, v in r["params"].items())
    if r.get("cash_yield", 0) > 0:
        params += f" · includes assumed {_pct(r['cash_yield'])} yearly interest on idle cash"
    page = (TEMPLATE
            .replace("__SCORE__", f"{r['overall_score']:.0f}").replace("__GRADE__", r["grade"])
            .replace("__DATE__", r["generated_for_data_through"]).replace("__PARAMS__", _e(params))
            .replace("__COUNTS__", " · ".join(f"{n} {sev}" for sev, n in counts.items() if n))
            .replace("__TILES__", tiles_html).replace("__METERS__", meters).replace("__ISSUES__", issue_rows)
            .replace("__COMPARE__", compare).replace("__YEARLY__", yearly).replace("__MONTHLY__", _monthly_table(s["monthly"]))
            .replace("__STRESS__", stress).replace("__FOLDS__", folds).replace("__COINS__", coins).replace("__FACTS__", facts)
            .replace("__DRIFT__", drift_html).replace("__RESEARCH__", research_tbl).replace("__UNIVERSE__", universe_tbl)
            .replace("__CRASH__", crash_tbl).replace("__CRASHNOTE__", _e(crash_note))
            .replace("__DATA__", json.dumps(chart_data, separators=(",", ":"))))
    path = path or REPORT_DIR / "report.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page, encoding="utf-8")
    return path


TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Strategy audit</title>
<style>
:root{color-scheme:light;--page:#f9f9f9;--surface:#ffffff;--ink:#191919;--ink2:#666666;--grid:#e7e7e7;--axis:#c2c2c2;--border:rgba(11,11,11,.10);
--series-1:#257de0;--series-2:#f47230;--series-3:#1f9e74;--track:#cce3fd;--pos:#257de0;--neg:#ec4647;--neutral:#efefef;
--critical:#dc3c3d;--serious:#f18a59;--warning:#fbb315;--info:#c2c2c2}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--page:#0b0b0b;--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;--grid:#303030;--axis:#474747;--border:rgba(255,255,255,.10);
--series-1:#338ced;--series-2:#e76624;--series-3:#3bb58c;--track:#0e3d7e;--pos:#338ced;--neg:#eb6263;--neutral:#383838;--info:#474747}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1040px;margin:0 auto;padding:32px 16px 64px}
h1{font-size:22px;margin:0 0 4px} h2{font-size:17px;margin:0 0 4px} .sub{color:var(--ink2);margin:0 0 16px;font-size:14px}
section{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:20px;margin-top:16px}
.hero{display:flex;gap:28px;align-items:center;flex-wrap:wrap}
.hero-num{font-size:64px;font-weight:650;line-height:1}.hero-num small{font-size:20px;color:var(--ink2);font-weight:500}
.grade{font-size:15px;color:var(--ink2)}
.hero-text{flex:1;min-width:260px}.hero-text p{margin:4px 0;color:var(--ink2)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin-top:16px}
.tile{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:14px 16px}
.tile-label{color:var(--ink2);font-size:13px}.tile-value{font-size:26px;font-weight:600}.tile-note{color:var(--ink2);font-size:12.5px}
.meter-row{display:grid;grid-template-columns:minmax(180px,2fr) 3fr 40px;gap:14px;align-items:center;padding:7px 0}
.meter-name span{display:block;color:var(--ink2);font-size:12.5px}
.meter-track{height:8px;border-radius:4px;background:var(--track)}.meter-fill{height:8px;border-radius:4px;background:var(--series-1)}
.meter-val{text-align:right;font-variant-numeric:tabular-nums;font-weight:600}
.issue{display:grid;grid-template-columns:104px 1fr;gap:14px;padding:12px 0;border-top:1px solid var(--grid)}.issue:first-of-type{border-top:0}
.sev{font-size:13px;font-weight:600;display:flex;align-items:center;gap:8px;height:24px}
.sev-icon{display:inline-flex;width:20px;height:20px;border-radius:50%;align-items:center;justify-content:center;font-size:11px;color:#fff}
.sev-critical .sev-icon{background:var(--critical)}.sev-serious .sev-icon{background:var(--serious);color:#0b0b0b}
.sev-warning .sev-icon{background:var(--warning);color:#0b0b0b}.sev-info .sev-icon{background:var(--info);color:var(--ink)}
.issue-title{font-weight:600}.issue-detail{color:var(--ink)}.issue-fix{color:var(--ink2);font-size:14px;margin-top:2px}
table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:7px 10px;text-align:left;border-bottom:1px solid var(--grid)}
th{color:var(--ink2);font-weight:500;font-size:13px}.num{text-align:right;font-variant-numeric:tabular-nums}.strong{font-weight:600}
.scroll{overflow-x:auto}
.heatmap td,.heatmap th{text-align:right;padding:6px 8px;border-bottom:0;font-variant-numeric:tabular-nums}
.heatmap td.heat{border:2px solid var(--surface);border-radius:6px;font-size:12.5px}
.legend{display:flex;gap:18px;font-size:13px;color:var(--ink2);margin:6px 0}.legend i{display:inline-block;width:14px;height:3px;border-radius:2px;margin-right:6px;vertical-align:middle}
.chart{position:relative}.chart svg{display:block;width:100%;height:auto}
.tip{position:absolute;pointer-events:none;background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:8px 10px;font-size:13px;box-shadow:0 4px 14px rgba(0,0,0,.12);display:none;white-space:nowrap}
.tip b{font-weight:600}.tip i{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}
.note{color:var(--ink2);font-size:13.5px}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}
.grid2>section{margin-top:0}.wrap{margin-top:16px}
</style></head><body><main>
<h1>Strategy audit</h1>
<p class="sub">Data through __DATE__ · parameters: __PARAMS__</p>
<section class="hero">
  <div><div class="hero-num">__SCORE__<small>/100</small></div><div class="grade">Method score · grade __GRADE__</div></div>
  <div class="hero-text"><p><b style="color:var(--ink)">Headline figures are walk-forward (out-of-sample):</b> for each six-month block the parameters were chosen using only earlier data, so these numbers were not tuned to the period they describe.</p>
  <p>Issues found: __COUNTS__. Past results do not guarantee future results; losses are possible.</p></div>
</section>
<div class="tiles">__TILES__</div>
<section><h2>Score breakdown</h2><p class="sub">Each category 0–100; hover a row for what it measures.</p>__METERS__</section>
<section><h2>Issues with the current method</h2><p class="sub">Most severe first.</p>__ISSUES__</section>
<section><h2>Growth of 100, strategy vs simply holding Bitcoin</h2><p class="sub">Walk-forward period, logarithmic scale (equal vertical distance = equal percentage change).</p>
<div class="legend" id="lg-equity"></div><div class="chart" id="ch-equity"></div></section>
<section><h2>Drawdown: loss from the previous high</h2><p class="sub">Percent below the highest value reached so far.</p>
<div class="legend" id="lg-drawdown"></div><div class="chart" id="ch-drawdown"></div></section>
<section><h2>Monthly returns, walk-forward (%)</h2><p class="sub">Blue = gain, red = loss, gray = flat (in cash).</p><div class="scroll">__MONTHLY__</div></section>
<div class="grid2 wrap"><section><h2>By year</h2>__YEARLY__</section><section><h2>Profit by coin</h2><p class="sub">Current parameters, full history.</p>__COINS__</section></div>
<section><h2>Honest vs fitted vs benchmark</h2><div class="scroll">__COMPARE__</div></section>
<section><h2>Stress tests</h2><p class="sub">Current parameters over the full history with one assumption made worse.</p><div class="scroll">__STRESS__</div></section>
<section><h2>Survivorship check</h2><p class="sub">Walk-forward over the same period. The point-in-time universe holds, each day, the most-traded coins at that time, including ones later delisted or collapsed.</p><div class="scroll">__UNIVERSE__</div></section>
<section><h2>Crash tests</h2><p class="sub">__CRASHNOTE__</p><div class="scroll">__CRASH__</div></section>
<section><h2>Research hygiene</h2><p class="sub">How many attempts the result was picked from, and whether any data is still unseen.</p><div class="scroll">__RESEARCH__</div></section>
<section><h2>Walk-forward blocks</h2><p class="sub">Rank: where the pre-chosen parameters landed among all tested settings in the unseen block (100% = best, 50% = no better than random).</p><div class="scroll">__FOLDS__</div></section>
<section><h2>Diagnostics</h2><div class="scroll">__FACTS__</div>__DRIFT__</section>
</main>
<script>
const DATA=__DATA__;
function lineChart(id,series,opt){
  const host=document.getElementById('ch-'+id),W=1000,H=opt.h||340,m={l:56,r:16,t:10,b:28};
  const xs=series[0].points.map(p=>Date.parse(p[0])),x0=xs[0],x1=xs[xs.length-1];
  const f=opt.log?Math.log10:(v=>v);
  let lo=Infinity,hi=-Infinity;series.forEach(s=>s.points.forEach(p=>{lo=Math.min(lo,p[1]);hi=Math.max(hi,p[1])}));
  if(opt.max!==undefined)hi=opt.max;
  let ticks=[];
  if(opt.log){const cand=[];for(let e=-2;e<7;e++)[1,2,5].forEach(k=>cand.push(k*10**e));ticks=cand.filter(v=>v>=lo*0.999&&v<=hi*1.001);lo=Math.min(lo,ticks[0]);hi=Math.max(hi,ticks[ticks.length-1]);}
  else{const span=hi-lo,step=[1,2,5,10,20,25,50].find(s=>span/s<=6)||100;lo=Math.floor(lo/step)*step;for(let v=lo;v<=hi+1e-9;v+=step)ticks.push(v);}
  const X=t=>m.l+(t-x0)/(x1-x0)*(W-m.l-m.r),Y=v=>m.t+(f(hi)-f(v))/(f(hi)-f(lo))*(H-m.t-m.b);
  let g='';
  ticks.forEach(v=>{g+=`<line x1="${m.l}" x2="${W-m.r}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--grid)"/><text x="${m.l-8}" y="${Y(v)+4}" text-anchor="end" font-size="12" fill="var(--ink2)">${opt.fmtTick(v)}</text>`});
  for(let y=new Date(x0).getUTCFullYear()+1;y<=new Date(x1).getUTCFullYear();y++){const t=Date.UTC(y,0,1);g+=`<line x1="${X(t)}" x2="${X(t)}" y1="${H-m.b}" y2="${H-m.b+5}" stroke="var(--axis)"/><text x="${X(t)}" y="${H-8}" text-anchor="middle" font-size="12" fill="var(--ink2)">${y}</text>`}
  g+=`<line x1="${m.l}" x2="${W-m.r}" y1="${H-m.b}" y2="${H-m.b}" stroke="var(--axis)"/>`;
  series.forEach((s,i)=>{const d=s.points.map((p,j)=>(j?'L':'M')+X(xs[j]).toFixed(1)+','+Y(p[1]).toFixed(1)).join('');
    if(opt.area&&i===0)g+=`<path d="${d}L${X(x1)},${Y(opt.max)}L${X(x0)},${Y(opt.max)}Z" fill="${s.color}" opacity=".10"/>`;
    g+=`<path d="${d}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
    const last=s.points[s.points.length-1];g+=`<circle cx="${X(x1)}" cy="${Y(last[1])}" r="4" fill="${s.color}" stroke="var(--surface)" stroke-width="2"/>`});
  g+=`<line id="cx-${id}" y1="${m.t}" y2="${H-m.b}" stroke="var(--axis)" style="display:none"/>`;
  host.innerHTML=`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${opt.label}">${g}</svg><div class="tip"></div>`;
  document.getElementById('lg-'+id).innerHTML=series.map(s=>`<span><i style="background:${s.color}"></i>${s.name}: ${opt.fmt(s.points[s.points.length-1][1])}</span>`).join('');
  const svg=host.querySelector('svg'),tip=host.querySelector('.tip'),cx=svg.querySelector('#cx-'+id);
  svg.addEventListener('mousemove',e=>{const r=svg.getBoundingClientRect(),px=(e.clientX-r.left)/r.width*W;
    const t=x0+(px-m.l)/(W-m.l-m.r)*(x1-x0);let j=Math.round((t-x0)/(x1-x0)*(xs.length-1));j=Math.max(0,Math.min(xs.length-1,j));
    cx.setAttribute('x1',X(xs[j]));cx.setAttribute('x2',X(xs[j]));cx.style.display='';
    tip.innerHTML=`<b>${series[0].points[j][0]}</b><br>`+series.map(s=>`<i style="background:${s.color}"></i>${s.name}: <b>${opt.fmt(s.points[j][1])}</b>`).join('<br>');
    tip.style.display='block';const left=(X(xs[j])/W)*r.width;tip.style.left=(left>r.width*0.6?left-tip.offsetWidth-12:left+12)+'px';tip.style.top='12px'});
  svg.addEventListener('mouseleave',()=>{tip.style.display='none';cx.style.display='none'});
}
const n0=v=>v>=1000?Math.round(v).toLocaleString('en-US'):v.toFixed(v<10?1:0);
lineChart('equity',DATA.equity,{log:true,label:'Growth of 100: strategy versus BTC buy and hold',fmt:n0,fmtTick:n0});
lineChart('drawdown',DATA.drawdown,{h:260,max:0,area:true,label:'Drawdown: strategy versus BTC buy and hold',fmt:v=>v.toFixed(1)+'%',fmtTick:v=>v+'%'});
</script></body></html>
"""
