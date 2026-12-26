import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import arena
from match import Clock, Engine, Game, Position, START
import session


class ClockTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock.fresh(5000, 1000)
        self.pos = Position(START, False, ("e2e4", "d2d4"))

    def test_increment_and_flag(self):
        c = self.clock.charge("w", 250, True).charge("b", 900)
        self.assertEqual(c.command(), "go wtime 5750 btime 4100 winc 1000 binc 1000")
        self.assertEqual(c.charge("b", 4100, True).result, "超时 · 白方胜")
        late = Game(clock=self.clock).play(self.pos, "e2e4", 5000)
        self.assertFalse(late.moves)
        self.assertEqual(late.clock.result, "超时 · 黑方胜")

    def test_restore_undo_validation(self):
        game = Game(clock=self.clock).play(self.pos, "e2e4", 700)
        with TemporaryDirectory() as temp:
            file = Path(temp) / "save.json"
            session.save(file, game, {}, {})
            loaded = session.load(file)[0]
            self.assertTrue(loaded.paused)
            self.assertEqual(loaded.clock, game.clock)
            self.assertEqual(game.undo().clock, self.clock)
            data = json.loads(file.read_text())
            data["clock"]["remaining"][0] = -1
            file.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                session.load(file)
            del data["clock"]
            file.write_text(json.dumps(data))
            self.assertIsNone(session.load(file)[0].clock)

    def test_arena(self):
        engine = Mock()
        engine.position.return_value = self.pos
        engines = dict(w=engine, b=engine)
        engine.until.side_effect = TimeoutError()
        engine.stop.return_value = None
        games = [arena.play(engines, [], white, self.clock, 1)
                 for white in ("native", "progressive")]
        engine.search_clock.assert_called_once_with(self.clock)
        engine.search.assert_called_once_with(600)
        self.assertEqual(engine.stop.call_count, 2)
        with patch.object(arena, "search", return_value=("e2e4", 250)):
            games.append(arena.play(engines, [], "native", self.clock, 1))
            self.assertEqual(games[-1]["trace"][0]["remaining_ms"], (5750, 5000))
            engine.position.side_effect = [self.pos, Position(START, False, ())]
            games.append(arena.play(engines, [], "native", self.clock, 1))
        self.assertEqual(arena.tally(games), dict(wins=1, losses=1, draws=1,
                         non_timeout_wins=0, non_timeout_losses=0,
                         native_timeouts=1, progressive_timeouts=1, unfinished=1))

    def test_real_mate_pair(self):
        engines = {}
        for side in "wb":
            engines[side] = Engine("daily", (1, 64), False)
            self.addCleanup(engines[side].close)
        for white in ("native", "progressive"):
            for engine in engines.values():
                engine.send("ucinewgame")
                engine.ready()
            game = arena.play(engines, ["f2f3", "e7e5", "g2g4"], white, self.clock, 1)
            summary = arena.tally([game])
            self.assertEqual(summary["non_timeout_wins"], int(white == "progressive"))
            self.assertEqual(summary["non_timeout_losses"], int(white == "native"))
            self.assertEqual(game["result"], "0-1")
            self.assertEqual(game["reason"], "将死 · 黑方胜")
            self.assertEqual(game["trace"][0]["move"], "d8h4")
