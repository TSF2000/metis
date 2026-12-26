"""Paired local Stockfish games. No session, history or private input."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import time

from match import Clock, Engine, Game, pace_ms


def search(engine, policy, pos, clock):
    left = clock.left(pos.side)
    start = time.monotonic()
    if policy == "native":
        engine.search_clock(clock)
    else:
        engine.search(pace_ms(int(pos.fen.split()[5])))
    try:
        budget = clock.search_ms(pos.side) if policy == "native" else left
        line = engine.until("bestmove ", max(0, start + budget / 1000 - time.monotonic()))
    except TimeoutError:
        line = engine.stop()
        if policy != "native" or not line:
            return None, left
    engine.active = False
    elapsed = max(1, round((time.monotonic() - start) * 1000))
    return (line.split()[1], elapsed) if elapsed < left else (None, left)


def play(engines, opening, white, clock, max_plies):
    game = Game()
    for move in opening:
        pos = engines["w"].position(game.moves)
        if pos.result(game.previous):
            raise ValueError("Opening continues past game end")
        game = game.play(pos, move)
    trace = []
    side = "w" if len(opening) % 2 == 0 else "b"
    winner = None
    while True:
        engine = engines[side]
        pos = engine.position(game.moves)
        reason = pos.result(game.previous)
        if reason:
            if not trace:
                raise ValueError("Opening already terminal")
            if not pos.legal and pos.check:
                winner = "b" if side == "w" else "w"
            break
        if len(trace) >= max_plies:
            reason = "unfinished"
            break
        policy = white if side == "w" else other(white)
        if len(pos.legal) == 1:
            move, elapsed = pos.legal[0], 0
        else:
            move, elapsed = search(engine, policy, pos, clock)
        clock = clock.charge(side, elapsed, True)
        trace.append(dict(side=side, move=None if clock.result else move,
                          elapsed_ms=elapsed, remaining_ms=clock.remaining))
        if clock.result:
            winner = "b" if side == "w" else "w"
            reason = "timeout"
            break
        game = game.play(pos, move)
        side = "b" if side == "w" else "w"
    result = {"w": "1-0", "b": "0-1"}.get(winner, "*" if reason == "unfinished" else "1/2-1/2")
    return dict(white=white, black=other(white), result=result, reason=reason, trace=trace)


def other(policy):
    return "progressive" if policy == "native" else "native"


def tally(games):
    counts = dict(non_timeout_wins=0, non_timeout_losses=0, wins=0, draws=0, losses=0, unfinished=0,
                  native_timeouts=0, progressive_timeouts=0)
    for game in games:
        result = game["result"]
        if result == "*":
            counts["unfinished"] += 1
        elif result == "1/2-1/2":
            counts["draws"] += 1
        else:
            winner = game["white" if result == "1-0" else "black"]
            counts["wins" if winner == "native" else "losses"] += 1
            if game["reason"] == "timeout":
                counts[other(winner) + "_timeouts"] += 1
            else:
                counts["non_timeout_wins" if winner == "native" else "non_timeout_losses"] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new JSONL file")
    parser.add_argument("--seconds", type=int, default=300)
    parser.add_argument("--increment", type=int, default=2)
    parser.add_argument("--plies", nargs="+", type=int, default=[8],
                        help="opening lengths from sample.uci, one pair each")
    parser.add_argument("--max-plies", type=int, default=400)
    args = parser.parse_args()
    sample = Path(__file__).with_name("sample.uci").read_text(encoding="utf8").split()
    if (args.seconds <= 0 or args.increment < 0 or args.max_plies <= 0
            or any(not 0 <= n < len(sample) for n in args.plies)):
        parser.error("invalid time control or ply count")
    clock = Clock.fresh(args.seconds * 1000, args.increment * 1000)
    run_pairs(args.output, [sample[:n] for n in args.plies], clock, args.max_plies)


def run_pairs(output, openings, clock, max_plies):
    games = []
    with output.open("x", encoding="utf8") as out, ExitStack() as stack:
        def record(data):
            print(json.dumps(data, ensure_ascii=False), file=out, flush=True)

        engines = {}
        for side in "wb":
            engine = engines[side] = Engine("daily", (1, 64), False)
            stack.callback(engine.close)
        record(dict(engine=engine.identity, network=engine.network, threads=1, hash_mib=64,
                    ponder=False, base_ms=clock.base, increment_ms=clock.inc,
                    max_plies=max_plies))
        for pair, opening in enumerate(openings, 1):
            for white in ("native", "progressive"):
                for engine in engines.values():
                    engine.send("ucinewgame")
                    engine.ready()
                game = play(engines, opening, white, clock, max_plies)
                games.append(game)
                record(dict(pair=pair, opening=opening, **game))
                print(pair, white, game["result"], game["reason"], len(game["trace"]), flush=True)
        summary = tally(games)
        record(dict(native=summary))
        print(summary)


if __name__ == "__main__":
    main()
