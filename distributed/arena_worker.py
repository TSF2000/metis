"""Persistent arena client. One connection owns all claims and renewals."""
from concurrent.futures import ThreadPoolExecutor
import ctypes
from http.client import HTTPConnection, HTTPException
import json
import os
import platform
import re
import subprocess
import threading
import time

from cluster import encode, LEASE


def hardware():
    cpu = os.cpu_count() or 1
    total = free = 0
    try:
        if os.name == "nt":
            class Memory(ctypes.Structure):
                _fields_ = [("size", ctypes.c_uint32), ("load", ctypes.c_uint32),
                            ("values", ctypes.c_uint64 * 7)]
            m = Memory()
            m.size = ctypes.sizeof(m)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                total, free = m.values[:2]
        elif platform.system() == "Darwin":
            stats = subprocess.check_output(["/usr/bin/vm_stat"], text=True, timeout=3)
            pages = sum(int(n) for n in re.findall(r"Pages (?:free|inactive):\s+(\d+)", stats))
            free = pages * os.sysconf("SC_PAGE_SIZE")
            total = int(subprocess.check_output(["/usr/sbin/sysctl","-n","hw.memsize"],timeout=2))
        else:
            free = os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return dict(cpu=cpu, free=max(0, free // 1048576), total=total//1048576)


def limits(info, slots=2):
    cpu, free = info["cpu"], info["free"]
    if not free:
        return 1, 1, 64
    cores = max(1, cpu - max(1, cpu // 5))
    # Two engines per pair, with only one searching at a time.
    slots = min(slots, cores, max(1, free // 2048))
    budget = free // (4 * slots) - 384
    memory = max([64] + [m for m in (128, 256, 512, 1024) if m <= budget])
    return slots, min(12, cores // slots), memory


class Monitor:
    def __init__(self):
        self.previous = None

    def sample(self):
        stats = hardware()
        try:
            if os.name == "nt":
                values = [ctypes.c_uint64() for _ in range(3)]
                if not ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(v) for v in values)):
                    return stats
                idle, kernel, user = (v.value for v in values)
                total = kernel + user
            elif platform.system() == "Darwin":
                ticks = (ctypes.c_uint32 * 4)()
                lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
                count = ctypes.c_uint(4)
                if lib.host_statistics(lib.mach_host_self(), 3, ticks, ctypes.byref(count)):
                    return stats
                idle, total = ticks[2], sum(ticks)
            else:
                return stats
            if self.previous:
                a,b = self.previous
                if total>b:
                    stats["load"] = max(0, min(100, round(100*(1-(idle-a)/(total-b)))))
            self.previous = idle,total
        except (OSError,AttributeError):
            pass
        return stats


class Task(threading.Event):
    def __init__(self, job, call):
        super().__init__()
        self.saved = job.get("saved")
        self.key = dict(id=job["case"]["id"], ticket=job["ticket"])
        self.info = {}
        self.call = call

    def on_info(self, line):
        tokens = line.split()
        try:
            self.info = {k:int(tokens[tokens.index(k)+1]) for k in ("depth","nodes","nps")}
        except (ValueError, IndexError):
            pass

    def publish(self, games, fen):
        self.info = {}
        while not self.is_set():
            try:
                if self.call("renew", **self.key, save=dict(games=games, fen=fen))["ok"]:
                    return
                self.set()
            except OSError:
                self.wait(1)
        raise RuntimeError("Lease cancelled")


class Connection(HTTPConnection):
    def __init__(self, ip, token, port=8765):
        super().__init__(ip, port, timeout=6)
        self.auth = "Bearer " + token
        self.lock = threading.RLock()

    def __call__(self, action, **data):
        with self.lock:
            return self.exchange(action, **data)

    def exchange(self, action, **data):
        try:
            self.request("POST", "/" + action, encode(data), {"Authorization": self.auth})
            response = self.getresponse()
            body = response.read()
            if response.status >= 500:
                raise OSError(response.status)
            if response.status != 200:
                raise ValueError(f"HTTP {response.status}，请重新配对")
            return json.loads(body)
        except (OSError, HTTPException) as error:
            self.close()
            raise OSError(str(error)) from error


def dispatch(call, role, stop, runner):
    monitor = Monitor()
    info = monitor.sample()
    info["guard"] = True
    print(role, info, flush=True)
    active = {}
    with ThreadPoolExecutor(4) as pool:
        try:
            while not stop.is_set():
                try:
                    stats = monitor.sample()
                    for ticket, (future, cancel, case, stamp) in list(active.items()):
                        key = dict(id=case["id"], ticket=ticket)
                        if cancel.is_set():
                            if future.done():
                                del active[ticket]
                            continue
                        if time.monotonic() - stamp > LEASE:
                            cancel.set()
                        elif future.done():
                            if future.exception():
                                print("Task failed", case["id"], future.exception(), flush=True)
                                call("renew", **key, failed=True)
                                del active[ticket]
                                continue
                            result = future.result()
                            ok = call("finish", **key, result=result)["ok"]
                            print(role, case["id"], "accepted" if ok else "discarded", flush=True)
                            del active[ticket]
                        elif not call("renew", **key, info=cancel.info, stats=stats)["ok"]:
                            cancel.set()
                        else:
                            active[ticket] = future, cancel, case, time.monotonic()
                    while (len(active) < 4 and not stop.is_set()
                           and not any(event.is_set() for _, event, _, _ in active.values())):
                        job = call("claim", worker=role, hardware=info, stats=stats, protocol=3)
                        if job["state"] == "done":
                            return
                        if job["state"] == "disconnect":
                            for _, event, _, _ in active.values():
                                event.set()
                            if hasattr(call, "close"):
                                call.close()
                            stop.wait(4)
                            break
                        if job["state"] == "wait":
                            break
                        case = job["case"]
                        slots, threads, memory = limits(info, job["slots"])
                        if (not 1 <= job["slots"] <= 4 or slots != job["slots"]
                                or case["threads"] > threads or case["hash_mib"] > memory
                                or len(active) >= slots):
                            raise ValueError("Unsafe resource allocation")
                        event = Task(job, call)
                        print(role, case["id"], case["threads"], case["hash_mib"], flush=True)
                        future = pool.submit(runner, role, case, event)
                        active[job["ticket"]] = future, event, case, time.monotonic()
                    stop.wait(2)
                except OSError as error:
                    for _, event, _, stamp in active.values():
                        if time.monotonic() - stamp >= LEASE:
                            event.set()
                    print("Retrying", error, flush=True)
                    stop.wait(2)
        finally:
            for _, event, _, _ in active.values():
                event.set()
            if hasattr(call, "close"):
                call.close()
