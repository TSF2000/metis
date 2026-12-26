"""Restricted browser workers for lan_demo only. No file serving or command execution."""
import argparse
from collections import Counter, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
from pathlib import Path
import secrets
import threading
import time

from cluster import client


class Problem(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


class Gateway:
    def __init__(self, call):
        self.call = call
        self.code = f"{secrets.randbelow(1000000):06d}"
        self.lock = threading.Lock()
        self.members = {}
        self.failures = deque()
        self.finished = None

    def tick(self, ip, data):
        with self.lock:
            now = time.monotonic()
            name = data.get("name")
            if name not in ("mac", "laptop"):
                raise Problem(400, "请选择副机类型")
            slot = self.members.get(name)
            token = data.get("session")
            if not token:
                while self.failures and self.failures[0] < now-60:
                    self.failures.popleft()
                if len(self.failures) >= 15:
                    raise Problem(429, "尝试过多，请一分钟后重试")
                if not secrets.compare_digest(str(data.get("code","")).encode(), self.code.encode()):
                    self.failures.append(now)
                    raise Problem(403, "配对码错误，请检查主机上的六位数字")
                if self.finished:
                    return dict(state="done", **self.finished)
                for other, member in self.members.items():
                    if now-member["seen"] < 15 and (other == name or member["ip"] == ip):
                        raise Problem(409, "该设备已加入。请返回原标签页，或关闭原页面后等 15 秒再试")
                slot = self.members[name] = dict(ip=ip, seen=now, session=secrets.token_hex(24), job=None)
            elif not slot or slot["ip"] != ip or slot["session"] != token:
                raise Problem(403, "连接已过期，请重新加入")
            slot["seen"] = now
            if self.finished:
                return dict(state="done", **self.finished)
            job = slot["job"]
            if job and data.get("ack") == job["case"]["id"] and now >= slot["ready"]:
                key = job["case"]["id"]
                self.call("finish", id=key, ticket=job["ticket"], result=dict(simulated=True,id=key))
                slot["job"] = None
            if data.get("leave"):
                del self.members[name]
                return dict(state="left")
            if not slot["job"]:
                job = self.call("claim", worker=name)
                if job["state"] == "run":
                    if job["case"].get("kind") != "demo":
                        raise Problem(400, "只允许模拟任务")
                    slot["job"] = job
                    slot["ready"] = time.monotonic()+1
            status = self.call("status")
            counts = Counter(status["counts"])
            total = counts["done"] + counts["pending"] + counts["running"]
            progress = dict(total=total, done=counts["done"],
                            workers={n:v.get("done",0) for n,v in status["workers"].items()
                                     if n in ("desktop","mac","laptop")})
            if total and total == counts["done"]:
                self.finished = progress
                return dict(state="done", **progress)
            return dict(state="run" if slot["job"] else "wait", session=slot["session"],
                        task=slot["job"]["case"]["id"] if slot["job"] else None, **progress)


class JoinHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *args):
        pass

    def reply(self, status, value, mime="application/json"):
        body = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime+"; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; style-src 'unsafe-inline'; base-uri 'none'")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host:
            return self.reply(403,{})
        if self.path == "/join.js":
            return self.reply(200, Path(__file__).with_name("join.js").read_bytes(), "text/javascript")
        if self.path != "/":
            return self.reply(404,{})
        self.reply(200,Path(__file__).with_name("join.html").read_bytes(),"text/html")

    def do_POST(self):
        if self.client_address[0] == self.server.server_address[0]:
            return self.reply(403,{})
        if (self.path != "/tick" or self.headers.get("Host") != self.server.host or
                self.headers.get("Origin") != "http://"+self.server.host or
                self.headers.get_content_type() != "application/json"):
            return self.reply(403,{})
        try:
            size = int(self.headers.get("Content-Length","0"))
            if not 0 < size <= 1024:
                raise ValueError()
            data = json.loads(self.rfile.read(size))
            if not isinstance(data,dict):
                raise ValueError()
            result = self.server.gateway.tick(self.client_address[0],data)
        except Problem as e:
            return self.reply(e.status,dict(error=e.message))
        except (ValueError, RecursionError):
            return self.reply(400,{})
        except OSError:
            return self.reply(503,dict(error="模拟调度器暂不可用"))
        self.reply(200,result)


class JoinServer(ThreadingHTTPServer):
    def __init__(self, addr, call, port=8767):
        self.network = ipaddress.ip_interface(addr+"/24").network
        if not self.network.is_private:
            raise ValueError("Private LAN only")
        super().__init__((addr,port),JoinHandler)
        self.host = f"{addr}:{self.server_port}"
        self.gateway = Gateway(call)

    def verify_request(self, request, address):
        return ipaddress.ip_address(address[0]) in self.network


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("addr")
    parser.add_argument("demo_log",type=Path)
    args = parser.parse_args()
    lines = args.demo_log.read_text(encoding="utf8").splitlines()
    url = f"http://{args.addr}:8765"
    if not lines[0].startswith("Demo "+url+" ") or not lines[1].startswith("Temporary demo code "):
        parser.error("Expected the current lan_demo output")
    call = client(url,lines[1].split()[-1])
    call("status")
    with JoinServer(args.addr,call) as server:
        print(f"http://{server.host}/#{server.gateway.code}",flush=True)
        timer = threading.Timer(3600,server.shutdown)
        timer.daemon = True
        timer.start()
        server.serve_forever()
