"""Single-owner UCI session. Tk submits immutable game snapshots."""
from contextlib import ExitStack
from dataclasses import dataclass, replace
from queue import Queue, Empty
from threading import Thread
import json
import os
import random
from pathlib import Path
import subprocess
import time

from analyze import ENGINE, MODES, DEFAULT_MODE, engine_options, check_resources
from fen import START, pieces, validate_fen
from metis_priority import foreground
from dual import Assistant, allowance


TRIAL = (800, 1600, 2800, 3600, 4200, 5000)


def pace_ms(fullmove, quick=False):
    """Follow the game clock's move number, including black-to-move setups."""
    budgets = TRIAL if quick else (600, 1500, 3000, 5000, 7000, 9000)
    return budgets[sum(fullmove > last for last in (5, 10, 20, 30, 40))]


@dataclass(frozen=True)
class Position:
    fen: str
    check: bool
    legal: tuple

    @property
    def side(self):
        return self.fen.split()[1]

    @property
    def key(self):
        layout, side, rights, ep = self.fen.split()[:4]
        # A pinned pawn may have a nominal but unusable en passant target.
        board = pieces(self.fen)
        if not any(m[2:4] == ep and board[m[:2]].lower() == "p" for m in self.legal):
            ep = "-"
        return layout, side, rights, ep

    def result(self, previous):
        if not self.legal:
            if self.check:
                return "将死 · " + ("黑方胜" if self.side == "w" else "白方胜")
            return "和棋 · 逼和"
        if previous.count(self.key) >= 2:
            return "和棋 · 三次重复"
        if int(self.fen.split()[4]) >= 100:
            return "和棋 · 五十回合"
        material = [(s, p.lower()) for s, p in pieces(self.fen).items() if p.lower() != "k"]
        if (len(material) == 1 and material[0][1] == "n" or
                all(p == "b" for s, p in material) and
                len({(ord(s[0])+int(s[1])) % 2 for s, p in material}) <= 1):
            return "和棋 · 子力不足"
        return ""


