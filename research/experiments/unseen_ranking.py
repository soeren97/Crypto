"""Measurement: does the coin ranking predict on coins it was never designed on?

Unchanged method (model.json parameters, cryptobot/strategy.py). No orders are simulated. Rank
correlation (IC) of the score with next week's return on non-overlapping weekly samples, the same
dates and the same t-statistic as analysis.signal_power / ranking_diagnostic.py, on:
  - the dynamic universe's members (must reproduce the known figures),
  - every coin with a USDT daily file that is NOT a universe candidate ("unseen").
See unseen-ranking.md for the declaration and the reading.

Market data is read from the main checkout (via harness.py); this script writes only next to itself.

    python research/experiments/unseen_ranking.py --coins-only   # writes unseen-ranking-coins.json
    python research/experiments/unseen_ranking.py                # writes unseen-ranking.json
"""
from __future__ import annotations

import argparse
import importlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MAIN_EXPERIMENTS = Path(r"C:\Code\Misc\Crypto\research\experiments")  # harness there reads the main checkout's data/
sys.path.insert(0, str(MAIN_EXPERIMENTS if (MAIN_EXPERIMENTS / "harness.py").exists() else HERE))
import harness  # noqa: E402

COINS_PATH = HERE / "unseen-ranking-coins.json"
OUT_PATH = HERE / "unseen-ranking.json"
WF = pd.Timestamp("2020-03-04")          # start of the walk-forward period
TOKENIZED_SINCE = pd.Timestamp("2026-06-01")  # Binance tokenized shares/ETFs (ticker + "B") start mid-2026
LEVERAGED = {"BULL", "BEAR"}              # Binance 3x BTC tokens; exclusion_reason needs a prefix before the suffix
ABSURD = 3.0                              # a next-week return above +300% counts as absurd
H = 7                                     # horizon and sampling step (days)


# ----------------------------------------------------------------------------- coin list
def build_coins(h, cfg: dict) -> dict:
    data_dir = harness.MAIN_DATA
    uni = json.loads((data_dir / "universe.json").read_text(encoding="utf-8"))
    quote = cfg["data_quote"]
    suffix = f"{quote}_1d.csv"
    bases = sorted(f.name[: -len(suffix)] for f in data_dir.glob(f"*{suffix}"))
    known = set(bases) | set(uni.get("excluded", {}))
    cands = set(uni["candidates"])
    excluded, unseen, first, days = {}, [], {}, {}
    for b in bases:
        df = h.data.load_symbol(f"{b}{quote}", cfg["start_date"], update=False)
        reason = h.universe.exclusion_reason(b, known, df)
        if reason:
            excluded[b] = reason
            continue
        for name, part in h.universe.split_at_gaps(df, b).items():
            if name not in cands:
                unseen.append(name)
                first[name], days[name] = part.index[0], len(part)
    not_primary = {}
    for c in unseen:
        if c in LEVERAGED:
            not_primary[c] = "leveraged BTC token"
        elif c.endswith("B") and "~" not in c and first[c] >= TOKENIZED_SINCE:
            not_primary[c] = "tokenized share or ETF"
    return {
        "quote": quote,
        "rule": "USDT daily file in data/, passes universe.exclusion_reason, split by universe.split_at_gaps, "
                "name not in data/universe.json candidates",
        "files_scanned": len(bases),
        "universe_json_built": uni.get("built"),
        "candidates": sorted(unseen),
        "excluded": dict(sorted(excluded.items())),
        "excluded_from_primary": dict(sorted(not_primary.items())),
        "days_of_history": {c: days[c] for c in sorted(unseen)},
        "first_day": {c: str(first[c].date()) for c in sorted(unseen)},
        "summary": {"unseen": len(unseen), "unseen_400_days": sum(d >= 400 for d in days.values()),
                    "excluded_from_primary": len(not_primary), "primary": len(unseen) - len(not_primary)},
    }


# ----------------------------------------------------------------------------- statistics
def summary(c: pd.Series) -> dict:
    c = c.dropna()
    t = c.mean() / c.std() * math.sqrt(len(c)) if len(c) > 2 and c.std() > 0 else float("nan")
    return {"mean": round(float(c.mean()), 4) if len(c) else None, "t": round(float(t), 2), "n": int(len(c))}


