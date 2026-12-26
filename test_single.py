"""Offline single-host checks. Optional Syzygy fixtures stay outside the repository."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import arena
from match import Clock, Engine, Game, Player, Position, START
import session

ROOT = Path(__file__).resolve().parent
TABLES = ROOT / ".local" / "single-tb"


class SingleHostTests(unittest.TestCase):
    def test_reserve(self):
        for left in (1, 10, 100, 5000, 120000):
            clock = Clock.fresh(left, 0)
            self.assertLessEqual(1, clock.search_ms("w"))
            self.assertLessEqual(left - clock.search_ms("w"), min(100, left // 4))
        engine = Mock()
        engine.until.side_effect = TimeoutError
        engine.stop.return_value = "bestmove e2e4"
        pos = Position(START, False, ("e2e4", "d2d4"))
        for end, expected in ((.95, ("e2e4", 950)), (1.01, (None, 1000))):
            with patch("arena.time.monotonic", side_effect=[0, 0, end]):
                self.assertEqual(arena.search(engine, "native", pos, Clock.fresh(1000, 0)), expected)

    def test_dynamic(self):
        game = Game(dynamic=True)
        check = Position(START, True, ("e2e4", "d2d4"))
        self.assertEqual(game.budget_ms(check), 900)
        self.assertEqual(Game().budget_ms(check), 600)
        self.assertEqual(replace(game, quick=True).budget_ms(check), 1200)
        self.assertEqual(replace(game, seconds=2).budget_ms(check), 2000)
        self.assertEqual(replace(game, clock=Clock.fresh(5000, 0)).budget_ms(check), 600)
        self.assertEqual(game.budget_ms(replace(check, legal=("e2e4",))), 600)
        promotion = Position("7k/P7/8/8/8/8/8/K7 w - - 0 41", False, ("a7a8q", "a7a8r"))
        self.assertEqual(game.budget_ms(promotion), 10500)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.json"
            session.save(path, game, {}, {})
            self.assertTrue(session.load(path)[0].dynamic)

    def test_book(self):
        player = Player()
        self.addCleanup(player.reset)
        player.book_path = ROOT / "openings.uci"
        player.table_path = None
        player.revision = 1
        game = Game(mode="daily", human="b", resources=(1, 64))
        player.handle(game, True)
        self.assertEqual(player.events.get_nowait()[-1], "book")
        self.assertEqual(player.current.moves, ("e2e4",))
        for line in player.book_path.read_text().splitlines():
            state = game
            for move in line.split():
                pos = player.engine.position(state.moves)
                state = state.play(pos, move)
            self.assertIsNone(player.book_move(state, player.engine.position(state.moves)))
        pos = player.engine.position(())
        player.book[()] = ["e2e5"]
        self.assertIsNone(player.book_move(game, pos))
        self.assertIsNone(player.book_move(replace(game, start=START[:-1]+"2"), pos))

    @unittest.skipUnless(TABLES.is_dir(), "optional local Syzygy fixtures")
    def test_syzygy(self):
        player = Player()
        self.addCleanup(player.reset)
        player.book_path = None
        player.table_path = TABLES
        player.prepare(Game(mode="daily", resources=(1, 64)), True)
        engine = player.engine
        for piece in "QR":
            pos = engine.position((), f"8/7k/8/8/8/8/1{piece}6/K7 w - - 0 1")
            engine.send("go depth 6")
            hits = 0
            while True:
                fields = engine.until("").split()
                if "tbhits" in fields:
                    hits = max(hits, int(fields[fields.index("tbhits")+1]))
                if fields[:1] == ["bestmove"]:
                    self.assertIn(fields[1], pos.legal)
                    break
            print(f"K{piece}vK {fields[1]} tbhits={hits}", flush=True)
            self.assertGreater(hits, 0)