@dataclass(frozen=True)
class Clock:
    base: int  # milliseconds per side
    inc: int
    remaining: tuple
    history: tuple = ()

    @classmethod
    def fresh(cls, base, inc):
        return cls(base, inc, (base, base))

    def left(self, side):
        return self.remaining[side == "b"]

    def charge(self, side, elapsed, moved=False):
        times = list(self.remaining)
        i = int(side == "b")
        times[i] = max(0, times[i] - elapsed)
        history = self.history
        if moved and times[i]:
            times[i] += self.inc
            history += (self.remaining,)
        return replace(self, remaining=tuple(times), history=history)

    def undo(self, count):
        if count > len(self.history):
            return Clock.fresh(self.base, self.inc)
        return replace(self, remaining=self.history[-count], history=self.history[:-count])

    @property
    def result(self):
        if 0 in self.remaining:
            return "超时 · " + ("黑方胜" if not self.remaining[0] else "白方胜")
        return ""

    def search_ms(self, side):
        """Soft deadline for stop and pipe latency. Charge the actual elapsed time."""
        left = self.left(side)
        reserve = min(100, left // 4, max(20, left // 50))
        return left - reserve

    def command(self):
        w, b = self.remaining
        return f"go wtime {w} btime {b} winc {self.inc} binc {self.inc}"


@dataclass(frozen=True)
class Game:
    mode: str = DEFAULT_MODE
    human: str = "w"
    seconds: int | None = None
    moves: tuple = ()
    previous: tuple = ()
    paused: bool = False
    prediction: str = ""
    start: str = START
    resources: tuple | None = None
    ponder_limit: int | None = None
    quick: bool = False
    clock: Clock | None = None
    dynamic: bool = False
    dual: bool = False

    @property
    def ponder_seconds(self):
        return 0 if self.clock else self.ponder_preference

    @property
    def ponder_preference(self):
        if self.ponder_limit is not None:
            return self.ponder_limit
        return 30 if MODES[self.mode].ponder else 0

    def budget_ms(self, pos):
        if self.seconds:
            return self.seconds * 1000
        base = pace_ms(int(pos.fen.split()[5]), self.quick)
        if self.clock or not self.dynamic or len(pos.legal) < 2:
            return base
        # A check with choices or a promotion deserves one bounded extension.
        if pos.check or any(len(move) == 5 for move in pos.legal):
            return base + min(1500, base // 2)
        return base

    @property
    def limits(self):
        profile = MODES[self.mode]
        return self.resources or (profile.threads, profile.hash_mib)

    @property
    def undo_index(self):
        # Each key records the side to move before that ply.
        for i in range(len(self.previous)-1, -1, -1):
            if self.previous[i][1] == self.human:
                return i
        return None

    def undo(self):
        i = self.undo_index
        if i is None:
            return self
        return replace(self, moves=self.moves[:i], previous=self.previous[:i], prediction="",
                       clock=self.clock.undo(len(self.moves)-i) if self.clock else None)

    def move_rows(self):
        fields = self.start.split()
        number = int(fields[5])
        moves = (("",) if fields[1] == "b" and self.moves else ()) + self.moves
        for j in range(0, len(moves), 2):
            black = moves[j+1] if j+1 < len(moves) else ""
            yield f"{number+j//2:5}.   {moves[j]:7}  {black}"

    def play(self, pos, move, elapsed=0):
        if move not in pos.legal:
            raise ValueError(f"非法着法 {move}")
        clock = self.clock.charge(pos.side, elapsed, True) if self.clock else None
        if clock and clock.result:
            return replace(self, clock=clock)
        return replace(self, clock=clock, moves=self.moves+(move,), previous=self.previous+(pos.key,),
                       prediction="")


class Engine:
    def __init__(self, mode, limits=None, ponder=None, *, executable=ENGINE):
        self.mode = mode
        profile = MODES[mode]
        self.ponder = profile.ponder if ponder is None else ponder
        self.limits = limits or (profile.threads, profile.hash_mib)
        check_resources(*self.limits)
        self.lines = Queue()
        self.active = False
        self.process = subprocess.Popen(
            [executable], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            creationflags=profile.priority | getattr(subprocess, "CREATE_NO_WINDOW", 0),
            text=True, encoding="utf-8")
        self.reader = Thread(target=self.read, daemon=True)
        self.reader.start()
        try:
            self.send("uci")
            self.identity = self.until("id name ")[8:]
            self.network = self.until("option name EvalFile type string default ").split()[-1]
            self.until("uciok")
            for name, value in engine_options(profile._replace(ponder=self.ponder), *self.limits).items():
                self.send(f"setoption name {name} value {value}")
            self.ready()
        except Exception:
            self.close()
            raise

    def syzygy(self, directory):
        assert not self.active
        path = Path(directory).expanduser().resolve()
        if (any(c in str(path) for c in "\r\n") or not path.is_dir()
                or not any(path.glob("*.rtbw"))):
            raise ValueError("Syzygy 路径无效或缺少 .rtbw 文件")
        self.send(f"setoption name SyzygyPath value {path}")
        self.ready()

    def read(self):
        try:
            for line in self.process.stdout:
                self.lines.put(line.strip())
        finally:
            self.lines.put(None)

    def send(self, command):
        print(command, file=self.process.stdin, flush=True)

    def line(self, timeout):
        line = self.lines.get(timeout=timeout)
        if line is None:
            raise RuntimeError("引擎已退出")
        if line.startswith("info depth ") and getattr(self, "on_info", None):
            self.on_info(line)
        return line

    def until(self, prefix, timeout=20):
        deadline = time.monotonic() + timeout
        while True:
            try:
                line = self.line(max(0, deadline-time.monotonic()))
            except Empty:
                raise TimeoutError(f"引擎超时 {prefix}") from None
            if line.startswith(prefix):
                return line

    def ready(self):
        self.send("isready")
        self.until("readyok")

    def configure(self, limits, ponder):
        assert not self.active
        check_resources(*limits)
        if self.limits != limits or self.ponder != ponder:
            # Stockfish reallocates the current hash when rebuilding its thread pool.
            changes = list(zip(("Threads", "Hash"), self.limits, limits))
            if limits[1] < self.limits[1]:
                changes.reverse()
            for name, old, new in changes:
                if old != new:
                    self.send(f"setoption name {name} value {new}")
            if self.ponder != ponder:
                self.send(f"setoption name Ponder value {str(ponder).lower()}")
            self.ready()
            self.limits = limits
            self.ponder = ponder

    def position(self, moves, start=START):
        assert not self.active
        base = "startpos" if start == START else "fen " + validate_fen(start)
        self.send("position " + base + (" moves " + " ".join(moves) if moves else ""))
        self.send("d")
        fen = self.until("Fen: ")[5:]
        check = bool(self.until("Checkers:")[9:].strip())
        self.send("go perft 1")
        legal = []
        while True:
            line = self.until("")
            if line.startswith("Nodes searched:"):
                if int(line.split()[-1]) != len(legal):
                    raise RuntimeError("合法着法数量不一致")
                return Position(fen, check, tuple(legal))
            if line.endswith(": 1") and len(line) in (7, 8):
                legal.append(line.split(":")[0])

    def search(self, milliseconds, ponder=False):
        self.send(("go ponder" if ponder else "go") + f" movetime {milliseconds}")
        self.active = True

    def search_clock(self, clock):
        self.send(clock.command())
        self.active = True

    def stop(self):
        if self.active:
            self.send("stop")
            best = self.until("bestmove ", 5)
            self.active = False
            return best

    def close(self):
        p = self.process
        try:
            if p.poll() is None:
                self.send("quit")
                p.wait(timeout=4)
        except (OSError, subprocess.TimeoutExpired):
            p.kill()
            p.wait()
        self.reader.join()
        p.stdout.close()
        try:
            p.stdin.close()
        except BrokenPipeError:
            pass  # The child exited while a command was buffered.


def opening_book(path):
    """Index ordered UCI lines. Only a legal candidate can leave the index."""
    book = {}
    if path and str(path).lower().endswith(".book.json"):
        data = json.loads(Path(path).expanduser().read_text(encoding="utf8"))
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("moves"), dict):
            raise ValueError("筛选开局库格式错误")
        for prefix, options in data["moves"].items():
            if not isinstance(options, list) or not all(isinstance(m, str) for m in options):
                raise ValueError("开局候选格式错误")
            book[tuple(prefix.split())] = list(dict.fromkeys(options))
    elif path:
        with Path(path).expanduser().open(encoding="utf-8-sig") as source:
            for line in source:
                moves = tuple(line.split())
                for i, move in enumerate(moves[:64]):
                    book.setdefault(moves[:i], []).append(move)
    return book


def choose_book_move(book, game, pos, *, varied=False, rng=random):
    if game.start == START and book:
        moves = [m for m in book.get(game.moves, ()) if m in pos.legal]
        if moves:
            return rng.choice(moves) if varied else moves[0]


class Player(Thread):
    """Only this thread issues UCI commands, including stops and retries."""
    def __init__(self):
        super().__init__()
        self.requests = Queue()
        self.priority = ExitStack()
        self.events = Queue()
        self.engine = None
        self.predicted = None
        self.book = None
        self.book_path = os.getenv("METIS_BOOK")
        self.table_path = os.getenv("METIS_SYZYGY")
        self.gpu = None
        self.force_revision = None
        self.current = None
        self.cached = None
        self.suspended = None

    def reset(self):
        self.sync_gpu(False)
        if self.engine:
            self.engine.close()
            self.engine = None
        self.predicted = self.cached = self.suspended = None

    def emit(self, kind, *data):
        if kind == "board":
            game, _, result, _ = data
            if game.paused or result:
                self.priority.close()
        self.events.put((self.revision, kind, *data))

    def run(self):
        retried = False
        try:
            while True:
                try:
                    wait = .05 if self.predicted and not self.cached else .5
                    try:
                        request = self.requests.get(timeout=wait)
                    except Empty:
                        self.idle()
                        continue
                    while request is not None and not self.requests.empty():
                        request = self.requests.get()
                    if request is None:
                        return
                    self.revision, self.current, new = request
                    # Overlap handles so a new move never opens a scheduling gap.
                    previous = self.priority.pop_all()
                    try:
                        self.priority.enter_context(foreground())
                    finally:
                        previous.close()
                    retried = False
                    self.handle(self.current, new)
                except Exception as exc:
                    self.reset()
                    if (not retried and self.requests.empty()
                            and isinstance(exc, (OSError, RuntimeError))):
                        retried = True
                        self.emit("recovering")
                        try:
                            self.handle(self.current, True)
                            continue
                        except Exception as retry_error:
                            self.reset()
                            exc = retry_error
                    self.priority.close()
                    self.emit("error", str(exc))
        finally:
            try:
                self.reset()
            finally:
                self.priority.close()

    def info(self, line):
        if line.startswith("info depth ") and " nps " in line:
            fields = line.split()
            def metric(name):
                return int(fields[fields.index(name)+1]) if name in fields else 0
            self.emit("depth", fields[2], metric("nps"), metric("nodes"),
                      metric("hashfull"), metric("time"))

    def idle(self):
        if self.gpu and self.gpu_status() != self.gpu_state:
            self.gpu_state = self.gpu_status()
            self.emit("dual", *self.gpu_state)
        engine = self.engine
        if not engine:
            return
        if engine.process.poll() is not None:
            raise RuntimeError("引擎意外退出")
        if not self.predicted or self.cached:
            return
        while not engine.lines.empty():
            self.info(engine.line(0))
        cap = self.predicted.ponder_seconds
        if cap > 0 and time.monotonic() - self.ponder_start >= cap:
            # Keep the result only for this precise prediction and history.
            self.cached = engine.stop()
            self.emit("capped")

    def book_move(self, game, pos):
        return choose_book_move(self.book, game, pos,
                                varied=str(self.book_path).lower().endswith(".book.json"))

    def human_turn(self, game, pos, result):
        if (result or game.paused or not game.ponder_seconds
                or game.prediction not in pos.legal or not self.requests.empty()):
            return "idle"
        expected = game.play(pos, game.prediction)
        if self.suspended and game == self.suspended[0]:
            self.predicted = expected
            _, self.expected_position, self.cached = self.suspended
            self.suspended = None
            return "capped"
        future = self.engine.position(expected.moves, expected.start)
        if future.result(expected.previous) or len(future.legal) == 1 or self.book_move(expected, future):
            return "idle"
        self.ponder_source = game
        self.expected_position = future
        self.predicted = expected
        self.ponder_start = time.monotonic()
        self.engine.search(game.budget_ms(future), ponder=True)
        return "ponder"

    def prepare(self, game, new):
        if self.engine:
            self.engine.stop()
            if self.engine.mode != game.mode:
                self.reset()
        ponder = bool(game.ponder_seconds)
        if not self.engine:
            if self.book is None:
                self.book = opening_book(self.book_path)
            self.engine = Engine(game.mode, game.limits, ponder)
            if self.table_path:
                self.engine.syzygy(self.table_path)
        else:
            self.engine.configure(game.limits, ponder)
            if new:
                self.engine.send("ucinewgame")
                self.engine.ready()
        # Saved moves are untrusted. Validate each ply before passing it to UCI
        # and reconstruct repetition history rather than trusting serialized keys.
        if game.moves and not game.previous:
            replay = replace(game, moves=(), clock=None)
            for move in game.moves:
                if not self.requests.empty():
                    return None
                before = self.engine.position(replay.moves, replay.start)
                if before.result(replay.previous):
                    raise ValueError("存档含终局之后的走法")
                replay = replay.play(before, move)
            game = replace(game, previous=replay.previous)
        return game

    def gpu_status(self):
        if self.gpu.error:
            return self.gpu.error + " · 仅 Stockfish", True
        if self.gpu.ready.is_set():
            return "双引擎 · GPU 已就绪", False
        return "双引擎 · 正在加载 BT4", False

    def sync_gpu(self, enabled):
        if not enabled:
            if self.gpu:
                self.gpu.close()
                self.gpu = None
            return
        if not self.gpu:
            self.gpu = Assistant()
            self.gpu.start()
        self.gpu_state = self.gpu_status()
        self.emit("dual", *self.gpu_state)

    def bestmove(self, pos, budget, hit, cached):
        engine = self.engine
        started = time.monotonic()
        if self.current.clock:
            engine.search_clock(self.current.clock)
        elif hit and not cached:
            engine.send("ponderhit")
        else:
            if cached:
                budget -= self.current.ponder_seconds * 1000
                if budget <= 0:
                    if self.gpu:
                        self.emit("dual", "预判已完成 · 沿用 Stockfish", False)
                    return cached
            engine.search(budget)
        deadline = started + budget/1000 + (0 if self.current.clock else 10)
        if not self.gpu or self.gpu.error:
            return self.wait_move(deadline)
        window = allowance(self.current, pos.side, budget)
        if window < 250:
            self.emit("dual", "余时较短 · 仅 Stockfish", True)
            return self.wait_move(deadline)
        vote = self.gpu.request(self.current, started + window * .00060)
        self.emit("dual", "双引擎 · 并行搜索" if self.gpu.ready.is_set() else
                  "Stockfish 搜索中 · BT4 加载中", False)
        try:
            return self.compare_moves(pos, vote, started, window, deadline)
        finally:
            vote.cancel.set()

    def compare_moves(self, pos, vote, started, window, deadline):
        # Keep the original search running unless a legal alternative is ready.
        # Native clock allocation is never interrupted to make room for a vote.
        cutoff = started + window * .00072
        end = started + window / 1000
        def split(pv):
            return (not self.current.clock and pv and vote.move in pos.legal
                    and vote.move != pv and cutoff <= time.monotonic() < end - .08)

        first = self.wait_move(deadline, split)
        if not first or not self.requests.empty():
            return None
        fields = first.split()
        if len(fields) < 2 or fields[1] not in pos.legal:
            raise RuntimeError("Stockfish 返回无效着法")
        best = fields[1]
        other = vote.move
        if self.force_revision == self.revision:
            self.emit("dual", "立即走棋 · Stockfish", False)
        elif other not in pos.legal:
            why = self.gpu.error or ("GPU 着法无效" if other else "GPU 未及时返回")
            self.emit("dual", why + " · 仅 Stockfish", True)
        elif best == other:
            self.emit("dual", f"双引擎一致 · {best}", False)
        else:
            left = min(int((end - time.monotonic()) * 1000) - 10, window // 3)
            if left < 70 or self.mate_seen:
                self.emit("dual", f"BT4 {other} · 沿用 Stockfish {best}", False)
                return first
            self.emit("dual", f"复核中 · SF {best} / BT4 {other}", False)
            self.engine.send(f"go movetime {left} searchmoves {best} {other}")
            self.engine.active = True
            second = self.wait_move(end, stop_on_timeout=True)
            if not second:
                return None
            fields = second.split()
            chosen = fields[1] if len(fields) > 1 else ""
            if (chosen not in (best, other) or self.force_revision == self.revision
                    or time.monotonic() >= end):
                second, chosen = first, best
            self.emit("dual", f"SF {best} / BT4 {other} · 复核选 {chosen}", False)
            return second
        return first

    def wait_move(self, deadline, split=None, stop_on_timeout=False):
        engine = self.engine
        pv = ""
        self.mate_seen = False
        while self.requests.empty():
            if self.force_revision == self.revision:
                return engine.stop()
            if time.monotonic() > deadline:
                if self.current.clock or stop_on_timeout:
                    return engine.stop()
                raise TimeoutError("搜索超时")
            if split and not self.mate_seen and split(pv):
                return engine.stop()
            try:
                line = engine.line(max(0, min(.015, deadline - time.monotonic())))
            except Empty:
                continue
            if line.startswith("bestmove "):
                engine.active = False
                return line
            if split and line.startswith("info depth ") and " pv " in line:
                pv = line.partition(" pv ")[2].split()[0]
                self.mate_seen |= " score mate " in line
            self.info(line)


    def handle(self, game, new):
        # Only carry a stopped, fully budgeted reply over an exact pause/resume.
        resumed = replace(game, paused=False)
        if new or (self.suspended and resumed != self.suspended[0]):
            self.suspended = None
        if (not new and game.paused and self.cached and
                self.predicted.ponder_seconds * 1000 >= game.budget_ms(self.expected_position)
                and resumed == self.ponder_source):
            self.suspended = (resumed, self.expected_position, self.cached)
        hit = game == self.predicted and not new
        cached = self.cached if hit else None
        self.predicted = self.cached = None
        if hit:
            pos = self.expected_position
        else:
            game = self.prepare(game, new)
            if not game or not self.requests.empty():
                return
            pos = self.engine.position(game.moves, game.start)
        self.current = game
        result = pos.result(game.previous) or (game.clock.result if game.clock else "")
        self.sync_gpu(game.dual and not game.paused and not result)
        if not result and not game.paused and pos.side != game.human:
            forced = len(pos.legal) == 1
            book_move = self.book_move(game, pos)
            state = "forced" if forced else "book" if book_move else "hit" if hit else "thinking"
            self.emit("board", game, pos, "", state)
            if forced or book_move:
                game = game.play(pos, book_move or pos.legal[0])
            else:
                budget = game.clock.search_ms(pos.side) if game.clock else game.budget_ms(pos)
                started = time.monotonic()
                line = self.bestmove(pos, budget, hit, cached)
                elapsed = round((time.monotonic() - started) * 1000)
                if not line or not self.requests.empty():
                    return
                fields = line.split()
                game = game.play(pos, fields[1], elapsed)
                if game.clock and game.clock.result:
                    self.sync_gpu(False)
                    self.emit("board", game, pos, game.clock.result, "idle")
                    return
                if fields[2:3] == ["ponder"]:
                    game = replace(game, prediction=fields[3])
            self.current = game
            pos = self.engine.position(game.moves, game.start)
            result = pos.result(game.previous)
        if result:
            self.sync_gpu(False)
        state = self.human_turn(game, pos, result)
        self.emit("board", game, pos, result, state)
