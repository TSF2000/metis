import unittest

from clock_replay import Clock, compare, simulate


def sample(ms):
    return dict(picks=[dict(seconds=t/1000, nodes=n) for t,n in
                       zip((5,ms,60),(5000,20000,60000))], regret=[.2,.1,0])


class ClockTests(unittest.TestCase):
    def test_boundary_before_increment(self):
        c = Clock(10, 100)
        self.assertFalse(c.charge(8, 2, 5000))
        self.assertEqual(c.left, 0)
        self.assertFalse(c.rates)

    def test_separate_clocks_and_stop(self):
        games = [((10,0), [("w",0,False),("b",1,False),("w",2,False),("b",3,False)]),
                 ((10,0), [("w",4,False)])]
        m, scores = simulate([sample(6)]*5, games, [1]*5, False, (None,None,1,0,0,0), False)
        self.assertEqual(set(scores), {0,1,4})
        self.assertEqual(m["flags"], [dict(game=0, ply=2, side="w", missing=False)])

    def test_guard_uses_only_prior_observations(self):
        games = [((150,18), [("w",0,False),("b",1,False),("w",2,False)])]
        for t in (10,40):
            _, scores = simulate([sample(t)]*3, games, [1]*3, True, (None,None,1,0,0,0), False)
            self.assertEqual(scores[0], .1)
            self.assertEqual(scores[1], .1)
            self.assertEqual(scores[2], .1 if t == 10 else .2)

    def test_gap_and_forced_increment(self):
        for forced in (True, False):
            games = [((10,10), [("w",None,forced),("b",0,False),("w",1,False)])]
            args = ([sample(6),sample(12)], games, [1,1], False, (None,None,1,2,0,0))
            self.assertEqual(simulate(*args, False)[0]["timeouts"], 1)
            self.assertEqual(simulate(*args, True)[0]["timeouts"], int(not forced))

    def test_no_common_samples(self):
        result = compare([sample(50)], [((10,0), [("w",0,False)])],
                         {"mid":[1]}, (None,None,1,0,0,0), False)
        self.assertIsNone(result["mid_guard"]["loss100"])
        self.assertEqual(result["mid_guard"]["completed"], 1)

    def test_ponder_cannot_credit_more_than_search(self):
        games = [((10,0), [("w",0,False),("b",1,False)])]
        m, _ = simulate([sample(6)]*2, games, [1,1], False, (None,None,1,2,0,20), False)
        self.assertEqual(m["total_ms"], 10)
