import unittest

import chess
import torch

from quality import features
from train_tactical import NAMES, tactical, enrich, evaluate, summary


class TacticalTests(unittest.TestCase):
    def test_special_moves_and_symmetry(self):
        for fen, idx, value in [
                ("7k/P7/8/8/8/8/8/K7 w - - 0 1",1,4),
                ("7k/8/8/3pP3/8/8/8/K7 w - d6 0 2",2,1),
                ("4r2k/8/8/8/8/8/4N3/4K3 w - - 0 1",5,1),
                ("7k/8/8/8/8/8/q7/R6K w - - 0 1",4,9)]:
            b = chess.Board(fen)
            before = b.fen()
            x = tactical(b)
            self.assertEqual(x[idx],value)
            self.assertEqual(x,tactical(b.mirror()))
            self.assertEqual(b.fen(),before)
            self.assertEqual(len(features(b)+x),len(NAMES))

    def test_holdout_and_integrity(self):
        torch.set_num_threads(1)
        rows = []
        for group,line in enumerate(("e4 e5 Nf3 Nc6","d4 d5 c4 e6","c4 c5 Nc3 Nc6")):
            b = chess.Board()
            for i,s in enumerate(line.split()):
                b.push_san(s)
                rows.append(dict(opening=line, ply=i, clock=[1,0], white="a", fen=b.fen(),
                                 x=features(b), regret=[0.,.2*(i%2),0.],
                                 picks=[dict(nodes=n,budget=n,seconds=.01) for n in (5000,20000,60000)]))
        a = evaluate(rows,"cpu")
        for r in rows[:4]:
            r["regret"] = [.5,0.,.2]
            del r["picks"][0]["seconds"]
            r["picks"][0]["seconds"] = 10.
        b = evaluate(rows,"cpu")
        for name in a["traces"]:
            self.assertEqual(a["traces"][name][:4],b["traces"][name][:4])
        with self.assertRaises(ValueError):
            enrich(rows+rows[:1])
        rows[0]["x"][0] += 1
        with self.assertRaises(ValueError):
            enrich(rows)

    def test_alert_accounting(self):
        rows = [dict(regret=[0.,loss,0.],picks=[dict(nodes=1,budget=1,seconds=1)]*3)
                for loss in (.1,.2,0.,.3)]
        trace = [dict(alert=i!=3,action=a) for i,a in enumerate((2,1,2,1))]
        m = summary(rows,{"risk":trace},range(4))["risk"]
        self.assertEqual([m[k] for k in ("hits","misses","false_alerts","blocked","rescued")],
                         [2,1,1,1,1])