def splits(c: pd.Series, regime: pd.Series, by_year: bool = True) -> dict:
    reg = regime.reindex(c.index)
    on, off = c[reg == 1], c[reg < 1]
    wf = lambda s: s[s.index >= WF]  # noqa: E731
    out = {
        "all_weeks": {"full_history": summary(c), "walk_forward": summary(wf(c))},
        "btc_filter_fully_on": {"full_history": summary(on), "walk_forward": summary(wf(on))},
        "btc_filter_partly_or_off": {"full_history": summary(off), "walk_forward": summary(wf(off))},
    }
    if by_year:
        out["by_year_all_weeks"] = {str(y): summary(s) for y, s in c.groupby(c.index.year)}
        out["by_year_filter_fully_on"] = {str(y): summary(s) for y, s in on.groupby(on.index.year)}
    return out


def ic_series(S, F, M) -> pd.Series:
    """Per sample date: Spearman correlation of score with next-week return over coins in M."""
    v = S.notna() & F.notna() & M
    ok = v.sum(axis=1) >= 4
    return S.where(v).rank(axis=1).corrwith(F.where(v).rank(axis=1), axis=1)[ok].dropna()


def fifth_spread(S, F, M) -> tuple[pd.Series, pd.Series]:
    """Per sample date: top fifth by score minus bottom fifth, mean and median next-week return."""
    v = S.notna() & F.notna() & M
    mean_d, med_d = {}, {}
    for d in S.index:
        m = v.loc[d]
        n = int(m.sum())
        if n < 5:
            continue
        q = n // 5
        s, f = S.loc[d][m], F.loc[d][m]
        order = s.sort_values(kind="stable").index
        lo, hi = f[order[:q]], f[order[-q:]]
        mean_d[d], med_d[d] = hi.mean() - lo.mean(), hi.median() - lo.median()
    return pd.Series(mean_d, dtype=float), pd.Series(med_d, dtype=float)


def group_spread(S, F, M, E, min_side: int = 3) -> tuple[pd.Series, pd.Series]:
    """Per sample date: eligible minus not eligible (coins in M with a score), mean and median."""
    v = S.notna() & F.notna() & M
    mean_d, med_d = {}, {}
    for d in S.index:
        m = v.loc[d]
        e = m & E.loc[d]
        ne = m & ~E.loc[d]
        if e.sum() < min_side or ne.sum() < min_side:
            continue
        f = F.loc[d]
        mean_d[d], med_d[d] = f[e].mean() - f[ne].mean(), f[e].median() - f[ne].median()
    return pd.Series(mean_d, dtype=float), pd.Series(med_d, dtype=float)


def pooled(S, F, M, E) -> dict:
    """As analysis.signal_power: all eligible coin-weeks against all others (mostly market timing)."""
    v = S.notna() & F.notna() & M
    fin, fout = F.where(v & E).stack(), F.where(v & ~E).stack()
    r = lambda x: round(float(x), 4) if np.isfinite(x) else None  # noqa: E731
    return {"fwd_return_when_eligible": r(fin.mean()), "fwd_return_when_not": r(fout.mean()),
            "median_when_eligible": r(fin.median()), "median_when_not": r(fout.median()),
            "hit_rate_when_eligible": r((fin > 0).mean()), "hit_rate_when_not": r((fout > 0).mean()),
            "coin_weeks_eligible": int(len(fin)), "coin_weeks_not": int(len(fout))}


def outliers(S, F, M) -> dict:
    v = S.notna() & F.notna() & M
    f = F.where(v).stack()
    big = f[f > ABSURD].sort_values(ascending=False)
    return {"coin_weeks": int(len(f)), "above_+300%": int((f > ABSURD).sum()), "above_+100%": int((f > 1.0).sum()),
            "below_-90%": int((f < -0.9).sum()),
            "largest": [{"date": str(d.date()), "coin": c, "next_week_return": round(float(x), 2)}
                        for (d, c), x in big.head(15).items()]}


