"""Optional, window-local second opinion. No access to saved games or grades."""
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from queue import Empty, Queue
from threading import Event, Thread

from history import Replay
from lc0_uci import EXE, WEIGHTS, Lc0
from metis_priority import foreground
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
        self.sf = self.lc = None

    def release(self):
        if self.lc:
            self.lc.close()
            self.lc = None
        if self.sf:
            self.sf.close()
            self.sf = None

    def run(self):
        try:
            while True:
                try:
                    task = self.pending.get(timeout=IDLE if self.sf else None)
                except Empty:
                    self.release()
                    continue
                if task is None:
                    return
                if task.cancel.is_set():
                    continue
                try:
                    task.result.put(self.compare(task))
                except (Cancelled, CancelledError):
                    self.release()
                except (OSError, RuntimeError, ValueError, IndexError) as exc:
                    task.result.put(("", "", "分析超时" if isinstance(exc, TimeoutError)
                                     else "请检查棋谱和引擎"))
                    self.release()
        finally:
            self.release()

    @foreground()
    def compare(self, task):
        if not EXE.is_file() or not WEIGHTS.is_file():
            return "", "", "未找到 Lc0 或 BT4 权重"
        game, index = task.game, task.ply - 1
        moves = game.moves[:index]
        if not self.sf:
            self.sf = Engine("daily", LIMITS, False)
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
