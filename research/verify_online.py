"""Verify two training runs, then execute paced1 on short held-out sequences."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
import time

import torch

import quality as q
from check_reuse import restore
from train_online import decide, load_collection, probe_features, stream, train


def audit(rows, first, second):
    if first["overall"] != second["overall"]:
        raise ValueError("Different aggregate results")
    for name, trace in first["traces"].items():
        balances = defaultdict(int)
        if len(trace) != len(rows) or len(second["traces"][name]) != len(rows):
            raise ValueError("Incomplete trace")
        spent = 0
        for i, (r, d) in enumerate(zip(rows, trace)):
            a = d["action"]
            if a != second["traces"][name][i]["action"]:
                raise ValueError("Different decisions")
            cost = 5000+(q.BUDGETS[a] if a else 0)
            spent += cost
            balances[stream(r)] += 20000-cost
            if balances[stream(r)] != d["credit"] or d["credit"] < 0:
                raise ValueError("Invalid prefix balance")
        if spent != first["overall"][name]["planned"]:
            raise ValueError("Invalid cost")


def execute(engine, rows, report):
    results = []
    for group in sorted(report["by_opening"]):
        other = [r for r in rows if r["opening"] != group]
        x = torch.tensor([probe_features(r["x"],r["picks"][0]) for r in other], dtype=torch.float64)
        loss = torch.tensor([r["regret"] for r in other], dtype=torch.float64)
        state = train(x, loss[:,:1]-loss[:,1:], "cpu")
        first = next(r for r in rows if r["opening"] == group)
        ids = [i for i,r in enumerate(rows) if stream(r)[:3] == stream(first)[:3]][:12]
        balances = defaultdict(int)
        for i in ids:
            r = rows[i]
            b = restore(r)
            key = stream(r)
            start = time.perf_counter()
            probe = q.search(engine,b,5000)
            a, balances[key], gain, _ = decide(state,q.features(b),probe,balances[key],1,True)
            calls = [probe]
            if a:
                calls.append(q.search(engine,b,20000))
            elapsed = time.perf_counter()-start
            direct = q.search(engine,b,20000)
            expected = report["traces"]["paced1"][i]
            if a != expected["action"] or balances[key] != expected["credit"]:
                raise ValueError("Live allocation mismatch")
            for item in calls+[direct]:
                ref = r["picks"][q.BUDGETS.index(item["budget"])]
                if any(item[k]!=ref[k] for k in ("move","nodes")):
                    raise ValueError("Live search mismatch")
            results.append(dict(index=i, calls=calls, direct=direct, gain=gain,
                                seconds=elapsed, action=a, credit=balances[key],
                                loss=r["regret"][a], medium_loss=r["regret"][1]))
    return results


def main(paths):
    torch.set_num_threads(1)
    a,b = [json.loads(p.read_bytes()) for p in paths]
    rows, meta = load_collection(Path(a["dataset"]))
    if (meta != a["collection"] or meta != b["collection"] or len(rows)!=1893 or
            len(a["by_opening"])!=5 or meta["sha256"]!=hashlib.sha256(q.ENGINE.read_bytes()).hexdigest()):
        raise ValueError("Dataset or engine mismatch")
    audit(rows,a,b)
    with closing(q.Engine("daily",(1,64),False,executable=q.ENGINE)) as engine:
        checks = execute(engine, rows, a)
    summary = dict(n=len(checks), restarts=sum(r["action"] for r in checks),
                   nodes=sum(c["nodes"] for r in checks for c in r["calls"]),
                   seconds=sum(r["seconds"] for r in checks),
                   direct_nodes=sum(r["direct"]["nodes"] for r in checks),
                   direct_seconds=sum(r["direct"]["seconds"] for r in checks),
                   loss100=100*sum(r["loss"] for r in checks)/len(checks),
                   direct_loss100=100*sum(r["medium_loss"] for r in checks)/len(checks))
    folder = q.ROOT/"runs"/datetime.now().strftime("live-%Y%m%d-%H%M%S-%f")
    folder.mkdir()
    result = dict(reports=list(map(str,paths)), summary=summary, checks=checks)
    (folder/"report.json").write_text(json.dumps(result, indent=2, allow_nan=False), "utf8")
    print(folder,summary)


if __name__ == "__main__":
    main(list(map(Path,sys.argv[1:])))
