"""Offline paired search experiment. Run from the Metis directory."""
import csv
import itertools
import json
import os
import random
import subprocess
import time
from pathlib import Path

from queue import Empty
from match import Engine, Game, START, TRIAL

PRIVATE = os.environ.get("METIS_PRIVATE_GAME") == "1"
OUT = Path(os.environ.get("CHESS_PACE_DIR") or ("pace_results" if PRIVATE else "pace_results_sample"))
STAGES = ["1–5", "6–10", "11–20", "21–30", "31–40", "41+"]
ARMS = ("fixed", "current", "trial")
# Three of each colour per band, chosen before searching.
PICKS = [
    "1W 3B 4W 4B 5W 5B",
    "6W 6B 7B 8W 9B 10W",
    "12W 14W 15B 18B 19B 20W",
    "21W 22W 24B 26B 29W 29B",
    "31W 32B 34W 35B 38W 40B",
    "42B 44W 46B 48W 50B 52W",
]
EXTRA = [
    ("queen", "d2d4 d7d5 c2c4 e7e6 b1c3 g8f6"),
    ("sicilian", "e2e4 c7c5 g1f3 d7d6 d2d4 c5d4 f3d4"),
    ("fork", "e2e4 e7e5 g1f3 b8c6 f1c4 g8f6 f3g5 d7d5 e4d5 f6d5"),
    ("castle", "d2d4 g8f6 c2c4 g7g6 b1c3 f8g7 e2e4 d7d6 g1f3 e8g8 f1e2 e7e5 e1g1"),
    ("castle_attack", "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 14"),
    ("centre", "r1bq1rk1/pp2bppp/2n1pn2/2pp4/2PP4/2NBPN2/PP3PPP/R1BQ1RK1 b - - 0 13"),
    ("back_rank", "4r1k1/pp3ppp/8/8/2Q5/8/PP3PPP/3R2K1 w - - 0 25"),
    ("open_files", "2r2rk1/pp3pp1/2n1p2p/3q4/3P4/2P1BN2/PP1Q1PPP/R3R1K1 b - - 1 23"),
    ("rook", "8/2p5/3p2k1/1P1P1p2/5P2/R4K2/6P1/2r5 w - - 0 38"),
    ("minor", "8/5pk1/2b1p1pp/1p6/3N1P2/1P4P1/5K1P/8 b - - 0 36"),
    ("race", "8/5pk1/6p1/1P5p/7P/6P1/5PK1/8 w - - 0 47"),
    ("rooks", "8/2r2pk1/6p1/1P5p/7P/5KP1/5P2/R7 b - - 0 45"),
]


def private_moves():
    rows = list(csv.DictReader(Path(".analysis/sf19.csv").read_text().splitlines()))
    san = [s for s in Path(".analysis/game.pgn").read_text().splitlines()[-1].split()
           if not s.endswith(".")][:-1]
    assert san == [r["SAN"] for r in rows]
    return [r["played"] for r in rows]


def sample_moves():
    return Path(__file__).with_name("sample.uci").read_text("ascii").split()


