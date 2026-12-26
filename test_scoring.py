"""Review scores, bounded searches and a short forced mate."""
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import Mock

from fen import START
from history import Replay
from match import Engine
from scoring import Analysis, FAST, Grade, Line, search


class GradeTests(unittest.TestCase):
    def test_limits(self):
        for loss, name in [(49, "接近首选"), (50, "不精确"), (99, "不精确"),
                           (100, "失误"), (199, "失误"), (200, "严重失误")]:
            grade = Grade(Line("a7a6", -30), Line("b7b6", -30-loss), FAST)
            self.assertEqual(grade.label, name)
            self.assertEqual(grade.flagged, loss >= 50)
        grade = Grade(Line("a7a6", 10), Line("b7b6", 30), FAST)
        self.assertEqual(grade.loss, 0)
        self.assertFalse(grade.flagged)

    def test_mate(self):
        win = Line("g6g7", 1, True)
        lose = Line("g2g4", -1, True)
        quiet = Line("e2e4", 30)
        for a, b, label, flag in [
            (win, win, "首选", False), (win, quiet, "错过将杀", True),
            (quiet, lose, "遭遇将杀", True),
            (win, Line("g6f5", 3, True), "仍可将杀", False),
            (lose, Line("a2a3", -3, True), "仍被将杀", False)
        ]:
            grade = Grade(a, b, FAST)
            self.assertEqual(grade.label, label)
            self.assertIsNone(grade.loss)
            self.assertEqual(grade.flagged, flag)

    def test_unfinished_iteration(self):
        engine = Mock()
        engine.line.side_effect = [
            "info depth 13 score cp -99 pv d5d4 c2d4",
            "info depth 14 score cp -91 upperbound pv b6a6 a1c1",
            "bestmove b6a6 ponder a1c1"]
        self.assertEqual(search(engine, FAST, Event()), Line("d5d4", -99, False, "c2d4"))
        engine.line.side_effect = ["info depth 1 score cp 33 lowerbound pv e2e4", "bestmove e2e4"]
        with self.assertRaises(RuntimeError):
            search(engine, FAST, Event())


class EngineReviewTests(unittest.TestCase):
    def analyze(self, moves):
        engine = Engine("daily", (1, 64), False)
        try:
            boards = tuple(engine.position(moves[:i]).fen.split()[0] for i in range(len(moves)+1))
        finally:
            engine.close()
        game = Replay(START, "w", moves, boards, "")
        job = Analysis(game, range(1, len(moves)+1), FAST)
        job.start()
        job.join(30)
        job.cancel.set()
        self.assertFalse(job.is_alive())
        self.assertFalse(job.error)
        self.assertEqual(job.results.qsize(), len(moves))
        grades = dict(job.results.get_nowait() for _ in moves)
        self.assertEqual(tuple(g.played.move for g in grades.values()), moves)
        return grades

    def test_fools_mate(self):
        grades = self.analyze(("f2f3", "e7e5", "g2g4", "d8h4"))
        self.assertEqual(grades[3].label, "遭遇将杀")
        self.assertEqual(grades[3].played.score, "M-1")
        self.assertEqual(grades[4].played.score, "M+1")

    def test_public_game(self):
        sample = Path(__file__).with_name("sample.uci").read_text(encoding="utf8")
        self.analyze(tuple(sample.split()))
