"""Paired local Stockfish games. No session, history or private input."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import time
import re
from statistics import median
from tempfile import NamedTemporaryFile
from analyze import ENGINE, check_resources

from match import Clock, Engine, Game, pace_ms


def progressive_ms(fullmove, left, guard=False):
    normal = pace_ms(fullmove)
    return min(normal, max(1, left // 20)) if guard else normal


def search(engine, policy, pos, clock, guard=False):
    left = clock.left(pos.side)
    start = time.monotonic()
    if policy == "native":
        engine.search_clock(clock)
    else:
        engine.search(progressive_ms(int(pos.fen.split()[5]), left, guard))
    try:
        budget = clock.search_ms(pos.side) if policy == "native" or guard else left
        line = engine.until("bestmove ", max(0, start + budget / 1000 - time.monotonic()))
    except TimeoutError:
        line = engine.stop()
        if (policy != "native" and not guard) or not line:
            return None, left
    engine.active = False
    elapsed = max(1, round((time.monotonic() - start) * 1000))
    return (line.split()[1], elapsed) if elapsed < left else (None, left)


def play(engines, opening, white, clock, max_plies, saved=(), publish=None, *, guard=False):
    game = Game()
    for move in opening:
        pos = engines["w"].position(game.moves)
        if pos.result(game.previous):
            raise ValueError("Opening continues past game end")
        game = game.play(pos, move)
    # Replay to rebuild repetition keys and check every saved move against legal moves.
    trace = list(saved)
    for ply in trace:
        pos = engines["w"].position(game.moves)
        if pos.result(game.previous) or pos.side != ply["side"]:
            raise ValueError("Invalid continuation")
        game = game.play(pos, ply["move"])
        clock = clock.charge(pos.side, ply["elapsed_ms"], True)
        if clock.result or clock.remaining != tuple(ply["remaining_ms"]):
            raise ValueError("Invalid continuation clock")
    side = "wb"[len(game.moves) % 2]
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
        if publish:
            publish(dict(white=white, black=other(white), reason="playing", result="*",
                         trace=list(trace)), pos.fen)
        policy = white if side == "w" else other(white)
        if len(pos.legal) == 1:
            move, elapsed = pos.legal[0], 0
        else:
            move, elapsed = search(engine, policy, pos, clock, guard)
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


POLICIES = ("native", "progressive")
BOOK = Path(__file__).with_name("openings.uci")
MOVE = re.compile(r"[a-h][1-8][a-h][1-8][qrbn]?")


def read_openings(path=BOOK):
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    openings = [line.split() for line in lines if line.strip()]
    if not openings or any(not MOVE.fullmatch(m) for line in openings for m in line):
        raise ValueError("Expected one UCI opening per line")
    return openings


def summary(games):
    times = {p: [] for p in POLICIES}
    for game in games:
        for ply in game["trace"]:
            policy = game["white" if ply["side"] == "w" else "black"]
            times[policy].append(ply["elapsed_ms"])
    timing = {p: dict(turns=len(ms), total_ms=sum(ms), median_ms=median(ms) if ms else None,
                      max_ms=max(ms, default=None)) for p, ms in times.items()}
    return dict(pairs=len(games)//2, native=tally(games), timing=timing)


def validate_pair(games, pair, opening, clock, limit, partial=False):
    """Check wire records and clock arithmetic without starting a host engine."""
    if not isinstance(games, list) or len(games) not in ((1, 2) if partial else (2,)):
        raise ValueError("Expected two games")
    for g, white in zip(games, POLICIES):
        if (g["pair"] != pair or g["opening"] != opening or g["white"] != white
                or g["black"] != other(white)):
            raise ValueError("Wrong opening or colors")
        trace = g["trace"]
        live = partial and g is games[-1] and g["reason"] == "playing" and g["result"] == "*"
        if not isinstance(trace, list) or not (0 if live else 1) <= len(trace) <= limit:
            raise ValueError("Invalid game length")
        current = clock
        for i, ply in enumerate(trace):
            side = "wb"[(len(opening) + i) % 2]
            ms = ply["elapsed_ms"]
            if ply["side"] != side or type(ms) is not int or not 0 <= ms <= current.left(side):
                raise ValueError("Invalid turn or time")
            current = current.charge(side, ms, True)
            if tuple(ply["remaining_ms"]) != current.remaining:
                raise ValueError("Clock drift")
            if current.result:
                if i != len(trace)-1 or ply["move"] is not None:
                    raise ValueError("Move after flag")
            elif not MOVE.fullmatch(ply["move"]):
                raise ValueError("Invalid move")
        if live:
            if current.result or len(trace) >= limit:
                raise ValueError("Continuation past game end")
            continue
        reason = g["reason"]
        winner = "0-1" if side == "w" else "1-0"
        if current.result:
            expected = ("timeout", winner)
        elif reason == "unfinished" and len(trace) == limit:
            expected = ("unfinished", "*")
        elif reason in ("和棋 · 三次重复", "和棋 · 逼和", "和棋 · 五十回合", "和棋 · 子力不足"):
            expected = (reason, "1/2-1/2")
        else:
            expected = ("将死 · 白方胜", "1-0") if side == "w" else ("将死 · 黑方胜", "0-1")
        if (reason, g["result"]) != expected:
            raise ValueError("Inconsistent outcome")


def start_engines(stack, executable=ENGINE, limits=(1, 64)):
    engines = {}
    for side in "wb":
        engine = engines[side] = Engine("daily", limits, False, executable=executable)
        stack.callback(engine.close)
    if len({(e.identity, e.network) for e in engines.values()}) != 1:
        raise ValueError("Engine mismatch")
    return engines


def play_pair(engines, pair, opening, clock, limit, saved=None, publish=None, *, guard=False):
    games = list(saved or [])
    trace = []
    if games:
        validate_pair(games, pair, opening, clock, limit, partial=True)
        if games[-1]["reason"] == "playing":
            trace = games.pop()["trace"]

    def update(current, fen):
        publish(games + [dict(pair=pair, opening=opening, **current)], fen)

    for white in POLICIES[len(games):]:
        for engine in engines.values():
            engine.send("ucinewgame")
            engine.ready()
        game = play(engines, opening, white, clock, limit, trace, update if publish else None, guard=guard)
        games.append(dict(pair=pair, opening=opening, **game))
        trace = []
        if publish:
            publish(list(games), "")
        print(pair, white, game["result"], game["reason"], len(game["trace"]), flush=True)
    validate_pair(games, pair, opening, clock, limit)
    return games


def checkpoint(output, records):
    with NamedTemporaryFile("w", dir=output.parent, delete=False, encoding="utf8") as f:
        for row in records:
            print(json.dumps(row, ensure_ascii=False), file=f)
    Path(f.name).replace(output)


def run_pairs(output, openings, clock, max_plies, resume=False, *, guard=False, limits=(1, 64)):
    check_resources(*limits)
    if not openings or clock.base <= 0 or clock.inc < 0 or max_plies <= 0:
        raise ValueError("Invalid arena settings")
    if not resume and output.exists():
        raise FileExistsError(output)
    games = []
    with ExitStack() as stack:
        engines = start_engines(stack, limits=limits)
        engine = engines["w"]
        meta = dict(arena_version=2, engine=engine.identity, network=engine.network,
                    threads=limits[0], hash_mib=limits[1], ponder=False, base_ms=clock.base,
                    increment_ms=clock.inc, max_plies=max_plies, openings=openings)
        # Preserve the original unguarded v2 file format.
        if guard:
            meta["guard"] = True
        if resume:
            header, *games, totals = map(json.loads, output.read_text("utf8").splitlines())
            if header != meta or len(games) % 2 or len(games) > 2*len(openings):
                raise ValueError("Different experiment or partial pair")
            for i in range(0, len(games), 2):
                validate_pair(games[i:i+2], i//2+1, openings[i//2], clock, max_plies)
            if totals != summary(games):
                raise ValueError("Incorrect checkpoint totals")
        else:
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("x", encoding="utf8") as f:
                for row in (meta, summary([])):
                    print(json.dumps(row), file=f)
        for i in range(len(games)//2, len(openings)):
            games.extend(play_pair(engines, i+1, openings[i], clock, max_plies, guard=guard))
            checkpoint(output, [meta, *games, summary(games)])
        print(summary(games))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="JSONL checkpoint")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--seconds", type=int, default=300)
    parser.add_argument("--increment", type=int, default=2)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--plies", nargs="+", type=int, help="prefix lengths from sample.uci")
    source.add_argument("--openings", type=Path, nargs="?", const=BOOK, help="UCI file (default openings.uci)")
    parser.add_argument("--max-plies", type=int, default=400)
    parser.add_argument("--guard", action="store_true",
                        help="cap progressive search at 5%% of remaining time and reserve stop time")
    parser.add_argument("--threads", type=int, default=1, help="threads per engine")
    parser.add_argument("--hash", type=int, default=64, help="MiB per engine")
    args = parser.parse_args()
    if args.openings:
        openings = read_openings(args.openings)
    else:
        sample = Path(__file__).with_name("sample.uci").read_text(encoding="utf8").split()
        plies = args.plies or [8]
        if any(not 0 <= n < len(sample) for n in plies):
            parser.error("invalid opening length")
        openings = [sample[:n] for n in plies]
    clock = Clock.fresh(args.seconds * 1000, args.increment * 1000)
    run_pairs(args.output, openings, clock, args.max_plies, args.resume,
              guard=args.guard, limits=(args.threads, args.hash))


if __name__ == "__main__":
    main()
