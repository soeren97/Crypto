"""cryptobot: rule-based, long-only crypto trend trader with built-in self-analysis."""
import os

# NumPy's OpenBLAS reserves a work buffer per thread when it loads: on a 12-thread PC that is
# about 350 MB of committed memory, for tiny matrices (the correlation of at most a few coins).
# One thread gave bit-identical panels, backtest and calibration grid (8 Dec 2026; analyze and tax
# not compared). Peak RAM is unchanged; committed memory drops. Only takes effect if numpy is
# not imported yet; set OPENBLAS_NUM_THREADS yourself to override.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
