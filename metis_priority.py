"""Session-local Windows activity signals. No research dependencies on desktop."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes as wt
import os
import time

FOREGROUND = r"Local\Metis.S6.Foreground"
STANDBY = r"Local\Metis.S6.Standby"

if os.name == "nt":
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateEventW.argtypes = (wt.LPVOID, wt.BOOL, wt.BOOL, wt.LPCWSTR)
    kernel.CreateEventW.restype = wt.HANDLE
    kernel.OpenEventW.argtypes = (wt.DWORD, wt.BOOL, wt.LPCWSTR)
    kernel.OpenEventW.restype = wt.HANDLE
    kernel.CloseHandle.argtypes = (wt.HANDLE,)


def present(name):
    if os.name != "nt":
        return False
    handle = kernel.OpenEventW(0x00100000, False, name)  # SYNCHRONIZE
    if not handle:
        return ctypes.get_last_error() != 2  # only FILE_NOT_FOUND means idle
    kernel.CloseHandle(handle)
    return True


@contextmanager
def signal(name):
    # Each client owns a handle. Windows drops the signal with its last owner,
    # including on crashes, without sharing PIDs or any game data.
    handle = kernel.CreateEventW(None, True, True, name) if os.name == "nt" else None
    if not handle and name == STANDBY:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        if handle:
            kernel.CloseHandle(handle)


@contextmanager
def foreground():
    with signal(FOREGROUND):
        # Called only on engine threads. A broken supervisor cannot block Play.
        end = time.monotonic() + 1.5
        while present(STANDBY) and time.monotonic() < end:
            time.sleep(.025)
        yield
