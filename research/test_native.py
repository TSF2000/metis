import math
import unittest
from train_native import samples


class SampleTests(unittest.TestCase):
    def game(self, first=90):
        return dict(white="progressive", black="native", trace=[
            dict(side="w", move="e2e4", elapsed_ms=60, remaining_ms=[1040, 1000]),
            dict(side="b", move="e7e5", elapsed_ms=first, remaining_ms=[1040, 1100-first]),
            dict(side="w", move="g1f3", elapsed_ms=80, remaining_ms=[1060, 1100-first]),
            dict(side="b", move="b8c6", elapsed_ms=50, remaining_ms=[1060, 1150-first])])

    case = dict(opening=[], base_ms=1000, increment_ms=100)

    def test_pre_move_only(self):
        first, second = samples(self.case, self.game())
        changed = next(samples(self.case, self.game(210)))
        self.assertEqual(first["x"], changed["x"])
        self.assertNotEqual(first["y"], changed["y"])
        self.assertEqual(second["left"], 1010)
        self.assertEqual(second["x"][-1], math.log(.09))
        self.assertEqual(second["ply"], 3)

    def test_clock_drift(self):
        game = self.game()
        game["trace"][0]["remaining_ms"][0] += 1
        with self.assertRaises(ValueError):
            list(samples(self.case, game))

    def test_timeout_is_censored(self):
        game = self.game()
        game["reason"] = "timeout"
        game["trace"][-1].update(move=None, elapsed_ms=1010, remaining_ms=[1060, 0])
        self.assertEqual(len(list(samples(self.case, game))), 1)


if __name__ == "__main__":
    unittest.main()
