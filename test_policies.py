"""Engine-free regression tests for the timing controls."""
import unittest
from match import Game, Position
from fen import START


class PolicyTests(unittest.TestCase):
    def test_boundaries(self):
        for first, last, default, balanced in (
            (1, 5, 600, 800), (6, 10, 1500, 1600), (11, 20, 3000, 2800),
            (21, 30, 5000, 3600), (31, 40, 7000, 4200), (41, 100, 9000, 5000),
        ):
            for move in (first, last):
                for side in ("w", "b"):
                    with self.subTest(move=move, side=side):
                        fen = f"{START.split()[0]} {side} KQkq - 0 {move}"
                        pos = Position(fen, False, ())
                        self.assertEqual(Game().budget_ms(pos), default)
                        self.assertEqual(Game(quick=True).budget_ms(pos), balanced)
                        self.assertEqual(Game(seconds=4).budget_ms(pos), 4000)
