import unittest

import torch

from test_online import rows
from train_direct import decide, evaluate, replay
from verify_direct import audit


class DirectTests(unittest.TestCase):
    def setUp(self):
        z = torch.zeros(7,dtype=torch.float64)
        self.state = dict(mean=z,scale=z+1,weights=torch.zeros((7,4),dtype=z.dtype),
                          intercept=z[:4],thresholds=[1,1,1,1])

    def test_no_borrow(self):
        for policy in ("risk","gain"):
            self.state["thresholds"] = [1,-1,1,-1]
            for credit,a in [(0,1),(39999,1),(40000,2)]:
                d = decide(self.state,[0]*7,credit,policy)
                self.assertEqual(d["action"],a)
                self.assertEqual(d["credit"],credit-(40000 if a==2 else 0))

    def test_separate_balances(self):
        data = rows(5)
        data[1]["fen"]="1 b - - 0 1"
        data[2]["white"]="progressive"
        data[3]["clock"]=[600000,0]
        for r in data:
            del r["regret"],r["picks"]
        self.assertEqual([d["credit"] for d in replay(data,self.state,"risk")],
                         [15000,15000,15000,15000,30000])
        with self.assertRaises(ValueError):
            replay(data[::-1],self.state,"gain")

    def test_holdout(self):
        data = rows(24)
        a = evaluate(data,"cpu")
        audit(data,a,a)
        for r in data[:8]:
            r["regret"]=[1.,0.,1.]
            r["picks"][0]["pv_history"][-1]["value"]+=500
        b = evaluate(data,"cpu")
        for name in ("risk","gain"):
            self.assertEqual(a["traces"][name][:8],b["traces"][name][:8])
        a["traces"]["risk"][0]["credit"]+=1
        with self.assertRaises(ValueError):
            audit(data,a,a)
