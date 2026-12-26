import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import build_opener,ProxyHandler,Request
from urllib.error import HTTPError
from cluster import Queue
from join import Gateway, JoinServer, Problem


class JoinTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        queue=Queue(Path(tmp.name)/"jobs.sqlite",
                    [dict(id=str(i),kind="demo") for i in range(3)])
        self.queue=queue
        self.g=Gateway(lambda action,**kw:queue.run(action,kw))

    def test_join(self):
        def join(ip,name):
            return self.g.tick(ip,dict(name=name,code=self.g.code))
        with self.assertRaises(Problem):
            self.g.tick("a",dict(name="mac",code="wrong"))
        self.assertRaises(Problem,join,"a","desktop")
        job=self.queue.run("claim",dict(worker="desktop"))
        a=join("a","mac")
        self.assertRaises(Problem,join,"a","laptop")
        self.assertRaises(Problem,join,"b","mac")
        b=join("b","laptop")
        ack=dict(name="mac",session=a["session"],ack=a["task"])
        self.assertRaises(Problem,self.g.tick,"b",ack)
        self.assertEqual(self.g.tick("a",ack)["done"],0)
        self.queue.run("finish",dict(id=job["case"]["id"],ticket=job["ticket"],result=True))
        with patch("join.time.monotonic",return_value=self.g.members["laptop"]["ready"]+2):
            self.assertEqual(self.g.tick("a",ack)["done"],2)
            self.assertEqual(self.g.tick("a",ack)["done"],2)
            result=self.g.tick("b",dict(name="laptop",session=b["session"],ack=b["task"]))
            self.assertEqual(result["state"],"done")
            self.assertEqual(result["workers"],dict(desktop=1,mac=1,laptop=1))

    def test_http(self):
        with JoinServer("127.0.0.1",self.g.call,0) as s:
            t=threading.Thread(target=s.serve_forever)
            t.start()
            try:
                opener=build_opener(ProxyHandler({}))
                url="http://"+s.host
                for path in ["/","/join.js"]:
                    with opener.open(url+path,timeout=3) as r:
                        self.assertNotIn(s.gateway.code.encode(),r.read())
                for path in ["/state","/results.json","/cluster.py"]:
                    with self.assertRaises(HTTPError):
                        opener.open(url+path,timeout=3)
                with self.assertRaises(HTTPError):
                    opener.open(Request(url+"/tick",b"{}"),timeout=3)
                self.assertFalse(s.verify_request(None,("192.168.1.2",1)))
            finally:
                s.shutdown()
                t.join()
