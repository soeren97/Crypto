"""Shared evaluation harness for strategy experiments (one per worktree).

Every December 2026 result in this folder was scored with it: walk-forward on the configured
universe, full history at the fitted parameters, 2x costs, and fills one day late.

Usage from a script inside a worktree:

    import sys; sys.path.insert(0, r"<main checkout>/research/experiments")
    import harness
    h = harness.setup(r"<worktree root>")          # imports cryptobot from THAT worktree, data from main
    cfg = h.cfg()                                    # fresh config (dynamic universe, as trading)
    cfg["risk"]["my_flag"] = ...                      # variant overrides
    res = h.evaluate(cfg, label="my variant")         # walk-forward + full history + stress rows
    h.save([res_baseline, res], "results.json")

Or from the command line (baseline):  python harness.py <worktree root>

Never touches model.json, grid_cache.pkl or research/trials.jsonl.

Holdout: panels end at the freeze's `holdout_start` (research/freeze.json), so a design experiment
never sees the unseen period, even when data/ already holds later candles. `h.panel()` and
`h.evaluate()` cut automatically; a panel built another way should go through `h.cut(panel)`.
Pass `holdout=True` only to measure the frozen method on the unseen period itself.
"""
from __future__ import annotations

import copy
import importlib
import json
import sys
import time
from pathlib import Path

# Market data of the main checkout (data/ is gitignored, so a git worktree has none).
MAIN_DATA = Path(__file__).resolve().parents[2] / "data"
FREEZE = Path(__file__).resolve().parents[2] / "research" / "freeze.json"


def holdout_start():
    """Last day of design data (the freeze's holdout_start), or None if the method is not frozen."""
    if not FREEZE.exists():
        return None
    import pandas as pd
    return pd.Timestamp(json.loads(FREEZE.read_text(encoding="utf-8"))["holdout_start"])


