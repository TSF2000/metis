"""Offline node check. Only starts an explicitly supplied engine, without search."""
import argparse
import platform
from pathlib import Path
import sqlite3
import subprocess
import sys


def check_engine(path):
    if not path.is_file() or path.suffix.lower() in {".zip", ".gz", ".tar", ".7z"}:
        raise ValueError("Specify the extracted Stockfish executable, not an archive or directory.")
    result = subprocess.run(
        [str(path.resolve())], cwd=path.resolve().parent, input=b"uci\nisready\nquit\n",
        capture_output=True, timeout=20, check=True)
    lines = result.stdout.decode("utf-8", "replace").splitlines()
    name = next((line[8:] for line in lines if line.startswith("id name ")), "")
    if "stockfish" not in name.lower() or "uciok" not in lines or "readyok" not in lines:
        raise ValueError("Stockfish UCI handshake failed")
    print("Engine:", name)
    for line in lines:
        if line.startswith("option name EvalFile"):
            print(line)
    print("UCI: OK (no search)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("engine", nargs="?", type=Path)
    args = parser.parse_args()
    print("System:", platform.system(), platform.machine())
    print("Python:", platform.python_version(), "SQLite:", sqlite3.sqlite_version)
    if sys.version_info < (3, 10):
        parser.error("Python 3.10+ required")
    import cluster
    print("Worker:", "OK" if callable(cluster.work) else "invalid")
    if args.engine is None:
        print("UCI: skipped (pass the path to your Stockfish executable)")
        return
    try:
        check_engine(args.engine)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
