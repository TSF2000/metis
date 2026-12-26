"""Screening, on-disk round trips and paired results."""
from contextlib import closing
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import book_arena
from match import Engine, Game, Position, START, choose_book_move, opening_book
from scoring import Line
from screen_book import candidates, compile_book, evaluate


class BookTests(unittest.TestCase):
    def test_margin(self):
        lines = [Line("e2e4", 30), Line("d2d4", 5), Line("a2a3", 4)]
        allowed = {"d2d4", "a2a3"}
        self.assertEqual(candidates(lines, allowed, 25), ["d2d4"])
        self.assertEqual(candidates([Line("a2a3", 1, True)], allowed, 25), [])
        self.assertEqual(candidates([], allowed, 25), [])

    def test_partial_iteration(self):
        engine = Mock()
        engine.until.side_effect = [
            "info depth 5 multipv 1 score cp 30 pv e2e4",
            "info depth 5 multipv 2 score cp 22 pv d2d4",
            "info depth 6 multipv 1 score cp 60 lowerbound pv d2d4",
            "info depth 6 multipv 2 score cp 29 pv e2e4",
            "bestmove d2d4"]
        self.assertEqual(evaluate(engine, 2, 5000), [Line("e2e4", 30), Line("d2d4", 22)])

    def test_choice(self):
        pos = Position(START, False, ("e2e4", "d2d4"))
        book = {(): ["e2e5", "d2d4", "e2e4"]}
        self.assertEqual(choose_book_move(book, Game(), pos), "d2d4")
        rng = Random(19)
        self.assertEqual({choose_book_move(book, Game(), pos, varied=True, rng=rng)
                          for _ in range(20)}, set(pos.legal))
        self.assertIsNone(choose_book_move(book, Game(start=START[:-1]+"2"), pos))

    def test_round_trip_and_color(self):
        with TemporaryDirectory() as tmp, closing(Engine("daily", (1, 64), False)) as first:
            pos = first.position(())
            path = Path(tmp)/"sample.uci"
            path.write_text("\n".join(pos.legal), encoding="ascii")
            out = path.with_suffix(".book.json")
            compile_book(path, out, 1, 10000, 25)
            book = opening_book(out)
            self.assertTrue(set(book[()]) <= set(pos.legal))
            with closing(Engine("daily", (1, 64), False)) as second:
                prefix = ("f2f3", "e7e5", "g2g4")
                for white in (0, 1):
                    game = book_arena.play([first, second], [{prefix: ["d8h4"]}]*2,
                                           prefix, white, Random(1), 5000, 1)
                    self.assertEqual(game["screened_color"], "b" if not white else "w")
                    self.assertEqual(game["result"], "loss" if white else "win")
