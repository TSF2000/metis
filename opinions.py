"""Optional, window-local second opinion. No access to saved games or grades."""
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from queue import Empty, Queue
import time
from threading import Event, Thread

from history import Replay
from lc0_uci import EXE, WEIGHTS, Lc0
from metis_priority import PLAY, Preempted, present, reviewing
from match import Engine
from scoring import Cancelled, FAST, LIMITS, search

NODES = 128
IDLE = 60


@dataclass
class Request:
    game: Replay
    ply: int
    preferred: str = ""
    cancel: Event = field(default_factory=Event)
    result: Queue = field(default_factory=Queue)


class Opinions(Thread):
    """Serialize requests and retire engines after inactivity or interrupted UCI."""
    def __init__(self):
        super().__init__()
        self.pending = Queue()
        self.sf = self.lc = self.game = None

    def release(self):
        lc, sf = self.lc, self.sf
        self.sf = self.lc = self.game = None
        try:
            if lc:
                lc.close()
        finally:
            if sf:
                sf.close()

    def run(self):
        expires = 0
        try:
            while True:
                if self.sf and (time.monotonic() >= expires or present(PLAY)):
                    self.release()
                try:
                    task = self.pending.get(timeout=.1 if self.sf else None)
                except Empty:
                    continue
                if task is None:
                    return
                if task.cancel.is_set():
                    continue
                try:
                    while not task.cancel.is_set():
                        try:
                            result = self.compare(task)
                        except Preempted:
                            self.release()
                            continue
                        expires = time.monotonic() + IDLE
                        if not task.cancel.is_set():
                            task.result.put(result)
                        break
                except (Cancelled, CancelledError):
                    self.release()
                except (OSError, RuntimeError, ValueError, IndexError) as exc:
                    task.result.put(("", "", "分析超时" if isinstance(exc, TimeoutError)
                                     else "请检查棋谱和引擎"))
                    self.release()
        finally:
            self.release()

    def compare(self, task):
        with reviewing(task.cancel if task else Event(), self.release):
            return self._compare(task)

    def _compare(self, task):
        if not EXE.is_file() or not WEIGHTS.is_file():
            return "", "", "未找到 Lc0 或 BT4 权重"
        game, index = task.game, task.ply - 1
        moves = game.moves[:index]
        if not self.sf:
            self.sf = Engine("daily", LIMITS, False)
        elif self.game is not game:
            self.sf.send("ucinewgame")
            self.sf.ready()
        self.game = game
        pos = self.sf.position(moves, game.start)
        if game.moves[index] not in pos.legal or pos.fen.split()[0] != game.layouts[index]:
            raise ValueError
        best = task.preferred or search(self.sf, FAST, task.cancel).move
        if best not in pos.legal:
            raise ValueError
        if task.cancel.is_set():
            raise Cancelled
        if not self.lc:
            self.lc = Lc0()
            self.lc.exchange("uci", "uciok", task.cancel, 15)
        move = self.lc.suggest(game.start, moves, task.cancel, limit=f"nodes {NODES}")
        if move not in pos.legal:
            raise ValueError
        return best, move, ""
