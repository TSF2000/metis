import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import arena
from match import Clock


class ArenaTests(unittest.TestCase):
    def test_guard(self):
        self.assertEqual(arena.progressive_ms(41, 3888), 9000)
        self.assertEqual(arena.progressive_ms(41, 3888, True), 194)
        self.assertEqual(arena.progressive_ms(41, 600000, True), 9000)
        self.assertEqual(arena.progressive_ms(1, 600000, True), 600)
        self.assertEqual(arena.progressive_ms(41, 9, True), 1)
        engine = Mock()
        engine.until.return_value = "bestmove e2e4"
        pos = Mock(side="w", fen="8/8/8/8/8/8/8/8 w - - 0 41")
        arena.search(engine, "progressive", pos, Clock.fresh(3888, 0), True)
        engine.search.assert_called_once_with(194)
        arena.search(engine, "native", pos, Clock.fresh(3888, 0), True)
        engine.search_clock.assert_called_once()

    def test_local_guard_and_resources(self):
        clock = Clock.fresh(1000, 0)
        with (TemporaryDirectory() as tmp, patch("arena.Engine") as engine,
              patch("arena.play") as play):
            engine.return_value.identity = "Stockfish 19"
            engine.return_value.network = "test"
            play.side_effect = [dict(white=w, black=arena.other(w), reason="unfinished",
                                     result="*", trace=[dict(side="w", move="e2e4",
                                     elapsed_ms=10, remaining_ms=[990, 1000])])
                                for w in arena.POLICIES]
            args = (Path(tmp)/"local.jsonl", [[]], clock, 1)
            arena.run_pairs(*args, guard=True, limits=(6, 256))
            self.assertEqual([c.args[1] for c in engine.call_args_list], [(6, 256)]*2)
            self.assertEqual([c.kwargs["guard"] for c in play.call_args_list], [True, True])
            for guard, limits in [(False, (6, 256)), (True, (6, 128)), (True, (1, 256))]:
                with self.assertRaises(ValueError):
                    arena.run_pairs(*args, resume=True, guard=guard, limits=limits)

    def test_openings(self):
        self.assertEqual(len(arena.read_openings()), 5)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"openings"
            for text in ("", "e2e4 invalid"):
                path.write_text(text)
                with self.assertRaises(ValueError):
                    arena.read_openings(path)

    def test_resume(self):
        lines = arena.read_openings()[:2]
        clock = Clock.fresh(1000, 100)
        engine = Mock(identity="Stockfish 19", network="test")
        with (TemporaryDirectory() as tmp, patch("arena.Engine", return_value=engine),
              patch("arena.play") as play):
            path = Path(tmp)/"games.jsonl"

            def game(white):
                return dict(white=white, black=arena.other(white), reason="unfinished", result="*",
                            trace=[dict(move="f1d3", side="w", elapsed_ms=25, remaining_ms=[1075, 1000])])

            pair = [game(p) for p in arena.POLICIES]
            play.side_effect = [*pair, pair[0], KeyboardInterrupt()]
            with self.assertRaises(KeyboardInterrupt):
                arena.run_pairs(path, lines, clock, 1)
            partial = path.read_bytes()
            self.assertEqual(len(partial.splitlines()), 4)
            with self.assertRaises(FileExistsError):
                arena.run_pairs(path, lines, clock, 1)
            with self.assertRaises(ValueError):
                arena.run_pairs(path, lines[::-1], clock, 1, True)
            with self.assertRaises(ValueError):
                arena.run_pairs(path, lines, clock, 2, True)
            self.assertEqual(partial, path.read_bytes())
            play.side_effect = pair
            arena.run_pairs(path, lines, clock, 1, True)
            arena.run_pairs(path, lines, clock, 1, True)
            self.assertEqual(play.call_count, 6)
            meta, *games, totals = map(json.loads, path.read_bytes().splitlines())
            self.assertEqual([g["pair"] for g in games], [1, 1, 2, 2])
            self.assertEqual(totals["timing"]["native"]["total_ms"], 50)
            self.assertEqual(totals["native"]["unfinished"], 4)
            games[0]["trace"][0]["remaining_ms"][0] += 1
            path.write_text("\n".join(map(json.dumps, [meta, *games, totals])))
            with self.assertRaises(ValueError):
                arena.run_pairs(path, lines, clock, 1, True)

    def test_flag_and_mate_black_to_move(self):
        opening = "f2f3 e7e5 g2g4".split()
        games = [dict(pair=1, opening=opening, white="native", black="progressive",
                      reason="timeout", result="1-0", trace=[
                          dict(side="b", elapsed_ms=1000, move=None, remaining_ms=[1000, 0])]),
                 dict(pair=1, opening=opening, white="progressive", black="native",
                      reason="将死 · 黑方胜", result="0-1", trace=[
                          dict(side="b", elapsed_ms=25, move="d8h4", remaining_ms=[1000, 975])])]
        arena.validate_pair(games, 1, opening, Clock.fresh(1000, 0), 1)
        totals = arena.summary(games)
        self.assertEqual(totals["native"]["non_timeout_wins"], 1)
        self.assertEqual(totals["native"]["progressive_timeouts"], 1)
        self.assertEqual(totals["timing"]["progressive"]["median_ms"], 1000)
        games[0]["result"] = "0-1"
        with self.assertRaises(ValueError):
            arena.validate_pair(games, 1, opening, Clock.fresh(1000, 0), 1)