def cases(engine):
    game = private_moves() if PRIVATE else sample_moves()
    found = {}
    moves = []
    for i, move in enumerate(game):
        key = str(i//2+1) + "WB"[i%2]
        pos = engine.position(moves)
        assert move in pos.legal
        found[key] = (START, moves.copy())
        moves.append(move)
    for key, spec in EXTRA:
        found[key] = (spec, []) if "/" in spec else (START, spec.split())
    rng = random.Random(1919)
    batch = []
    orders = list(itertools.permutations(ARMS))
    rng.shuffle(orders)
    for j, group in enumerate(PICKS):
        names = group.split() + [x[0] for x in EXTRA[2*j:2*j+2]]
        rng.shuffle(names)
        for key in names:
            start, moves = found[key]
            pos = engine.position(moves, start)
            ms = Game().budget_ms(pos)
            assert ms == [600,1500,3000,5000,7000,9000][j] and len(pos.legal)>1, (key,pos)
            batch.append(dict(id=key, stage=STAGES[j], fen=pos.fen, legal=len(pos.legal),
                              start=start, moves=moves, order=orders[len(batch)%6],
                              budgets=dict(fixed=3000, current=ms, trial=TRIAL[j])))
    rng.shuffle(batch)
    return batch


def search(e, case, ms, allowed=(), *, adaptive=False, exact=False):
    e.send("ucinewgame")
    e.ready()
    pos = e.position(case["moves"], case["start"])
    assert pos.fen == case["fen"]
    suffix = " searchmoves " + " ".join(allowed) if allowed else ""
    begin = time.perf_counter()
    cap = min(ms + 2000, 7000) if adaptive else ms
    e.send(f"go movetime {cap}" + suffix)
    pending = adaptive
    recent = {}
    window = []
    extended = False
    lines = {}
    while True:
        elapsed_s = time.perf_counter() - begin
        if pending and elapsed_s >= ms/1000:
            pending = False
            window = list(recent.values())[-5:]
            extended = len(set(window)) > 1
            if not extended:
                e.send("stop")
        timeout = (ms if pending else cap)/1000 - elapsed_s
        try:
            tokens = e.line(max(0, timeout if pending else timeout+15)).split()
        except Empty:
            if pending:
                continue
            raise TimeoutError("No bestmove") from None
        if tokens[:1] == ["bestmove"]:
            elapsed = round(1000*(time.perf_counter()-begin), 2)
            best = tokens[1]
            break
        if "pv" in tokens and "score" in tokens and "depth" in tokens:
            pv = tokens[tokens.index("pv")+1:]
            if not pv:
                continue
            k = tokens.index("score")
            bound = next((b for b in ("lowerbound","upperbound") if b in tokens),"")
            if pending and not bound:
                recent[int(tokens[tokens.index("depth")+1])] = pv[0]
            if bound and (exact or allowed or ms==15000):
                continue
            lines[pv[0]] = dict(bound=bound, unit=tokens[k+1], value=int(tokens[k+2]), pv=pv[:10],
                                **{name:int(tokens[tokens.index(name)+1])
                                   for name in ("depth","nodes","time","nps")})
    assert best in pos.legal and best in lines and (not allowed or best in allowed), (best, list(lines), ms, allowed)
    result = dict(best=best, ms=elapsed, budget=cap if extended else ms, **lines[best])
    if adaptive:
        result.update(window=window, extended=extended)
    return result


def other_cpu(e):
    cmd = ("Get-Process stockfish* | Where-Object Id -ne " + str(e.process.pid)
           + " | ForEach-Object {Write-Output ($_.Id.ToString()+' '+$_.TotalProcessorTime.Ticks)}")
    output = subprocess.check_output(["powershell.exe","-NoProfile","-Command",cmd],
                                     creationflags=subprocess.CREATE_NO_WINDOW, text=True)
    return dict(line.split() for line in output.splitlines() if line.strip())


def paired(e, case, reference=15000, review=12000):
    results = {a:search(e, case, case["budgets"][a]) for a in case["order"]}
    results["ref"] = search(e, case, reference, exact=True)
    candidates = sorted({v["best"] for v in results.values()})
    # Give every disputed candidate its own cold, single-PV search.
    if len(candidates)>1:
        random.Random(case["id"]).shuffle(candidates)
        scores = {m:search(e, case, review, [m]) for m in candidates}
    else:
        scores = {candidates[0]:results["ref"]}
    return results, scores


def measure(e, case):
    while True:
        before = other_cpu(e)
        results, scores = paired(e, case)
        after = other_cpu(e)
        if before.keys() == after.keys() and all(int(after[k])-int(before[k])<1000000 for k in after):
            return dict(**case, results=results, scores=scores)
        print("Other engine active, repeating",case["id"],flush=True)
        time.sleep(15)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    engine = Engine("high", ponder=False)
    try:
        batch = cases(engine)
        for i, case in enumerate(batch,1):
            path = OUT / (case["id"]+".json")
            if path.exists():
                old = json.loads(path.read_text(encoding="utf8"))
                assert all(old[k]==v for k,v in json.loads(json.dumps(case)).items())
                continue
            print(i, case["id"], flush=True)
            data = measure(engine,case)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
            tmp.replace(path)
    finally:
        engine.close()
