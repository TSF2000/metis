"""Private LAN host. Local mode exercises the same HTTP path with one desktop."""
import argparse
import ipaddress
import json
import secrets
import socket
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from cluster import Queue, Handler, ThreadingHTTPServer, client, work
from panel import Panel
from real import MODELS, manifest, run, validate, Engine

ROOT = Path(__file__).resolve().parent.parent


class PrivateServer(ThreadingHTTPServer):
    def verify_request(self, request, address):
        return ipaddress.ip_address(address[0]) in self.network


class API(Handler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.headers.get("Authorization") != self.server.auth:
            time.sleep(1)
        super().do_POST()


def serve(addr, local=False, full=False):
    ip = ipaddress.IPv4Address(addr)
    if not ip.is_private or ip.is_loopback != local or ip.is_unspecified:
        raise ValueError("Select private LAN IPv4")
    folder = ROOT/".local"/("pace-" + time.strftime("%Y%m%d-%H%M%S"))
    folder.mkdir(parents=True)
    jobs = [c for role in (["desktop"] if local else MODELS) for c in manifest(role,full)]
    (folder/"manifest.json").write_text(json.dumps(jobs,indent=2),"utf8")
    e = Engine("daily",(1,64),False)
    try:
        legal = {c["id"]:e.position(c["moves"],c["start"]).legal for c in jobs}
    finally:
        e.close()

    def verify(c,r):
        validate(c,r)
        if not set(r["scores"]).issubset(legal[c["id"]]):
            raise ValueError("Illegal move")

    path = folder/"jobs.sqlite"
    queue = Queue(path,jobs,verify)
    token = secrets.token_hex(8)
    stop = threading.Event()
    with ExitStack() as stack:
        api = stack.enter_context(PrivateServer((addr,0 if local else 8765),API))
        api.network = ipaddress.ip_interface(addr+"/24").network
        api.auth = "Bearer "+token
        api.queue = queue
        ui = stack.enter_context(ThreadingHTTPServer(("127.0.0.1",0 if local else 8766),Panel))
        ui.uri = path.as_uri()+"?mode=rw"
        ui.experiment = "配对实测" if full else "低负载校准"
        for server in (api,ui):
            threading.Thread(target=server.serve_forever,daemon=True).start()
            stack.callback(server.shutdown)
        if not local:
            print("Pair:",addr,token,"  Panel: http://127.0.0.1:8766/",flush=True)
        print(folder,flush=True)
        call = client(f"http://{addr}:{api.server_port}",token)
        call("status")

        def desktop():
            try:
                work(call,"desktop",stop,lambda c:run("desktop",c))
            except Exception:
                stop.set()
                raise
        worker = threading.Thread(target=desktop,daemon=True)
        worker.start()
        try:
            deadline = time.monotonic()+(180 if local else 3600)
            while time.monotonic()<deadline and not stop.wait(.5):
                rows = queue.run("export",{})
                if len(rows)==len(jobs):
                    groups = {}
                    for row in rows:
                        c,r = row["case"],row["result"]
                        role = row["worker"]
                        if role!=c["target"]:
                            raise ValueError("Wrong worker")
                        group = groups.setdefault(r["model"],{})
                        group[c["stage"]] = {a:{k:v[k] for k in ("ms","nodes","depth","best","nps")}
                                             for a,v in r["results"].items()}
                    report = dict(groups=groups,rows=rows,retries=sum(r["attempts"]-1 for r in rows))
                    (folder/"results.json").write_text(json.dumps(report,indent=2),"utf8")
                    print("Completed",len(rows),"retries",report["retries"],flush=True)
                    time.sleep(3)
                    return
            raise RuntimeError("Incomplete run. See jobs.sqlite")
        finally:
            stop.set()
            worker.join(5)


def address():
    ips = [a for a in socket.gethostbyname_ex(socket.gethostname())[2]
           if ipaddress.ip_address(a).is_private and not a.startswith(("127.","169.254."))]
    if len(ips)==1:
        return ips[0]
    print("LAN IPv4:",ips)
    return input("Host IPv4: ").strip()


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--local",action="store_true")
    parser.add_argument("--full",action="store_true")
    parser.add_argument("--bind")
    args = parser.parse_args()
    serve("127.0.0.1" if args.local else args.bind or address(),args.local,args.full)
