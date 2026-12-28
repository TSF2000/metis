"""V10. Offline Syzygy audit. Never start an engine or fetch files."""
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import random
from time import perf_counter_ns

import chess.syzygy

from style import DATA, MANIFEST, ROOT, checked

LOCAL = Path(__file__).resolve().parents[1] / ".local"


def inventory(folder, checks):
    sizes, errors = Counter(), {}
    files = []
    for path in sorted(folder.glob("*.rtb[wz]")):
        try:
            if path.is_symlink() or path.resolve().parent != folder.resolve():
                raise ValueError("external")
            sizes[f"{len(path.stem)-1}{path.suffix}"] += path.stat().st_size
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != checks.get(path.name):
                    raise ValueError("unverified")
            files.append(path)
        except (ValueError, OSError) as exc:
            errors[path.name] = str(exc)
    return files, sizes, errors


def probe(tb, board):
    if not board.is_valid() or board.castling_rights or (board.is_checkmate() or board.is_stalemate()):
        return {"status": "excluded"}
    try:
        wdl = tb.probe_wdl(board)
        dtz = tb.probe_dtz(board)
    except KeyError:
        return {"status": "missing"}
    except (OSError, ValueError, IndexError, AssertionError, OverflowError):
        return {"status": "error"}
    if (wdl not in (-2, -1, 0, 1, 2) or not isinstance(dtz, int)
            or (wdl == 0) != (dtz == 0) or wdl * dtz < 0
            or (abs(wdl) == 1) != (abs(dtz) > 100)):
        return {"status": "error"}
    result = dict(status="hit", wdl=wdl, dtz=dtz)
    if board.halfmove_clock:
        result["status"] = "clock_unresolved"
    else:
        result["outcome"] = {2: "win", -2: "loss"}.get(wdl, "draw")
    return result


def fixture(name):
    rng = random.Random(name)
    white, black = name.split("v")
    for _ in range(1000):
        board = chess.Board(None)
        pieces = white + black.lower()
        for square, symbol in zip(rng.sample(range(64), len(pieces)), pieces):
            board.set_piece_at(square, chess.Piece.from_symbol(symbol))
        if board.is_valid() and not (board.is_checkmate() or board.is_stalemate()) and not board.is_check():
            return board
    raise ValueError(name)


def audit(tb, boards):
    counts, statuses, rows = Counter(), Counter(), []
    for board in boards:
        count = board.occupied.bit_count()
        counts[count] += 1
        start = perf_counter_ns()
        result = probe(tb, board) if count <= 7 else {"status": "over_limit"}
        elapsed = perf_counter_ns() - start
        statuses[result["status"]] += 1
        if count <= 7:
            rows.append(dict(fen=board.fen(), ns=elapsed, **result))
    return dict(pieces=counts, statuses=statuses, rows=rows,
                hits=sum("wdl" in row for row in rows),
                probe_ms=sum(row["ns"] for row in rows) / 1e6)


def main():
    meta = json.loads(checked(DATA / "manifest.json", MANIFEST))
    boards = [chess.Board(json.loads(line)["fen"]) for line in
              checked(DATA / "samples.jsonl", meta["samples_sha256"]).splitlines()]
    if len(boards) != 1893 or not all(b.is_valid() for b in boards):
        raise ValueError("Unexpected V2 input")
    start = perf_counter_ns()
    src = LOCAL / "chess-data"
    checks = json.loads((src / "sha256.json").read_bytes())
    for line in (src / "five.jsonl").read_bytes().splitlines():
        item = json.loads(line)
        if item["ok"]:
            checks[item["url"].split("/")[-1]] = item["sha256"]
    files, sizes, errors = inventory(LOCAL / "single-tb", checks)
    names = sorted(chess.syzygy.tablenames(piece_count=5))
    expected = {name + ext for name in names for ext in (".rtbw", ".rtbz")}
    report = dict(chess=chess.__version__, manifest_sha256=MANIFEST,
                  verified=len(files), bytes_by_type=sizes, rejected=errors,
                  unavailable=sorted(expected - {p.name for p in files}),
                  inventory_ms=(perf_counter_ns()-start)/1e6)
    with chess.syzygy.Tablebase() as tb:
        for path in files:
            tb.add_file(str(path))
        report["v2"] = audit(tb, boards)
        report["constructed"] = audit(tb, map(fixture, names))
    folder = ROOT / "runs" / datetime.now().strftime("syzygy-%Y%m%d-%H%M%S-%f")
    folder.mkdir()
    path = folder / "report.json"
    path.write_text(json.dumps(report, indent=2), "utf8")
    saved = json.loads(path.read_bytes())
    print(path)
    for key in ("v2", "constructed"):
        print(Counter(row.get("outcome") for row in saved[key].pop("rows")))
    print(saved)


if __name__ == "__main__":
    main()
