"""Run Stockfish 19 at full skill from the initial position or a UCI move list."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import NamedTuple


class Profile(NamedTuple):
    label: str
    threads: int
    hash_mib: int
    ponder: bool
    priority: int


MODES = {
    "daily": Profile("日常", 6, 1024, False, getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)),
    "high": Profile("高性能", 10, 2048, True, getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)),
    "extreme": Profile("极限", 12, 4096, True, getattr(subprocess, "NORMAL_PRIORITY_CLASS", 0)),
}
DEFAULT_MODE = "high"

DEFAULT_ENGINE = Path(__file__).resolve().parents[1] / "stockfish/stockfish-windows-x86-64-universal.exe"


ENGINE = Path(os.environ.get("METIS_ENGINE") or DEFAULT_ENGINE).expanduser().resolve()


def check_resources(threads, hash_mib):
    if not 1 <= threads <= 12:
        raise ValueError("线程数范围为 1–12")
    if not 1 <= hash_mib <= 8192:
        raise ValueError("Hash 缓存范围为 1–8192 MiB")


def engine_options(profile, threads=None, hash_mib=None):
    return {"Threads": threads or profile.threads, "Hash": hash_mib or profile.hash_mib,
            "Skill Level": 20, "UCI_LimitStrength": "false", "MultiPV": 1,
            "Ponder": str(profile.ponder).lower()}


def main():
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="本地 Stockfish 全力分析，默认思考 30 秒")
    parser.add_argument("moves", nargs="*", help="从开局开始的坐标着法，例如 e2e4 e7e5")
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--mode", choices=MODES, default=DEFAULT_MODE,
                        help="daily 日常 6 线程，high 高性能 10 线程（默认），extreme 极限 12 线程")
    parser.add_argument("--threads", type=int, help="覆盖模式的线程数")
    parser.add_argument("--hash", type=int, help="覆盖模式的缓存大小，单位 MiB")
    args = parser.parse_args()
    profile = MODES[args.mode]
    if args.threads is None:
        args.threads = profile.threads
    if args.hash is None:
        args.hash = profile.hash_mib
    try:
        check_resources(args.threads, args.hash)
    except ValueError as exc:
        parser.error(str(exc))
    if args.seconds <= 0:
        parser.error("秒数需为正整数")
    if not ENGINE.is_file():
        parser.error(f"找不到引擎 {ENGINE}")
    options = engine_options(profile, args.threads, args.hash)
    with subprocess.Popen([ENGINE], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          creationflags=profile.priority,
                          text=True, encoding="utf-8") as engine:
        def send(command):
            print(command, file=engine.stdin, flush=True)

        def until(prefix):
            for line in engine.stdout:
                if line.startswith(prefix):
                    return line.strip()
                if line.startswith(("id name", "info string", "Unknown command")):
                    print(line.strip())
            raise RuntimeError("引擎提前退出")

        try:
            send("uci")
            until("uciok")
            for key, value in options.items():
                send(f"setoption name {key} value {value}")
            send("isready")
            until("readyok")
            # Stockfish may silently truncate an illegal move list. Check each ply.
            send("position startpos")
            for i, move in enumerate(args.moves):
                send("go perft 1")
                legal = set()
                for line in engine.stdout:
                    if line.startswith("Nodes searched:"):
                        break
                    if re.match(r"^[a-h][1-8][a-h][1-8][qrbn]?:", line):
                        legal.add(line.split(":")[0])
                if move not in legal:
                    parser.error(f"第 {i+1} 个着法不合法或格式有误 {move}")
                send("position startpos moves " + " ".join(args.moves[:i+1]))
            print(f"{profile.label}模式，{args.threads} 线程，缓存 {args.hash} MiB，思考 {args.seconds} 秒，评分以行棋方为准")
            send(f"go movetime {args.seconds * 1000}")
            for line in engine.stdout:
                if line.startswith("bestmove"):
                    move = line.split()[1]
                    print("没有合法着法" if move == "(none)" else f"推荐走法 {move}")
                    return
                if line.startswith("info depth") and " pv " in line:
                    fields = line.split()
                    score = fields.index("score")
                    value = int(fields[score+2])
                    rating = f"{value/100:+.2f}" if fields[score+1] == "cp" else f"#{value}"
                    print(f"深度 {fields[2]}  评分 {rating}  变化 {' '.join(fields[fields.index('pv')+1:][:8])}", flush=True)
            raise RuntimeError("引擎未返回推荐走法")
        finally:
            if engine.poll() is None:
                send("quit")


if __name__ == "__main__":
    main()
