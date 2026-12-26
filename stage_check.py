"""One offline acceptance pass. Stop at the first failure or after four short games."""
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import mkdtemp
import time

from arena import run_pairs
from match import Clock

ROOT = Path(__file__).resolve().parent
OPENINGS = [
    "e2e4 c7c5 g1f3 b8c6".split(),
    "d2d4 d7d5 c2c4 e7e6".split(),
]
PLIES = 6
CONTROL = Clock.fresh(12000, 1000)


def verify(path):
    meta, *games, summary = map(json.loads, path.read_text(encoding="utf8").splitlines())
    if (len(games) != 2 * len(OPENINGS) or meta["base_ms"] != CONTROL.base
            or meta["increment_ms"] != CONTROL.inc or meta["max_plies"] != PLIES):
        raise ValueError("Incomplete batch or unexpected time control")
    timings = {"native": [], "progressive": []}
    for i, game in enumerate(games):
        opening = OPENINGS[i // 2]
        if (game["pair"] != i // 2 + 1 or game["opening"] != opening
                or game["white"] != ("progressive" if i % 2 else "native")
                or game["black"] != ("native" if i % 2 else "progressive")):
            raise ValueError("Opening or color mismatch")
        if (game["reason"] != "unfinished" or game["result"] != "*"
                or len(game["trace"]) != PLIES):
            raise ValueError(f"Unexpected early finish in game {i+1}: {game['reason']}")
        remaining = list(CONTROL.remaining)
        for j, ply in enumerate(game["trace"], len(opening)):
            side = j % 2
            ms = ply["elapsed_ms"]
            if (ply["side"] != "wb"[side] or not ply["move"]
                    or not 0 <= ms < remaining[side]):
                raise ValueError("Missing move, wrong turn or time forfeit")
            remaining[side] += CONTROL.inc - ms
            if remaining != ply["remaining_ms"]:
                raise ValueError("Clock drift")
            timings[game[("white", "black")[side]]].append(ms)
    if summary["native"] != dict(wins=0, draws=0, losses=0, unfinished=len(games),
                                 non_timeout_wins=0, non_timeout_losses=0,
                                 native_timeouts=0, progressive_timeouts=0):
        raise ValueError("Incorrect arena totals")
    return {policy: dict(moves=len(ms), median_ms=median(ms), max_ms=max(ms))
            for policy, ms in timings.items()}


def main():
    start = time.monotonic()
    env = dict(os.environ, METIS_PRIVATE_GAME="0")
    env.pop("METIS_BOOK", None)
    env.pop("METIS_SYZYGY", None)
    tests = sorted(p.stem for p in ROOT.glob("test_*.py"))
    for args in (["-m", "unittest", *tests], ["smoke_ui.py"]):
        subprocess.run([sys.executable, "-B", "-X", "utf8", *args], cwd=ROOT,
                       env=env, check=True, timeout=90)
    folder = ROOT / ".local"
    folder.mkdir(exist_ok=True)
    report = Path(mkdtemp(prefix="stage-", dir=folder)) / "games.jsonl"
    print(report, flush=True)
    run_pairs(report, OPENINGS, CONTROL, PLIES)
    print(verify(report))
    print(f"PASS in {time.monotonic()-start:.1f}s. Stopped for review.")


if __name__ == "__main__":
    main()
