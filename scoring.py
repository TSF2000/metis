"""On-demand review using a separate single-threaded Stockfish process."""
from concurrent.futures import CancelledError
from contextlib import closing
from dataclasses import dataclass
from queue import Empty, Queue
from threading import Event, Thread
import time

from metis_priority import Preempted, check_review, reviewing
from match import Engine

LIMITS = (1, 64)
FAST = 25_000
DEEP = 250_000


@dataclass(frozen=True)
class Line:
    move: str
    value: int
    mate: bool = False
    reply: str = ""

    @property
    def score(self):
        return f"M{self.value:+d}" if self.mate else f"{self.value/100:+.2f}"


@dataclass(frozen=True)
class Grade:
    best: Line
    played: Line
    nodes: int

    @property
    def loss(self):
        if not (self.best.mate or self.played.mate):
            return max(0, self.best.value - self.played.value)

    @property
    def label(self):
        a, b = self.best, self.played
        if a.move == b.move:
            return "首选"
        if self.loss is not None:
            for limit, name in ((200, "严重失误"), (100, "失误"), (50, "不精确")):
                if self.loss >= limit:
                    return name
            return "接近首选" if b.value <= a.value else "建议复查"
        if b.mate and b.value < 0:
            return "仍被将杀" if a.mate and a.value < 0 else "遭遇将杀"
        if a.mate and a.value > 0:
            return "仍可将杀" if b.mate else "错过将杀"
        return "建议复查"

    @property
    def flagged(self):
        return (self.loss or 0) >= 50 or self.label in ("错过将杀", "遭遇将杀")


def parse_line(text):
    fields = text.split()
    if ("score" not in fields or "pv" not in fields or
            "lowerbound" in fields or "upperbound" in fields):
        return None
    score = fields.index("score")
    pv = fields[fields.index("pv")+1:]
    if not pv or fields[score+1] not in ("cp", "mate"):
        return None
    return Line(pv[0], int(fields[score+2]), fields[score+1] == "mate",
                pv[1] if len(pv) > 1 else "")


class Cancelled(Exception):
    pass


def search(engine, nodes, cancel, move=""):
    if cancel.is_set():
        raise Cancelled
    engine.send(f"go nodes {nodes}" + (" searchmoves " + move if move else ""))
    deadline = time.monotonic() + 60
    latest = None
    while not cancel.is_set():
        check_review()
        if time.monotonic() >= deadline:
            raise TimeoutError("复盘搜索超时")
        try:
            text = engine.line(.1)
        except Empty:
            continue
        if text.startswith("bestmove "):
            best = text.split()[1]
            # A node limit can cut off an aspiration search. The final bestmove
            # may have only a bound. Keep the last fully scored PV as a pair.
            if latest is None or (move and (best != move or latest.move != move)):
                raise RuntimeError("未获取有效评分")
            return latest
        if text.startswith("info depth "):
            line = parse_line(text)
            if line:
                latest = line
    raise Cancelled


def evaluate(engine, game, ply, nodes, cancel):
    move = game.moves[ply-1]
    pos = engine.position(game.moves[:ply-1], game.start)
    if move not in pos.legal or pos.fen.split()[0] != game.layouts[ply-1]:
        raise ValueError("棋谱与局面不符")
    best = search(engine, nodes, cancel)
    played = best if best.move == move else search(engine, nodes, cancel, move)
    return Grade(best, played, nodes)


class Analysis(Thread):
    """Each job owns its queue so a late result cannot reach a different game."""
    def __init__(self, game, plies, nodes, cache=None):
        super().__init__()
        self.game, self.plies, self.nodes = game, plies, nodes
        self.cache = cache
        self.cancel = Event()
        self.results = Queue()
        self.error = ""

    def run(self):
        remaining = iter(self.plies)
        ply = next(remaining, None)
        while not self.cancel.is_set():
            try:
                with reviewing(self.cancel), closing(Engine("daily", LIMITS, False)) as engine:
                    while ply is not None and not self.cancel.is_set():
                        check_review()
                        grade = evaluate(engine, self.game, ply, self.nodes, self.cancel)
                        if self.cache is not None:
                            self.cache.save(ply, grade)
                        self.results.put((ply, grade))
                        ply = next(remaining, None)
                return
            except Preempted:
                continue
            except (Cancelled, CancelledError):
                return
            except (RuntimeError, OSError, ValueError, IndexError) as exc:
                self.error = str(exc)
                return
