"""Isolated tests for the disposable score database."""
from dataclasses import replace
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fen import START
from history import Replay
from scoring import Analysis, DEEP, FAST, Grade, Line
from score_cache import ScoreCache


class CacheTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "scores.sqlite3"
        self.exe = self.path.with_suffix(".bin")
        self.exe.write_bytes(b"engine A")
        self.game = Replay(START, "w", ("e2e4", "e7e5"), ("a", "b", "c"), "")
        self.grade = Grade(Line("d2d4", 30), Line("e2e4", -2, True, "e7e5"), FAST)

    def store(self, **changes):
        return ScoreCache(self.path, replace(self.game, **changes), self.exe)

    def test_depth_and_identity(self):
        self.assertEqual(self.store().load(), {})
        self.assertFalse(self.path.exists())
        deep = replace(self.grade, nodes=DEEP)
        self.store().save(1, deep)
        self.store().save(1, self.grade)
        self.assertEqual(self.store(human="b").load(), {1: deep})
        self.assertEqual(self.store(moves=("e2e4", "c7c5")).load(), {})
        self.assertEqual(self.store(start=START.replace("0 1", "0 2")).load(), {})
        with patch("score_cache.POLICY", 99):
            self.assertEqual(self.store().load(), {})
        self.exe.write_bytes(b"another engine")
        self.assertEqual(self.store().load(), {})

    def test_cancel_before_ui_poll(self):
        job = Analysis(self.game, [1, 2], FAST, self.store())

        def finish_one(*args):
            job.cancel.set()
            return self.grade

        with patch("scoring.Engine"), patch("scoring.evaluate", side_effect=finish_one):
            job.start()
            job.join(5)
        self.assertFalse(job.is_alive())
        self.assertEqual(self.store().load(), {1: self.grade})

    def test_corrupt_row(self):
        self.store().save(1, self.grade)
        db = sqlite3.connect(self.path)
        try:
            with db:
                db.execute("UPDATE scores SET lines='broken'")
            self.assertEqual(self.store().load(), {})
            self.store().save(1, self.grade)
            self.assertEqual(self.store().load(), {1: self.grade})
        finally:
            db.close()

    def test_unavailable_database(self):
        self.path.write_bytes(b"broken")
        cache = self.store()
        self.assertEqual(cache.load(), {})
        self.assertTrue(cache.failed)
        self.assertEqual(self.path.read_bytes(), b"broken")
        cache = self.store()
        job = Analysis(self.game, [1], FAST, cache)
        with patch("scoring.Engine"), patch("scoring.evaluate", return_value=self.grade):
            job.run()
        self.assertTrue(cache.failed)
        self.assertEqual(job.results.get_nowait(), (1, self.grade))
