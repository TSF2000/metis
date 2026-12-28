"""Independent LAN queue. The default runner simulates work."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sqlite3
from threading import Event, Thread
import time
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request


LEASE = 60
LIMIT = 1024 * 1024


def encode(value):
    return json.dumps(value, allow_nan=False, sort_keys=True).encode()


class Queue:
    def __init__(self, path, cases, validate=None, capacities=None):
        self.validate = validate
        self.capacities = capacities
        self.profiles = {}
        self.pinned = any("target" in c for c in cases)
        self.path = path
        ids = [case["id"] for case in cases]
        if not ids or len(ids) != len(set(ids)):
            raise ValueError("Need distinct case IDs")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, payload BLOB, worker TEXT, ticket TEXT,
                deadline REAL DEFAULT 0, attempts INTEGER DEFAULT 0, result BLOB)""")
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS nodes(name TEXT PRIMARY KEY, seen REAL)")
            db.execute("CREATE TABLE IF NOT EXISTS pauses(scope TEXT PRIMARY KEY)")
            db.execute("CREATE TABLE IF NOT EXISTS completed(id TEXT PRIMARY KEY, stamp REAL)")
            existing = db.execute("SELECT payload FROM jobs ORDER BY rowid").fetchall()
            if existing and capacities is not None:
                # Only placement and engine limits may change on a LAN retry.
                for (raw,), base in zip(existing, cases):
                    actual = json.loads(raw)
                    actual.update({k: base[k] for k in ("target", "threads", "hash_mib")})
                    if encode(actual) != encode(base):
                        raise ValueError("Different experiment")
                if len(existing) != len(cases):
                    raise ValueError("Different job count")
            elif existing and existing != [(encode(c),) for c in cases]:
                raise ValueError("Different experiment. Choose a new database.")
            if not existing:
                db.executemany("INSERT INTO jobs(id,payload) VALUES (?,?)",
                               [(c["id"], encode(c)) for c in cases])

    def run(self, action, data, now=None):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time() if now is None else now
            if action == "claim":
                worker = data["worker"]
                if not isinstance(worker, str) or not 1 <= len(worker) <= 100:
                    raise ValueError()
                db.execute("INSERT OR REPLACE INTO nodes VALUES (?,?)", (worker, now))
                if db.execute("SELECT 1 FROM pauses WHERE scope IN ('',?)", (worker,)).fetchone():
                    if db.execute("SELECT 1 FROM jobs WHERE result IS NULL").fetchone():
                        return {"state": "wait"}
                    return {"state": "done"}
                constraint = ""
                params = (now,)
                if self.capacities is not None:
                    busy, = db.execute("""SELECT count(*) FROM jobs WHERE worker=?
                        AND deadline>? AND result IS NULL""", (worker, now)).fetchone()
                    if busy >= self.capacities.get(worker, 0):
                        return {"state": "wait"}
                elif self.pinned:
                    if db.execute("SELECT 1 FROM jobs WHERE worker=? AND deadline>? AND result IS NULL",
                                  (worker, now)).fetchone():
                        return {"state": "wait"}
                    constraint = " AND json_extract(CAST(payload AS TEXT),'$.target')=?"
                    params += (worker,)
                row = db.execute("SELECT id,payload FROM jobs WHERE result IS NULL AND deadline<=?"
                                 + constraint + (" ORDER BY attempts DESC,rowid LIMIT 1" if self.capacities is not None
                                                 else " ORDER BY attempts,rowid LIMIT 1"), params).fetchone()
                if not row:
                    pending = db.execute("SELECT 1 FROM jobs WHERE result IS NULL LIMIT 1")
                    return {"state": "wait" if pending.fetchone() else "done"}
                ticket = secrets.token_hex(16)
                db.execute("""UPDATE jobs SET worker=?,ticket=?,deadline=?,attempts=attempts+1
                              WHERE id=?""", (worker, ticket, now + LEASE, row[0]))
                case = json.loads(row[1])
                if self.capacities is not None:
                    case.update(self.profiles[worker], target=worker)
                    db.execute("UPDATE jobs SET payload=? WHERE id=?", (encode(case), row[0]))
                return {"state": "run", "ticket": ticket, "case": case}
            if action in ("renew", "finish"):
                key = data["id"], data["ticket"]
                where = " WHERE id=? AND ticket=? AND deadline>? AND result IS NULL"
                if action == "renew":
                    changed = db.execute("UPDATE jobs SET deadline=?" + where,
                                         (now + LEASE, *key, now))
                else:
                    if self.validate:
                        source = db.execute("SELECT payload FROM jobs WHERE id=? AND ticket=?", key).fetchone()
                        if not source:
                            return {"ok": False}
                        self.validate(json.loads(source[0]), data["result"])
                    result = encode(data["result"])
                    changed = db.execute("UPDATE jobs SET result=?" + where, (result, *key, now))
                    if not changed.rowcount:
                        same = db.execute("SELECT 1 FROM jobs WHERE id=? AND ticket=? AND result=?",
                                          (*key, result)).fetchone()
                        return {"ok": bool(same)}
                if changed.rowcount:
                    db.execute("""INSERT OR REPLACE INTO nodes SELECT worker,? FROM jobs
                                  WHERE id=?""", (now, key[0]))
                    if action == "finish":
                        db.execute("INSERT INTO completed VALUES (?,?)", (key[0], now))
                return {"ok": bool(changed.rowcount)}
            if action == "status":
                counts = Counter()
                by_worker = {}
                for worker, deadline, done, attempts in db.execute(
                        "SELECT worker,deadline,result IS NOT NULL,attempts FROM jobs"):
                    state = "done" if done else "running" if deadline > now else "pending"
                    counts[state] += 1
                    counts["retries"] += max(0, attempts - 1)
                    if state != "pending":
                        by_worker.setdefault(worker, Counter())[state] += 1
                return dict(counts=counts, workers=by_worker)
            if action == "export":
                return [dict(case=json.loads(case), worker=worker, attempts=n, result=json.loads(r))
                        for case, worker, n, r in db.execute(
                            "SELECT payload,worker,attempts,result FROM jobs WHERE result IS NOT NULL ORDER BY rowid")]
            raise ValueError()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.connection.settimeout(8)
        if not secrets.compare_digest(self.headers.get("Authorization", "").encode(),
                                      self.server.auth.encode()):
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= LIMIT or self.path not in ("/claim", "/renew", "/finish", "/status"):
                raise ValueError()
            body = encode(self.server.queue.run(self.path[1:], json.loads(self.rfile.read(size))))
        except (ValueError, KeyError, TypeError, OverflowError, sqlite3.ProgrammingError):
            return self.send_error(400)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def client(url, token):
    opener = build_opener(ProxyHandler({}))

    def call(action, **data):
        req = Request(url.rstrip("/") + "/" + action, encode(data),
                      {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        with opener.open(req, timeout=6) as response:
            return json.load(response)
    return call


def simulate(case):
    if case["kind"] != "demo":
        raise ValueError("Only demo tasks supported")
    time.sleep(1)
    return {"simulated": True, "id": case["id"]}


def work(call, name, stop, runner=simulate):
    def request(action, **data):
        while not stop.is_set():
            try:
                return call(action, **data)
            except HTTPError:
                raise
            except OSError as error:
                print("Retrying", error, flush=True)
                stop.wait(3)
        return {}

    while not stop.is_set():
        job = request("claim", worker=name)
        if not job or job["state"] == "done":
            return
        if job["state"] == "wait":
            stop.wait(2)
            continue
        case = job["case"]
        key = dict(id=case["id"], ticket=job["ticket"])
        finished = Event()

        def heartbeat():
            while not finished.wait(LEASE / 3):
                try:
                    if not call("renew", **key)["ok"]:
                        break
                except OSError:
                    continue

        thread = Thread(target=heartbeat, daemon=True)
        thread.start()
        try:
            result = runner(case)
        finally:
            finished.set()
            thread.join()
        accepted = request("finish", **key, result=result)
        print(name, case["id"], "accepted" if accepted.get("ok") else "discarded", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["serve", "worker", "status", "export"])
    parser.add_argument("--db", default=str(Path(__file__).with_name("demo.sqlite")))
    parser.add_argument("--count", default=24, type=int)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--name")
    parser.add_argument("--slots", type=int, default=1)
    args = parser.parse_args()
    token = os.environ.get("CHESS_TOKEN", "")
    if args.mode != "export" and (len(token) < 24 or not token.isascii() or not token.isalnum()):
        parser.error("Set CHESS_TOKEN to a random ASCII alphanumeric secret (24+ characters)")
    if args.mode in ("serve", "export"):
        if args.mode == "export" and not Path(args.db).is_file():
            parser.error("Missing database")
        queue = Queue(args.db, [dict(id=f"demo-{i}", kind="demo") for i in range(args.count)])
        if args.mode == "export":
            print(json.dumps(queue.run("export", {}), indent=2))
            return
        with ThreadingHTTPServer((args.bind, args.port), Handler) as server:
            server.auth = "Bearer " + token
            server.queue = queue
            print("Demo server", server.server_address, flush=True)
            server.serve_forever()
    elif args.mode == "status":
        print(json.dumps(client(args.url, token)("status"), indent=2))
    else:
        if not args.name or not 1 <= args.slots <= 32:
            parser.error("Specify --name and 1 to 32 slots")
        stop = Event()
        with ThreadPoolExecutor(args.slots) as pool:
            try:
                tasks = [pool.submit(work, client(args.url, token), args.name, stop)
                         for _ in range(args.slots)]
                while not all(t.done() for t in tasks):
                    for task in tasks:
                        if task.done():
                            task.result()
                    time.sleep(.2)
                for task in tasks:
                    task.result()
            finally:
                stop.set()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
