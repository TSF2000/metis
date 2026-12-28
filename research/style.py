"""V8. Offline descriptive statistics for the two pinned V2 arena files."""
from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

import chess
import chess.pgn

ROOT = Path("F:/Metis")
DATA = ROOT / "data/quality-20261227-230340-968599"
MANIFEST = "6bdd072b6ebb826e167bd35d8c61cbe3d126570b5b6a87cb70ab33a81c610e75"


def checked(path, digest):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"Changed input {path}")
    return raw


def stage(board):
    if (board.occupied & ~board.pawns & ~board.kings).bit_count() <= 4:
        return "end"
    return "opening" if board.fullmove_number <= 10 else "middle"


def time_band(ms):
    if ms is None:
        return "unknown"
    return "under10" if ms < 10000 else "10to60" if ms < 60000 else "60plus"


def severity(loss):
    if loss is None:
        return "unknown"
    return "large" if loss >= .1 else "small" if loss else "tied_best"


def replay(item):
    board = chess.Board()
    for move in item["prefix"]:
        board.push_uci(move)
    if board.fen() != item["fen"]:
        raise ValueError("Wrong exercise position")
    for field in ("played", "medium", "best"):
        move = chess.Move.from_uci(item[field])
        if move not in board.legal_moves:
            raise ValueError("Illegal exercise move")
        board.push(move)
        board.pop()


def analyze(rows, pairs):
    index = {}
    positions = set()
    for i, row in enumerate(rows):
        key = (row["opening"], tuple(row["clock"]), row["white"], row["ply"])
        position = tuple(row["fen"].split()[:4])
        if key in index or position in positions:
            raise ValueError("Duplicate sample")
        positions.add(position)
        index[key] = i

    seen, coverage, exercises = set(), Counter(), []
    stats = {name: defaultdict(Counter) for name in ("medium", "played")}
    for pair in pairs:
        case = pair["case"]
        clock = case["base_ms"], case["increment_ms"]
        for game in pair["result"]["games"]:
            prefix = list(case["opening"])
            line = tuple(prefix + [t["move"] for t in game["trace"] if t["move"] is not None])
            if line in seen:
                coverage["duplicate_games"] += 1
                continue
            seen.add(line)
            board = chess.Board()
            for move in prefix:
                board.push_uci(move)
            remaining = [clock[0]] * 2
            for ply, turn in enumerate(game["trace"]):
                played = turn["move"]
                if played is None:
                    if ply != len(game["trace"]) - 1:
                        raise ValueError("Move after termination")
                    break
                side = "w" if board.turn else "b"
                if side != turn["side"] or chess.Move.from_uci(played) not in board.legal_moves:
                    raise ValueError("Invalid trace")
                key = (" ".join(case["opening"]), clock, game["white"], ply)
                i = index.pop(key, None)
                if i is None:
                    coverage["unsampled"] += 1
                else:
                    row = rows[i]
                    if row["fen"] != board.fen() or row["moves"] != prefix:
                        raise ValueError("Sample misaligned")
                    coverage["sampled"] += 1
                    ms = remaining["wb".index(side)] if remaining is not None else None
                    scores = {m: r["utility"] for m, r in row["reviews"].items()}
                    best = max(scores, key=scores.get)
                    medium = row["picks"][1]["move"]
                    if scores[best] - scores[medium] != row["regret"][1]:
                        raise ValueError("Medium loss mismatch")
                    losses = {}
                    for name, uci in (("medium", medium), ("played", played)):
                        loss = scores[best] - scores[uci] if uci in scores else None
                        losses[name] = loss
                        move = chess.Move.from_uci(uci)
                        if move not in board.legal_moves:
                            raise ValueError("Illegal candidate")
                        kind = ("evasion" if board.is_check() else
                                "check" if board.gives_check(move) else
                                "capture" if board.is_capture(move) else "quiet")
                        for group in ("all", "stage/" + stage(board), "side/" + side,
                                      "clock/" + time_band(ms), "move/" + kind):
                            counts = stats[name][group]
                            counts["n"] += 1
                            counts[severity(loss)] += 1
                    if any(v is not None and v >= .1 for v in losses.values()):
                        exercises.append(dict(sample=i, prefix=prefix.copy(), fen=board.fen(),
                                              before_ms=ms, played=played, medium=medium,
                                              best=best, utility=scores, loss=losses))
                remaining = turn.get("remaining_ms")
                prefix.append(played)
                board.push_uci(played)
    if index:
        raise ValueError("Unmatched samples")
    return dict(games=len(seen), coverage=coverage, stats=stats, exercises=exercises)


def export_practice(folder, items):
    path = folder / "practice.pgn"
    with path.open("w", encoding="utf8") as stream:
        for item in items:
            game = chess.pgn.Game()
            game.setup(chess.Board(item["fen"]))
            game.headers["Event"] = f"V8 sample {item['sample']}"
            for label in ("best", "medium", "played"):
                move = chess.Move.from_uci(item[label])
                node = game.variation(move) if game.has_variation(move) else game.add_variation(move)
                node.comments.append(label)
            print(game, file=stream, end="\n\n")
    with path.open(encoding="utf8") as stream:
        for item in items:
            game = chess.pgn.read_game(stream)
            expected = list(dict.fromkeys(item[k] for k in ("best", "medium", "played")))
            if (game is None or game.errors or game.board().fen() != item["fen"] or
                    [n.move.uci() for n in game.variations] != expected):
                raise ValueError("Invalid practice PGN")
        if chess.pgn.read_game(stream) is not None:
            raise ValueError("Unexpected extra exercise")


def main():
    meta = json.loads(checked(DATA / "manifest.json", MANIFEST))
    rows = [json.loads(line) for line in
            checked(DATA / "samples.jsonl", meta["samples_sha256"]).splitlines()]
    pairs = [pair for src in meta["sources"]
             for pair in json.loads(checked(src["file"], src["sha256"]))["rows"]]
    report = analyze(rows, pairs)
    report.update(collection=meta, manifest_sha256=MANIFEST)
    folder = ROOT / "runs" / datetime.now().strftime("style-%Y%m%d-%H%M%S-%f")
    folder.mkdir()
    path = folder / "report.json"
    path.write_text(json.dumps(report, indent=2, allow_nan=False), "utf8")
    saved = json.loads(path.read_bytes())
    for item in saved["exercises"]:
        replay(item)
    export_practice(folder, saved["exercises"])
    print(path, saved["games"], saved["coverage"], len(saved["exercises"]))
    print(saved["stats"])


if __name__ == "__main__":
    main()
