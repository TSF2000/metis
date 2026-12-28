import unittest

from paired_eval import estimate, evaluate, votes


def fixture():
    case = dict(pair=1, opening=[], base_ms=100, increment_ms=0, max_plies=1,
                threads=1, hash_mib=64, ponder=False)
    pair = [dict(pair=1, opening=[], white=a, black=b, result="0-1", reason="timeout",
                 trace=[dict(side="w", elapsed_ms=100, remaining_ms=[0, 100], move=None)])
            for a, b in [("native", "progressive"), ("progressive", "native")]]
    return case, pair


class Paired(unittest.TestCase):
    def test_flags_and_truncation(self):
        case, pair = fixture()
        report = evaluate([(case, pair)])
        self.assertEqual(report["native"]["score"], .5)
        self.assertIsNone(report["native"]["elo"])
        self.assertIsNone(report["native_score_without_flags"])
        for policy in ("native", "progressive"):
            self.assertEqual(report["all_games"]["native"][policy+"_timeouts"], 1)
            self.assertEqual(report["all_games"]["timing"][policy]["total_ms"], 100)
        pair[0].update(reason="unfinished", result="*",
                       trace=[dict(side="w", elapsed_ms=30, remaining_ms=[70, 100], move="e2e4")])
        report = evaluate([(case, pair)])
        self.assertEqual(report["complete_pairs"], 0)
        self.assertIsNone(report["native"]["score"])
        self.assertEqual(report["all_games"]["native"]["unfinished"], 1)

        with self.assertRaises(ValueError):
            evaluate([(case, pair)], independent=True)

    def test_white_win_and_black_draw(self):
        case, pair = fixture()
        for game, result, reason in zip(pair, ["1-0", "1/2-1/2"], ["将死 · 白方胜", "和棋 · 逼和"]):
            game.update(result=result, reason=reason,
                        trace=[dict(side="w", elapsed_ms=30, remaining_ms=[70, 100], move="e2e4")])
        report = evaluate([(case, pair)], independent=True)
        self.assertEqual(report["native"]["score"], .75)
        self.assertEqual(report["native_score_without_flags"], .75)
        self.assertEqual(report["native"]["score_ci95"], [0, 1])

    def test_inference_requires_consistent_settings(self):
        case, pair = fixture()
        other = dict(case, pair=2, opening=["e2e4", "e7e5"])
        games = [dict(g, pair=2, opening=other["opening"]) for g in pair]
        self.assertEqual(evaluate([(case, pair), (other, games)], True)["complete_pairs"], 2)
        for change in (dict(threads=2), dict(guard=True), dict(target="other"),
                       dict(network="other"), dict(engine="other")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                evaluate([(case, pair), (dict(other, **change), games)], True)
        with self.assertRaises(ValueError):
            evaluate([(case, pair), (dict(other, increment_ms=50), games)])

    def test_invalid_pairs(self):
        case, pair = fixture()
        for invalid in [pair[:1], pair[::-1], [pair[0], dict(pair[1], opening=["e2e4"])],
                        [pair[0], dict(pair[1], result="1-0")]]:
            with self.assertRaises(ValueError):
                evaluate([(case, invalid)])
        with self.assertRaises(ValueError):
            evaluate([(case, pair), (case, pair)])

    def test_intervals(self):
        for invalid in (-.25, 1.25, float("nan")):
            with self.assertRaises(ValueError):
                estimate([invalid], True)
        result = estimate([1, .5] * 100, independent=True)
        self.assertAlmostEqual(result["elo"], 190.8485, places=3)
        low, high = result["score_ci95"]
        self.assertLess(low, .75)
        self.assertGreater(high, .75)
        self.assertLess(result["elo_ci95"][0], result["elo"])
        self.assertIsNone(estimate([1]*20, True)["elo"])
        self.assertIsNone(estimate([], True)["score_ci95"])

    def test_missing_votes(self):
        result = votes([("a", "b", 1), ("a", "a", 2), ("a", "", 50)])
        self.assertEqual(result["rate"], .5)
        self.assertEqual(result["mean_seconds"], 1.5)
        self.assertIsNone(votes([])["rate"])
