"""One GPU worker per enabled Play window. Stockfish never waits for a vote."""
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from queue import Queue
from threading import Event, Thread
import time

from fen import START
from lc0_uci import EXE, WEIGHTS, Lc0


@dataclass
class Vote:
    start: str
    moves: tuple
    deadline: float
    cancel: Event = field(default_factory=Event)
    move: str = ""


class Assistant(Thread):
    def __init__(self):
        super().__init__()
        self.pending = Queue()
        self.closing = Event()
        self.ready = Event()
        self.error = ""
        self.active = None

    def request(self, game, deadline):
        ticket = Vote(game.start, game.moves, deadline)
        self.pending.put(ticket)
        return ticket

    def close(self):
        self.closing.set()
        self.pending.put(None)
        ticket = self.active
        if ticket:
            ticket.cancel.set()

    def run(self):
        engine = None
        try:
            if not EXE.is_file() or not WEIGHTS.is_file():
                self.error = "缺少 Lc0 或 BT4"
                return
            engine = Lc0()
            engine.exchange("uci", "uciok", self.closing, 15)
            # isready alone does not load the CUDA network.
            engine.suggest(START, (), self.closing, limit="nodes 1")
            self.ready.set()
            while not self.closing.is_set():
                ticket = self.pending.get()
                if ticket is None:
                    return
                self.active = ticket
                if self.closing.is_set():
                    return
                ms = int((ticket.deadline - time.monotonic()) * 1000)
                if ms < 30 or ticket.cancel.is_set():
                    self.active = None
                    continue
                try:
                    move = engine.suggest(ticket.start, ticket.moves, ticket.cancel,
                                          limit=f"movetime {ms}", timeout=ms/1000 + 2)
                    if not ticket.cancel.is_set() and not self.closing.is_set():
                        ticket.move = move
                except CancelledError:
                    # Drain the previous bestmove before accepting another position.
                    # A cancelled isready may have no running search to stop.
                    if not self.closing.is_set() and engine.searching:
                        engine.exchange("stop", "bestmove ", self.closing, 1)
                finally:
                    self.active = None
        except CancelledError:
            pass
        except (OSError, RuntimeError, ValueError, IndexError) as exc:
            self.error = "GPU 超时" if isinstance(exc, TimeoutError) else "GPU 不可用"
        finally:
            self.active = None
            if engine:
                engine.close()


def allowance(game, side, budget):
    """Soft comparison window in ms, never use the full remaining clock."""
    if game.clock:
        return min(budget // 4, game.clock.left(side) // 30 + game.clock.inc // 2)
    return budget
