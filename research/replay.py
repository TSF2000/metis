"""V11. Standalone viewer for the pinned public V2, V5 and V6 runs."""
from datetime import datetime
import json
from pathlib import Path
from statistics import median

import chess
from clock_replay import Clock, SCENARIOS, BUDGETS, timeline
from style import ROOT, DATA, MANIFEST, checked

REFERENCE = ROOT / "runs/clock-20261227-233906-930254/report.json"
DIGEST = "8e41ddc86e32ca9b1f82a8125453cb8c0981ae743685ca4d32b82fb122209663"


def decision(d, cuts, balance):
    low, high = d["scores"][2:]
    floor, ceiling = cuts[2:]
    alert = high > ceiling
    if alert:
        action = 2 if balance >= 40000 else 1
        why = "升档信号" if action == 2 else "升档差额不足 40000，保留中档"
    elif low < floor:
        action = 0 if balance < 80000 else 1
        why = "降档积攒余额" if not action else "余额已达 80000，保留中档"
    else:
        action, why = 1, "未触发升降档"
    after = balance + 20000 - BUDGETS[action]
    if (alert, action, after) != (d["alert"], d["action"], d["credit"]):
        raise ValueError("V5 decision mismatch")
    return dict(target=action, why=why, balance=[balance, after],
                low=[low, floor], high=[high, ceiling])


def measured(left, turn, side, inc):
    after = left.copy()
    after[side] -= turn["elapsed_ms"]
    if (after[side] <= 0) != (turn["move"] is None):
        raise ValueError("Timeout mismatch")
    after[side] = 0 if after[side] <= 0 else after[side] + inc
    if after != turn["remaining_ms"]:
        raise ValueError("Clock mismatch")
    return after


def simulate(games, name, ref):
    base, inc, speed, lag, spike, ponder = SCENARIOS[name]
    if (speed, spike, ponder) != (1, 0, 0):
        raise ValueError("Unsupported scenario")
    drops = attempts = 0
    total = 0
    for g in games:
        clocks = [Clock(*(g["clock"] if base is None else (base, inc))) for _ in range(2)]
        for t in g["turns"]:
            if not t["move"]:
                continue
            c = clocks[t["side"]]
            before = c.left
            nodes = 0
            a = None
            rate = median(c.rates) if c.rates else 1000
            limit = min(before, c.inc + before / 25) - 2 - max(c.lags, default=0)
            if "target" in t:
                a = c.choose(t["target"])
                attempts += 1
                drops += a < t["target"]
                p = t["picks"][a]
                elapsed, nodes = p["ms"], p["nodes"]
            else:
                elapsed = 0 if t["forced"] else 18
            if not c.charge(elapsed, lag, nodes):
                raise ValueError("Unexpected simulated timeout")
            total += elapsed + lag
            t[name] = dict(action=a, left=[before, c.left], cost=elapsed + lag,
                           rate=rate, limit=limit)
    if (attempts != ref["completed"] or drops != ref["drops"] or
            ref["timeouts"] or abs(total - ref["total_ms"]) > 1e-6):
        raise ValueError("V6 mismatch")


def build():
    meta = json.loads(checked(DATA / "manifest.json", MANIFEST))
    rows = [json.loads(line) for line in checked(DATA / "samples.jsonl", meta["samples_sha256"]).splitlines()]
    v6 = json.loads(checked(REFERENCE, DIGEST))
    v5 = json.loads(checked(v6["source"], v6["sha256"]))
    trace = v5["traces"]["v5_gain"]
    if meta != v5["collection"] or len(trace) != len(rows):
        raise ValueError("Wrong collection")
    lines = timeline(rows, meta)
    games = []
    for src in meta["sources"]:
        for pair in json.loads(checked(src["file"], src["sha256"]))["rows"]:
            opening = pair["case"]["opening"]
            for game in pair["result"]["games"]:
                clock, line = lines[len(games)]
                board = chess.Board()
                for move in opening:
                    board.push_uci(move)
                turns = []
                games.append(dict(clock=list(clock), opening=" ".join(opening), white=game["white"],
                                  black=game["black"], result=game["result"], turns=turns))
                left, credit = [clock[0]] * 2, [0, 0]
                for ply, raw in enumerate(game["trace"]):
                    side = int(not board.turn)
                    move = raw["move"]
                    if raw["side"] != "wb"[side] or (move is None and ply != len(game["trace"])-1):
                        raise ValueError("Invalid trace")
                    before = left
                    left = measured(left, raw, side, clock[1])
                    t = dict(side=side, move=move, fen=board.fen(), before=before,
                             after=left, ms=raw["elapsed_ms"])
                    turns.append(t)
                    if move is None:
                        continue
                    _, i, t["forced"] = line[ply]
                    if i is not None:
                        r = rows[i]
                        cuts = v5["thresholds"][r["opening"]]["v5"]
                        t.update(decision(trace[i], cuts, credit[side]))
                        credit[side] = t["balance"][1]
                        t["picks"] = []
                        for budget, p in zip(BUDGETS, r["picks"], strict=True):
                            if p["budget"] != budget or chess.Move.from_uci(p["move"]) not in board.legal_moves:
                                raise ValueError("Bad pick")
                            review = r["reviews"][p["move"]]
                            t["picks"].append(dict(move=p["move"], nodes=p.get("nodes"),
                                ms=1000*p["seconds"], depth=p.get("depth"), judge=review.get("depth")))
                    board.push_uci(move)
    for name in ("original", "increment"):
        simulate(games, name, v6["filled"][name]["v5_gain_guard"])
    return games


def render(games):
    data = json.dumps(games, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return Path(__file__).with_suffix(".html").read_text("utf8").replace("__DATA__", data.replace("<", r"\u003c"))


if __name__ == "__main__":
    games = build()
    html = render(games)
    folder = ROOT / "runs" / datetime.now().strftime("replay-%Y%m%d-%H%M%S-%f")
    folder.mkdir()
    path = folder / "replay.html"
    path.write_bytes(html.encode())
    if path.read_text("utf8") != html:
        raise ValueError("Readback failed")
    print(path, path.stat().st_size)
