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
            finally:
                ui.shutdown()
