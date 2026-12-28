"""Shared direct UCI transport for local Lc0 processes."""
from concurrent.futures import CancelledError
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
from threading import Thread
import time

from fen import START, validate_fen

EXE = Path(os.getenv("METIS_LC0") or "F:/Metis/lc0-0321/lc0.exe")
WEIGHTS = Path(os.getenv("METIS_BT4") or "F:/Metis/models/BT4-1024x15x32h-swa-6147500.pb.gz")


class Lc0:
    def __init__(self):
        self.searching = False
        self.lines = Queue()
        self.process = subprocess.Popen(
            [str(EXE.resolve()), "--backend=cuda-fp16", "--weights=" + str(WEIGHTS.resolve())],
            cwd=EXE.resolve().parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        Thread(target=self.read, daemon=True).start()

    def read(self):
        with self.process.stdout as stream:
            try:
                for line in stream:
                    self.lines.put(line.strip())
            finally:
                self.lines.put(None)

    def exchange(self, command, prefix, cancel, timeout):
        if cancel.is_set():
            raise CancelledError
        print(command, file=self.process.stdin, flush=True)
        self.searching = prefix == "bestmove "
        deadline = time.monotonic() + timeout
        while not cancel.is_set():
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            try:
                line = self.lines.get(timeout=min(.1, left))
            except Empty:
                continue
            if line is None:
                raise RuntimeError
            if line.startswith(prefix):
                self.searching = False
                return line
        raise CancelledError

    def suggest(self, start, moves, cancel, *, limit, timeout=45):
        base = "startpos" if start == START else "fen " + validate_fen(start)
        position = "position " + base + (" moves " + " ".join(moves) if moves else "")
        self.exchange("ucinewgame\nisready", "readyok", cancel, 30)
        line = self.exchange(f"{position}\ngo {limit}", "bestmove ", cancel, timeout)
        return line.split()[1]

    def close(self):
        p = self.process
        try:
            print("stop\nquit", file=p.stdin, flush=True)
            p.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            p.kill()
            p.wait()
        finally:
            try:
                p.stdin.close()
            except OSError:
                pass
