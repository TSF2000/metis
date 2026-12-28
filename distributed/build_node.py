"""Build a source-only offline bundle. Never include engine, credentials or user files."""
import argparse
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

base = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("--arena", action="store_true")
parser.add_argument("--output", type=Path, help="Override the destination zip path")
args = parser.parse_args()
arena = args.arena
extra = ("arena_jobs.py", "arena_worker.py", "../arena.py", "../openings.uci") if arena else ()
with ZipFile(args.output or base/("ArenaNode.zip" if arena else "ChessNode.zip"),"w") as z:
    for name in ("cluster.py","real.py","real_node.py","Start-Windows.cmd","Start-Mac.command",
                 "../LICENSE", "../sample.uci", "../match.py",
                 "../metis_priority.py", "../dual.py", "../lc0_uci.py", "../fen.py","../analyze.py","../pace_test.py") + extra:
        path = base/name
        entry = ZipInfo("ChessNode/"+path.name)
        entry.create_system = 3
        entry.external_attr = (0o100755 if name.endswith(".command") else 0o100644)<<16
        entry.compress_type = ZIP_DEFLATED
        data = path.read_bytes()
        if arena and name.startswith("Start-"):
            data = data.replace(b"real_node.py", b"arena_jobs.py")
        if name.endswith(".command"):
            data = data.replace(b"\r\n",b"\n")
        z.writestr(entry,data)
