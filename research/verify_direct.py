"""Audit held-out decisions, review influential positions and test local public lines."""
from collections import defaultdict
from contextlib import closing
import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path
import random
import sys
import time

import torch
import quality as q
from check_reuse import restore
from train_direct import baseline, decide, load_collection, replay_v3, stream, summarize


def audit(rows, a, b):
    if a["overall"] != b["overall"]:
        raise ValueError("Different metrics")
    for name, trace in a["traces"].items():
        credit = defaultdict(int)
        for r,d,e in zip(rows,trace,b["traces"][name],strict=True):
            action = d["action"]
            cost = q.BUDGETS[action] + (5000 if name=="paced1" and action else 0)
            key = stream(r)
            credit[key] += 20000-cost
            if action!=e["action"] or credit[key]<0 or credit[key]!=d["credit"] or d["credit"]!=e["credit"]:
                raise ValueError("Decision or balance mismatch")


def openings(rows):
    root = Path(__file__).resolve().parents[1]/".local/chess-data"
    hashes = json.loads((root/"sha256.json").read_bytes())
    rng = random.Random(42)
    prefixes = {tuple(r["opening"].split()[:4]) for r in rows}
    for letter in "abcde":
        path = root/(letter+".tsv")
        if hashlib.sha256(path.read_bytes()).hexdigest()!=hashes[path.name]:
            raise ValueError("Changed public data")
        with path.open(encoding="utf8") as f:
            lines = list(csv.DictReader(f,delimiter="\t"))
        rng.shuffle(lines)
        for line in lines:
            san = [s for s in line["pgn"].split() if not s.endswith(".")]
            if not 8<=len(san)<=16:
                continue
            b = q.chess.Board()
            for s in san:
                b.push_san(s)
            prefix = tuple(m.uci() for m in b.move_stack[:4])
            if prefix not in prefixes and not b.is_game_over(claim_draw=True):
                prefixes.add(prefix)
                yield line,b
                break
        else:
            raise ValueError("No eligible opening")


def public(engine, rows, state):
    seen = {tuple(r["fen"].split()[:4]) for r in rows}
    sample, traces = [], {"risk":[], "gain":[]}
    for line,b in openings(rows):
        opening = " ".join(m.uci() for m in b.move_stack)
        credit = defaultdict(int)
        print(line,flush=True)
        for ply in range(12):
            if b.is_game_over(claim_draw=True):
                break
            key = tuple(b.fen().split()[:4])
            if key in seen:
                raise ValueError("Repeated position")
            seen.add(key)
            if b.legal_moves.count()==1:
                b.push(next(iter(b.legal_moves)))
                continue
            x = q.features(b)
            for name,trace in traces.items():
                d = decide(state,x,credit[name,b.turn],name)
                credit[name,b.turn] = d["credit"]
                trace.append(d)
            r = dict(opening=opening,source=line,ply=ply,clock=[0,0],white="medium",
                     fen=b.fen(),moves=[m.uci() for m in b.move_stack],x=x,**q.label(engine,b))
            sample.append(r)
            b.push_uci(r["picks"][1]["move"])
    traces["paced1"] = replay_v3(sample,baseline(rows),1,True)
    calls = [c for r in sample for c in r["picks"]+list(r["reviews"].values())]
    return dict(rows=sample,traces=traces,overall=summarize(sample,traces,range(len(sample))),
                nodes=sum(c["nodes"] for c in calls),seconds=sum(c["seconds"] for c in calls))


def review(engine, rows, trace):
    def delta(i):
        loss = rows[i]["regret"]
        return loss[trace[i]["action"]]-loss[1]
    changes = []
    for i in sorted(range(len(rows)),key=lambda i:-abs(delta(i)))[:10]:
        r = rows[i]
        board = restore(r)
        moves = [r["picks"][j]["move"] for j in (1,trace[i]["action"])]
        calls = [q.search(engine,board,360000,board.parse_uci(m)) for m in moves]
        changes.append(dict(index=i,old=delta(i),new=calls[0]["utility"]-calls[1]["utility"],calls=calls))
    adjusted = sum(map(delta,range(len(rows))))+sum(c["new"]-c["old"] for c in changes)
    return dict(changes=changes,adjusted_delta100=100*adjusted/len(rows),
                nodes=sum(c["nodes"] for d in changes for c in d["calls"]))


def main(tags):
    torch.set_num_threads(1)
    a,b = [json.loads((q.ROOT/"runs"/t/"report.json").read_bytes()) for t in tags]
    rows,meta = load_collection(Path(a["dataset"]))
    if a["collection"]!=meta or b["collection"]!=meta or hashlib.sha256(q.ENGINE.read_bytes()).hexdigest()!=meta["sha256"]:
        raise ValueError("Input mismatch")
    audit(rows,a,b)
    state = torch.load(q.ROOT/"models"/tags[0]/"direct.pt",weights_only=True)
    start = time.perf_counter()
    with closing(q.Engine("daily",(1,64),False,executable=q.ENGINE)) as engine:
        result = public(engine,rows,state)
        deep = review(engine,rows,a["traces"]["risk"])
    folder = q.ROOT/"runs"/datetime.now().strftime("public-%Y%m%d-%H%M%S-%f")
    folder.mkdir()
    result.update(tags=tags,deep=deep,wall=time.perf_counter()-start)
    (folder/"report.json").write_text(json.dumps(result,allow_nan=False,indent=2),"utf8")
    print(folder,result["overall"],result["nodes"],result["wall"],deep["adjusted_delta100"],deep["nodes"])


if __name__ == "__main__":
    main(sys.argv[1:])
