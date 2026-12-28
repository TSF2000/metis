from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import torch

from test_probe import example
from train_mlp import evaluate, restore, rule


class MlpTests(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(example(i), opening=str(i//12)) for i in range(36)]

    def test_holdout_and_quota(self):
        with TemporaryDirectory() as d:
            folder = Path(d)
            a = evaluate(self.rows, "cpu", folder)
            state = torch.load(folder/"fold-0.pt", weights_only=True)
            self.assertEqual(state["excluded"], "0")
            self.assertEqual(state["ridge"]["mean"].tolist(), [23.5]*7)
            for fold in a["by_opening"].values():
                for name,m in fold.items():
                    self.assertEqual(m["planned"], 240000)
                    self.assertEqual(m["counts"], [0,12,0] if name=="medium" else [8,1,3])
            for r in self.rows[:12]:
                r["regret"] = [0., 1., 1.]
                r["picks"][0]["nodes"] += 1000
            b = evaluate(self.rows, "cpu", folder)
            for name,actions in a["actions"].items():
                self.assertEqual(actions[:12], b["actions"][name][:12])
            changed = torch.load(folder/"fold-0.pt", weights_only=True)
            torch.testing.assert_close(changed["weights"], state["weights"], atol=0, rtol=0)

    def test_rule(self):
        x = torch.zeros(4,7)
        x[:,1] = torch.tensor([50,5,6,2])
        x[1,3] = 1
        x[2:,4] = torch.tensor([1,2])
        self.assertEqual(rule(x)[:,1].argsort().tolist(), [0,1,2,3])

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            restore({"config": {"version":"other"}})
        for rows in (self.rows[:12], self.rows+[self.rows[0]]):
            with self.assertRaises(ValueError):
                evaluate(rows, "cpu", None)
