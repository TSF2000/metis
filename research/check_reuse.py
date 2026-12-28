"""Paired local restarts and deeper review of the worst medium misses."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
import time

import quality as q
from train_quality import load_collection


def sample(rows):
    games = defaultdict(list)
    for i, r in enumerate(rows):
        games[r["opening"], tuple(r["clock"]), r["white"]].append(i)
    if len(games) != 20:
        raise ValueError("Expected the 20-game public collection")
    return [ids[len(ids)*k//6] for ids in games.values() for k in (1, 3, 5)]


def restore(row):
    b = q.chess.Board()
    for m in row["moves"]:
        b.push_uci(m)
    if b.fen() != row["fen"]:
        raise ValueError("History mismatch")
    return b


def compare(engine, row, i, order):
    b = restore(row)
    def split(warm):
        return [q.search(engine, b, 5000), q.search(engine, b, 15000, reuse=warm)]
    methods = dict(direct=lambda: [q.search(engine, b, 20000)],
                   warm=lambda: split(True), cold=lambda: split(False))
    names = list(methods)
    runs = {k: methods[k]() for k in names[order:]+names[:order]}
    for k, run in runs.items():
        if run[0]["move"] != row["picks"][int(k == "direct")]["move"]:
            raise ValueError("Cannot reproduce initial pick")
    reviews = dict(row["reviews"])
    for run in runs.values():
        m = run[-1]["move"]
        if m not in reviews:
            reviews[m] = q.search(engine, b, q.JUDGE, b.parse_uci(m))
    best = max(x["utility"] for x in reviews.values())
    loss = {k: best-reviews[v[-1]["move"]]["utility"] for k, v in runs.items()}
    return dict(index=i, runs=runs, reviews=reviews, loss=loss)


def deeper(engine, row, i):
    b = restore(row)
    scores = {m: q.search(engine, b, 2*q.JUDGE, b.parse_uci(m)) for m in row["reviews"]}
    best = max(x["utility"] for x in scores.values())
    return dict(index=i, before=row["regret"][1], reviews=scores,
                after=best-scores[row["picks"][1]["move"]]["utility"])


def main(dataset):
    rows, meta = load_collection(dataset)
    if (len(rows) != 1893 or meta["options"] != q.OPTIONS or
            hashlib.sha256(q.ENGINE.read_bytes()).hexdigest() != meta["sha256"]):
        raise ValueError("Check dataset or engine")
    ids = sample(rows)
    worst = sorted(range(len(rows)), key=lambda i: -rows[i]["regret"][1])[:10]
    start = time.perf_counter()
    with closing(q.Engine("daily", (1, 64), False, executable=q.ENGINE)) as engine:
        pairs = [compare(engine, rows[i], i, j%3) for j, i in enumerate(ids)]
        checks = [deeper(engine, rows[i], i) for i in worst]
    summary = {}
    for k in pairs[0]["runs"]:
        calls = [s for p in pairs for s in p["runs"][k]]
        summary[k] = dict(nodes=sum(s["nodes"] for s in calls),
                          seconds=sum(s["seconds"] for s in calls),
                          loss100=100*sum(p["loss"][k] for p in pairs)/len(pairs),
                          better=sum(p["loss"][k]<p["loss"]["direct"] for p in pairs),
                          worse=sum(p["loss"][k]>p["loss"]["direct"] for p in pairs))
    extra = [s for p in pairs for m, s in p["reviews"].items()
             if m not in rows[p["index"]]["reviews"]]
    extra.extend(s for c in checks for s in c["reviews"].values())
    report = dict(dataset=str(dataset.resolve()), collection=meta, summary=summary,
                  validation_nodes=sum(s["nodes"] for s in extra),
                  validation_seconds=sum(s["seconds"] for s in extra),
                  wall_seconds=time.perf_counter()-start, pairs=pairs, deeper=checks)
    path = q.ROOT/"runs"/datetime.now().strftime("reuse-%Y%m%d-%H%M%S-%f")
    path.mkdir()
    (path/"report.json").write_text(json.dumps(report, indent=2, allow_nan=False), "utf8")
    print(path, summary, [(c["before"], c["after"]) for c in checks])


if __name__ == "__main__":
    main(Path(sys.argv[1]))
