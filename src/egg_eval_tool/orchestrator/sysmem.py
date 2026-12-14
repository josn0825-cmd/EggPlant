"""System and per-process memory readings without hard dependencies.

Uses psutil when it is installed; otherwise /proc on Linux and the Win32 API (ctypes) on
Windows. Every function returns ``None`` when a reading is not available, and callers treat
``None`` as "unknown" (no memory-based throttling).
"""
from __future__ import annotations

import os
import sys

try:  # optional
    import psutil  # type: ignore
except Exception:  # noqa: BLE001
    psutil = None

GB = 1024 ** 3


def system() -> tuple[float, float] | None:
    """(total_gb, available_gb)."""
    if psutil is not None:
        vm = psutil.virtual_memory()
        return vm.total / GB, vm.available / GB
    if sys.platform.startswith("linux"):
        try:
            info = {}
            with open("/proc/meminfo", encoding="ascii") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    info[k] = int(v.split()[0]) * 1024
            return info["MemTotal"] / GB, info.get("MemAvailable", info.get("MemFree", 0)) / GB
        except (OSError, KeyError, ValueError):
            return None
    if os.name == "nt":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]

            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
            return st.ullTotalPhys / GB, st.ullAvailPhys / GB
        except Exception:  # noqa: BLE001
            return None
    return None


def rss(pid: int) -> float | None:
    """Resident memory of one process in GB."""
    if psutil is not None:
        try:
            return psutil.Process(pid).memory_info().rss / GB
        except Exception:  # noqa: BLE001
            return None
    if sys.platform.startswith("linux"):
        try:
            with open(f"/proc/{pid}/status", encoding="ascii") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        return int(line.split()[1]) * 1024 / GB
        except (OSError, ValueError):
            return None
        return None
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

            h = ctypes.windll.kernel32.OpenProcess(0x1000 | 0x0010, False, pid)  # QUERY_LIMITED | VM_READ
            if not h:
                return None
            try:
                c = PMC()
                c.cb = ctypes.sizeof(PMC)
                if ctypes.windll.psapi.GetProcessMemoryInfo(h, ctypes.byref(c), c.cb):
                    return c.WorkingSetSize / GB
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
        except Exception:  # noqa: BLE001
            return None
    return None


def lower_priority() -> None:
    """Run the current process below normal priority so the PC stays responsive."""
    try:
        if os.name == "nt":
            import ctypes

            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)
        else:
            os.nice(5)
    except Exception:  # noqa: BLE001
        pass
