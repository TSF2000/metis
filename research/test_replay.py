import json
import unittest

from replay import build, decision, measured, render


class ReplayTests(unittest.TestCase):
    def test_charge(self):
        turn = dict(move="e2e4", elapsed_ms=9, remaining_ms=[3, 10])
        self.assertEqual(measured([10, 10], turn, 0, 2), [3, 10])
        with self.assertRaises(ValueError):
            measured([10, 10], turn, 1, 2)

    def test_zero_before_increment(self):
        turn = dict(move=None, elapsed_ms=10, remaining_ms=[10, 0])
        self.assertEqual(measured([10, 10], turn, 1, 2), [10, 0])
        with self.assertRaises(ValueError):
            measured([10, 11], turn, 1, 2)

    def test_credit_boundaries(self):
        for before, high, action, after in [(39999, 1, 1, 39999), (40000, 1, 2, 0),
                                            (79999, 0, 0, 94999), (80000, 0, 1, 80000)]:
            d = dict(scores=[0, 0, -1, high], alert=bool(high), action=action, credit=after)
            self.assertEqual(decision(d, [0]*4, before)["balance"], [before, after])
            with self.assertRaises(ValueError):
                decision(dict(d, credit=-1), [0]*4, before)

    def test_script_escape(self):
        self.assertNotIn("</script><img", render(["</script><img"]))

    def test_public_replay(self):
        games = build()
        data = render(games).split('id="data">')[1].split("</script>")[0]
        self.assertEqual(json.loads(data), games)
        turns = [t for g in games for t in g["turns"]]
        self.assertEqual((len(games), len(turns)), (20, 2202))
        self.assertEqual(sum(not t["move"] for t in turns), 7)
        sampled = [t for t in turns if "picks" in t]
        self.assertEqual(len(sampled), 1893)
        self.assertTrue(all(p["depth"] is None for t in sampled for p in t["picks"]))
        self.assertEqual(sum(t["increment"]["action"] < t["target"] for t in sampled), 1091)
