"""Check the public benchmark without reading a private game or running searches."""
import unittest
from collections import Counter
from unittest.mock import patch

import pace_test as pace


class SampleTests(unittest.TestCase):
    @patch.object(pace, "PRIVATE", False)
    def test_public_positions(self):
        engine = pace.Engine("daily", (1, 64), False)
        self.addCleanup(engine.close)
        batch = pace.cases(engine)
        self.assertEqual(len({c["fen"] for c in batch}), 48)
        counts = Counter((c["stage"], c["fen"].split()[1]) for c in batch)
        self.assertEqual(counts, {(s, side): 4 for s in pace.STAGES for side in "wb"})
        for c in batch:
            pos = engine.position(c["moves"], c["start"])
            self.assertEqual(c["budgets"]["trial"], pace.Game(quick=True).budget_ms(pos))
