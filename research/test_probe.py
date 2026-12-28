from pathlib import Path
import tempfile
import unittest

import torch

from quality import BUDGETS, FEATURES
from compare_quality import compare
from train_quality import train
from train_probe import PROBE_FEATURES, allocate_probe, evaluate, measure, probe_features


def example(i):
    picks = [dict(budget=n, nodes=n+1, seconds=.001, move="d2d4") for n in BUDGETS]
    picks[0]["pv_history"] = [
        dict(depth=1, move="e2e4", mate=False, value=30),
        dict(depth=2, move="d2d4", mate=False, value=i)]
    return dict(opening=str(i//8), fen=str(i), x=[i]*len(FEATURES),
                regret=[.01*i, .02, 0], picks=picks)


class ProbeTests(unittest.TestCase):
    def test_history(self):
        row = example(5)
        first = row["picks"][0]
        x = probe_features(row["x"], first)
        self.assertEqual(len(x), len(PROBE_FEATURES))
        self.assertEqual(x[len(FEATURES):], [2, 1, 1, 0, 5, 1, 0, 25, 25])
        first["pv_history"] = [dict(depth=245, move="d2d4", mate=True, value=-2)]
        self.assertEqual(probe_features(row["x"], first)[-5:], [500, 0, 1, 0, 0])
        with self.assertRaises(ValueError):
            probe_features(row["x"], row["picks"][1])

    def test_cost_includes_probe_on_restarts(self):
        for n in (1, 3, 4, 17, 80):
            rows = [example(i) for i in range(n)]
            for tier in (1, 2):
                policy = allocate_probe(torch.arange(n), tier)
                summary = measure(rows, torch.zeros(n, 3), policy)
                count = (n*15000)//BUDGETS[tier]
                self.assertEqual(policy.tolist(), [0]*(n-count) + [tier]*count)
                self.assertEqual(summary["actual_nodes"], n*5001 + count*(BUDGETS[tier]+1))
                self.assertLessEqual(summary["planned_nodes"], n*20000)
                self.assertAlmostEqual(summary["search_seconds"], (n+count)*.001)

    def test_independent_comparison(self):
        rows = [example(i) for i in range(24)]
        for r in rows:
            r.update(clock=[600000, 0], reviews={},
                     gain=[r["regret"][0]-v for v in r["regret"]])
        with tempfile.TemporaryDirectory() as tmp:
            board = train(rows, "cpu", Path(tmp)/"board.pt")
            probe = evaluate(rows, "cpu", Path(tmp)/"probe.pt")
            summary = compare(rows, board, probe)["overall"]
            for k in ("1", "2"):
                self.assertEqual(summary["matched_"+k]["planned"], summary["probe_"+k]["planned"])
                self.assertLessEqual(summary["oracle_"+k]["loss"], summary["probe_"+k]["loss"])
            probe["policies"]["1"][0] = 2
            with self.assertRaises(ValueError):
                compare(rows, board, probe)

    def test_no_holdout_or_deep_search_leakage(self):
        rows = [example(i) for i in range(24)]
        with tempfile.TemporaryDirectory() as tmp:
            def run():
                return evaluate(rows, "cpu", Path(tmp)/"model.pt")
            prior = run()
            for row in rows[:8]:
                row["regret"] = [0, .7, .3]
                row["picks"][1]["move"] = row["picks"][2]["move"] = "a2a3"
            after = run()
            self.assertEqual(prior["predicted_gain"][:8], after["predicted_gain"][:8])
            for tier in ("1", "2"):
                self.assertEqual(prior["policies"][tier][:8], after["policies"][tier][:8])
            self.assertNotEqual(prior["predicted_gain"][8:], after["predicted_gain"][8:])


if __name__ == "__main__":
    unittest.main()
