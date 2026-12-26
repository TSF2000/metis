"""Play paired games from public UCI prefixes, with identical node limits off book."""
import argparse
from collections import Counter
from contextlib import ExitStack
import json
from pathlib import Path
import random

from match import Engine, Game, choose_book_move, opening_book


def play(engines, books, opening, white, rng, nodes, limit):
    game = Game()
    for engine in engines:
        engine.send("ucinewgame")
        engine.ready()
    for move in opening:
        pos = engines[0].position(game.moves)
        if pos.result(game.previous):
            raise ValueError("Terminal opening")
        game = game.play(pos, move)
    hits = Counter()
    while True:
        side = len(game.moves) % 2
        engine = engines[side]
        pos = engine.position(game.moves)
        reason = pos.result(game.previous)
        policy = white if side == 0 else 1-white
        if reason:
            if len(game.moves) == len(opening):
                raise ValueError("Terminal opening")
            result = ("loss" if policy else "win") if not pos.legal and pos.check else "draw"
            break
        if len(game.moves) - len(opening) >= limit:
            reason = result = "unfinished"
            break
        move = choose_book_move(books[policy], game, pos, varied=bool(policy), rng=rng)
        if move:
            hits[("ordered", "screened")[policy]] += 1
        elif len(pos.legal) == 1:
            move = pos.legal[0]
        else:
            engine.send(f"go nodes {nodes}")
            move = engine.until("bestmove ", timeout=60).split()[1]
        game = game.play(pos, move)
    return dict(opening=opening, screened_color="wb"[1-white], result=result, reason=reason,
                hits=dict(hits), moves=game.moves[len(opening):])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "screened", "output"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--pairs", type=int, default=4)
    parser.add_argument("--nodes", type=int, default=5000)
    parser.add_argument("--max-plies", type=int, default=160)
    parser.add_argument("--seed", type=int, default=19)
    args = parser.parse_args()
    books = (opening_book(args.source), opening_book(args.screened))
    prefixes = sorted(p for p in books[0] if len(p) == 2)
    if not 1 <= args.pairs <= len(prefixes) or min(args.nodes, args.max_plies) < 1:
        parser.error("Need one distinct two-ply prefix per pair and positive search limits")
    rng = random.Random(args.seed)
    totals = Counter()
    with args.output.open("x", encoding="utf8") as out, ExitStack() as stack:
        def record(row):
            print(json.dumps(row, ensure_ascii=False), file=out, flush=True)
        engines = []
        for _ in range(2):
            engine = Engine("daily", (1, 64), False)
            stack.callback(engine.close)
            engines.append(engine)
        record(dict(engine=engine.identity, network=engine.network, seed=args.seed,
                    nodes=args.nodes, max_plies=args.max_plies, pairs=args.pairs))
        for index, opening in enumerate(rng.sample(prefixes, args.pairs), 1):
            for white in (1, 0):
                game = play(engines, books, opening, white, rng, args.nodes, args.max_plies)
                record(dict(pair=index, **game))
                totals[game["result"]] += 1
        record(dict(screened=totals))
        print(dict(totals))


if __name__ == "__main__":
    main()
