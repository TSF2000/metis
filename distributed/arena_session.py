"""Serialize round changes, panel controls and worker leases."""
from contextlib import closing
import secrets
import json
from arena_progress import Journal, check_prefix
from arena_jobs import read_openings
import sqlite3
import threading
import time

from arena_worker import limits
from panel import snapshot, pause
from real import MODELS


class Session:
    def __init__(self, queue, folder, resume, new_round):
        self.lock = threading.RLock()
        self.folder = self.root = folder
        self.new_round = new_round
        self.info = {}
        self.metrics = {}
        self.rates = {}
        self.history_cache = (0, [])
        self.tickets = {}
        self.seen = {}
        self.disabled = set()
        self.settings = {r: (1, 1, 64) if resume else (2, 0, 0) for r in MODELS}
        self.closing = False
        self.install(queue)

    def install(self, queue):
        self.queue = queue
        self.round = secrets.token_hex(16)
        self.final = {}
        self.stopped = False
        self.starts = {}
        self.journal = Journal(queue.path)
        self.tickets.clear()
        with closing(sqlite3.connect(queue.path)) as db, db:
            case = json.loads(db.execute("SELECT payload FROM jobs LIMIT 1").fetchone()[0])
            self.guard = case["kind"] == "arena-v4"
            db.execute("""CREATE TABLE IF NOT EXISTS resources(
                role TEXT PRIMARY KEY, slots INTEGER, threads INTEGER, memory INTEGER)""")
            for role, slots, threads, memory in db.execute("SELECT * FROM resources"):
                self.settings[role] = slots, threads, memory
            db.executemany("INSERT OR IGNORE INTO resources VALUES (?,?,?,?)",
                           [(r, *v) for r,v in self.settings.items()])
            db.executemany("INSERT OR IGNORE INTO nodes VALUES (?,0)", [(r,) for r in MODELS])
            db.execute("UPDATE jobs SET worker=NULL,ticket=NULL,deadline=0 WHERE result IS NULL")

    def profile(self, role):
        slots, threads, memory = self.settings[role]
        maximum = limits(self.info.get(role, dict(cpu=1, free=0)), slots)
        return (maximum[0], min(threads or 12, maximum[1]), min(memory or 1024, maximum[2]))

    def compatible(self, role):
        return not self.guard or self.info.get(role, {}).get("guard") is True

    def local(self, action, **data):
        return self.run(action, data, local=True)

    def run(self, action, data, local=False):
        with self.lock:
            if action == "status":
                return dict(persistent=True, protocol=3)
            if action != "claim":
                role = self.tickets.get(data["ticket"])
                i = data["id"]
                live = self.journal.live.get(i)
                if not role or not live or live["ticket"] != data["ticket"]:
                    return dict(ok=False)
                if action == "finish" and i in self.journal.saved:
                    check_prefix(self.journal.saved[i]["games"], data["result"]["games"])
                result = self.queue.run(action, data)
                if result["ok"] and action == "renew":
                    if data.get("failed") or self.journal.update(data):
                        with closing(sqlite3.connect(self.queue.path)) as db, db:
                            db.execute("UPDATE jobs SET worker=NULL,ticket=NULL,deadline=0 WHERE ticket=?",
                                       (data["ticket"],))
                            pause(db, dict(scope=role,paused=True))
                        self.tickets.pop(data["ticket"], None)
                        self.journal.log(f"{role} {i} 引擎异常或无进展，暂停领取并重派")
                        return dict(ok=False)
                    if "stats" in data:
                        self.metrics[role] = data["stats"]
                    nps = data.get("info",{}).get("nps",0)
                    if nps:
                        self.rates[role] = .8*self.rates.get(role,nps)+.2*nps
                if result["ok"] and action=="finish" and not live.get("finished"):
                    self.journal.log(f"{role} 完成 {i}")
                    live["finished"] = True
                if result["ok"] and role and role not in self.disabled:
                    self.seen[role] = time.time()
                return result
            if self.closing:
                return dict(state="done")
            if not local and data.get("protocol") != 3:
                return dict(state="done")
            role = data["worker"]
            if role not in MODELS or local != (role == "desktop"):
                raise ValueError()
            info = data["hardware"]
            if any(type(info[k]) is not int or not 0 <= info[k] <= 10**9 for k in ("cpu","free")):
                raise ValueError()
            if role in self.disabled:
                return dict(state="disconnect")
            if role not in self.seen or time.time()-self.seen[role]>12:
                self.journal.log(f"{role} 已连接")
            self.metrics[role] = data.get("stats",info)
            self.info[role] = info
            self.seen[role] = time.time()
            if not self.compatible(role):
                return dict(state="wait")
            slots, threads, memory = self.profile(role)
            # Give other connected, idle nodes first choice before filling a second slot.
            if slots > 1:
                with closing(sqlite3.connect(self.queue.path)) as db:
                    busy = {r for r, in db.execute(
                        "SELECT worker FROM jobs WHERE result IS NULL AND deadline>?", (time.time(),))}
                    paused = {r for r, in db.execute("SELECT scope FROM pauses")}
                if role in busy and any(r not in busy | paused and self.compatible(r) and time.time()-seen < 4
                                        for r,seen in self.seen.items()):
                    return dict(state="wait")
            if slots > 1 and role in busy:
                # Prefer faster idle capacity for extra pairs, with a bounded wait.
                with closing(sqlite3.connect(self.queue.path)) as db:
                    counts = dict(db.execute("""SELECT worker,count(*) FROM jobs
                        WHERE deadline>? AND result IS NULL GROUP BY worker""",(time.time(),)))
                for other, seen in self.seen.items():
                    if (other != role and other not in paused and self.compatible(other) and time.time()-seen < 3
                            and self.rates.get(other,0) > 1.15*self.rates.get(role,0)
                            and counts.get(other,0)<self.profile(other)[0]):
                        return dict(state="wait")
            self.queue.capacities[role] = slots
            self.queue.profiles[role] = dict(threads=threads, hash_mib=memory)
            job = self.queue.run(action, data)
            if job["state"] == "run":
                self.tickets[job["ticket"]] = role
                self.starts[job["case"]["id"]] = time.time()
                job["slots"] = slots
                self.journal.claim(job, role)
            return dict(state="wait") if job["state"] == "done" else job

    def untouched(self):
        with closing(sqlite3.connect(self.queue.path)) as db:
            return not db.execute("SELECT 1 FROM jobs WHERE attempts>0").fetchone()

    def history(self, now):
        if now-self.history_cache[0] < 20:
            return self.history_cache[1]
        history = []
        for path in self.root.parent.glob("*/results.json"):
            try:
                if not (path.parent/"manifest.json").is_file():
                    continue
                result = json.loads(path.read_text("utf8"))
                case = result["rows"][0]["case"]
                if case["kind"] not in ("arena-v2","arena-v3","arena-v4"):
                    continue
                overall = result["overall"]
                workers = result["workers"]
                if (not isinstance(workers, dict) or not isinstance(overall, dict)
                        or not isinstance(overall.get("timing"), dict)
                        or not all(isinstance(v, dict) and type(v.get("total_ms")) is int
                                   for v in overall["timing"].values())
                        or not all(isinstance(g, dict) and type(g.get("pairs")) is int
                                   and isinstance(g.get("native"), dict)
                                   for g in (overall, *workers.values()))):
                    continue
                history.append(dict(guard=case["kind"] == "arena-v4", name=path.parent.name, stamp=path.stat().st_mtime,
                    clock=[case["base_ms"]//1000,case["increment_ms"]//1000],
                    overall=result["overall"], workers=result["workers"]))
            except (KeyError,ValueError,OSError,TypeError,IndexError):
                continue
        history.sort(key=lambda r:r["stamp"], reverse=True)
        self.history_cache = now,history[:30]
        return self.history_cache[1]

    def state(self):
        now = time.time()
        with closing(sqlite3.connect(self.queue.path)) as db:
            state = snapshot(db, now)
            tasks = {i: dict(attempt=a, seconds=int(now-self.starts.get(i, now)))
                     for i,a in db.execute("SELECT id,attempts FROM jobs WHERE result IS NULL")}
            events = db.execute("SELECT stamp,message FROM events ORDER BY rowid DESC LIMIT 40").fetchall()
            case = json.loads(db.execute("SELECT payload FROM jobs LIMIT 1").fetchone()[0])
            samples = [sum(p["elapsed_ms"] for g in json.loads(raw)["games"] for p in g["trace"])/1000
                       for raw, in db.execute("SELECT result FROM jobs WHERE result IS NOT NULL")]
        capacity = 0
        active = {i for n in state["nodes"] for i in n["active"]}
        for i,t in tasks.items():
            t.update(self.journal.describe(i,now,i in active))
        for node in state["nodes"]:
            r = node["name"]
            if r not in MODELS:
                continue
            node.update(stats=self.metrics.get(r,{}), connected=r not in self.disabled, hardware=self.info.get(r),
                        settings=self.settings[r], profile=self.profile(r))
            node["age"] = int(now-self.seen[r]) if r in self.seen else None
            if (node["connected"] and not node["paused"] and node["age"] is not None
                    and node["age"] < 12 and self.compatible(r)):
                capacity += node["profile"][0]
        history = self.history(now)
        if not samples:
            for h in history:
                if h["guard"] == self.guard and h["clock"] == [case["base_ms"]//1000, case["increment_ms"]//1000]:
                    samples.append(sum(v["total_ms"] for v in h["overall"]["timing"].values())
                                   / (1000*max(1,h["overall"]["pairs"])))
                    break
        eta = None
        if samples and capacity and tasks and not state["paused"]:
            average = sum(samples)/len(samples)
            work = [max(1,average-sum(p["elapsed_ms"] for g in self.journal.saved.get(i,{}).get("games",[])
                    for p in g["trace"])/1000) for i in tasks]
            eta = round(max(max(work),sum(work)/capacity))
        return dict(state, journal=True, guard=self.guard, history=history, events=events, eta=eta, openings=read_openings(),
                    config=[case["base_ms"]//1000, case["increment_ms"]//1000, case["max_plies"]],
                    untouched=self.untouched(), round=self.round, stopped=self.stopped, folder=self.folder.name, tasks=tasks, **self.final)

    def control(self, data):
        if data["round"] != self.round or self.closing:
            raise ValueError()
        op = data["op"]
        if op == "stop":
            if self.final:
                raise ValueError()
            with closing(sqlite3.connect(self.queue.path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                pause(db, dict(scope="", paused=True))
                db.execute("""UPDATE jobs SET worker=NULL,ticket=NULL,deadline=0
                              WHERE result IS NULL""")
            self.tickets.clear()
            self.journal.log("已停止本轮，保留存档")
            self.stopped = True
            self.round = secrets.token_hex(16)  # Invalidate outstanding panel commands.
            return
        if op == "next":
            if not (self.final or self.stopped or self.untouched()) or type(data["full"]) not in (bool,dict):
                raise ValueError()
            folder = self.root.with_name(self.root.name+"-"+time.strftime("%Y%m%d-%H%M%S")+"-"+secrets.token_hex(2))
            with closing(sqlite3.connect(self.queue.path)) as db:
                paused = db.execute("SELECT scope FROM pauses WHERE scope != ''").fetchall()
            queue = self.new_round(folder, data["full"])
            with closing(sqlite3.connect(queue.path)) as db, db:
                db.executemany("INSERT OR IGNORE INTO pauses VALUES (?)", paused)
            self.install(queue)
            self.folder = folder
            self.history_cache = (0, [])
            print("New round:", folder, flush=True)
            return
        role = data["scope"]
        if role not in MODELS and not (role == "" and op == "pause"):
            raise ValueError()
        with closing(sqlite3.connect(self.queue.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if op == "pause":
                pause(db, data)
                if not role and not data["paused"]:
                    self.stopped = False
            elif op == "settings":
                values = data["values"]
                if (len(values) != 3 or any(type(v) is not int for v in values)
                        or not 1 <= values[0] <= 4 or not 0 <= values[1] <= 12
                        or values[2] not in (0,64,128,256,512,1024)
                        or db.execute("SELECT 1 FROM jobs WHERE worker=? AND result IS NULL AND deadline>?",
                                      (role,time.time())).fetchone()):
                    raise ValueError()
                db.execute("INSERT OR REPLACE INTO resources VALUES (?,?,?,?)", (role, *values))
                self.settings[role] = tuple(values)
            elif op == "connect":
                self.disabled.discard(role)
            elif op in ("disconnect", "cancel"):
                sql = "UPDATE jobs SET worker=NULL,ticket=NULL,deadline=0 WHERE worker=? AND result IS NULL"
                if op == "disconnect":
                    db.execute(sql, (role,))
                    for ticket, owner in list(self.tickets.items()):
                        if owner == role:
                            del self.tickets[ticket]
                    self.disabled.add(role)
                    self.seen.pop(role, None)
                else:
                    if not db.execute(sql+" AND id=? AND attempts=?",
                                      (role,data["id"],data["attempt"])).rowcount:
                        raise ValueError()
                    self.tickets.pop(self.journal.live[data["id"]]["ticket"], None)
                    pause(db, dict(scope=role, paused=True))
            else:
                raise ValueError()
        labels = dict(pause="暂停领取" if data.get("paused") else "恢复领取", settings="修改资源",
                      connect="允许连接", disconnect="断开并收回任务", cancel="停止重派")
        self.journal.log(f"{role or '全局'} {labels[op]} {data.get('id','')}")
