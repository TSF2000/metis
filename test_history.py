"""Offline history tests. Each case uses a new temporary database."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

import history
from fen import START
from match import Game, Position


class HistoryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"棋局 #1"/"history.sqlite3"
        self.pos = Position(START, False, ("e2e4",))

    def test_append_and_reopen(self):
        self.assertEqual(history.games(self.path), [])
        self.assertFalse(self.path.exists())
        first = history.save(self.path, Game(), self.pos, "")
        game = Game().play(self.pos, "e2e4")
        after = Position("rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1",
                         False, ("c7c5",))
        second = history.save(self.path, game, after, "")
        self.assertEqual([row[0] for row in history.games(self.path)], [second, first])
        self.assertEqual(history.load(self.path, first).moves, ())
        replay = history.load(self.path, second)
        self.assertEqual(replay.layouts, (START.split()[0], after.fen.split()[0]))
        self.assertEqual(replay.moves, game.moves)

    def test_black_castles(self):
        start = "r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 1 17"
        pos = Position(start, False, ("e8g8",))
        game = Game(start=start, human="b").play(pos, "e8g8")
        pos = Position("r4rk1/8/8/8/8/8/8/R3K2R w KQ - 2 18", False, ("e1c1",))
        game = game.play(pos, "e1c1")
        end = Position("r4rk1/8/8/8/8/8/8/2KR3R b - - 3 18", False, ())
        replay = history.load(self.path, history.save(self.path, game, end, ""))
        self.assertEqual(replay.layouts[1], pos.fen.split()[0])
        self.assertEqual(replay.human, "b")
        self.assertEqual([s.split() for s in replay.labels()][1:],
                         [["17.", "黑", "e8g8"], ["18.", "白", "e1c1"]])

    def test_incomplete_and_damaged(self):
        with self.assertRaises(ValueError):
            history.save(self.path, Game(moves=("e2e4",)), self.pos, "")
        good = history.save(self.path, Game(), self.pos, "")
        bad = history.save(self.path, Game(), self.pos, "")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE games SET layouts='[]' WHERE id=?", (bad,))
        with self.assertRaises(ValueError):
            history.load(self.path, bad)
        self.assertEqual(history.load(self.path, good).start, START)
