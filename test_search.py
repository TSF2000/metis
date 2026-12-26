"""Integration checks for search timing, session recovery and precomputed replies."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import session
from match import Game, Engine, Player, pace_ms


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.commands = []
        send = Engine.send
        def traced(engine, command):
            self.commands.append(command)
            send(engine, command)
        watch = patch.object(Engine, "send", traced)
        watch.start()
        self.addCleanup(watch.stop)
        self.player = Player()
        self.player.start()
        self.rev = 0
        self.game = Game(mode="daily", resources=(2, 64))
        self.addCleanup(self.shutdown)

    def shutdown(self):
        self.player.requests.put(None)
        self.player.join(15)
        self.assertFalse(self.player.is_alive())

    def request(self, game):
        self.rev += 1
        self.player.requests.put((self.rev, game, False))

    def event(self, name):
        while True:
            rev, kind, *args = self.player.events.get(timeout=15)
            if rev != self.rev:
                continue
            if kind == "error" and name != "error":
                self.fail(args)
            if kind == name:
                return args

    def board(self, state):
        game, pos, _, phase = self.event("board")
        self.assertEqual(state, phase)
        return game, pos

    def test_pace_and_force(self):
        self.assertEqual([pace_ms(i) for i in (1, 5, 6, 11, 21, 31, 41, 80)],
                         [600, 600, 1500, 3000, 5000, 7000, 9000, 9000])
        forced = "rnbqkbnr/ppppp1pp/5p2/7Q/4P3/8/PPPP1PPP/RNB1KBNR b KQkq - 1 2"
        self.request(replace(self.game, start=forced))
        self.board("forced")
        self.assertEqual(self.board("idle")[0].moves, ("g7g6",))
        self.assertFalse(any(c.startswith("go movetime") for c in self.commands))
        late = "8/pp3k2/2p2p1p/4p3/4P3/1P2K1P1/P6P/8 b - - 3 43"
        self.request(replace(self.game, start=late))
        game, pos = self.board("thinking")
        self.event("depth")
        self.assertIn("go movetime 9000", self.commands)
        self.player.force_revision = self.rev
        moved, _ = self.board("idle")
        self.assertIn(moved.moves[0], pos.legal)
        self.assertIn("stop", self.commands)

    def test_quick(self):
        import json
        game = replace(self.game, quick=True, ponder_limit=1, prediction="e2e4")
        for n, ms in zip((1,5,6,10,11,20,21,30,31,40,41,90),
                         (800,800,1600,1600,2800,2800,3600,3600,4200,4200,5000,5000)):
            self.assertEqual(pace_ms(n, True), ms)
        with TemporaryDirectory() as d:
            path = Path(d)/"save"
            session.save(path, game, {}, {})
            self.assertTrue(session.load(path)[0].quick)
            old = json.loads(path.read_text())
            del old["quick"]
            for seconds in (None, 7):
                path.write_text(json.dumps(dict(old, seconds=seconds)))
                restored = session.load(path)[0]
                self.assertFalse(restored.quick)
                self.assertEqual(restored.seconds, seconds)
        self.request(game)
        self.board("ponder")
        self.event("depth")
        self.assertIn("go ponder movetime 800", self.commands)
        self.request(self.player.predicted)
        self.board("hit")
        self.event("board")
        self.assertIn("ponderhit", self.commands)

    def test_quick_ponder_boundary(self):
        # Predicted black move ends move 5. White starts move 6.
        start = self.game.start.replace(" w ", " b ")[:-1]+"5"
        game = replace(self.game, start=start, human="b", prediction="e7e5",
                       quick=True, ponder_limit=1)
        self.request(game)
        self.board("ponder")
        self.event("capped")
        self.assertIn("go ponder movetime 1600", self.commands)
        self.request(self.player.predicted)
        self.board("hit")
        self.event("depth")
        self.assertIn("go movetime 600", self.commands)

    def test_capped_reply(self):
        start = replace(self.game, ponder_limit=1, prediction="e2e4")
        self.request(start)
        self.board("ponder")
        self.event("capped")
        self.assertFalse(self.player.engine.active)
        self.assertIn("go ponder movetime 600", self.commands)
        cached = self.player.cached.split()[1]
        self.request(replace(start, paused=True))
        self.board("idle")
        self.request(start)
        self.board("capped")
        self.assertEqual(self.commands.count("go ponder movetime 600"), 1)
        self.request(self.player.predicted)
        self.board("hit")
        game, _ = self.event("board")[:2]
        self.assertEqual(game.moves, ("e2e4", cached))
        self.assertFalse(any(c.startswith("go movetime") for c in self.commands))
        self.request(replace(start, seconds=2))
        self.board("ponder")
        self.event("capped")
        self.request(self.player.predicted)
        self.board("hit")
        self.event("depth")
        self.assertIn("go movetime 1000", self.commands)
        self.request(start)
        game, pos = self.board("ponder")
        self.event("capped")
        self.request(game.play(pos, "d2d4"))
        self.board("thinking")
        self.event("depth")
        self.assertIn("go movetime 600", self.commands)

    def test_process_recovery(self):
        self.request(self.game)
        game, pos = self.board("idle")
        old = self.player.engine
        old.send("quit")
        self.event("recovering")
        self.assertEqual(self.board("idle"), (game, pos))
        self.assertIsNot(self.player.engine, old)
        self.assertIsNotNone(old.process.poll())
        self.request(game.play(pos, "e2e4"))
        self.board("thinking")
        self.assertEqual(len(self.board("idle")[0].moves), 2)

    def test_restore(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)/"test.json"
            limits = {"daily": (2, 64), "high": (8, 2048)}
            caps = {"daily": 5, "high": -1}
            game = replace(self.game, human="b", seconds=7, ponder_limit=5,
                           start="r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 1 17",
                           moves=("e8g8", "e1c1"))
            session.save(path, game, limits, caps)
            restored, resources, ponder = session.load(path)
            self.assertTrue(restored.paused)
            self.assertEqual((resources, ponder), (limits, caps))
            self.request(restored)
            loaded, pos = self.board("idle")
            self.assertEqual(pos.side, "b")
            self.assertEqual(len(loaded.previous), 2)
            self.assertEqual(loaded.undo().moves, ())
            self.assertEqual(loaded.seconds, 7)
            self.request(replace(restored, moves=("a1a8",)))
            self.assertIn("非法", self.event("error")[0])
            self.assertFalse(any("moves a1a8" in cmd for cmd in self.commands))
            session.save(path, replace(game, moves=("e8g8\nquit",)), limits, caps)
            with self.assertRaises(ValueError):
                session.load(path)
