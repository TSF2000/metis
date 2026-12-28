"""Local Stockfish budget experiments on paired public arena traces."""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import random
import sys
import time

import chess.engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from match import Engine
from scoring import parse_line

ROOT = Path("F:/Metis")
ENGINE = Path(__file__).resolve().parents[2] / "stockfish/stockfish-windows-x86-64-universal.exe"
OPTIONS = {"Threads": 1, "Hash": 64, "Skill Level": 20, "UCI_LimitStrength": False}
BUDGETS = (5000, 20000, 60000)
JUDGE = 180000
FEATURES = ["move", "legal", "pieces", "check", "captures", "pawns", "material_delta"]
SEED = 42


def features(board):
    moves = list(board.legal_moves)
    delta = sum(v * (len(board.pieces(i, board.turn)) - len(board.pieces(i, not board.turn)))
                for i, v in enumerate([0, 1, 3, 3, 5, 9]) if i)
    return [board.fullmove_number, len(moves), len(board.piece_map()), int(board.is_check()),
            sum(board.is_capture(m) for m in moves), len(chess.SquareSet(board.pawns)), delta]


def key(board):
    return " ".join(board.fen().split()[:4])


def positions(paths, limit):
    seen, sources, pairs, selected = set(), [], set(), []
    rng = random.Random(SEED)
    for path in paths:
        raw = path.read_bytes()
        sources.append(dict(file=str(path.resolve()), sha256=hashlib.sha256(raw).hexdigest()))
        for row in json.loads(raw)["rows"]:
            case, games = row["case"], row["result"]["games"]
            opening = " ".join(case["opening"])
            clock = (case["base_ms"], case["increment_ms"])
            pair = (opening, clock)
            if pair in pairs or [g["white"] for g in games] != ["native", "progressive"]:
                raise ValueError("Duplicate or incomplete pair")
            pairs.add(pair)
            for game in games:
                if game["opening"] != case["opening"] or {game["white"], game["black"]} != {"native", "progressive"}:
                    raise ValueError("Invalid pair")
                board = chess.Board()
                for uci in case["opening"]:
                    board.push_uci(uci)
                pool = []
                for ply, turn in enumerate(game["trace"]):
                    if turn["side"] != ("w" if board.turn else "b"):
                        raise ValueError("Side mismatch")
                    if turn["move"] is None:
                        if game["reason"] != "timeout" or ply != len(game["trace"])-1:
                            raise ValueError("Invalid timeout")
                        break
                    if key(board) not in seen and board.legal_moves.count() > 1 and not board.is_game_over(claim_draw=True):
                        pool.append((ply, board.copy()))
                        seen.add(key(board))
                    board.push(board.parse_uci(turn["move"]))
                n = min(limit, len(pool))
                for i in range(n):
                    ply, b = rng.choice(pool[i*len(pool)//n:(i+1)*len(pool)//n])
                    selected.append((b, dict(opening=opening, clock=clock, white=game["white"], ply=ply,
                                             moves=[m.uci() for m in b.move_stack], fen=b.fen(), x=features(b))))
    return selected, sources


def score(pov, board):
    value = pov.pov(board.turn)
    return dict(cp=value.score(), mate=value.mate(),
                utility=value.wdl(model="sf16.1", ply=board.ply()).expectation())


def search(engine, board, nodes, move=None, *, reuse=False):
    start = time.perf_counter()
    if not reuse:
        engine.send("ucinewgame")
        engine.ready()
    engine.send("position startpos moves " + " ".join(m.uci() for m in board.move_stack))
    engine.send(f"go nodes {nodes}" + (f" searchmoves {move.uci()}" if move else ""))
    actual, best = 0, None
    shallow = {}
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        line = engine.line(60)
        if line.startswith("bestmove "):
            chosen = board.parse_uci(line.split()[1])
            break
        if line.startswith("info depth "):
            fields = line.split()
            if "nodes" in fields:
                actual = max(actual, int(fields[fields.index("nodes")+1]))
                pv = parse_line(line)
                if pv:
                    best, depth, score_nodes = pv, int(fields[2]), actual
                    if not move and nodes == BUDGETS[0]:
                        # One unbounded PV per depth, from the initial probe only.
                        shallow[depth] = dict(depth=depth, move=pv.move, mate=pv.mate, value=pv.value)
    else:
        raise TimeoutError("Budget search timed out")
    if not chosen or not actual:
        raise ValueError("Missing search result")
    result = dict(move=chosen.uci(), budget=nodes, nodes=actual, seconds=time.perf_counter()-start)
    if not move and nodes == BUDGETS[0]:
        result["pv_history"] = list(shallow.values())
    if move:
        if chosen != move or not best or best.move != move.uci():
            raise ValueError("Missing exact candidate score")
        value = (chess.engine.Mate if best.mate else chess.engine.Cp)(best.value)
        result.update(score(chess.engine.PovScore(value, board.turn), board),
                      depth=depth, score_nodes=score_nodes)
    return result


def label(engine, board):
    picks = [search(engine, board, n) for n in BUDGETS]
    reviews = {uci: search(engine, board, JUDGE, board.parse_uci(uci))
               for uci in sorted({p["move"] for p in picks})}
    values = [reviews[p["move"]]["utility"] for p in picks]
    return dict(picks=picks, reviews=reviews, regret=[max(values)-v for v in values],
                gain=[v-values[0] for v in values])


def collect(paths, limit):
    selected, sources = positions(paths, limit)
    if not selected:
        raise ValueError("No eligible positions")
    tag = datetime.now().strftime("quality-%Y%m%d-%H%M%S-%f")
    folder = ROOT/"data"/tag
    folder.mkdir(parents=True, exist_ok=False)
    print(tag, len(selected), flush=True)
    start = time.perf_counter()
    counts = Counter()
    engine = Engine("daily", (OPTIONS["Threads"], OPTIONS["Hash"]), False, executable=ENGINE)
    try:
        with (folder/"samples.jsonl").open("x", encoding="utf8") as out:
            for board, row in selected:
                row.update(label(engine, board))
                for k, items in [("pick", row["picks"]), ("review", row["reviews"].values())]:
                    counts[k+"_nodes"] += sum(item["nodes"] for item in items)
                    counts[k+"_seconds"] += sum(item["seconds"] for item in items)
                    counts[k+"_calls"] += len(items)
                print(json.dumps(row, allow_nan=False), file=out, flush=True)
    finally:
        engine.close()
    manifest = dict(engine=engine.identity, sha256=hashlib.sha256(ENGINE.read_bytes()).hexdigest(),
                    chess=chess.__version__, options=OPTIONS, budgets=BUDGETS, judge=JUDGE,
                    wdl="sf16.1", seed=SEED, per_game=limit, features=FEATURES, sources=sources,
                    n=len(selected), cost=counts, seconds=time.perf_counter()-start,
                    samples_sha256=hashlib.sha256((folder/"samples.jsonl").read_bytes()).hexdigest())
    (folder/"manifest.json").write_text(json.dumps(manifest, indent=2), "utf8")
    print(counts, manifest["seconds"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, nargs="+")
    parser.add_argument("--per-game", type=int, default=4)
    args = parser.parse_args()
    if args.per_game < 1:
        parser.error("per-game must be positive")
    collect(args.results, args.per_game)
