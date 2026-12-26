"""Loopback-only console for a local distributed demo database."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def snapshot(db, now):
    db.execute("BEGIN")
    paused = {s for s, in db.execute("SELECT scope FROM pauses")}
    nodes = {name: dict(name=name, age=int(max(0, now-seen)), done=0, active=[],
                        paused=name in paused)
             for name, seen in db.execute("SELECT name,seen FROM nodes ORDER BY name")}
    done = running = retries = total = 0
    for key, worker, deadline, attempts, finished in db.execute(
            "SELECT id,worker,deadline,attempts,result IS NOT NULL FROM jobs"):
        total += 1
        retries += max(0, attempts-1)
        if worker is None:
            continue
        node = nodes.setdefault(worker, dict(name=worker, age=None, done=0,
                                             active=[], paused=worker in paused))
        if finished:
            done += 1
            node["done"] += 1
        elif deadline > now:
            running += 1
            node["active"].append(key)
    recent = [dict(id=i, name=w, stamp=t, attempts=a) for i,w,t,a in db.execute(
        """SELECT id,worker,stamp,attempts FROM jobs LEFT JOIN completed USING(id)
           WHERE result IS NOT NULL ORDER BY stamp DESC LIMIT 12""")]
    buckets = [0]*30
    for stamp, in db.execute("SELECT stamp FROM completed WHERE stamp>?", (now-300,)):
        buckets[max(0, 29-int(max(0, now-stamp)/10))] += 1
    return dict(total=total, done=done, running=running, retries=retries, paused="" in paused,
                nodes=list(nodes.values()), recent=recent, buckets=buckets)


def pause(db, data):
    scope, value = data["scope"], data["paused"]
    if type(scope) is not str or type(value) is not bool:
        raise ValueError()
    if scope and not db.execute("SELECT 1 FROM nodes WHERE name=?", (scope,)).fetchone():
        raise ValueError()
    db.execute("INSERT OR IGNORE INTO pauses VALUES (?)" if value else
               "DELETE FROM pauses WHERE scope=?", (scope,))


class Panel(BaseHTTPRequestHandler):
    def reply(self, content, mime="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", mime+"; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header("Content-Length", str(len(content)))
        if self.path == "/results.json":
            self.send_header("Content-Disposition", 'attachment; filename="demo-results.json"')
        self.end_headers()
        self.wfile.write(content)

    def handle_api(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != host:
            return self.send_error(403)
        if self.command == "POST" and (self.path != "/pause" or
                self.headers.get("Origin") != "http://"+host or
                self.headers.get_content_type() != "application/json"):
            return self.send_error(403)
        if self.command == "GET" and self.path in ("/", "/panel.js"):
            file = "panel.html" if self.path == "/" else "panel.js"
            body = Path(__file__).with_name(file).read_bytes()
            if file=="panel.html" and hasattr(self.server,"experiment"):
                body = body.replace("模拟实验".encode(),self.server.experiment.encode())
            return self.reply(body,
                              "text/html" if file.endswith("html") else "text/javascript")
        try:
            with closing(sqlite3.connect(self.server.uri, uri=True, timeout=2)) as db, db:
                if self.path == "/results.json":
                    result = [dict(case=json.loads(c), worker=w, attempts=a, result=json.loads(r))
                              for c,w,a,r in db.execute("""SELECT payload,worker,attempts,result
                              FROM jobs WHERE result IS NOT NULL ORDER BY rowid""")]
                elif self.command == "POST":
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 4096:
                        raise ValueError()
                    self.connection.settimeout(4)
                    pause(db, json.loads(self.rfile.read(size)))
                    result = {"ok": True}
                elif self.path == "/state":
                    result = snapshot(db, time.time())
                else:
                    return self.send_error(404)
            self.reply(json.dumps(result).encode())
        except (ValueError, KeyError, TypeError):
            self.send_error(400)
        except sqlite3.Error:
            self.send_error(503)

    do_GET = do_POST = handle_api

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path(__file__).with_name("demo.sqlite"))
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    uri = args.db.resolve().as_uri()+"?mode=rw"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db:
            snapshot(db, time.time())
    except sqlite3.Error:
        parser.error("Start the updated cluster.py serve first and check --db")
    with ThreadingHTTPServer(("127.0.0.1", args.port), Panel) as server:
        server.uri = uri
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
