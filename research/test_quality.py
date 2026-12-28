import unittest
from unittest.mock import patch
import tempfile
from pathlib import Path

import chess.engine
import torch

import quality as q
from train_quality import train, allocate, metrics


class QualityTests(unittest.TestCase):
    def test_black_pov_and_mate(self):
        b = chess.Board()
        b.push_uci("e2e4")
        def white(s):
            return q.score(chess.engine.PovScore(s, chess.WHITE), b)
        self.assertEqual(white(chess.engine.Cp(120))["cp"], -120)
        self.assertLess(white(chess.engine.Cp(120))["utility"], .5)
        self.assertEqual(white(chess.engine.Mate(2)), dict(mate=-2, cp=None, utility=0))
        self.assertEqual(white(chess.engine.Mate(-3))["utility"], 1)

    def test_reuse_and_negative_gain(self):
        replies = [dict(move=m) for m in ("e2e4", "d2d4", "e2e4")]
        replies.extend([dict(utility=.25), dict(utility=.5)])
        with patch.object(q, "search", side_effect=replies) as mock:
            row = q.label(None, chess.Board())
        self.assertEqual([c.args[2] for c in mock.call_args_list], [*q.BUDGETS, q.JUDGE, q.JUDGE])
        self.assertEqual(row["gain"], [0, -.25, 0])
        self.assertEqual(row["regret"], [0, .25, 0])

    def test_bounds_and_reset(self):
        class Fake:
            commands = []
            lines = iter(["info depth 2 score cp 10 nodes 80 pv e2e4",
                          "info depth 3 score cp 30 lowerbound nodes 102 pv e2e4", "bestmove e2e4"])
            def send(self, cmd):
                self.commands.append(cmd)
            def ready(self):
                self.commands.append("ready")
            def line(self, timeout):
                return next(self.lines)
        engine = Fake()
        b = chess.Board()
        result = q.search(engine, b, 100, b.parse_uci("e2e4"))
        self.assertEqual(engine.commands[:2], ["ucinewgame", "ready"])
        self.assertEqual(engine.commands[-1], "go nodes 100 searchmoves e2e4")
        self.assertEqual((result["cp"], result["score_nodes"], result["nodes"]), (10, 80, 102))

    def test_matched_budget(self):
        for n in (1, 10, 11, 16, 45):
            p = allocate(torch.arange(n*2).reshape(n, 2))
            self.assertEqual(sum(q.BUDGETS[i] for i in p), n*q.BUDGETS[1])
            self.assertEqual(p.tolist(), sorted(p.tolist()))
        m = metrics(torch.eye(3, dtype=torch.double), torch.tensor([0, 1, 2]))
        self.assertAlmostEqual(m["mean_loss_random"], 1/3)

    def test_holdout_labels_do_not_affect_predictions(self):
        rows = [dict(opening=str(i//2), fen=str(i), x=[i]*len(q.FEATURES),
                     regret=[.01*i, .01, 0], reviews={}) for i in range(6)]
        with tempfile.TemporaryDirectory() as tmp:
            def run():
                return train(rows, "cpu", Path(tmp)/"test.pt")["predicted_gain"]
            pred = run()
            rows[1]["regret"] = [0, .9, 1]
            self.assertEqual(pred[:2], run()[:2])
            rows[2]["fen"] = rows[0]["fen"]
            with self.assertRaises(ValueError):
                run()


if __name__ == "__main__":
    unittest.main()
