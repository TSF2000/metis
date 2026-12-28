"""Direct pre-search node allocation, grouped by opening."""
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import sys
import time

import torch

from quality import BUDGETS, ROOT
from train_online import metrics, stream, replay as replay_v3, train as train_v3, probe_features
from train_quality import fit, predict, load_collection

MID = BUDGETS[1]


def train(rows, device):
    x = torch.tensor([r["x"] for r in rows], dtype=torch.float64, device=device)
    loss = torch.tensor([r["regret"] for r in rows], dtype=torch.float64, device=device)
    y = torch.stack([(loss.max(1).values >= .1).double(), (loss[:, 1] >= .1).double(),
                     loss[:, 0]-loss[:, 1], loss[:, 1]-loss[:, 2]], 1)
    state = fit(x, y)
    scores = predict(state, x)
    state["thresholds"] = [float(torch.quantile(scores[:, j], q))
                           for j, q in enumerate((.4, .85, .4, .85))]
    return state


def decide(state, features, credit, policy):
    if credit < 0 or policy not in ("risk", "gain"):
        raise ValueError("Invalid balance or policy")
    scores = predict(state, torch.tensor(features, dtype=torch.float64)).tolist()
    j = 0 if policy == "risk" else 2
    cuts = state["thresholds"]
    alert = scores[j+1] > cuts[j+1]
    if alert:
        a = 2 if credit + MID >= BUDGETS[2] else 1
    else:
        a = 0 if scores[j] < cuts[j] and credit < 80000 else 1
    return dict(action=a, credit=credit+MID-BUDGETS[a], alert=alert, scores=scores)


def replay(rows, state, policy):
    balances, last, trace = defaultdict(int), {}, []
    for r in rows:
        key = stream(r)
        if r["ply"] <= last.get(key, -1):
            raise ValueError("Moves out of order")
        last[key] = r["ply"]
        d = decide(state, r["x"], balances[key], policy)
        balances[key] = d["credit"]
        trace.append(d)
    return trace


def baseline(rows):
    x = torch.tensor([probe_features(r["x"], r["picks"][0]) for r in rows], dtype=torch.float64)
    loss = torch.tensor([r["regret"] for r in rows], dtype=torch.float64)
    return train_v3(x, loss[:, :1]-loss[:, 1:], "cpu")


def summarize(rows, traces, ids):
    out = {"medium": metrics(rows, ids, [1]*len(rows), False)}
    for name, trace in traces.items():
        actions = [d["action"] for d in trace]
        m = out[name] = metrics(rows, ids, actions, name == "paced1")
        missed = {i for i in ids if rows[i]["regret"][1] >= .1}
        large = {i for i in ids if rows[i]["regret"][actions[i]] >= .1}
        m.update(avoided=len(missed-large), introduced=len(large-missed))
        if name != "paced1":
            alerts = {i for i in ids if trace[i]["alert"]}
            m.update(alerts=len(alerts), hits=len(alerts & missed),
                     upgraded_hits=sum(actions[i]==2 for i in missed))
    return out


def evaluate(rows, device):
    groups = sorted({r["opening"] for r in rows})
    if len(groups)<2 or len({tuple(r["fen"].split()[:4]) for r in rows}) != len(rows):
        raise ValueError("Need unique positions and multiple openings")
    traces = {k: [None]*len(rows) for k in ("risk","gain","paced1")}
    elapsed = defaultdict(float)
    folds, cuts = {}, {}
    for group in groups:
        other = [r for r in rows if r["opening"] != group]
        ids = folds[group] = [i for i,r in enumerate(rows) if r["opening"] == group]
        held = [rows[i] for i in ids]
        state, v3 = train(other, device), baseline(other)
        cuts[group] = state["thresholds"]
        for name in traces:
            start = time.perf_counter()
            ds = replay_v3(held,v3,1,True) if name=="paced1" else replay(held,state,name)
            elapsed[name] += time.perf_counter()-start
            for i,d in zip(ids,ds):
                traces[name][i] = d
    return dict(overall=summarize(rows,traces,range(len(rows))),
                by_opening={g:summarize(rows,traces,ids) for g,ids in folds.items()},
                replay_seconds=dict(elapsed), thresholds=cuts, traces=traces)


def main(dataset, device):
    torch.set_num_threads(1)
    rows, meta = load_collection(dataset)
    start = time.perf_counter()
    result = evaluate(rows, device)
    tag = datetime.now().strftime("direct-%Y%m%d-%H%M%S-%f")
    run, model = ROOT/"runs"/tag, ROOT/"models"/tag
    run.mkdir()
    model.mkdir()
    state = train(rows, device)
    torch.save(state, model/"direct.pt")
    saved = torch.load(model/"direct.pt", weights_only=True)
    for k in state:
        if torch.is_tensor(state[k]):
            torch.testing.assert_close(state[k],saved[k])
        elif state[k] != saved[k]:
            raise ValueError("Metadata mismatch")
    result.update(dataset=str(dataset.resolve()), collection=meta, device=device,
                  torch=str(torch.__version__), seconds=time.perf_counter()-start)
    (run/"report.json").write_text(json.dumps(result,allow_nan=False,indent=2),"utf8")
    print(tag,result["seconds"],result["overall"],result["replay_seconds"])
    for g,v in result["by_opening"].items():
        print(g,[round(m["loss100"],4) for m in v.values()])


if __name__ == "__main__":
    main(Path(sys.argv[1]),sys.argv[2])
