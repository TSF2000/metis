from contextlib import closing
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from arena_host import prepare, PersistentAPI, finalize
from arena_session import Session
from arena_worker import Connection, limits
from test_arena_queue import fixture


class SessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"one"
        self.make = lambda p, full: prepare(p, full, False, True)[0]
        self.s = Session(self.make(self.path, False), self.path, False, self.make)
        self.info = dict(cpu=12, free=16384)

    def change(self, op, scope="desktop", **kw):
        self.s.control(dict(round=self.s.round, op=op, scope=scope, **kw))

    def test_guard_requires_updated_worker(self):
        from arena_jobs import validate
        full = dict(pairs=1, base=12, inc=1, limit=2, openings=[0], guard=True)
        self.change("next", full=full)
        self.assertTrue(self.s.state()["guard"])
        data = dict(worker="mac", protocol=3, hardware=self.info)
        self.assertEqual(self.s.run("claim", data)["state"], "wait")
        data["hardware"] = dict(self.info, guard=True)
        case = self.s.run("claim", data)["case"]
        self.assertEqual(case["kind"], "arena-v4")
        result = fixture(case)
        result.update(threads=case["threads"], hash_mib=case["hash_mib"])
        with self.assertRaises(ValueError):
            validate(case, result)
        validate(case, dict(result, guard=True))

    def test_old_worker_does_not_block_guarded_slots(self):
        self.change("next", full=dict(pairs=2, base=12, inc=1, limit=2, openings=[0], guard=True))
        old = dict(worker="mac", protocol=3, hardware=self.info)
        self.assertEqual(self.s.run("claim", old)["state"], "wait")
        self.s.rates["mac"] = 100
        for _ in range(2):
            job = self.s.local("claim", worker="desktop", hardware=dict(self.info, guard=True))
            self.assertEqual(job["state"], "run")

    def test_incomplete_history_is_skipped(self):
        folder = self.path.parent/"broken"
        folder.mkdir()
        (folder/"manifest.json").write_text("[]")
        (folder/"results.json").write_text(
            '{"rows":[{"case":{"kind":"arena-v3","base_ms":12000,"increment_ms":1000}}],'
            '"overall":{},"workers":{}}')
        self.assertEqual(self.s.state()["history"], [])

    def test_limits(self):
        self.assertEqual(limits(self.info), (2,5,1024))
        self.assertEqual(limits(dict(cpu=2, free=0), 4), (1,1,64))
        self.assertEqual(limits(dict(cpu=4, free=2200), 4), (1,3,128))

    def test_revoke(self):
        def claim():
            return self.s.local("claim", worker="desktop", hardware=self.info)
        self.change("settings", values=[2,3,256])
        a, b = claim(), claim()
        self.assertEqual(claim()["state"], "wait")
        self.assertEqual(b["case"]["threads"], 3)
        with self.assertRaises(ValueError):
            self.change("settings", values=[1,1,64])
        with self.assertRaises(ValueError):
            self.change("cancel", id="pair-1", attempt=2)
        self.change("cancel", id="pair-1", attempt=1)
        self.assertFalse(self.s.local("renew", id="pair-1", ticket=a["ticket"])["ok"])
        self.assertTrue(self.s.local("renew", id="pair-2", ticket=b["ticket"])["ok"])
        self.assertEqual(claim()["state"], "wait")
        c = self.s.run("claim", dict(worker="mac", protocol=3, hardware=self.info))
        self.assertEqual(c["case"]["target"], "mac")
        self.assertEqual(c["case"]["id"], "pair-1")
        self.assertFalse(self.s.local("finish", id="pair-1", ticket=a["ticket"], result={})["ok"])
        self.change("disconnect")
        self.assertEqual(claim()["state"], "disconnect")
        self.change("connect")
        self.change("pause", paused=False)
        self.assertEqual(claim()["case"]["id"], "pair-2")
        q = prepare(self.path, False, True, True)[0]
        restored = Session(q, self.path, True, self.make)
        self.assertEqual(restored.settings["desktop"], (2,3,256))
        self.assertEqual(restored.state()["running"], 0)

    def test_persistent(self):
        with ThreadingHTTPServer(("127.0.0.1",0), PersistentAPI) as api:
            api.auth = "Bearer test"
            api.queue = self.s
            threading.Thread(target=api.serve_forever,daemon=True).start()
            try:
                with closing(Connection("127.0.0.1","test",api.server_port)) as call:
                    self.assertTrue(call("status")["persistent"])
                    sock = call.sock
                    self.assertIsNotNone(sock)
                    def claim():
                        return call("claim", worker="mac", protocol=3, hardware=self.info)
                    for _ in range(2):
                        job = claim()
                        c = job["case"]
                        result = dict(fixture(c), threads=c["threads"], hash_mib=c["hash_mib"])
                        self.assertTrue(call("finish", id=c["id"], ticket=job["ticket"], result=result)["ok"])
                    self.assertEqual(claim()["state"], "wait")
                    self.s.final = dict(overall=finalize(self.path,self.s.queue,2))
                    self.change("next",full=True)
                    self.assertTrue(claim()["case"]["full"])
                    self.assertIs(call.sock,sock)
                    self.s.closing = True
                    self.assertTrue(call("status")["persistent"])
                    self.assertEqual(claim()["state"], "done")
            finally:
                api.shutdown()

    def test_stop_and_resume(self):
        def claim():
            return self.s.local("claim", worker="desktop", hardware=self.info)

        old = self.s.round
        a, b = claim(), claim()
        c = a["case"]
        result = dict(fixture(c), threads=c["threads"], hash_mib=c["hash_mib"])
        self.assertTrue(self.s.local("finish", id=c["id"], ticket=a["ticket"], result=result)["ok"])
        self.change("stop")
        state = self.s.state()
        self.assertTrue(state["paused"] and state["stopped"])
        self.assertEqual((state["done"], state["running"]), (1, 0))
        key = dict(id=b["case"]["id"], ticket=b["ticket"])
        self.assertFalse(self.s.local("renew", **key)["ok"])
        self.assertFalse(self.s.local("finish", result={}, **key)["ok"])
        self.assertEqual(claim()["state"], "wait")
        with self.assertRaises(ValueError):
            self.s.control(dict(round=old, op="pause",scope="",paused=False))
        self.change("pause","",paused=False)
        self.assertEqual(claim()["case"], b["case"])
        self.assertFalse(self.s.state()["stopped"])

    def test_controls_over_http(self):
        import json
        from panel import Panel
        from http.client import HTTPConnection
        with ThreadingHTTPServer(("127.0.0.1", 0), Panel) as ui:
            ui.session = self.s
            threading.Thread(target=ui.serve_forever, daemon=True).start()
            try:
                ui.close_requested = threading.Event()
                def request(data=None, path="/arena"):
                    with closing(HTTPConnection("127.0.0.1", ui.server_port, timeout=3)) as c:
                        if data is None:
                            c.request("GET", "/state")
                        else:
                            c.request("POST", path, json.dumps(data), {
                                "Origin": f"http://127.0.0.1:{ui.server_port}",
                                "Content-Type": "application/json"})
                        response = c.getresponse()
                        self.assertEqual(response.status, 200)
                        return json.loads(response.read())

                state = request()
                self.assertEqual(len(state["nodes"]), 3)
                def control(op, role, **kw):
                    return request(dict(round=state["round"], op=op, scope=role, **kw))
                control("pause", "", paused=True)
                self.s.run("claim", dict(worker="mac",protocol=3,hardware=self.info))
                control("pause", "", paused=False)
                local = lambda: self.s.local("claim", worker="desktop",hardware=self.info)
                local()
                self.assertEqual(local()["state"], "wait")
                control("cancel","desktop",id="pair-1",attempt=1)
                self.assertEqual(request()["running"], 0)
                self.assertEqual(self.s.run("claim", dict(worker="mac",protocol=3,hardware=self.info))["case"]["id"],"pair-1")
                request(dict(round=state["round"], op="stop"), "/close")
                self.assertTrue(ui.close_requested.is_set())
                self.assertEqual(self.s.state()["running"], 0)
                self.assertEqual(local()["state"], "done")
            finally:
                ui.shutdown()

    def test_recovery_after_reassignment_and_restart(self):
        from copy import deepcopy
        from arena_worker import Task
        from arena_progress import annotate
        job = self.s.local("claim", worker="desktop", hardware=self.info)
        task = Task(job,self.s.local)
        games = fixture(job["case"])["games"]
        partial = [games[0], dict(games[1], reason="playing",trace=games[1]["trace"][:1])]
        task.publish(partial,"board")
        task.on_info("info depth 18 nodes 41234 nps 500000")
        self.s.local("renew", **task.key, info=task.info)
        view = self.s.state()["tasks"]["pair-1"]
        self.assertEqual((view["game"],view["ply"],view["info"]["depth"]), (2,1,18))
        bad = deepcopy(partial)
        bad[-1]["trace"][0]["move"] = "e4f5"
        with self.assertRaises(ValueError):
            task.publish(bad,"changed")
        self.change("cancel",id="pair-1",attempt=1)
        self.assertFalse(self.s.local("renew",**task.key,save={})["ok"])
        self.assertFalse(self.s.local("finish", **task.key, result={})["ok"])
        q = prepare(self.path, False, True, True)[0]
        s = Session(q,self.path,True,self.make)
        new = s.run("claim",dict(worker="mac",hardware=self.info,protocol=3))
        self.assertEqual(new["saved"],partial)
        c = new["case"]
        result = dict(fixture(c),threads=c["threads"],hash_mib=c["hash_mib"])
        self.assertTrue(s.run("finish",dict(id=c["id"],ticket=new["ticket"],result=result))["ok"])
        rows = annotate(q.path,q.run("export",{}))
        self.assertEqual([r["worker"] for r in rows[0]["runs"]],["desktop","mac"])

    def test_hang_and_custom(self):
        settings = dict(pairs=3,base=60,inc=2,limit=80,openings=[3,1])
        self.change("next",full=settings)
        job = self.s.local("claim",worker="desktop",hardware=self.info)
        self.assertEqual(job["case"]["base_ms"],60000)
        self.s.journal.live["pair-1"]["changed"] -= 100
        self.assertFalse(self.s.local("renew",id="pair-1",ticket=job["ticket"])["ok"])
        self.assertEqual(self.s.state()["running"],0)
        self.assertEqual(prepare(self.s.folder,False,True,True)[1],3)
        self.assertEqual(self.s.run("claim",dict(worker="mac",hardware=self.info,protocol=3))["case"]["id"],"pair-1")
