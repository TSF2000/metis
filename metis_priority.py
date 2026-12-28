"""Session-local Windows activity signals. No research dependencies on desktop."""
from contextlib import contextmanager
from concurrent.futures import CancelledError
from contextvars import ContextVar
import subprocess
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


PLAY = r"Local\Metis.S7.Play"
_review = ContextVar("review_cancel", default=None)


@contextmanager
def playing():
    with signal(PLAY), foreground():
        yield


class Preempted(Exception):
    """Discard interrupted UCI state and retry only the unfinished request."""


def check_review():
    cancel = _review.get()
    if cancel is not None:
        if cancel.is_set():
            raise CancelledError
        if present(PLAY):
            raise Preempted


@contextmanager
def reviewing(cancel, release=None):
    while present(PLAY):
        if release is not None:
            release()
        if cancel.wait(.1):
            raise CancelledError
    with foreground():
        token = _review.set(cancel)
        try:
            check_review()
            yield
        finally:
            _review.reset(token)


def shutdown(process, reader, timeout):
    """Only the owning thread writes to stdin or retires the process."""
    try:
        if process.poll() is None:
            print("stop\nquit", file=process.stdin, flush=True)
            process.wait(timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        process.wait(timeout=2)
    finally:
        reader.join(timeout=1)
        if not reader.is_alive():
            process.stdout.close()
        try:
            process.stdin.close()
        except OSError:
            pass
