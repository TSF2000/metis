"""Windows-only bounded offline work. Does not query Codex, engines or the network."""
import argparse
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

ROOT = Path("F:/Metis/runs/standby")
PROJECT = Path(__file__).resolve().parents[1]
CONTROL = ROOT / "owner.json"
sys.path.insert(0, str(PROJECT))
from metis_priority import FOREGROUND, STANDBY, present, signal

STUDY_FILES = ["research/" + n for n in
               "standby_study train_mlp quality train_online train_probe train_quality style".split()]
FILES = ("analyze match fen dual lc0_uci scoring session test_dual metis_priority".split()
         + ["research/resource_manager", "research/standby"] + STUDY_FILES)


def save(path, data):
    temp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    os.replace(temp, path)


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def lock():
    f = (ROOT / "run.lock").open("a+b")
    f.seek(0)
    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    return f


def fingerprint(source=PROJECT):
    h = hashlib.sha256()
    for name in FILES:
        h.update((source / (name + ".py")).read_bytes())
    return h.hexdigest()


def study_path():
    # Supervisor changes must never invalidate the completed V2 experiment.
    key = hashlib.sha256(b"".join((PROJECT / (n+".py")).read_bytes().replace(b"\r\n", b"\n")
                         for n in STUDY_FILES)).hexdigest()[:16]
    # Preserve the original mixed-line-ending V2 directory after Git checkout.
    if key == "670360dd21b9a002":
        key = "22731f327613b892"
    return ROOT / ("robust-" + key)


def supervise(tasks, slots, folder, check, timeout):
    """Run one phase. Reap every child before releasing the activity signal."""
    pending = list(tasks)
    active = {}
    env = dict(os.environ, __PYVENV_LAUNCHER__=sys.executable)

    def finish(name):
        p, _ = active[name]
        if p.poll() is None:
            p.kill()
        p.wait()
        del active[name]
        save(folder/(name+".exit.json"), dict(pid=p.pid, end=time.time(), code=p.returncode))

    try:
        while pending or active:
            reason = check(active)
            if reason:
                return reason
            for name, (p, deadline) in list(active.items()):
                if p.poll() is not None:
                    finish(name)
                    if p.returncode:
                        return "failed-"+name
                elif time.monotonic() >= deadline:
                    return "timeout-"+name
            while pending and len(active) < slots:
                name, args = pending.pop(0)
                with (folder/(name+".log")).open("a") as stream:
                    p = subprocess.Popen([sys._base_executable, "-B", "-X", "utf8", *args],
                        env=env, cwd=PROJECT, stdin=subprocess.DEVNULL, stdout=stream,
                        stderr=subprocess.STDOUT,
                        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.IDLE_PRIORITY_CLASS)
                active[name] = (p, time.monotonic()+timeout)
                save(folder/(name+".pid.json"), dict(pid=p.pid, start=time.time()))
            if active:
                time.sleep(.1)
        return ""
    finally:
        for name in list(active):
            finish(name)


def work(token):
    from resource_manager import capacity, contain_worker, monitor, pressure, process_usage
    from standby_study import SHARDS
    cfg = read(CONTROL)
    if cfg["token"] != token:
        return
    contain_worker()
    folder = PROJECT.parent
    passed = ROOT / (fingerprint()+".passed")
    study = study_path()
    study.mkdir(exist_ok=True)
    sample = {}
    def note(state, **extra):
        save(folder/"status.json", dict(state=state, time=time.time(), pid=os.getpid(),
                                        resources=sample, **extra))

    def stopped():
        return (time.time() >= cfg["stop"] or read(CONTROL)["token"] != token
                or (ROOT/"pause").exists())

    def check(active):
        nonlocal sample
        if stopped():
            return "yielded"
        if present(FOREGROUND):
            return "foreground"
        if time.time()-sample["at"] >= 1:
            sample = measure()
            sample["worker_rss_mib"] = process_usage(active)
            reason = pressure(sample, cfg, running=True)
            if reason:
                return reason
            note("running", children={k:p.pid for k,(p,_) in active.items()}, cpu_slots=slots)
        return ""

    def task(mode):
        return mode, ["research/standby_study.py", mode, str(study)]

    def run():
        reason = check({})
        if reason:
            return reason
        if not passed.exists():
            reason = supervise([("tests", ["-m","unittest","test_dual"])], 1, folder, check, 40)
            if reason:
                return reason
            passed.write_text(str(folder))
        if (study/"summary.json").exists():
            return "complete"
        if shutil.disk_usage(ROOT).free < 3*1024**3:
            return "low-disk"
        tasks = [task("gpu")] + [task(str(i)) for i in range(SHARDS)]
        reason = supervise(tasks, slots+1, folder, check, 3600)
        if not reason:
            reason = supervise([task("summary")], 1, folder, check, 120)
        return reason or "complete"

    note("waiting")
    with monitor() as measure:
        time.sleep(.3)
        while not stopped():
            latest = max((Path(cfg["project"])/(n+".py")).stat().st_mtime for n in FILES)
            if time.time() < max(cfg["start"], latest+cfg["quiet_seconds"]):
                time.sleep(1)
                continue
            sample = measure()
            reason = "foreground" if present(FOREGROUND) else pressure(sample, cfg)
            if not reason:
                slots = capacity(sample, min(cfg["cpu_workers"], SHARDS))
                with lock(), signal(STANDBY):
                    note("running", cpu_slots=slots)
                    reason = run()
                if reason in ("complete","yielded","low-disk") or reason.startswith(("failed-", "timeout-")):
                    return note(reason)
            note("waiting", reason=reason)
            # Recheck cancellation during cooldown. Completed folds survive a yield.
            for _ in range(12):
                if stopped():
                    break
                time.sleep(.25)
    note("yielded")


