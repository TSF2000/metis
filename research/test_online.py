import tempfile
import unittest
from pathlib import Path

import torch

from test_probe import example
from train_online import BUDGETS, PROBE_FEATURES, evaluate, replay


def rows(n):
    result = []
    for i in range(n):
        r = example(i)
        r.update(fen=f"{i} w - - 0 1", clock=[300000, 2000], white="native", ply=i*2)
        result.append(r)
    return result


def constant(value):
    z = torch.zeros(len(PROBE_FEATURES), dtype=torch.float64)
    return dict(mean=z, scale=z+1, weights=torch.stack([z,z], 1),
                intercept=torch.tensor([value,value]), cutoffs=[0,0])


class OnlineTests(unittest.TestCase):
    def test_prefix_budget(self):
        for tier in (1,2):
            for gain in (-1,1):
                for paced in (True,False):
                    spent = 0
                    for i,d in enumerate(replay(rows(8), constant(gain), tier, paced), 1):
                        spent += 5000 + (BUDGETS[tier] if d["action"] else 0)
                        self.assertEqual(d["credit"], 20000*i-spent)
                        self.assertGreaterEqual(d["credit"], 0)
                    if paced:
                        self.assertLessEqual(d["credit"], BUDGETS[tier]+15000)

    def test_separate_balances(self):
        data = rows(5)
        data[1]["fen"] = "1 b - - 0 1"
        data[2]["clock"] = [600000,0]
        data[3]["white"] = "progressive"
        self.assertEqual([d["action"] for d in replay(data,constant(1),1)], [0,0,0,0,1])

    def test_order_and_future(self):
        data = rows(8)
        trace = replay(data, constant(1), 2)
        for r in data[:6]:
            del r["regret"]
            r["picks"] = r["picks"][:1]
        self.assertEqual(replay(data[:6], constant(1), 2), trace[:6])
        with self.assertRaises(ValueError):
            replay(data[::-1], constant(1), 1)

    def test_held_labels_and_future_features(self):
        data = rows(24)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"test.pt"
            before = evaluate(data, "cpu", path)
            for r in data[:8]:
                r["regret"] = [0, .99, .4]
            data[7]["x"][0] += 1000
            after = evaluate(data, "cpu", path)
            self.assertEqual(before["cutoffs"]["0"], after["cutoffs"]["0"])
            for k,t in before["traces"].items():
                self.assertEqual(t[:7], after["traces"][k][:7])
                cost = sum(5000+(BUDGETS[d["action"]] if d["action"] else 0) for d in t)
                self.assertEqual(before["overall"][k]["actual"], cost+24+sum(bool(d["action"]) for d in t))


if __name__ == "__main__":
    unittest.main()
