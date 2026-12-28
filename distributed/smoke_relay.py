"""Offline release check: transfer game two between packaged clients over loopback."""
import argparse
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from zipfile import ZipFile

from arena_host import prepare, finalize, PersistentAPI
from arena_jobs import PATHS
from arena_session import Session


CLIENT = """
import os,sys,threading
from arena_worker import Connection, dispatch
from arena_jobs import run
if sys.argv[3] == "mock":
    import arena
    from arena_jobs import NETWORK
    from types import SimpleNamespace
    from unittest.mock import Mock
    line = arena.read_openings()[0] + ["e4d5", "e6d5"]
    def position(moves):
        assert list(moves) == line[:len(moves)]
        side = "wb"[len(moves) % 2]
        return SimpleNamespace(side=side, fen="mock "+side, key=moves,
                               legal=line[len(moves):len(moves)+1], result=lambda previous: "")
    arena.Engine = lambda *a, **kw: Mock(identity="Stockfish 19", network=NETWORK, position=position)
call=Connection("127.0.0.1",os.environ["SMOKE_TOKEN"],int(sys.argv[2]))
assert call("status")["protocol"]==3
dispatch(call,sys.argv[1],threading.Event(),run)
"""


class RelaySession(Session):
    checkpoint = None

    def run(self, action, data, local=False):
        with self.lock:
            reply = super().run(action, data, local)
            games = data.get("save", {}).get("games", [])
            if (self.checkpoint is None and reply.get("ok") and len(games) == 2
                    and len(games[1]["trace"]) == 1):
                self.checkpoint = games
                self.control(dict(op="cancel", scope="laptop", round=self.round,
                                  id="pair-1", attempt=1))
                return dict(ok=False)
            return reply


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true", help="Use scripted moves without an engine")
    parser.add_argument("--package", type=Path, default=Path(__file__).with_name("ArenaNode.zip"))
    args = parser.parse_args()
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        with ZipFile(args.package) as archive:
            if archive.testzip():
                raise RuntimeError("Broken package")
            archive.extractall(root)
        folder = root/"round"
        config = dict(pairs=1,base=12,inc=1,limit=2,openings=[0])
        queue,_ = prepare(folder,config,False,True)
        session = RelaySession(queue,folder,True,None)
        api = stack.enter_context(ThreadingHTTPServer(("127.0.0.1",0),PersistentAPI))
        token = secrets.token_hex(8)
        api.auth = "Bearer "+token
        api.queue = session
        threading.Thread(target=api.serve_forever,daemon=True).start()
        stack.callback(api.shutdown)
        clients = []

        def start(role):
            child = subprocess.Popen([sys.executable,"-B","-X","utf8","-c",CLIENT,role,str(api.server_port),
                                      "mock" if args.mock else "engine"],
                cwd=root/"ChessNode", env=dict(os.environ, METIS_ENGINE=str(PATHS["desktop"]),SMOKE_TOKEN=token))
            clients.append(child)

        saved = None
        try:
            start("laptop")
            deadline = time.monotonic()+75
            while time.monotonic()<deadline:
                time.sleep(.1)
                if any(p.poll() is not None for p in clients):
                    raise RuntimeError("Worker quit early")
                with session.lock:
                    state = session.state()
                    if state["done"]:
                        break
                    if saved is None and session.checkpoint is not None:
                        saved = session.checkpoint
                        start("mac")
            else:
                raise TimeoutError("No completed relay")
            finalize(folder,queue,1)
            row = json.loads((folder/"results.json").read_text("utf8"))["rows"][0]
            games = row["result"]["games"]
            assert saved and games[0]==saved[0] and games[1]["trace"][0]==saved[1]["trace"][0]
            assert [r["worker"] for r in row["runs"]]==["laptop","mac"]
            assert row["runs"][1]["restored"] and row["runs"][1]["plies"]==3
            print("Relay OK. Three plies preserved, fourth played by second worker.")
        finally:
            session.closing = True
            for child in clients:
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.terminate()
                    child.wait()
            if any(p.returncode for p in clients) and sys.exc_info()[0] is None:
                raise RuntimeError("Worker failed to shut down cleanly")


if __name__=="__main__":
    main()