def analyse(S, F, M, regime, E=None, A=None, spreads: bool = True) -> dict:
    """All figures for one coin set. E = eligible, A = passes history + volume gates."""
    keep = F <= ABSURD
    v = S.notna() & F.notna() & M
    out = {
        "coins_per_week_median": float(v.sum(axis=1)[v.sum(axis=1) > 0].median()) if v.values.any() else 0.0,
        "distinct_coins_scored": int(v.any(axis=0).sum()),
        "ic": splits(ic_series(S, F, M), regime),
        "ic_without_absurd_weeks": splits(ic_series(S, F, M & keep), regime, by_year=False),
        "outliers": outliers(S, F, M),
    }
    if spreads:
        mean_d, med_d = fifth_spread(S, F, M)
        tmean, _ = fifth_spread(S, F, M & keep)
        out["top_minus_bottom_fifth"] = {"mean": splits(mean_d, regime, by_year=False),
                                         "median": splits(med_d, regime, by_year=False),
                                         "mean_without_absurd": splits(tmean, regime, by_year=False)}
    if E is not None:
        mean_d, med_d = group_spread(S, F, M, E)
        tmean, _ = group_spread(S, F, M & keep, E)
        out["eligible_minus_not"] = {"mean": splits(mean_d, regime, by_year=False),
                                     "median": splits(med_d, regime, by_year=False),
                                     "mean_without_absurd": splits(tmean, regime, by_year=False),
                                     "pooled_like_audit": pooled(S, F, M, E),
                                     "pooled_like_audit_without_absurd": pooled(S, F, M & keep, E)}
        if A is not None:
            mean_d, med_d = group_spread(S, F, M & A, E)
            tmean, _ = group_spread(S, F, M & A & keep, E)
            out["eligible_minus_not_among_history_and_volume_ok"] = {
                "mean": splits(mean_d, regime, by_year=False), "median": splits(med_d, regime, by_year=False),
                "mean_without_absurd": splits(tmean, regime, by_year=False)}
    return out


