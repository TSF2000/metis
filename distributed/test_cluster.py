import tempfile
import unittest
from pathlib import Path
from threading import Thread, Event, Barrier
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError

import cluster as c


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'test.sqlite'

    def test_recovery(self):
        cases = [dict(id='only')]
        q = c.Queue(self.path, cases)
        def claim(t):
            return q.run('claim', dict(worker='win'), t)
        first = dict(id='only', ticket=claim(1)['ticket'], result=1)
        self.assertTrue(q.run('renew', first, 30)['ok'])
        self.assertEqual(claim(62)['state'], 'wait')
        second = dict(first, ticket=claim(91)['ticket'])
        self.assertFalse(q.run('finish', first, 92)['ok'])
        self.assertTrue(q.run('finish', second, 92)['ok'])
        q = c.Queue(self.path, cases)
        self.assertTrue(q.run('finish', second, 201)['ok'])
        self.assertFalse(q.run('finish', dict(second, result=2), 201)['ok'])
        self.assertEqual(claim(201)['state'], 'done')
        self.assertEqual(q.run('status', {})['counts']['retries'], 1)
        self.assertRaises(ValueError, c.Queue, self.path, [dict(id='other')])
        self.assertRaises(ValueError, c.Queue, self.path, cases*2)

    def test_dynamic_capacity_retry_and_resume(self):
        cases = [dict(id=str(i), target="mac", threads=1, hash_mib=64, guard=False)
                 for i in range(3)]
        q = c.Queue(self.path, cases, capacities={"mac": 2, "desktop": 1})
        q.profiles = {"mac": dict(threads=2, hash_mib=128),
                      "desktop": dict(threads=4, hash_mib=256)}
        first = q.run("claim", dict(worker="mac"), 1)
        q.run("claim", dict(worker="mac"), 2)
        self.assertEqual(q.run("claim", dict(worker="mac"), 3)["state"], "wait")
        retry = q.run("claim", dict(worker="desktop"), 61)
        self.assertEqual(retry["case"], dict(cases[0], target="desktop", threads=4, hash_mib=256))
        self.assertFalse(q.run("renew", dict(id="0", ticket=first["ticket"]), 62)["ok"])
        restored = c.Queue(self.path, cases, capacities={})
        self.assertEqual(restored.run("status", {}, 62)["counts"]["retries"], 1)
        for changed in (cases[:-1], [dict(cases[0], guard=0), *cases[1:]]):
            with self.assertRaises(ValueError):
                c.Queue(self.path, changed, capacities={})

    def test_local(self):
        cases = [dict(id=str(i), kind='demo') for i in range(6)]
        with c.ThreadingHTTPServer(('127.0.0.1', 0), c.Handler) as server:
            server.queue = c.Queue(self.path, cases)
            server.auth = 'Bearer valid'
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                url = 'http://127.0.0.1:' + str(server.server_port)
                with self.assertRaises(HTTPError) as denied:
                    c.client(url, 'wrong')('claim', worker='bad')
                self.assertEqual(denied.exception.code, 403)
                barrier = Barrier(3, timeout=8)
                def runner(case):
                    barrier.wait()
                    return case['id']
                with ThreadPoolExecutor(3) as pool:
                    workers = [pool.submit(c.work, c.client(url,'valid'), name, Event(), runner)
                               for name in ('pc','mac','laptop')]
                    for task in workers:
                        task.result(timeout=12)
                status = c.client(url,'valid')('status')
                self.assertEqual(status['counts']['done'], 6)
                self.assertEqual(len(status['workers']), 3)
                self.assertEqual([r['result'] for r in server.queue.run('export', {})],
                                 [case['id'] for case in cases])
            finally:
                server.shutdown()
                thread.join()


if __name__ == '__main__':
    unittest.main()
