import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from opening_split import OUT, PUBLIC, QUALITY, REPO, ROOT, freeze, key, replay, select
import chess


class OpeningTests(unittest.TestCase):
    def test_transposition(self):
        _, a = replay("g1f3 d7d5 d2d4 g8f6".split())
        _, b = replay("d2d4 g8f6 g1f3 d7d5".split())
        self.assertEqual(a[-1], b[-1])
        self.assertNotEqual(a[:3], b[:3])
        row = dict(family="new", eco="A01", plies=8, ended=False, uci="a")
        result, stats = select([(row, b[3:] + ["later"])], set(), {a[-1]})
        self.assertFalse(result)
        self.assertEqual(stats["old_position"], 1)

    def test_position_rights(self):
        board = chess.Board("4k3/8/8/3pP3/8/8/8/4K2R w K d6 0 2")
        original = key(board)
        board.fullmove_number += 1
        self.assertEqual(original, key(board))
        board.ep_square = None
        self.assertNotEqual(original, key(board))
        castle = key(board)
        board.castling_rights = 0
        self.assertNotEqual(castle, key(board))

    def test_invalid(self):
        for move in ("e2e5", "0000"):
            with self.assertRaises(ValueError):
                replay([move])

    def test_family_and_path(self):
        def line(f, p):
            return dict(family=f, eco="B00", plies=8, ended=False, uci=f+p), [p]
        rows = [line("old","x"), line("a","y"), line("a","z"), line("b","y"), line("c","w")]
        result, stats = select(rows, {"old"}, set(), quota=1)
        self.assertEqual(stats["old_family"], 1)
        self.assertEqual(len({r["family"] for r in result}), len(result))
        self.assertEqual(len({r["uci"][-1] for r in result}), len(result))
        self.assertEqual(select(rows[::-1], {"old"}, set(), 1)[0], result)

    def test_immutable(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "split"
            digest = freeze(folder, {"x":1}, False)
            self.assertEqual(digest, freeze(folder, {"x":1}, True))
            with self.assertRaises(FileExistsError):
                freeze(folder, {}, False)
            with self.assertRaises(ValueError):
                freeze(folder, {}, True)

    @unittest.skipUnless((OUT / "manifest.json").exists(), "Local frozen V7 data")
    def test_local_overlap(self):
        report = json.loads((OUT / "manifest.json").read_bytes())
        occupied = set()
        families = set().union(*report["excluded_openings"].values())

        def positions(moves):
            b = chess.Board()
            seen = set()
            for i, m in enumerate(moves, 1):
                b.push_uci(m)
                if i >= 4:
                    seen.add(tuple(b.fen().split()[:4]))
            return b, seen

        occupied.update(positions((REPO / "sample.uci").read_text().split())[1])
        for folder in ("arena-full-01", "arena-full-01-20261227-201344-8b5b"):
            for pair in json.loads((REPO / ".local" / folder / "results.json").read_bytes())["rows"]:
                for game in pair["result"]["games"]:
                    moves = pair["case"]["opening"] + [t["move"] for t in game["trace"] if t["move"]]
                    occupied.update(positions(moves)[1])
        for r in json.loads(PUBLIC.read_bytes())["rows"]:
            occupied.update(positions(r["moves"] + [r["picks"][1]["move"]])[1])
        self.assertEqual(len(occupied), report["excluded_positions"])
        for folder in (QUALITY,
                       ROOT / "data/quality-20261227-225928-369521",
                       ROOT / "data/native-20261227-225110-575118"):
            for line in (folder / "samples.jsonl").read_bytes().splitlines():
                row = json.loads(line)
                self.assertIn(row["opening"], report["excluded_openings"])
                if "fen" in row:
                    self.assertIn(tuple(row["fen"].split()[:4]), occupied)
        for r in report["candidates"]:
            b, path = positions(r["uci"].split())
            self.assertEqual(b.fen(), r["fen"])
            self.assertFalse(occupied & path)
            self.assertNotIn(r["family"], families)
            occupied.update(path)
            families.add(r["family"])
