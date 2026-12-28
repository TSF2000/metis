import threading
from http.server import ThreadingHTTPServer
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import json
from arena_host import prepare, serve
from arena_jobs import jobs, report, run, validate
from real import NETWORK, MODELS


def fixture(c):
    games = [dict(pair=c["pair"], opening=c["opening"], white=w, black=b,
                  reason="unfinished", result="*", trace=[
                      dict(side="w", move="e4e5", elapsed_ms=900, remaining_ms=[12100, 12000]),
                      dict(side="b", move="g8f6", elapsed_ms=800, remaining_ms=[12100, 12200])])
             for w, b in [("native", "progressive"), ("progressive", "native")]]
    return dict(id=c["id"], engine="Stockfish 19", network=NETWORK,
                threads=1, hash_mib=64, ponder=False, platform="test", machine="test",
                model=MODELS[c["target"]], games=games)


class ArenaQueueTests(unittest.TestCase):
    def test_whitelist(self):
        self.assertEqual([c["target"] for c in jobs(True)], ["laptop", "mac", "laptop", "mac", "laptop"])
        with patch("arena_jobs.start_engines") as start:
            case = jobs()[0]
            for role, c in [("mac", case), ("desktop", case), ("laptop", dict(case, base_ms=1)),
                            ("laptop", dict(case, opening=[]))]:
                with self.assertRaises(ValueError):
                    run(role, c)
            start.assert_not_called()

    def test_pair_only(self):
        c = jobs()[0]
        for key, value in [("network", "bad"), ("games", fixture(c)["games"][:1]),
                           ("threads", 2), ("model", "other")]:
            result = fixture(c)
            result[key] = value
            with self.assertRaises(ValueError):
                validate(c, result)
        for key, value in [("pair", 2), ("opening", []), ("white", "native"), ("result", "1-0")]:
            result = fixture(c)
            result["games"][1][key] = value
            with self.assertRaises(ValueError):
                validate(c, result)

    def test_restart(self):
        with TemporaryDirectory() as tmp, patch("arena.Engine") as engine:
            path = Path(tmp)/"arena"
            q, n = prepare(path, False, False)
            self.assertEqual(n, 2)
            with self.assertRaisesRegex(FileExistsError, "--resume"):
                prepare(path, False, False)
            self.assertEqual(q.run("claim", dict(worker="desktop"), 0)["state"], "wait")
            for role in ("laptop", "mac"):
                job = q.run("claim", dict(worker=role), 1)
                c = job["case"]
                self.assertEqual(c["target"], role)
                data = dict(ticket=job["ticket"], id=c["id"], result=fixture(c))
                self.assertTrue(q.run("finish", data, 2)["ok"])
                self.assertTrue(q.run("finish", data, 3)["ok"])
                q, n = prepare(path, False, True)
            from arena_progress import Journal, annotate
            journal = Journal(q.path)
            journal.claim(job, role)
            results = report(annotate(q.path, q.run("export", {})))
            self.assertEqual(results["overall"]["native"]["unfinished"], 4)
            self.assertEqual(results["workers"]["mac"]["pairs"], 1)
            with self.assertRaises(ValueError):
                prepare(path, True, True)
            ready = threading.Event()

            class TestUI(ThreadingHTTPServer):
                def __init__(self, address, handler):
                    super().__init__(("127.0.0.1", 0), handler)

                def serve_forever(self):
                    nonlocal ui
                    ui = self
                    ready.set()
                    super().serve_forever()

            ui = None
            with patch("arena_host.PrivateServer") as server, patch("arena_host.ThreadingHTTPServer", TestUI):
                host = threading.Thread(target=serve, args=("192.168.1.20", path), kwargs={"resume": True}, daemon=True)
                host.start()
                self.assertTrue(ready.wait(3))
                url = f"http://127.0.0.1:{ui.server_port}"

                def api(route, data=None):
                    req = Request(url+route, None if data is None else json.dumps(data).encode(),
                                  {"Origin": url, "Content-Type": "application/json"})
                    with build_opener(ProxyHandler({})).open(req, timeout=3) as response:
                        return json.load(response)
                try:
                    for _ in range(100):
                        state = api("/state")
                        if "close_id" in state:
                            break
                        ui.close_requested.wait(.02)
                    self.assertEqual(state["overall"], results["overall"])
                    with self.assertRaises(HTTPError) as stale:
                        api("/close", {"close_id": "previous"})
                    self.assertEqual(stale.exception.code, 409)
                    self.assertEqual(api("/results.json"), results["rows"])
                    self.assertEqual(results["rows"][1]["runs"][0]["worker"], "mac")
                    self.assertEqual(api("/state")["done"], 2)
                    self.assertTrue(api("/close", {"close_id": state["close_id"]})["ok"])
                    host.join(3)
                    self.assertFalse(host.is_alive())
                finally:
                    ui.close_requested.set()
                    host.join(3)
                server.assert_not_called()
            self.assertEqual(json.loads((path/"results.json").read_text("utf8")), results)
            engine.assert_not_called()

class PairingTests(unittest.TestCase):
    def test_reuse_and_rotate(self):
        from arena_host import pairing_key
        with TemporaryDirectory() as tmp:
            key = Path(tmp)/"private"/"arena.key"
            first = pairing_key(key)
            self.assertEqual(len(first),16)
            self.assertEqual(first,pairing_key(key))
            self.assertNotEqual(first,pairing_key(key,True))
            key.write_text("bad","ascii")
            with self.assertRaises(ValueError):
                pairing_key(key)

    def test_single_host(self):
        from arena_host import ThreadingHTTPServer as ExclusivePanel, Panel
        with ExclusivePanel(("127.0.0.1",0),Panel) as server:
            with self.assertRaises(OSError):
                with ThreadingHTTPServer(server.server_address, Panel):
                    pass
