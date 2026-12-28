"""Read-only hardware telemetry and admission policy for local background work."""
import ctypes
from ctypes import wintypes as wt
from contextlib import contextmanager
import time

import psutil
import pynvml as nv

MIB = 1024 ** 2


@contextmanager
def monitor():
    nv.nvmlInit()
    try:
        device = nv.nvmlDeviceGetHandleByIndex(0)
        psutil.cpu_percent(None)  # prime the per-thread delta
        def sample():
            ram = psutil.virtual_memory()
            memory = nv.nvmlDeviceGetMemoryInfo(device, version=nv.nvmlMemory_v2)
            return dict(at=time.time(), cpu_pct=psutil.cpu_percent(None),
                        logical_cpu=psutil.cpu_count() or 1, ram_pct=ram.percent,
                        ram_available_mib=ram.available//MIB,
                        gpu=nv.nvmlDeviceGetName(device),
                        gpu_pct=nv.nvmlDeviceGetUtilizationRates(device).gpu,
                        vram_used_mib=memory.used//MIB, vram_free_mib=memory.free//MIB,
                        vram_reserved_mib=memory.reserved//MIB,
                        temp_c=nv.nvmlDeviceGetTemperature(device, nv.NVML_TEMPERATURE_GPU),
                        watts=round(nv.nvmlDeviceGetPowerUsage(device)/1000, 2))
        yield sample
    finally:
        nv.nvmlShutdown()


def process_usage(active):
    rss = 0
    for process, _ in active.values():
        try:
            rss += psutil.Process(process.pid).memory_info().rss
        except psutil.NoSuchProcess:
            continue
    return rss // MIB


def pressure(s, cfg, running=False):
    # Do not treat our own CUDA utilization as another foreground workload.
    if s["temp_c"] >= cfg["max_temp"] - (0 if running else 5):
        return "temperature"
    if cfg["max_watts"] and s["watts"] >= cfg["max_watts"] * (1 if running else .9):
        return "power"
    if s["ram_available_mib"] < (2048 if running else 4096):
        return "ram"
    if s["vram_free_mib"] < (1024 if running else 2048):
        return "vram"
    if running and s["cpu_pct"] >= 95:
        return "cpu"
    if not running and s["cpu_pct"] >= 40:
        return "cpu"
    if not running and s["gpu_pct"] >= 20:
        return "gpu"
    return ""


def capacity(s, limit):
    # Keep two logical CPUs and at least 2 GiB free. GPU feeder gets a slot too.
    idle = int(s["logical_cpu"] * (100-s["cpu_pct"])/100)
    return max(1, min(limit, idle-3, (s["ram_available_mib"]-2048)//1024 - 1))


def contain_worker():
    """Run only in the isolated supervisor. Children automatically inherit the job."""
    class Basic(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                    ("flags", wt.DWORD), ("min_ws", ctypes.c_size_t),
                    ("max_ws", ctypes.c_size_t), ("count", wt.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wt.DWORD),
                    ("scheduling", wt.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64*6),
                    ("memory", ctypes.c_size_t*4)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = wt.HANDLE
    k.SetInformationJobObject.argtypes = (wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD)
    k.AssignProcessToJobObject.argtypes = (wt.HANDLE, wt.HANDLE)
    k.GetCurrentProcess.restype = wt.HANDLE
    k.CloseHandle.argtypes = (wt.HANDLE,)
    job = k.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    info = Extended()
    info.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
            and k.AssignProcessToJobObject(job, k.GetCurrentProcess())):
        error = ctypes.WinError(ctypes.get_last_error())
        k.CloseHandle(job)
        raise error
    # The supervisor itself belongs to the job. Leave the sole non-inheritable
    # handle open until OS process teardown, even on unhandled exceptions.
    return job
