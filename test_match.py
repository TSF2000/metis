import unittest
from dataclasses import replace
from unittest.mock import patch
from match import Game, Engine, Player, Position
from fen import START, validate_fen, pieces, layout
from analyze import check_resources
import time


class MatchTests(unittest.TestCase):
    def test_setup(self):
        for fen in (START, "4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 24",
                    "r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 1 17",
                    "7k/8/8/8/8/8/7R/K7 b - - 0 1"):
            self.assertEqual(layout(pieces(fen)), fen.split()[0])
            self.assertEqual(validate_fen(fen), fen)
        for fen in ("", START + "\nquit", "8/8/8/8/8/8/8/8 w - - 0 1",
                    "8/8/8/8/8/8/8/3kK3 w - - 0 1",
                    "7k/8/8/8/8/8/7R/K7 w - - 0 1",
                    "7k/8/8/8/8/8/8/KP6 b - - 0 1",
                    "7k/8/8/8/8/8/8/K7 b K - 0 1",
                    "7k/8/8/8/8/8/8/K7 b - a3 0 1",
                    "7k/8/8/8/8/8/8/K8 b - - 0 1",
                    "7k/8/8/8/8/8/8/K7 b - - 0 0",
                    "7k/8/8/8/8/8/8/K7 b - - -1 1",
                    "7k/8/8/8/8/8/5n2/7K b - - 0 1"):
            with self.subTest(fen=fen), self.assertRaises(ValueError):
                validate_fen(fen)
        for bad in ((0, 1), (13, 1), (2, 0), (2, 8193)):
            with self.assertRaises(ValueError):
                check_resources(*bad)
        check_resources(12, 8192)

    def test_custom_history(self):
        fen = "r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 1 17"
        e = Engine("high", (2, 64))
        self.addCleanup(e.close)
        game = Game(start=fen, resources=(2, 64))
        before = e.position((), fen)
        game = game.play(before, "e8g8")
        self.assertIsNone(game.undo_index)
        pos = e.position(game.moves, fen)
        pending = game.play(pos, "e1c1")
        self.assertEqual(pending.undo(), game)
        pos = e.position(pending.moves, fen)
        replied = pending.play(pos, pos.legal[0])
        self.assertEqual(replace(replied, prediction="g1f3").undo(), game)
        self.assertEqual(len(replied.previous), 3)
        rows = list(replied.move_rows())
        self.assertEqual(rows[0].split(), ["17.", "e8g8"])
        self.assertEqual(rows[1].split()[0:2], ["18.", "e1c1"])
        self.assertEqual(e.position(game.moves, fen).side, "w")
        self.assertIn("e5d6", e.position((), "4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 24").legal)
        self.assertIn("a7a8n", e.position((), "4k3/P7/8/8/8/8/8/4K3 w - - 0 1").legal)

    def test_rules(self):
        e = Engine("daily")
        self.addCleanup(e.close)
        def position(line):
            return e.position(line.split())
        self.assertEqual(len(position("").legal), 20)
        self.assertIn("e1g1", position("e2e4 e7e5 g1f3 b8c6 f1c4 g8f6").legal)
        self.assertIn("e5d6", position("e2e4 a7a6 e4e5 d7d5").legal)
        pos = position("a2a4 h7h5 a4a5 h5h4 a5a6 h4h3 a6b7 h3g2")
        self.assertEqual({m[4] for m in pos.legal if m.startswith("b7a8")}, set("qrbn"))
        mate = position("f2f3 e7e5 g2g4 d8h4")
        self.assertEqual(mate.result(()), "将死 · 黑方胜")
        start = position("")
        repeated = position("g1f3 g8f6 f3g1 f6g8")
        self.assertIn("重复", repeated.result((start.key, start.key)))
        with self.assertRaises(ValueError):
            Game().play(start, "e2e5")
        self.assertIn("不足", Position("8/8/8/8/8/8/K7/7k w - - 0 1",False,("a2a3",)).result(()))

    def test_session(self):
        commands = []
        send = Engine.send
        def trace(engine, command):
            commands.append(command)
            send(engine, command)
        with patch.object(Engine, "send", trace):
            worker = Player()
            worker.start()
            rev = 0
            def request(game, new=False):
                nonlocal rev
                rev += 1
                worker.requests.put((rev, game, new))
            def board(state):
                while True:
                    version, kind, *data = worker.events.get(timeout=20)
                    if kind == "error":
                        self.fail(data)
                    if version == rev and kind == "board":
                        self.assertEqual(data[-1], state)
                        return data[:2]
            try:
                opening = Game(human="b", seconds=1)
                request(opening, True)
                board("thinking")
                game, pos = board("ponder")
                first = worker.engine.process
                time.sleep(1.1)
                request(worker.predicted)
                board("hit")
                self.assertIn("ponderhit", commands)
                game, pos = board("ponder")
                self.assertIs(first, worker.engine.process)
                other = next(m for m in pos.legal if m != worker.predicted.moves[-1])
                request(game.play(pos, other))
                board("thinking")
                self.assertIn("stop", commands)
                game, pos = board("ponder")
                self.assertEqual(game.moves[-2], other)
                request(replace(game, paused=True))
                board("idle")
                self.assertFalse(worker.engine.active)
                request(game)
                board("ponder")
                request(replace(game, resources=(3, 96)))
                tuned, _ = board("ponder")
                self.assertEqual(tuned.moves, game.moves)
                self.assertIs(worker.engine.process, first)
                self.assertIn("setoption name Threads value 3", commands)
                self.assertIn("setoption name Hash value 96", commands)
                request(tuned.undo())
                undone, _ = board("idle")
                self.assertEqual(undone.moves, game.moves[:-2])
                self.assertFalse(worker.engine.active)
                request(Game(mode="extreme", human="b", seconds=30), True)
                board("thinking")
                self.assertIsNotNone(first.poll())
                extreme = worker.engine.process
                request(Game(mode="extreme"), True)
                self.assertFalse(board("idle")[0].moves)
                self.assertIs(extreme, worker.engine.process)
                request(Game(mode="daily", human="b", seconds=1), True)
                board("thinking")
                self.assertIsNotNone(extreme.poll())
                daily = worker.engine.process
                self.assertEqual(len(board("idle")[0].moves), 1)
                self.assertFalse(worker.engine.active)
                for n in (6, 10, 12):
                    self.assertIn(f"setoption name Threads value {n}", commands)
                request(opening, True)
                board("thinking")
                board("ponder")
                self.assertIsNotNone(daily.poll())
                final = worker.engine.process
            finally:
                worker.requests.put(None)
                worker.join(25)
            self.assertFalse(worker.is_alive())
            self.assertIsNotNone(final.poll())


if __name__ == "__main__":
    unittest.main()
