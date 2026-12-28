"""Local checks with temporary saves and simulated votes."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import session
from match import Game, Player, Position, START


class DualTests(unittest.TestCase):
    def test_save_compatibility(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.json"
            session.save(path, Game(dual=True), {}, {})
            self.assertTrue(session.load(path)[0].dual)
            data = json.loads(path.read_text())
            del data["dual"]
            path.write_text(json.dumps(data))
            self.assertFalse(session.load(path)[0].dual)
            data["dual"] = "false"
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                session.load(path)

    def test_disabled_and_undo(self):
        worker = Player()
        worker.sync_gpu(False)
        self.assertIsNone(worker.gpu)
        pos = Position(START, False, ("e2e4", "d2d4"))
        game = replace(Game(), dual=True)
        self.assertEqual(game.play(pos, "e2e4").undo(), game)

    def test_gpu_cancellation_preserves_history(self):
        from threading import Event
        from concurrent.futures import CancelledError
        from unittest.mock import patch
        import time
        from dual import Assistant
        start = "r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 1 17"
        game = Game(start=start, moves=("e8g8",), dual=True)
        active = Event()
        def suggest(fen, moves, cancel, **kwargs):
            if not moves:
                return "e2e4"
            if not active.is_set():
                active.set()
                cancel.wait(2)
                raise CancelledError
            return "e1c1"

        with patch("dual.EXE"), patch("dual.WEIGHTS"), patch("dual.Lc0") as create:
            engine = create.return_value
            engine.suggest.side_effect = suggest
            engine.searching = True
            gpu = Assistant()
            gpu.start()
            try:
                old = gpu.request(game, time.monotonic()+3)
                self.assertTrue(active.wait(2))
                old.cancel.set()
                fresh = gpu.request(game, time.monotonic()+3)
                end = time.monotonic()+2
                while not fresh.move and time.monotonic() < end:
                    time.sleep(.01)
                self.assertEqual((old.move, fresh.move), ("", "e1c1"))
                self.assertEqual(engine.suggest.call_args.args[:2], (start, game.moves))
                self.assertEqual(engine.exchange.call_args.args[:2], ("stop", "bestmove "))
            finally:
                gpu.close()
                gpu.join(2)
            self.assertFalse(gpu.is_alive())
            engine.close.assert_called_once()

    def test_gpu_unavailable(self):
        from unittest.mock import patch
        from dual import Assistant
        with patch("dual.EXE") as path, patch("dual.Lc0") as create:
            path.is_file.return_value = False
            gpu = Assistant()
            gpu.run()
            self.assertTrue(gpu.error)
            create.assert_not_called()

    def test_vote_and_budget(self):
        from unittest.mock import Mock, patch
        from match import Clock
        pos = Position(START, False, ("e2e4", "d2d4", "g1f3"))
        for case in ("agree", "different", "invalid", "mate", "force", "short",
                     "clock", "late", "outside", "cached", "hit"):
            with self.subTest(case=case), patch("match.time.monotonic", return_value=1.) as now:
                player = Player()
                player.engine = engine = Mock()
                player.gpu = gpu = Mock(error="")
                player.revision = 1
                player.current = Game(dual=True, ponder_limit=1)
                if case in ("clock", "short"):
                    clock = Clock.fresh(60000 if case=="clock" else 600, 0)
                    player.current = replace(player.current, clock=clock)
                gpu.request.return_value.move = {"agree":"e2e4", "invalid":"e2e5"}.get(case, "d2d4")
                first = "bestmove e2e4 ponder c7c5"
                engine.stop.return_value = first
                if case=="force":
                    player.force_revision = 1
                def line(timeout):
                    if engine.send.called and engine.send.call_args.args[0].startswith("go "):
                        if case=="late":
                            now.return_value = 2.01
                        return "bestmove g1f3" if case=="outside" else "bestmove d2d4"
                    if now.return_value==1.:
                        now.return_value = 1.25 if case=="short" else 1.75
                        score = "mate 2" if case=="mate" else "cp 20"
                        return f"info depth 10 score {score} pv e2e4"
                    return first
                engine.line.side_effect = line
                budget = player.current.clock.search_ms("w") if player.current.clock else 1000
                result = player.bestmove(pos, budget, case in ("hit","cached"), first if case=="cached" else None)
                self.assertEqual(result, "bestmove d2d4" if case in ("different","clock","hit") else first)
                if case in ("different","clock","late","outside"):
                    ms = 666 if case=="clock" else 240
                    engine.send.assert_called_once_with(f"go movetime {ms} searchmoves e2e4 d2d4")
                elif case=="hit":
                    self.assertEqual(engine.send.call_args_list[0].args, ("ponderhit",))
                else:
                    engine.send.assert_not_called()
                if player.current.clock:
                    engine.search_clock.assert_called_once_with(clock)
                    engine.stop.assert_not_called()
                if case in ("short","cached"):
                    gpu.request.assert_not_called()
                else:
                    gpu.request.return_value.cancel.set.assert_called_once()
