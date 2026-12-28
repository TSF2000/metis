import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import chess.syzygy

from syzygy_audit import ROOT, audit, fixture, inventory, probe


class SyzygyTests(unittest.TestCase):
    def setUp(self):
        self.board = fixture("KQvK")
        self.tb = Mock()

    def test_zero_clock(self):
        for wdl, dtz, label in [(2, 5, "win"), (1, 101, "draw"), (0, 0, "draw"),
                                (-1, -103, "draw"), (-2, -8, "loss")]:
            self.tb.probe_wdl.return_value = wdl
            self.tb.probe_dtz.return_value = dtz
            self.assertEqual(probe(self.tb, self.board)["outcome"], label)

    def test_clock(self):
        self.tb.probe_wdl.return_value = 2
        self.tb.probe_dtz.return_value = 5
        for clock in [1, 95, 99, 100]:
            self.board.halfmove_clock = clock
            result = probe(self.tb, self.board)
            self.assertEqual(result["status"], "clock_unresolved")
            self.assertNotIn("outcome", result)

    def test_missing(self):
        with chess.syzygy.Tablebase() as tb:
            report = audit(tb, [chess.Board(), self.board])
        self.assertEqual(report["statuses"], {"over_limit": 1, "missing": 1})
        self.assertEqual(report["hits"], 0)
        self.assertNotIn("outcome", report["rows"][0])

    def test_partial_and_invalid(self):
        self.tb.probe_wdl.return_value = 2
        for failure in [KeyError(), OSError(), ValueError()]:
            self.tb.probe_dtz.side_effect = failure
            self.assertNotIn("outcome", probe(self.tb, self.board))
        self.tb.probe_dtz.side_effect = None
        self.tb.probe_dtz.return_value = -2
        self.assertEqual(probe(self.tb, self.board), {"status": "error"})

    def test_invalid_file(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "temp") as folder:
            path = Path(folder) / "KQvK.rtbw"
            path.write_bytes(b"broken")
            files, _, errors = inventory(path.parent, {path.name: hashlib.sha256(b"ok").hexdigest()})
            self.assertFalse(files)
            self.assertIn(path.name, errors)

    def test_castling(self):
        board = chess.Board("4k3/8/8/8/8/8/8/4K2R w K - 0 1")
        self.assertEqual(probe(self.tb, board), {"status": "excluded"})
        self.tb.probe_wdl.assert_not_called()
