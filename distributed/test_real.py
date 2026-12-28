"""Offline queue and browser pairing checks, without LAN exposure."""
import tempfile
import unittest
from pathlib import Path
from threading import Thread
from http.client import HTTPConnection
from unittest.mock import patch
from cluster import Queue, ThreadingHTTPServer
from real import manifest, run, validate
from real_node import Pair


class RealTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.q = Queue(Path(folder.name)/"q.sqlite",manifest("mac")+manifest("laptop"),validate)

    def test_calibration(self):
        ids = set()
        for role in ("desktop", "laptop", "mac"):
            jobs = manifest(role)
            self.assertEqual(len(jobs), 2)
            for job, reference in zip(jobs, manifest("desktop")):
                self.assertEqual(job["target"], role)
                self.assertEqual(job["kind"], "calibration")
                self.assertEqual((job["threads"], job["hash_mib"]), (1, 64))
                self.assertEqual(job, dict(reference, id=job["id"], target=role))
                ids.add(job["id"])
            self.assertNotEqual(jobs[0]["fen"], jobs[1]["fen"])
        self.assertEqual(len(ids), 6)

    def test_guarded_runner(self):
        from arena_jobs import configured, run as play
        from real import NETWORK
        case, = configured(dict(pairs=1, base=600, inc=0, limit=400, guard=True, openings=[0]))
        with patch("arena_jobs.start_engines") as start, patch("arena_jobs.play_pair") as pair:
            for invalid in (dict(case, threads=13), dict(case, base_ms=600001), dict(case, ponder=True)):
                with self.assertRaises(ValueError):
                    play("laptop", invalid)
            start.assert_not_called()
            engine = start.return_value["w"]
            engine.identity, engine.network = "Stockfish 19", NETWORK
            with patch("arena_jobs.validate"):
                self.assertTrue(play("laptop", case)["guard"])
            self.assertTrue(pair.call_args.kwargs["guard"])

    def test_pinning(self):
        def claim(name,t):
            return self.q.run("claim",dict(worker=name),t)
        job = claim("mac",1)
        self.assertEqual(job["case"]["target"],"mac")
        self.assertEqual(claim("mac",2)["state"],"wait")
        self.assertEqual(claim("desktop",65)["state"],"wait")
        self.assertEqual(claim("laptop",66)["case"]["target"],"laptop")
        with self.assertRaises((KeyError,ValueError)):
            self.q.run("finish",dict(id=job["case"]["id"],ticket=job["ticket"],result={}),4)
        self.assertRaises(ValueError,run,"mac",dict(job["case"],threads=8))
        self.assertRaises(ValueError,run,"mac",dict(job["case"],moves=["quit"]))
        self.assertEqual(self.q.run("status",{})["counts"].get("done",0),0)

    def test_pair(self):
        with ThreadingHTTPServer(("127.0.0.1",0),Pair) as ui:
            ui.route = "/test"
            ui.host = f"127.0.0.1:{ui.server_port}"
            ui.role = "mac"
            Thread(target=ui.serve_forever,daemon=True).start()
            try:
                def request(method,path,headers=None,body="ip=127.0.0.1&code=0"):
                    conn = HTTPConnection(ui.host,timeout=3)
                    conn.request(method,path,body if method=="POST" else None,headers or {})
                    reply = conn.getresponse()
                    data = reply.read().decode()
                    conn.close()
                    return reply.status,data
                self.assertIn("配对码",request("GET","/test")[1])
                self.assertEqual(request("GET","/")[0],404)
                self.assertEqual(request("POST","/test")[0],403)
                self.assertIn("失败",request("POST","/test",{"Origin":"http://"+ui.host})[1])
                with patch("real_node.client") as client:
                    status, msg = request("POST","/test",{"Origin":"http://"+ui.host},
                                          "ip=192.168.1.20&code=1234567890abcdef")
                    self.assertIn("已配对",msg)
                    self.assertEqual(status,200)
                    client.return_value.assert_called_once_with("status")
                    self.assertIs(ui.call,client.return_value)
                ui.arena = True
                headers = {"Origin": "http://"+ui.host}
                body = "ip=192.168.1.20&code=1234567890ABCDEF"
                with patch("arena_worker.Connection") as connect:
                    connection = connect.return_value
                    connection.return_value = {"protocol": 2}
                    self.assertIn("不匹配", request("POST", "/test", headers, body)[1])
                    connection.close.assert_called_once()
                    connection.return_value = {"protocol": 3}
                    self.assertIn("已配对", request("POST", "/test", headers, body)[1])
                    connect.assert_called_with("192.168.1.20", "1234567890abcdef")
                    self.assertIs(ui.call, connection)
            finally:
                ui.shutdown()
