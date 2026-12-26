"""Build a source-only offline bundle. Never include engine, credentials or user files."""
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

base = Path(__file__).resolve().parent
with ZipFile(base/"ChessNode.zip","w") as z:
    for name in ("cluster.py","real.py","real_node.py","Start-Windows.cmd","Start-Mac.command",
                 "../LICENSE", "../sample.uci", "../match.py","../fen.py","../analyze.py","../pace_test.py"):
        path = base/name
        entry = ZipInfo("ChessNode/"+path.name)
        entry.create_system = 3
        entry.external_attr = (0o100755 if name.endswith(".command") else 0o100644)<<16
        entry.compress_type = ZIP_DEFLATED
        data = path.read_bytes()
        if name.endswith(".command"):
            data = data.replace(b"\r\n",b"\n")
        z.writestr(entry,data)
