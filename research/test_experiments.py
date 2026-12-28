from contextlib import closing
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest

from experiments import compare, sync


class Index(unittest.TestCase):
    def test_progress_path_conflict_and_removal(self):
        with tempfile.TemporaryDirectory(dir="F:/Metis/runs") as tmp, closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            path = Path(tmp) / "demo-a" / "report.json"
            path.parent.mkdir()
            path.write_text('{"complete":false,"rows":[1,2],"overall":{"loss":3}}')
            sync(db, [path])
            self.assertEqual(sync(db, [path]), {"unchanged": 1})
            progress = db.execute("SELECT progress FROM runs").fetchone()[0]
            self.assertEqual(json.loads(progress), {"state": "partial", "rows": 2})
            with self.assertRaises(ValueError):
                sync(db, [path.with_name("other.json")])
            self.assertEqual(compare(db, "demo", "overall.loss")["mean"], 3)
            path.unlink()
            self.assertEqual(sync(db, [path]), {"missing": 1})
            self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM metrics").fetchone()[0], 0)

    def test_refresh_and_rollback(self):
        with tempfile.TemporaryDirectory(dir="F:/Metis/runs") as tmp, closing(sqlite3.connect(":memory:")) as db:
            first, second = [Path(tmp) / name / "report.json" for name in ("demo-a", "demo-b")]
            for path in (first, second):
                path.parent.mkdir()
                path.write_text('{"overall":{"loss":1,"n":2}}')
            self.assertEqual(sync(db, [first, second]), {"added": 2})
            self.assertEqual(sync(db, [first, second]), {"unchanged": 2})
            first.write_text('{"overall":{"loss":3}}')
            second.write_text('{')
            with self.assertRaises(ValueError):
                sync(db, [first, second])
            self.assertEqual(compare(db, "demo", "overall.loss")["mean"], 1)
            self.assertEqual(sync(db, [first]), {"updated": 1})
            self.assertEqual(compare(db, "demo", "overall.loss")["mean"], 2)
            self.assertEqual(compare(db, "demo", "overall.n")["count"], 1)
            self.assertEqual(first.read_text(), '{"overall":{"loss":3}}')
