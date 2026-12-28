"""Desktop scheduler tests. No game files or engine launches."""
import os
from threading import Event
import unittest
from unittest.mock import Mock, patch

from metis_priority import check_review, playing
from scoring import Analysis


class Scheduling(unittest.TestCase):
    def setUp(self):
        prefix = rf"Local\Metis.Test.{os.getpid()}."
        for name in ("PLAY", "FOREGROUND", "STANDBY"):
            replacement = patch("metis_priority." + name, prefix + name)
            replacement.start()
            self.addCleanup(replacement.stop)
        play = patch("opinions.PLAY", prefix + "PLAY")
        play.start()
        self.addCleanup(play.stop)

    def test_release_both_after_close_error(self):
        from opinions import Opinions
        worker = Opinions()
        worker.sf = sf = Mock()
        worker.lc = Mock()
        worker.lc.close.side_effect = OSError
        with self.assertRaises(OSError):
            worker.release()
        worker.release()
        sf.close.assert_called_once()

    def test_shutdown_unresponsive_engine(self):
        from subprocess import TimeoutExpired
        from metis_priority import shutdown
        process, reader = Mock(), Mock()
        process.poll.return_value = None
        process.wait.side_effect = [TimeoutExpired("engine", 1), 0]
        reader.is_alive.return_value = False
        shutdown(process, reader, 1)
        process.kill.assert_called_once()
        self.assertEqual(process.wait.call_count, 2)
        reader.join.assert_called_once()
        process.stdin.close.assert_called_once()
        process.stdout.close.assert_called_once()

    @unittest.skipUnless(os.name == "nt", "Windows session events")
    def test_interruption_keeps_completed_grades(self):
        started, released, proceed = Event(), Event(), Event()
        calls = []

        def evaluate(engine, game, ply, nodes, cancel):
            calls.append(ply)
            if calls == [1, 2]:
                started.set()
                proceed.wait(3)
                check_review()
            return ply

        job = Analysis(None, [1, 2], 1)
        with patch("scoring.Engine") as engine, patch("scoring.evaluate", evaluate):
            engine.return_value.close.side_effect = released.set
            job.start()
            self.assertTrue(started.wait(3))
            with playing():
                proceed.set()
                self.assertTrue(released.wait(3))
                self.assertEqual(calls, [1, 2])
            job.join(3)
            self.assertFalse(job.is_alive())
            self.assertEqual(calls, [1, 2, 2])
            self.assertEqual(list(job.results.queue), [(1, 1), (2, 2)])

    @unittest.skipUnless(os.name == "nt", "Windows session events")
    def test_cancel_waiting(self):
        with playing(), patch("scoring.Engine") as engine:
            job = Analysis(None, [1], 1)
            job.start()
            job.cancel.set()
            job.join(2)
            self.assertFalse(job.is_alive())
            engine.assert_not_called()

    def test_review_reuse_and_game_boundary(self):
        from history import Replay, START
        from opinions import Opinions, Request

        def game():
            return Replay(START, "w", ("e2e4",), (START.split()[0],), "")

        with patch("opinions.EXE"), patch("opinions.WEIGHTS"), patch("opinions.Engine") as sf, \
                patch("opinions.Lc0") as lc:
            pos = sf.return_value.position.return_value
            pos.legal, pos.fen = ("e2e4", "d2d4"), START
            lc.return_value.suggest.return_value = "d2d4"
            worker = Opinions()
            first = game()
            try:
                for replay in [first, first, game()]:
                    self.assertEqual(worker.compare(Request(replay, 1, "e2e4")),
                                     ("e2e4", "d2d4", ""))
                sf.assert_called_once()
                lc.assert_called_once()
                sf.return_value.send.assert_called_once_with("ucinewgame")
                sf.return_value.ready.assert_called_once()
            finally:
                worker.release()
            sf.return_value.close.assert_called_once()
            lc.return_value.close.assert_called_once()
