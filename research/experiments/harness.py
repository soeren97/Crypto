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

    def panel(self, cfg: dict) -> dict:
        key = cfg.get("universe_mode", "fixed")
        if key not in self._panels:
            self._panels[key] = self.data.load_panel(cfg, update=False)
        return self._panels[key]

    def evaluate(self, cfg: dict, label: str, panel: dict | None = None, stress: bool = True) -> dict:
        """Walk-forward (the honest number) plus full-history backtest at the fitted params,
        and full-history stress rows: 2x costs and orders filled a day late."""
        t0 = time.time()
        cfg = copy.deepcopy(cfg)
        panel = panel if panel is not None else self.panel(cfg)
        fit = self.optimize.fit(panel, cfg, verbose=False, save=False, use_cache=False)
        model = fit["model"]
        wf_eq = fit["wf"]["oos_equity"]
        params = dict(model["params"])
        out = {
            "label": label,
            "params": params,
            "walk_forward": self._summ(wf_eq),
        }
        full = self.backtest.run_backtest(panel, params, cfg, record=True)
        out["full"] = self._summ(full.equity, full)
        if stress:
            c2 = self.backtest.run_backtest(panel, params, cfg, record=False, cost_mult=2.0)
            d1 = self.backtest.run_backtest(panel, params, cfg, record=False, exec_delay=1)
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