# ----------------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--coins-only", action="store_true", help="only write the unseen coin list")
    args = ap.parse_args()

    h = harness.setup(ROOT)
    strategy = importlib.import_module("cryptobot.strategy")
    cfg = h.cfg()
    assert cfg.get("universe_mode") == "dynamic"

    if args.coins_only or not COINS_PATH.exists():
        coins = build_coins(h, cfg)
        COINS_PATH.write_text(json.dumps(coins, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(coins["summary"]), flush=True)
        if args.coins_only:
            return
    coins = json.loads(COINS_PATH.read_text(encoding="utf-8"))

    params = json.loads((ROOT / "model.json").read_text(encoding="utf-8"))["params"]
    risk, rc = cfg["risk"], cfg["regime_coin"]
    warm = int(cfg["warmup_days"])

    # Real universe (as the audit and ranking_diagnostic.py)
    up = h.data.load_panel(cfg, update=False)
    us = strategy.compute_signals(up, params, risk, rc)
    close = up["close"]
    idx = close.index[list(range(warm, len(close) - H, H))]
    member = up["member"].reindex_like(close).fillna(False).astype(bool)
    fwd_u = (close.shift(-H) / close - 1.0).loc[idx]
    regime = us["regime"]

    # Unseen coins: same loader, pointed at our own coin list (BTC is added for the BTC filter only)
    h.universe.UNIVERSE_PATH = COINS_PATH
    pn = h.data.load_panel(cfg, update=False)
    h.universe.UNIVERSE_PATH = harness.MAIN_DATA / "universe.json"
    pn.pop("member")  # top 12 of unseen + BTC: not wanted; eligibility must not depend on it
    same_dates = pn["close"].index.equals(close.index)
    assert same_dates, "unseen panel dates differ from the universe panel"
    ns = strategy.compute_signals(pn, params, risk, rc)
    assert (ns["regime"].reindex(idx).fillna(-1) == regime.reindex(idx).fillna(-1)).all()
    cl = pn["close"]
    fwd_n = (cl.shift(-H) / cl - 1.0).loc[idx]
    allc = [c for c in coins["candidates"] if c in cl.columns]
    prim = [c for c in allc if c not in coins["excluded_from_primary"]]
    missing = sorted(set(coins["candidates"]) - set(cl.columns))
    has_hist = cl.notna().cumsum() >= int(risk["min_history_days"])
    gates = has_hist & (ns["adv"] >= float(risk["min_quote_volume"]))

    def colmask(cols):
        return pd.DataFrame(np.broadcast_to(cl.columns.isin(cols), cl.shape), index=cl.index, columns=cl.columns)

    def top12(cols):
        qv = pn["quote_volume"][cols]
        m = h.universe.membership(qv, int(cfg["universe_size"]), int(cfg["universe_volume_days"]))
        return m.reindex(columns=cl.columns, fill_value=False).fillna(False).astype(bool)

    Sn, En, An = ns["score"].loc[idx], ns["eligible"].loc[idx], gates.loc[idx]
    Mp, Ma = colmask(prim).loc[idx], colmask(allc).loc[idx]
    T12p, T12a = top12(prim).loc[idx], top12(allc).loc[idx]

    Su, Eu, Mu = us["score"].loc[idx], us["eligible"].loc[idx], member.loc[idx]
    gates_u = ((close.notna().cumsum() >= int(risk["min_history_days"])) & (us["adv"] >= float(risk["min_quote_volume"]))).loc[idx]
    k = int(params["top_k"])
    crowded = (Eu & Mu).sum(axis=1) > k

    out: dict = {
        "params": params,
        "data_through": str(close.index[-1].date()),
        "walk_forward_start": str(WF.date()),
        "sample_dates": {"first": str(idx[0].date()), "last": str(idx[-1].date()), "n": len(idx),
                         "same_dates_as_universe_panel": bool(same_dates)},
        "coin_list": coins["summary"],
        "unseen_without_data_file": missing,
        "weeks_btc_filter_fully_on": int((regime.reindex(idx) == 1).sum()),
        "sets": {},
    }
    S = out["sets"]
    print("universe members ...", flush=True)
    S["universe_members"] = analyse(Su, fwd_u, Mu, regime, E=Eu, A=gates_u)
    S["universe_members_eligible"] = analyse(Su, fwd_u, Mu & Eu, regime)
    S["universe_members_eligible_more_than_top_k"] = {
        "ic": splits(ic_series(Su, fwd_u, Mu & Eu)[lambda c: crowded.reindex(c.index).values], regime, by_year=False)}
    print("unseen ...", flush=True)
    S["unseen_all"] = analyse(Sn, fwd_n, Mp, regime, E=En, A=An)
    S["unseen_all_incl_tokenized"] = analyse(Sn, fwd_n, Ma, regime, E=En, A=An)
    S["unseen_eligible"] = analyse(Sn, fwd_n, Mp & En, regime)
    S["unseen_top12"] = analyse(Sn, fwd_n, Mp & T12p, regime, E=En, A=An)
    S["unseen_top12_incl_tokenized"] = analyse(Sn, fwd_n, Ma & T12a, regime, spreads=False)
    S["unseen_top12_eligible"] = analyse(Sn, fwd_n, Mp & T12p & En, regime)

    # ------------------------------------------------------------------ post hoc (see addendum in the .md)
    print("post hoc ...", flush=True)
    Vu, Vn = us["vol"].loc[idx], ns["vol"].loc[idx]
    cands = list(close.columns)
    assert not set(cands) & set(prim)
    both = lambda a, b: pd.concat([a[cands], b[prim]], axis=1)  # noqa: E731
    Sx, Fx = both(Su, Sn), both(fwd_u, fwd_n)
    Vx = both(us["vol"].loc[idx], ns["vol"].loc[idx])
    qv_all = both(up["quote_volume"], pn["quote_volume"])
    top12_all = h.universe.membership(qv_all, int(cfg["universe_size"]), int(cfg["universe_volume_days"]))
    member_x = pd.concat([member, pd.DataFrame(False, index=close.index, columns=prim)], axis=1)
    member_matches = bool((top12_all == member_x).all().all())
    med = qv_all.rolling(int(cfg["universe_volume_days"]), min_periods=int(cfg["universe_volume_days"])).median()
    vrank = med.rank(axis=1, ascending=False, method="first")
    band = ((vrank > 12) & (vrank <= 24) & med.notna()).loc[idx]
    Mx_mem = member_x.loc[idx]
    is_cand = pd.DataFrame(np.broadcast_to(Sx.columns.isin(cands), Sx.shape), index=idx, columns=Sx.columns)
    true_x = pd.DataFrame(True, index=idx, columns=Sx.columns)
    artefacts = {"COCOS", "DREP", "BNX", "QUICK", "SUN"}
    Mp_clean = Mp & ~pd.DataFrame(np.broadcast_to(cl.columns.isin(artefacts), Mp.shape), index=idx, columns=cl.columns)

    def partial_ic(S, F, V, M) -> pd.Series:
        """Per week: Spearman correlation of S with F holding V fixed (partial rank correlation)."""
        v = S.notna() & F.notna() & V.notna() & M
        ok = v.sum(axis=1) >= 5
        rs, rf, rv = (X.where(v).rank(axis=1) for X in (S, F, V))
        sf, sv, vf = rs.corrwith(rf, axis=1), rs.corrwith(rv, axis=1), rv.corrwith(rf, axis=1)
        p = (sf - sv * vf) / np.sqrt((1 - sv ** 2) * (1 - vf ** 2))
        return p[ok].replace([np.inf, -np.inf], np.nan).dropna()

    ph: dict = {"combined_top12_equals_universe_membership": member_matches}
    ph["A_all_candidates_incl_members_anchor"] = {"ic": splits(ic_series(Sx, Fx, is_cand), regime, by_year=False)}
    ph["A_outside_universe_all_coins"] = analyse(Sx, Fx, ~Mx_mem, regime)
    ph["A_outside_universe_candidates_only"] = analyse(Sx, Fx, ~Mx_mem & is_cand, regime)
    ph["A_everything_incl_members"] = {"ic": splits(ic_series(Sx, Fx, true_x), regime, by_year=False)}
    ph["B_volatility_own_ic"] = {
        "unseen_all": splits(ic_series(Vn, fwd_n, Mp), regime, by_year=False),
        "universe_members": splits(ic_series(us["vol"].loc[idx], fwd_u, Mu), regime, by_year=False),
        "outside_universe_all_coins": splits(ic_series(Vx, Fx, ~Mx_mem), regime, by_year=False)}
    ph["B_score_ic_volatility_held_fixed"] = {
        "unseen_all": splits(partial_ic(Sn, fwd_n, ns["vol"].loc[idx], Mp), regime),
        "unseen_top12": splits(partial_ic(Sn, fwd_n, ns["vol"].loc[idx], Mp & T12p), regime, by_year=False),
        "universe_members": splits(partial_ic(Su, fwd_u, us["vol"].loc[idx], Mu), regime, by_year=False),
        "outside_universe_all_coins": splits(partial_ic(Sx, Fx, Vx, ~Mx_mem), regime, by_year=False)}
    # eligibility of candidates without the membership condition (the band is outside the universe)
    us_nm = strategy.compute_signals({key: v for key, v in up.items() if key != "member"}, params, risk, rc)
    assert us_nm["score"].equals(us["score"])
    ph["C_volume_rank_13_to_24"] = analyse(Sx, Fx, band, regime, E=both(us_nm["eligible"].loc[idx], En),
                                           A=both(gates_u, An))
    # D: the five coins with a token swap removed entirely. The spreads (means) here were added after
    # seeing that the untrimmed means were driven by the swaps (see the .md).
    ph["D_unseen_all_without_redenominated_coins"] = {"coins_removed": sorted(artefacts),
                                                      **analyse(Sn, fwd_n, Mp_clean, regime, E=En, A=An)}
    ph["D_unseen_top12_without_redenominated_coins"] = analyse(Sn, fwd_n, Mp_clean & T12p, regime, E=En, A=An)
    out["post_hoc"] = ph

    # descriptive: how the score lines up with volatility in each set (rank correlation, mean over days)
    out["score_vs_volatility_rank_correlation"] = {
        "universe_members": round(float(Su.where(Mu).rank(axis=1).corrwith(Vu.where(Mu).rank(axis=1), axis=1).mean()), 3),
        "unseen_all": round(float(Sn.where(Mp).rank(axis=1).corrwith(Vn.where(Mp).rank(axis=1), axis=1).mean()), 3),
    }

    OUT_PATH.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    # short console summary
    for name, s in S.items():
        ic = s["ic"]
        f = lambda d: f"{d['mean']:+.3f} (t {d['t']:.2f}, n {d['n']})" if d["mean"] is not None else "n/a"  # noqa: E731
        print(f"{name:<44} all full {f(ic['all_weeks']['full_history'])} | wf {f(ic['all_weeks']['walk_forward'])}"
              f" | on wf {f(ic['btc_filter_fully_on']['walk_forward'])} | off wf {f(ic['btc_filter_partly_or_off']['walk_forward'])}")
    print("post hoc:", "combined top 12 == membership:", member_matches)
    for name, s in ph.items():
        if isinstance(s, dict) and "ic" in s:
            ic = s["ic"]
            print(f"  {name:<44} all full {f(ic['all_weeks']['full_history'])} | wf {f(ic['all_weeks']['walk_forward'])}"
                  f" | on wf {f(ic['btc_filter_fully_on']['walk_forward'])}")
    for grp in ("B_volatility_own_ic", "B_score_ic_volatility_held_fixed"):
        for name, ic in ph[grp].items():
            print(f"  {grp}/{name:<28} all wf {f(ic['all_weeks']['walk_forward'])} | on wf {f(ic['btc_filter_fully_on']['walk_forward'])}"
                  f" | off wf {f(ic['btc_filter_partly_or_off']['walk_forward'])}")
    print(f"wrote {OUT_PATH}")


if __name__ == "__main__":
    main()
