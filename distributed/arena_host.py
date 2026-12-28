"""Persistent LAN arena with optional desktop participation."""
import argparse
from contextlib import ExitStack
import ipaddress
import json
from pathlib import Path
import secrets
import socket
import re
from tempfile import NamedTemporaryFile
import threading
import time

from cluster import Queue, ThreadingHTTPServer as HTTPServer
from panel import Panel
from real_host import API, PrivateServer as LANServer
from arena_jobs import jobs, report, validate, run
from arena_session import Session
from arena_worker import dispatch
from arena_progress import annotate


KEY_PATH = Path(__file__).resolve().parents[1]/".local"/"arena-pair.key"


def pairing_key(path=KEY_PATH, rotate=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if rotate or not path.exists():
        # Only the host holding both ports may create or rotate this file.
        with NamedTemporaryFile("w", encoding="ascii", dir=path.parent, delete=False) as f:
            f.write(secrets.token_hex(8))
        Path(f.name).replace(path)
    key = path.read_text("ascii").strip()
    if not re.fullmatch("[a-f0-9]{16}", key):
        raise ValueError("配对码文件异常，请使用 --rotate-key 重新生成。")
    return key


class Exclusive:
    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class ThreadingHTTPServer(Exclusive, HTTPServer):
    pass


class PrivateServer(Exclusive, LANServer):
    pass


class PersistentAPI(API):
    protocol_version = "HTTP/1.1"


def prepare(folder, full, resume, dynamic=False):
    config = folder / "settings.json"
    if resume and config.is_file():
        full = json.loads(config.read_text("utf8"))
    cases = jobs(full)
    manifest = folder / "manifest.json"
    path = folder / "jobs.sqlite"
    if resume:
        if not path.is_file() or json.loads(manifest.read_text("utf8")) != cases:
            raise ValueError("Missing queue or different arena settings")
    else:
        try:
            folder.mkdir(parents=True)
        except FileExistsError:
            raise FileExistsError(
                f"{folder} 已存在，未覆盖。新一轮请换新目录。"
                "续跑或重新导出原报告，请在原命令末尾加 --resume。"
            ) from None
        if isinstance(full, dict):
            config.write_text(json.dumps(full), "utf8")
        manifest.write_text(json.dumps(cases, indent=2), "utf8")
    return Queue(path, cases, validate, {} if dynamic else None), len(cases)


def finalize(folder, queue, count):
    rows = annotate(queue.path, queue.run("export", {}))
    if len(rows) != count:
        raise ValueError("Incomplete run")
    results = report(rows)
    tmp = folder / "results.json.tmp"
    tmp.write_text(json.dumps(results, ensure_ascii=False, indent=2), "utf8")
    tmp.replace(folder / "results.json")
    print("Completed pairs:", count, results["overall"], flush=True)
    return results["overall"]


def serve(addr, folder, full=False, resume=False, desktop=False, paused=False, rotate=False):
    ip = ipaddress.IPv4Address(addr)
    if not any(ip in ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("Select a private LAN IPv4")
    with ExitStack() as stack:
        ui = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 8766), Panel))
        queue, count = prepare(folder, full, resume, dynamic=True)
        ui.uri = queue.path.resolve().as_uri()+"?mode=rw"
        ui.experiment = "实战换色" if full or (folder/"settings.json").is_file() else "实战短测"
        ui.close_requested = threading.Event()
        if queue.run("status", {})["counts"]["done"] == count:
            ui.report_path = queue.path
            ui.final_state = dict(overall=finalize(folder, queue, count), close_id=secrets.token_hex(16))
        else:
            api = stack.enter_context(PrivateServer((addr, 8765), PersistentAPI))
            token = pairing_key(rotate=rotate)
            session = ui.session = Session(queue, folder, resume,
                lambda path, mode: prepare(path, mode, False, dynamic=True)[0])
            if not desktop:
                session.disabled.add("desktop")
            if paused:
                session.control(dict(op="pause", round=session.round, scope="", paused=True))
            api.network = ipaddress.ip_interface(addr+"/24").network
            api.auth = "Bearer "+token
            api.queue = session
            threading.Thread(target=api.serve_forever, daemon=True).start()
            stack.callback(api.shutdown)
            print("Pair:", addr, token, flush=True)
            stop = threading.Event()
            worker = threading.Thread(target=dispatch, args=(session.local, "desktop", stop, run), daemon=True)
            worker.start()
            stack.callback(worker.join, 8)
            stack.callback(stop.set)

        threading.Thread(target=ui.serve_forever, daemon=True).start()
        stack.callback(ui.shutdown)
        print("Panel: http://127.0.0.1:8766/", folder, flush=True)
        while not ui.close_requested.wait(1):
            if hasattr(ui, "session"):
                with session.lock:
                    if session.final:
                        continue
                    counts = session.queue.run("status", {})["counts"]
                    if not counts["pending"] and not counts["running"]:
                        overall = finalize(session.folder, session.queue, counts["done"])
                        session.history_cache = (0, [])
                        session.journal.log("结果已保存")
                        session.final = dict(overall=overall, close_id=secrets.token_hex(16))
                        print("结果已保存，节点待命。可从面板启动下一轮。", flush=True)
        if hasattr(ui, "session"):
            time.sleep(7)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--bind", required=True)
    parser.add_argument("--desktop", action="store_true", help="Enable desktop at startup")
    parser.add_argument("--paused", action="store_true", help="Select nodes before dispatch")
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--rotate-key", action="store_true", help="Replace the saved LAN pairing code")
    args = parser.parse_args()
    try:
        serve(args.bind, args.folder, args.full, args.resume, args.desktop, args.paused, args.rotate_key)
    except KeyboardInterrupt:
        pass
    except OSError as error:
        if getattr(error,"winerror",None) in (10048,10013) or error.errno == 98:
            parser.exit(2,"无法独占 8765 或 8766 端口。请检查已有主机窗口和端口占用，勿重复启动。\n")
        parser.exit(2, f"{error}\n")
    except ValueError as error:
        parser.exit(2, f"{error}\n")
