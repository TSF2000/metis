import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError

from cluster import Queue
from panel import Panel, ThreadingHTTPServer


class PanelTests(unittest.TestCase):
    def test_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"test.sqlite"
            q = Queue(path, [{"id":str(i)} for i in range(3)])
            with ThreadingHTTPServer(("127.0.0.1",0),Panel) as server:
                server.uri = path.as_uri()+"?mode=rw"
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                try:
                    url = "http://127.0.0.1:"+str(server.server_port)
                    def api(route="/state", data=None, origin=url):
                        req = Request(url+route, None if data is None else json.dumps(data).encode(),
                                      {"Origin":origin, "Content-Type":"application/json"})
                        with build_opener(ProxyHandler({})).open(req,timeout=3) as resp:
                            return json.load(resp)
                    def claim(name):
                        return q.run("claim",dict(worker=name))
                    with self.assertRaises(HTTPError) as early:
                        api("/close", {})
                    self.assertEqual(early.exception.code, 409)
                    job = claim("desktop")
                    stop = dict(scope="",paused=True)
                    with self.assertRaises(HTTPError) as error:
                        api("/pause",stop,"http://example.org")
                    self.assertEqual(error.exception.code,403)
                    api("/pause",stop)
                    self.assertEqual(claim("mac")["state"],"wait")
                    self.assertEqual(api()["running"],1)
                    self.assertTrue(q.run("finish",dict(id="0",ticket=job["ticket"],result=123))["ok"])
                    api("/pause",dict(scope="mac",paused=True))
                    api("/pause",dict(scope="",paused=False))
                    self.assertEqual(claim("mac")["state"],"wait")
                    self.assertEqual(claim("desktop")["state"],"run")
                    api("/pause",dict(scope="mac",paused=False))
                    self.assertEqual(claim("mac")["state"],"run")
                    state = api()
                    self.assertEqual((state["done"],state["running"],sum(state["buckets"])),(1,2,1))
                    self.assertEqual(api("/results.json")[0]["result"],123)
                finally:
                    server.shutdown()
                    thread.join()


if __name__ == "__main__":
    unittest.main()
