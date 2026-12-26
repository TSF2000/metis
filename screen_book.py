"""Compile a local UCI repertoire into a screened book with Stockfish."""
import argparse
from contextlib import closing
import json
from pathlib import Path

from match import Engine, opening_book
from scoring import parse_line


def candidates(lines, allowed, margin):
    """Keep near-best book moves only. Let live search handle mate scores."""
    if not lines or lines[0].mate:
        return []
    return [line.move for line in lines if not line.mate and line.move in allowed
            and 0 <= lines[0].value - line.value <= margin]


def evaluate(engine, count, nodes):
    # Use a complete MultiPV iteration, never mix partial depths or bounds.
    engine.send(f"go nodes {nodes}")
    latest = []
    batch = {}
    while True:
        text = engine.until("")
        if text.startswith("bestmove "):
            return latest
        if not text.startswith("info depth ") or " multipv " not in text:
            continue
        fields = text.split()
        rank = int(fields[fields.index("multipv")+1])
        if rank == 1:
            batch = {}
        line = parse_line(text)
        if line:
            batch[rank] = (fields[2], line)
        if rank == count and len(batch) == count and all(d == fields[2] for d, _ in batch.values()):
            latest = [batch[i][1] for i in range(1, count+1)]


def compile_book(source, target, plies, nodes, margin):
    if target.exists() or not target.name.endswith(".book.json"):
        raise ValueError("Choose a new *.book.json output")
    book = opening_book(source)
    reachable = {()}
    screened = {}
    searched = 0
    with closing(Engine("daily", (1, 64), False)) as engine:
        engine.send("setoption name MultiPV value 5")
        engine.ready()
        for prefix in sorted(book, key=lambda p: (len(p), p)):
            if len(prefix) >= plies:
                break
            if prefix not in reachable:
                continue
            pos = engine.position(prefix)
            legal = set(pos.legal).intersection(book[prefix])
            # An opponent may play a move that failed our own evaluation.
            reachable.update(prefix+(m,) for m in legal)
            if not legal or len(pos.legal) < 2:
                continue
            lines = evaluate(engine, min(5, len(pos.legal)), nodes)
            searched += 1
            moves = candidates(lines, legal, margin)
            if moves:
                screened[" ".join(prefix)] = moves
    if not screened:
        raise ValueError("No eligible book moves")
    with target.open("x", encoding="utf8") as output:
        json.dump(dict(version=1, engine=engine.identity, nodes=nodes, plies=plies,
                       margin_cp=margin, moves=screened), output, ensure_ascii=False)
    print(f"Positions searched: {searched}, retained: {len(screened)}, "
          f"multiple choices: {sum(len(v)>1 for v in screened.values())}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--plies", type=int, default=10)
    parser.add_argument("--nodes", type=int, default=10000)
    parser.add_argument("--margin", type=int, default=25)
    args = parser.parse_args()
    if not 1 <= args.plies <= 64 or args.nodes < 1000 or not 0 <= args.margin <= 100:
        parser.error("Use 1-64 plies, at least 1000 nodes and 0-100 cp")
    compile_book(args.source, args.target, args.plies, args.nodes, args.margin)