def main():
    ROOT.mkdir(exist_ok=True, parents=True)
    if sys.argv[1:2] == ["worker"]:
        try:
            work(sys.argv[2])
        except Exception as exc:
            save(PROJECT.parent/"status.json", dict(state="error", error=str(exc), time=time.time()))
            raise
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["claim", "arm", "status", "probe"])
    parser.add_argument("--reset", type=int)
    parser.add_argument("--remaining", type=int)
    parser.add_argument('--now', action='store_true')
    parser.add_argument("--max-seconds", type=int, help="Optional earlier stop for short windows")
    parser.add_argument("--max-temp", type=int, default=82, help="GPU stop threshold in Celsius")
    parser.add_argument("--max-watts", type=int, default=0, help="GPU stop threshold in watts, 0 disables")
    parser.add_argument("--cpu-workers", type=int, choices=range(1,5), default=4)
    args = parser.parse_args()
    if not 10 <= args.max_temp <= 95 or args.max_watts < 0 or (args.max_seconds is not None and args.max_seconds <= 0):
        parser.error("Invalid resource or time limit")
    if args.command == "probe":
        from resource_manager import capacity, monitor, pressure
        with monitor() as measure:
            time.sleep(.5)
            sample = measure()
        reason = "foreground" if present(FOREGROUND) else pressure(sample, vars(args))
        print(json.dumps(dict(resources=sample, blocked_by=reason,
                              cpu_slots=0 if reason else capacity(sample,args.cpu_workers)), indent=2))
        return
    if args.command == "status":
        owner = read(CONTROL) if CONTROL.exists() else {}
        status = ROOT / owner.get("token","") / "status.json"
        print(json.dumps(dict(owner=owner, worker=read(status) if status.exists() else None,
                              foreground=present(FOREGROUND), active=present(STANDBY),
                              paused=(ROOT/"pause").exists()), indent=2))
        return
    if args.command == "arm" and (not args.reset or args.remaining is None or not 0 <= args.remaining <= 100):
        parser.error("arm needs --reset <unix seconds> --remaining <percent>")
    token = uuid.uuid4().hex
    save(CONTROL, dict(token=token, owner="development"))
    for _ in range(40):
        try:
            with lock():
                break
        except OSError:
            time.sleep(.25)
    else:
        raise RuntimeError("Worker has not yielded. Do not start concurrent work.")
    if args.command == "claim":
        print("Development has priority")
        return
    now = time.time()
    stop = args.reset - 180
    start = now + (0 if args.now else min(max(60, args.remaining * 30), max(60, (stop-now)/4)))
    if stop-start < 90 or (ROOT/"pause").exists():
        print("Skipped: paused or too close to reset")
        return
    if args.max_seconds is not None:
        stop = min(stop, now + args.max_seconds)
    folder = ROOT / token
    source = folder / "src"
    (source/"research").mkdir(parents=True)
    for name in FILES:
        shutil.copyfile(PROJECT/(name+".py"), source/(name+".py"))
    if fingerprint() != fingerprint(source):
        raise RuntimeError("Source changed while taking snapshot")
    cfg = dict(token=token, owner="standby", start=start, stop=stop, reset=args.reset,
               remaining=args.remaining, source=fingerprint(), project=str(PROJECT),
               max_temp=args.max_temp, max_watts=args.max_watts, cpu_workers=args.cpu_workers,
               quiet_seconds=0 if args.now else 180)
    save(folder/"plan.json", cfg)
    save(CONTROL, cfg)
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="0", CUDA_CACHE_PATH="F:/Metis/cache/cuda", OMP_NUM_THREADS="1",
               MKL_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", PYTHONNOUSERSITE="1",
               TEMP="F:/Metis/temp", TMP="F:/Metis/temp")
    with (folder/"worker.log").open("w") as log:
        p = subprocess.Popen([sys.executable, "-B", str(source/"research/standby.py"), "worker", token],
                             cwd=source, env=env, stdin=subprocess.DEVNULL, stdout=log,
                             stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW |
                             subprocess.IDLE_PRIORITY_CLASS)
    print(folder, p.pid)


if __name__ == "__main__":
    main()
