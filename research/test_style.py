import copy
from pathlib import Path
import tempfile
import unittest

import chess

from style import analyze, export_practice, replay, severity, stage, time_band


class StyleTests(unittest.TestCase):
    def setUp(self):
        board = chess.Board()
        board.push_uci("e2e4")
        self.row = dict(opening="", clock=[60000, 0], white="a", ply=1,
                        fen=board.fen(), moves=["e2e4"], regret=[0, .1, 0],
                        reviews={"e7e5": dict(utility=.5), "c7c5": dict(utility=.6)},
                        picks=[{}, dict(move="e7e5")])
        self.trace = [dict(side="w", move="e2e4", remaining_ms=[9000, 60000]),
                      dict(side="b", move="d7d5", remaining_ms=[9000, 2000])]
        self.pair = dict(case=dict(opening=[], base_ms=60000, increment_ms=0),
                         result=dict(games=[dict(white="a", trace=self.trace)]))
        self.row["regret"][1] = .6 - .5

    def run_sample(self):
        return analyze([self.row], [self.pair])

    def test_repeat_game(self):
        other = copy.deepcopy(self.pair)
        other["result"]["games"][0]["white"] = "renamed"
        result = analyze([self.row], [self.pair, other])
        self.assertEqual(result["coverage"]["duplicate_games"], 1)
        self.assertEqual(result["stats"]["played"]["all"], {"n": 1, "unknown": 1})

    def test_before_time(self):
        stats = self.run_sample()["stats"]
        self.assertEqual(stats["medium"]["clock/60plus"]["n"], 1)
        self.trace[0].pop("remaining_ms")
        self.assertEqual(self.run_sample()["stats"]["played"]["clock/unknown"]["n"], 1)

    def test_practice(self):
        self.row["reviews"]["c7c5"]["utility"] = .75
        self.row["regret"][1] = .25
        self.trace[1]["move"] = "e7e5"
        item, = self.run_sample()["exercises"]
        replay(item)
        with tempfile.TemporaryDirectory() as folder:
            export_practice(Path(folder), [item])
        item["best"] = "e2e4"
        with self.assertRaises(ValueError):
            replay(item)

    def test_alignment(self):
        with self.assertRaises(ValueError):
            analyze([self.row] * 2, [self.pair])
        self.row["moves"] = []
        with self.assertRaises(ValueError):
            self.run_sample()

    def test_bounds(self):
        self.assertEqual([time_band(t) for t in (9999, 10000, 60000)],
                         ["under10", "10to60", "60plus"])
        self.assertEqual(severity(.1), "large")
        self.assertEqual(stage(chess.Board()), "opening")
        self.assertEqual(stage(chess.Board("7k/8/8/8/8/8/8/K7 w - - 0 1")), "end")
