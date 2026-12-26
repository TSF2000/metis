"""Short-lived three-machine smoke test. No chess engines are started."""
from collections import Counter
from contextlib import closing
import ipaddress
import json
from pathlib import Path
import secrets
import sqlite3
import sys
import threading
import time

from cluster import Queue, Handler, ThreadingHTTPServer, client, work
from panel import Panel, pause, snapshot
from join import JoinServer


class DemoServer(ThreadingHTTPServer):
    def verify_request(self, request, address):
        return ipaddress.ip_address(address[0]) in self.network


def main(addr):
    network = ipaddress.ip_interface(addr + "/24").network
    if not network.is_private:
        raise ValueError("Private address required")
    folder = Path(__file__).resolve().parent.parent / ".local"
    folder.mkdir(exist_ok=True)
    path = folder / time.strftime("lan-%Y%m%d-%H%M%S.sqlite")
    if path.exists():
        raise FileExistsError(path)
    jobs = Queue(path, [dict(id=f"demo-{n:03}", kind="demo") for n in range(180)])
    token = secrets.token_hex(16)
    url = f"http://{addr}:8765"
    with closing(sqlite3.connect(path)) as db, DemoServer((addr,8765), Handler) as api, \
            ThreadingHTTPServer(("127.0.0.1",8766), Panel) as ui, \
            JoinServer(addr, client(url,token)) as join:
        api.network = network
        api.auth = "Bearer " + token
        api.queue = jobs
        ui.uri = path.as_uri()+"?mode=rw"
        with db:
            pause(db, dict(scope="", paused=True))
        stop = threading.Event()
        for server in (api, ui, join):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        threading.Thread(target=work, args=(client(url, token), "desktop", stop), daemon=True).start()
        print("Demo", url, path, flush=True)
        print("Temporary demo code", token, flush=True)
        print(f"Join http://{join.host}/#{join.gateway.code}", flush=True)
        deadline = time.monotonic()+3600
        waiting = True
        try:
            while time.monotonic() < deadline:
                with db:
                    state = snapshot(db,time.time())
                if waiting:
                    live = {n["name"] for n in state["nodes"] if n["age"] < 10}
                    if not state["paused"]:
                        waiting = False
                    elif {"desktop","laptop","mac"} <= live:
                        with db:
                            pause(db, dict(scope="", paused=False))
                        waiting = False
                if state["done"] == state["total"]:
                    rows = jobs.run("export", {})
                    valid = all(r["result"] == dict(simulated=True,id=r["case"]["id"]) for r in rows)
                    counts = Counter(r["worker"] for r in rows)
                    passed = valid and set(counts)=={"desktop","mac","laptop"}
                    report = dict(passed=passed, counts=counts, retries=state["retries"])
                    path.with_suffix(".json").write_text(json.dumps(report),encoding="utf8")
                    print(report, flush=True)
                    time.sleep(6)
                    api.shutdown()
                    time.sleep(900)
                    break
                time.sleep(1)
        finally:
            stop.set()
            join.shutdown()
            api.shutdown()
            ui.shutdown()


if __name__ == "__main__":
    main(sys.argv[1])
