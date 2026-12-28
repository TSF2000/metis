"""Host-side checkpoint journal. Session.lock serializes updates with ticket revocation."""
from contextlib import closing
import json
import sqlite3
import time

from arena_jobs import control, validate_pair
from cluster import encode


def check_prefix(previous, games):
    if len(games) < len(previous):
        raise ValueError("Lost game")
    for old, new in zip(previous, games):
        if old["reason"] != "playing":
            if encode(old) != encode(new):
                raise ValueError("Changed completed game")
        elif encode(old["trace"]) != encode(new["trace"][:len(old["trace"])]):
            raise ValueError("Divergent continuation")


class Journal:
    def __init__(self, path):
        self.path = path
        self.live = {}
        self.saved = {}
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS saves(id TEXT PRIMARY KEY,stamp REAL,body BLOB)")
            db.execute("CREATE TABLE IF NOT EXISTS events(stamp REAL,message TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS runs(id TEXT,stamp REAL,body BLOB)")
            for i, stamp, raw in db.execute("SELECT * FROM saves"):
                self.saved[i] = dict(json.loads(raw), stamp=stamp)
        self.log("调度服务已就绪")

    def log(self, message):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO events VALUES (?,?)", (time.time(),message))

    def claim(self, job, role):
        c = job["case"]
        i = c["id"]
        now = time.time()
        self.live[i] = dict(ticket=job["ticket"], case=c, since=now, info={}, changed=now)
        games = self.saved.get(i, {}).get("games", [])
        job["saved"] = games
        count = sum(len(g["trace"]) for g in games)
        record = dict(worker=role, threads=c["threads"], hash_mib=c["hash_mib"],
                      restored=bool(games), plies=count)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO runs VALUES (?,?,?)", (i, now, encode(record)))
        self.log(f"{role} 领取 {i}" + (f" · 从累计 {count} 步恢复" if games else ""))

    def update(self, data):
        i = data["id"]
        live = self.live[i]
        c = live["case"]
        now = time.time()
        if "save" in data:
            save = data["save"]
            games, fen = save["games"], save["fen"]
            if not isinstance(fen,str) or len(fen)>140:
                raise ValueError()
            validate_pair(games, c["pair"], c["opening"], control(c), c["max_plies"], partial=True)
            check_prefix(self.saved.get(i, {}).get("games", []), games)
            body = dict(games=games, fen=fen)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("INSERT OR REPLACE INTO saves VALUES (?,?,?)", (i,now,encode(body)))
            self.saved[i] = dict(body, stamp=now)
            live.update(since=now, changed=now, info={})
        info = data.get("info", {})
        if info and info != live["info"]:
            if any(type(info[k]) is not int or info[k] < 0 for k in ("depth","nps","nodes")):
                raise ValueError()
            live.update(info=info, changed=now)
        games = self.saved.get(i, {}).get("games", [])
        # A long native search may be legitimate. Allow its entire remaining clock.
        budget = c["base_ms"]
        if games and games[-1]["reason"]=="playing" and games[-1]["trace"]:
            ply = games[-1]["trace"][-1]
            budget = ply["remaining_ms"][ply["side"]=="w"]
        return now-live["changed"] > 90 or now-live["since"] > budget/1000 + 45

    def describe(self, i, now, running):
        save = self.saved.get(i)
        live = self.live.get(i, {}) if running else {}
        result = dict(info=live.get("info",{}), thinking=int(now-live.get("since",now)))
        if save:
            games = save["games"]
            game = games[-1]
            trace = game["trace"]
            result.update(fen=save["fen"], game=len(games), ply=len(trace), white=game["white"],
                          saved=save["stamp"], reason=game["reason"],
                          moves=game["opening"]+[p["move"] for p in trace if p["move"]],
                          clocks=trace[-1]["remaining_ms"] if trace else None)
        return result


def annotate(path, rows):
    with closing(sqlite3.connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='runs'").fetchone():
            return rows
        for row in rows:
            row["runs"] = [json.loads(b) for b, in db.execute(
                "SELECT body FROM runs WHERE id=? ORDER BY stamp", (row["case"]["id"],))]
    return rows
