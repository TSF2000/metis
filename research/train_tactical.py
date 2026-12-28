"""V5 paired ablation of pre-move tactical features on fixed public traces."""
from datetime import datetime
import json
from pathlib import Path
from statistics import mean
import sys
import time

import chess
import torch

from quality import ROOT, FEATURES, features, key
from train_direct import load_collection, train, replay, summarize
from verify_direct import audit

NAMES = FEATURES + ["checks", "promotions", "best_capture_margin",
                    "own_exposed", "their_exposed", "own_pins", "their_pins",
                    "own_ring_attacked", "their_ring_attacked"]
VALUE = (0, 1, 3, 3, 5, 9, 20)


def tactical(board):
    checks = promotions = margin = 0
    for move in board.legal_moves:
        checks += board.gives_check(move)
        promotions += bool(move.promotion)
        if board.is_capture(move):
            victim = board.piece_type_at(move.to_square) or chess.PAWN
            risk = board.is_attacked_by(not board.turn, move.to_square)
            cost = VALUE[board.piece_type_at(move.from_square)] if risk else 0
            margin = max(margin, VALUE[victim] - cost)
    exposed, pins, ring = [], [], []
    for side in (board.turn, not board.turn):
        loose = pinned = 0
        for sq in chess.scan_forward(board.occupied_co[side] & ~board.kings):
            pinned += board.is_pinned(side, sq)
            if board.is_attacked_by(not side, sq) and not board.is_attacked_by(side, sq):
                loose += VALUE[board.piece_type_at(sq)]
        exposed.append(loose)
        pins.append(pinned)
        ring.append(sum(board.is_attacked_by(not side, sq)
                        for sq in chess.scan_forward(chess.BB_KING_ATTACKS[board.king(side)])))
    return [checks, promotions, margin, *exposed, *pins, *ring]


def enrich(rows):
    seen, result = set(), []
    for r in rows:
        board = chess.Board(r["fen"])
        if not board.is_valid() or key(board) in seen or features(board) != r["x"]:
            raise ValueError("Invalid, duplicate or mismatched position")
        seen.add(key(board))
        result.append(dict(r, x=r["x"] + tactical(board)))
    return result


def summary(rows, traces, ids):
    out = summarize(rows, traces, ids)
    for name in traces:
        m = out[name]
        m.update(false_alerts=m["alerts"]-m["hits"], misses=out["medium"]["large"]-m["hits"],
                 blocked=m["alerts"]-m["counts"][2],
                 rescued=sum(rows[i]["regret"][1] >= .1 > rows[i]["regret"][2]
                             and traces[name][i]["action"] == 2 for i in ids))
    return out


def evaluate(rows, device):
    start = time.perf_counter()
    extended = enrich(rows)
    extraction = time.perf_counter()-start
    groups = sorted({r["opening"] for r in rows})
    if len(groups) < 2:
        raise ValueError("Need multiple openings")
    traces, folds, cuts, timing = {}, {}, {}, {}
    for group in groups:
        ids = folds[group] = [i for i,r in enumerate(rows) if r["opening"] == group]
        cuts[group] = {}
        for version, data in (("v4", rows), ("v5", extended)):
            state = train([r for r in data if r["opening"] != group], device)
            cuts[group][version] = state["thresholds"]
            held = [data[i] for i in ids]
            for policy in ("risk", "gain"):
                name = version + "_" + policy
                trace = traces.setdefault(name, [None]*len(rows))
                start = time.perf_counter()
                decisions = replay(held, state, policy)
                timing[name] = timing.get(name, 0.) + time.perf_counter()-start
                for i,d in zip(ids, decisions, strict=True):
                    trace[i] = d
    overall = summary(rows, traces, range(len(rows)))
    by = {g:summary(rows,traces,ids) for g,ids in folds.items()}
    macro = {k:mean(v[k]["loss100"] for v in by.values()) for k in overall}
    result = dict(overall=overall, by_opening=by, equal_loss100=macro, thresholds=cuts,
                  features=NAMES, traces=traces, replay_seconds=timing, extraction_seconds=extraction)
    audit(rows,result,result)
    return result


def main(dataset, device):
    torch.set_num_threads(1)
    rows, meta = load_collection(dataset)
    report = evaluate(rows,device)
    report.update(dataset=str(dataset.resolve()), collection=meta, device=device, torch=str(torch.__version__))
    folder = ROOT/"runs"/datetime.now().strftime("tactical-%Y%m%d-%H%M%S-%f")
    folder.mkdir()
    (folder/"report.json").write_text(json.dumps(report,allow_nan=False,indent=2),"utf8")
    print(folder, report["equal_loss100"], report["extraction_seconds"])
    if device == "cpu":
        print(report["overall"])
        for group,v in report["by_opening"].items():
            print(group, [(round(m["loss100"],4),m["large"],m.get("hits")) for m in v.values()])


if __name__ == "__main__":
    main(Path(sys.argv[1]),sys.argv[2])