class H:
    def __init__(self, root: Path):
        self.root = root
        sys.path.insert(0, str(root))
        for m in [m for m in sys.modules if m == "cryptobot" or m.startswith("cryptobot.")]:
            del sys.modules[m]
        import cryptobot  # noqa
        pkg = Path(cryptobot.__file__).resolve().parent
        assert pkg.parent == root.resolve(), f"imported cryptobot from {pkg}, expected inside {root}"
        self.config = importlib.import_module("cryptobot.config")
        self.data = importlib.import_module("cryptobot.data")
        self.optimize = importlib.import_module("cryptobot.optimize")
        self.universe = importlib.import_module("cryptobot.universe")
        self.backtest = importlib.import_module("cryptobot.backtest")
        self.metrics = importlib.import_module("cryptobot.metrics")
        try:  # tranches (Dec 2026); older worktrees have no such module
            self.tranches = importlib.import_module("cryptobot.tranches")
        except ImportError:
            self.tranches = None
        # read market data from the main checkout (data/ is gitignored, so worktrees have none)
        for mod in (self.config, self.data, self.optimize, self.universe):
            if hasattr(mod, "DATA_DIR"):
                mod.DATA_DIR = MAIN_DATA
        if hasattr(self.universe, "UNIVERSE_PATH"):
            self.universe.UNIVERSE_PATH = MAIN_DATA / "universe.json"
        print(f"[harness] cryptobot from {pkg}; data from {MAIN_DATA}", flush=True)
        self._panels: dict = {}

    def cfg(self) -> dict:
        return self.config.load_config(self.root / "config.json")

    @staticmethod
    def cut(panel: dict, holdout: bool = False) -> dict:
        """The panel without the unseen period (days after the freeze's holdout_start).
        Works on one panel or on tranche panels ({hour: panel})."""
        end = None if holdout else holdout_start()
        if panel and all(isinstance(k, int) for k in panel):
            return {h: H.cut(p, holdout) for h, p in panel.items()}
        if end is None or panel["close"].index[-1] <= end:
            return panel
        return {k: v.loc[:end] for k, v in panel.items()}

    def panel(self, cfg: dict, holdout: bool = False) -> dict:
        """What the configured method trades on: one panel, or {hour: panel} with tranches."""
        key = (cfg.get("universe_mode", "fixed"), json.dumps(cfg.get("tranches")), holdout)
        if key not in self._panels:
            load = getattr(self.data, "load_method_panels", None)
            raw = load(cfg, update=False) if load else self.data.load_panel(cfg, update=False)
            self._panels[key] = self.cut(raw, holdout)
        return self._panels[key]

    def run(self, panel: dict, params: dict, cfg: dict, **kw):
        """run_backtest, or the tranche portfolio when `panel` is {hour: panel}."""
        if self.tranches is not None:
            return self.tranches.run_method(panel, params, cfg, **kw)
        return self.backtest.run_backtest(panel, params, cfg, **kw)

    def evaluate(self, cfg: dict, label: str, panel: dict | None = None, stress: bool = True,
                 holdout: bool = False) -> dict:
        """Walk-forward (the honest number) plus full-history backtest at the fitted params,
        and full-history stress rows: 2x costs and orders filled a day late."""
        t0 = time.time()
        cfg = copy.deepcopy(cfg)
        panel = self.cut(panel, holdout) if panel is not None else self.panel(cfg, holdout)
        fit = self.optimize.fit(panel, cfg, verbose=False, save=False, use_cache=False)
        model = fit["model"]
        wf_eq = fit["wf"]["oos_equity"]
        params = dict(model["params"])
        out = {
            "label": label,
            "params": params,
            "walk_forward": self._summ(wf_eq),
        }
        full = self.run(panel, params, cfg, record=True)
        out["full"] = self._summ(full.equity, full)
        if stress:
            c2 = self.run(panel, params, cfg, record=False, cost_mult=2.0)
            d1 = self.run(panel, params, cfg, record=False, exec_delay=1)
            out["full_2x_costs"] = self._summ(c2.equity, c2)
            out["full_delay_1d"] = self._summ(d1.equity, d1)
        out["seconds"] = round(time.time() - t0, 1)
        self._print(out)
        return out

    def _summ(self, eq, res=None) -> dict:
        m = self.metrics.compute_metrics(eq)
        yr = self.metrics.yearly_returns(eq)
        d = {k: round(float(m[k]), 4) for k in ("cagr", "volatility", "sharpe", "max_drawdown", "longest_underwater_days")}
        d["start"], d["end"] = str(eq.index[0].date()), str(eq.index[-1].date())
        d["years"] = {int(k): round(float(v), 4) for k, v in yr.items()}
        if res is not None:
            years = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
            d["orders"] = int(res.n_orders)
            d["turnover_per_year"] = round(res.traded_value / float(eq.mean()) / years, 2)
            d["fees"] = round(float(res.fees), 2)
            if res.weights is not None:
                d["avg_invested"] = round(float(res.weights.sum(axis=1).mean()), 4)
        return d

    @staticmethod
    def _print(o: dict) -> None:
        w, f = o["walk_forward"], o["full"]
        line = (f"[{o['label']}] WF cagr {w['cagr']:.1%} sharpe {w['sharpe']:.2f} dd {w['max_drawdown']:.1%} | "
                f"full cagr {f['cagr']:.1%} sharpe {f['sharpe']:.2f} dd {f['max_drawdown']:.1%} orders {f.get('orders')}")
        if "full_2x_costs" in o:
            line += f" | 2x cost {o['full_2x_costs']['cagr']:.1%} | delay {o['full_delay_1d']['cagr']:.1%}"
        print(line + f"  ({o['seconds']}s)", flush=True)
        print("    WF years: " + ", ".join(f"{y}:{v:+.1%}" for y, v in w["years"].items()), flush=True)

    @staticmethod
    def save(results: list, path: str | Path) -> None:
        Path(path).write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")


def setup(root: str | Path) -> H:
    return H(Path(root))


if __name__ == "__main__":
    h = setup(sys.argv[1] if len(sys.argv) > 1 else r"C:\Code\Misc\Crypto")
    r = h.evaluate(h.cfg(), "baseline")
    if len(sys.argv) > 2:
        h.save([r], sys.argv[2])
