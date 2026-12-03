"""Diagnostic: where, and how much, does the momentum ranking predict next week's return?

Measures only; changes nothing in the method. Uses cached price data (no downloads), the
parameters in model.json and the dynamic universe. Rank correlations (IC) are taken on
non-overlapping samples, on universe members only, like analysis.signal_power. Writes
ranking-diagnostic.json next to this file and prints a summary.

Run from the repository root:  python research/experiments/ranking_diagnostic.py
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from cryptobot.config import load_config  # noqa: E402
from cryptobot.data import load_panel  # noqa: E402
from cryptobot.strategy import _windows, compute_signals  # noqa: E402

WF = pd.Timestamp("2020-03-04")  # start of the walk-forward (honest) period

cfg = load_config()
panel = load_panel(cfg, update=False)
params = json.loads((ROOT / "model.json").read_text(encoding="utf-8"))["params"]
risk = cfg["risk"]
sig = compute_signals(panel, params, risk, cfg["regime_coin"])
close, score, elig, vol, regime = panel["close"], sig["score"], sig["eligible"], sig["vol"], sig["regime"]
member = panel["member"].reindex_like(close).fillna(False).astype(bool)
warm = int(cfg["warmup_days"])
k, buf = int(params["top_k"]), int(risk["keep_buffer"])


def ic_series(s: pd.DataFrame, mask: pd.DataFrame, h: int = 7) -> pd.Series:
    """Per-sample rank correlation of s with the next h days' return, coins in mask only."""
    fwd = close.shift(-h) / close - 1.0
    idx = close.index[list(range(warm, len(close) - h, h))]
    S, F, M = s.loc[idx], fwd.loc[idx], mask.loc[idx]
    v = S.notna() & F.notna() & M
    ok = v.sum(axis=1) >= 4
    return S.where(v).rank(axis=1).corrwith(F.where(v).rank(axis=1), axis=1)[ok].dropna()


def summary(c: pd.Series) -> dict:
    t = c.mean() / c.std() * math.sqrt(len(c)) if len(c) > 2 and c.std() > 0 else float("nan")
    return {"ic": round(float(c.mean()), 4), "t": round(float(t), 2), "n": int(len(c))}


def wf(c: pd.Series) -> pd.Series:
    return c[c.index >= WF]


out: dict = {"params": params, "data_through": str(close.index[-1].date()), "walk_forward_start": str(WF.date())}

# A. How often does the ranking decide anything (walk-forward period, current parameters)?
n_elig = (elig & member).loc[WF:].sum(axis=1)
out["days_by_eligible_count"] = {
    "no_coin_eligible": round(float((n_elig == 0).mean()), 3),
    f"1_to_{k}_eligible_all_held": round(float(((n_elig > 0) & (n_elig <= k)).mean()), 3),
    f"more_than_{k}_ranking_chooses": round(float((n_elig > k).mean()), 3),
    f"more_than_{k + buf}_ranking_can_force_a_sale": round(float((n_elig > k + buf).mean()), 3),
}

# B. The current score, h = 7.
base = ic_series(score, member)
reg = regime.reindex(base.index)
on, off = base[reg == 1], base[reg < 1]
crowded = (elig & member).sum(axis=1) > k
among = ic_series(score, member & elig)
among = among[crowded.reindex(among.index).fillna(False).values]
out["score"] = {
    "full_history": summary(base),
    "walk_forward": summary(wf(base)),
    "walk_forward_without_2025": summary(wf(base)[wf(base).index.year != 2025]),
    "by_year": {str(y): summary(c) for y, c in base.groupby(base.index.year)},
    "btc_filter_fully_on": {"full_history": summary(on), "walk_forward": summary(wf(on)),
                            "walk_forward_without_2025": summary(wf(on)[wf(on).index.year != 2025]),
                            "walk_forward_by_year": {str(y): summary(c) for y, c in wf(on).groupby(wf(on).index.year)}},
    "btc_filter_partly_or_off": {"full_history": summary(off), "walk_forward": summary(wf(off))},
    f"more_than_{k}_eligible_ranked_among_eligible": {"full_history": summary(among), "walk_forward": summary(wf(among))},
}

# C. Horizon (full history).
out["score_by_horizon"] = {str(h): summary(ic_series(score, member, h)) for h in (1, 3, 7, 14, 28)}

# D. Each momentum window on its own.
out["momentum_window_alone"] = {}
for w in _windows(params["mom_window"]):
    c = ic_series((close / close.shift(w) - 1.0) / (vol * math.sqrt(w / 365)), member)
    out["momentum_window_alone"][str(w)] = {"full_history": summary(c), "walk_forward": summary(wf(c))}

# E. Other signals looked at (diagnostic only; listed so later experiments can disclose them).
others = {"past_7d_return": close / close.shift(7) - 1.0, "past_1d_return": close / close.shift(1) - 1.0,
          "volatility": vol}
out["other_signals"] = {name: {"full_history": summary(ic_series(s, member)), "walk_forward": summary(wf(ic_series(s, member)))}
                        for name, s in others.items()}

# F. Volatility: rank (median) effect vs mean-return effect, h = 7.
fwd = close.shift(-7) / close - 1.0
mean_d, med_d, mean_on = [], [], []
for d in close.index[list(range(warm, len(close) - 7, 7))]:
    m = member.loc[d] & vol.loc[d].notna() & fwd.loc[d].notna()
    if m.sum() < 4:
        continue
    v, f = vol.loc[d][m], fwd.loc[d][m]
    top = v >= v.median()
    mean_d.append(f[top].mean() - f[~top].mean())
    med_d.append(f[top].median() - f[~top].median())
    if regime.loc[d] == 1:
        mean_on.append(mean_d[-1])


def diff(x: list) -> dict:
    a = np.array(x)
    return {"weekly": round(float(a.mean()), 5), "t": round(float(a.mean() / a.std() * math.sqrt(len(a))), 2), "n": len(a)}


out["volatility_high_minus_low_half"] = {"mean": diff(mean_d), "median": diff(med_d), "mean_btc_filter_fully_on": diff(mean_on)}
out["score_vs_volatility_rank_correlation"] = round(float(
    score.where(member).rank(axis=1).corrwith(vol.where(member).rank(axis=1), axis=1).mean()), 3)

(HERE / "ranking-diagnostic.json").write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
print(json.dumps(out, indent=2))
