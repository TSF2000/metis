"""Freeze local opening candidates without searching or reading personal games."""
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

import chess

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / ".local/chess-data"
ROOT = Path("F:/Metis")
OUT = ROOT / "data/openings-v7"
QUALITY = ROOT / "data/quality-20261227-230340-968599"
PUBLIC = ROOT / "runs/public-20261227-233219-132025/report.json"


def key(board):
    return " ".join(board.fen(en_passant="legal").split()[:4])


def replay(moves, san=False):
    board, path = chess.Board(), []
    for token in moves:
        if san and token.endswith(".") and token[:-1].isdigit():
            continue
        if not (board.push_san(token) if san else board.push_uci(token)):
            raise ValueError("Null move")
        path.append(key(board))
    if not path:
        raise ValueError("Empty line")
    return board, path


def select(lines, families, seen, quota=6):
    counts, pool = Counter(), []
    for row, path in lines:
        if row["family"] in families:
            counts["old_family"] += 1
        elif seen.intersection(path):
            counts["old_position"] += 1
        elif not 8 <= row["plies"] <= 16 or row["ended"]:
            counts["length_or_terminal"] += 1
        else:
            pool.append((row, path))
    pool.sort(key=lambda x: sha256(("v7/" + x[0]["uci"]).encode()).digest())
    used, occupied, result = set(), set(), []
    for group in "ABCDE*":
        n = 0
        for row, path in pool:
            if group != "*" and not row["eco"].startswith(group):
                continue
            if row["family"] in used or occupied.intersection(path):
                continue
            used.add(row["family"])
            occupied.update(path)
            result.append(dict(row, split="dev" if group == "*" else "test"))
            n += 1
            if n == quota and group != "*":
                break
    counts["unselected"] = len(pool) - len(result)
    return result, counts


def build():
    sources = {}

    def read(file, expected=None):
        raw = file.read_bytes()
        digest = sha256(raw).hexdigest()
        if expected is not None and digest != expected:
            raise ValueError(f"Changed input {file}")
        sources[str(file)] = dict(bytes=len(raw), sha256=digest)
        return raw.decode("utf8")

    hashes = json.loads(read(DATA / "sha256.json"))
    ledger = [json.loads(s) for s in read(DATA / "ledger.jsonl").splitlines()]
    lines, names = [], defaultdict(set)
    for letter in "abcde":
        name = letter + ".tsv"
        url = "https://raw.githubusercontent.com/lichess-org/chess-openings/master/" + name
        record, = [r for r in ledger if r["url"] == url]
        file = DATA / name
        raw = read(file, hashes[name])
        if not record["ok"] or record["sha256"] != hashes[name] or record["bytes"] != sources[str(file)]["bytes"]:
            raise ValueError(name)
        sources[str(file)].update(url=url, commit=None, license=None)
        for i, item in enumerate(csv.DictReader(io.StringIO(raw), delimiter="\t"), 2):
            b, path = replay(item["pgn"].split(), True)
            family = item["name"].split(":")[0].strip()
            names[path[-1]].add(family)
            row = dict(item, family=family, source=f"{name}:{i}", plies=len(path),
                       uci=" ".join(m.uci() for m in b.move_stack), fen=b.fen(),
                       ended=b.is_game_over(claim_draw=True))
            lines.append((row, path[3:]))

    seen, old = set(), {}

    def exclude(moves, opening_length):
        board, path = replay(moves)
        seen.update(path[3:])
        opening = " ".join(moves[:opening_length])
        old[opening] = sorted(next((names[p] for p in reversed(path[:opening_length]) if p in names), set()))
        return board

    project = read(REPO / "openings.uci").splitlines()
    for line in project:
        exclude(line.split(), len(line.split()))
    sample = read(REPO / "sample.uci").split()
    if sample[:len(project[0].split())] != project[0].split():
        raise ValueError("Unexpected sample opening")
    exclude(sample, len(project[0].split()))
    meta = json.loads(read(QUALITY / "manifest.json"))
    samples = read(QUALITY / "samples.jsonl", meta["samples_sha256"]).splitlines()
    aligned = set()
    games = 0
    for src, folder in zip(meta["sources"], ("arena-full-01", "arena-full-01-20261227-201344-8b5b"), strict=True):
        file = REPO / ".local" / folder / "results.json"
        if Path(src["file"]) != file:
            raise ValueError("Unexpected arena source")
        for pair in json.loads(read(file, src["sha256"]))["rows"]:
            start = pair["case"]["opening"]
            if " ".join(start) not in project:
                raise ValueError("Unknown opening")
            for game in pair["result"]["games"]:
                games += 1
                board = exclude(start, len(start))
                for turn in game["trace"]:
                    if turn["move"] is None:
                        break
                    aligned.add(board.fen())
                    if not board.push_uci(turn["move"]):
                        raise ValueError("Null move")
                    seen.add(key(board))
    if games != 20 or len(samples) != 1893 or any(json.loads(s)["fen"] not in aligned for s in samples):
        raise ValueError("Incomplete arena coverage")
    short = json.loads(read(PUBLIC))["rows"]
    public = {}
    for row in short:
        start = row["opening"].split()
        if row["moves"] != start + public.setdefault(row["opening"], []):
            raise ValueError("Discontinuous public game")
        board = exclude(row["moves"], len(start))
        if board.fen() != row["fen"]:
            raise ValueError("Public position mismatch")
        move = row["picks"][1]["move"]
        public[row["opening"]].append(move)
        board.push_uci(move)
        seen.add(key(board))
    if len(project) != 5 or len(public) != 5 or len(short) != 60 or len(old) != 10:
        raise ValueError("Incomplete exclusions")
    families = set().union(*old.values())
    selected, rejected = select(lines, families, seen)
    summary = {part: dict(Counter(r["eco"][0] for r in selected if r["split"] == part))
               for part in ("test", "dev")}
    return dict(version=7, chess=chess.__version__, sources=sources, rows=len(lines),
                excluded_openings=old, excluded_positions=len(seen), rejected=rejected,
                coverage=summary, candidates=selected)


def freeze(folder, report, check):
    raw = (json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()
    file = folder / "manifest.json"
    if check:
        if file.read_bytes() != raw:
            raise ValueError("Frozen split differs")
    else:
        folder.mkdir(parents=True, exist_ok=False)
        with file.open("xb") as out:
            out.write(raw)
    return sha256(raw).hexdigest()


if __name__ == "__main__":
    if sys.argv[1:] not in (["--freeze"], ["--check"]):
        raise SystemExit("Choose --freeze or --check")
    report = build()
    print(report["excluded_openings"], report["coverage"], report["rejected"])
    print(freeze(OUT, report, sys.argv[1] == "--check"))
