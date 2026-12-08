"""Memory of the current process on Windows, from the Win32 API (no extra package needed).

peak  = peak working set: the most physical RAM the process has held.
now   = current working set.
committed = private bytes: memory the process has committed, which counts against RAM plus page file
            (Task Manager's "commit size").
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

MB = 2**20


class _Counters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t)]


def memory() -> dict[str, float]:
    """{"peak", "now", "committed"} in MB."""
    c = _Counters()
    c.cb = ctypes.sizeof(c)
    psapi, kernel = ctypes.WinDLL("psapi"), ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    if not psapi.GetProcessMemoryInfo(wintypes.HANDLE(kernel.GetCurrentProcess()), ctypes.byref(c), c.cb):
        raise ctypes.WinError()
    return {"peak": c.PeakWorkingSetSize / MB, "now": c.WorkingSetSize / MB, "committed": c.PrivateUsage / MB}
