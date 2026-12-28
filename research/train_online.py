"""Streaming node allocation. Only training openings determine cutoffs."""
import argparse
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import time

import torch

from quality import BUDGETS, ROOT
from train_probe import PROBE_FEATURES, probe_features
from train_quality import RIDGE, fit, load_collection, predict

LOW, MID, HIGH = BUDGETS


def train(x, y, device):
    state = fit(x.to(device), y.to(device), PROBE_FEATURES)
    scores = predict(state, x)
    # Independent restart rates affordable at steady state: 75% or 25%.
    state["cutoffs"] = [float(torch.quantile(scores[:, j], 1-(MID-LOW)/budget))
                        for j, budget in enumerate((MID, HIGH))]
    return state


def decide(state, board_features, probe, credit, tier, paced=False):
    """One player's accumulated unused planned nodes, initially zero."""
    if credit < 0 or tier not in (1, 2):
        raise ValueError("Invalid credit or tier")
    x = torch.tensor(probe_features(board_features, probe), dtype=torch.float64)
    gain = float(predict(state, x)[tier-1])
    available = credit + MID - LOW
    requested = gain > max(0., state["cutoffs"][tier-1])
    spend = requested or (paced and available >= BUDGETS[tier]+MID-LOW)
    action = tier if spend and available >= BUDGETS[tier] else 0
    return action, available-(BUDGETS[tier] if action else 0), gain, requested


def stream(row):
    return row["opening"], tuple(row["clock"]), row["white"], row["fen"].split()[1]


def replay(rows, state, tier, paced=False):
    balances, last = defaultdict(int), {}
    trace = []
    for r in rows:
        key = stream(r)
        if r["ply"] <= last.get(key, -1):
            raise ValueError("Out of order or repeated move")
        last[key] = r["ply"]
        action, balances[key], gain, requested = decide(
            state, r["x"], r["picks"][0], balances[key], tier, paced)
        trace.append(dict(action=action, credit=balances[key], gain=gain, requested=requested))
    return trace


def metrics(rows, ids, actions, probe):
    calls, losses, delta = [], [], []
    for i in ids:
        r, a = rows[i], actions[i]
        if probe and a:
            calls.append(r["picks"][0])
        calls.append(r["picks"][a])
        losses.append(r["regret"][a])
        delta.append(losses[-1]-r["regret"][1])
    return dict(n=len(ids), counts=[sum(actions[i]==a for i in ids) for a in range(3)],
                loss100=100*sum(losses)/len(ids), large=sum(v >= .1 for v in losses),
                better=sum(d < 0 for d in delta), worse=sum(d > 0 for d in delta),
                planned=sum(c["budget"] for c in calls), actual=sum(c["nodes"] for c in calls),
                seconds=sum(c["seconds"] for c in calls))


def diagnose(rows, x):
    misses = sorted((i for i,r in enumerate(rows) if r["regret"][1]>=.1),
                    key=lambda i: -rows[i]["regret"][1])
    total = sum(r["regret"][1] for r in rows)
    result = dict(large=misses, share=sum(rows[i]["regret"][1] for i in misses)/total if total else 0)
    for a in (0, 2):
        result[str(a)] = dict(
            improved=sum(rows[i]["regret"][a]<rows[i]["regret"][1] for i in misses),
            avoided=sum(rows[i]["regret"][a]<.1 for i in misses),
            introduced=sum(r["regret"][a]>=.1>r["regret"][1] for r in rows))
    slices = {}
    for name, condition in {
        "late_switch": x[:, PROBE_FEATURES.index("late_switches")] > 0,
        "near_equal": x[:, PROBE_FEATURES.index("near_equal")] > 0,
        "few_pieces": x[:, 2] <= 12,
        "volatile": x[:, PROBE_FEATURES.index("recent_cp_range")] >= 50,
    }.items():
        ids = condition.nonzero().flatten().tolist()
        slices[name] = dict(n=len(ids), large=sum(i in misses for i in ids),
                            critical=sum(max(rows[i]["regret"])>=.1 for i in ids))
    result.update(slices=slices, critical=sum(max(r["regret"])>=.1 for r in rows))
    return result


def evaluate(rows, device, model):
    groups = sorted({r["opening"] for r in rows})
    if len(groups)<2 or len({tuple(r["fen"].split()[:4]) for r in rows}) != len(rows):
        raise ValueError("Need multiple openings and unique positions")
    x = torch.tensor([probe_features(r["x"], r["picks"][0]) for r in rows], dtype=torch.float64)
    loss = torch.tensor([r["regret"] for r in rows], dtype=torch.float64)
    y = loss[:, :1]-loss[:, 1:]
    ids = list(range(len(rows)))
    folds, cutoffs = {}, {}
    traces = {k: [None]*len(rows) for k in ("restart1", "restart2", "paced1", "paced2")}
    elapsed = defaultdict(float)
    for g in groups:
        test = torch.tensor([r["opening"] == g for r in rows])
        held = folds[g] = test.nonzero().flatten().tolist()
        state = train(x[~test], y[~test], device)
        cutoffs[g] = state["cutoffs"]
        subset = [rows[i] for i in held]
        for name in traces:
            start = time.perf_counter()
            decisions = replay(subset, state, int(name[-1]), name.startswith("paced"))
            elapsed[name] += time.perf_counter()-start
            for i, d in zip(held, decisions):
                traces[name][i] = d
    policies = {k: [a]*len(rows) for a,k in enumerate(("low","medium","high"))}
    policies.update({k:[d["action"] for d in t] for k,t in traces.items()})
    def report(indices):
        return {k:metrics(rows, indices, actions, k in traces) for k,actions in policies.items()}
    # Offline expectation at the same restart count within each player-game.
    streams = defaultdict(list)
    for i,r in enumerate(rows):
        streams[stream(r)].append(i)
    random100 = {}
    for name in traces:
        tier = int(name[-1])
        expected = 0.
        for indices in streams.values():
            ratio = sum(policies[name][i]==tier for i in indices)/len(indices)
            expected += sum((1-ratio)*rows[i]["regret"][0]+ratio*rows[i]["regret"][tier]
                            for i in indices)
        random100[name] = 100*expected/len(rows)
    state = train(x, y, device)
    torch.save(state, model)
    saved = torch.load(model, map_location="cpu", weights_only=True)
    torch.testing.assert_close(predict(state, x), predict(saved, x))
    if saved["cutoffs"] != state["cutoffs"]:
        raise ValueError("Cutoff mismatch")
    clocks = sorted({tuple(r["clock"]) for r in rows})
    return dict(overall=report(ids), by_opening={g:report(v) for g,v in folds.items()},
                by_clock={str(c):report([i for i in ids if tuple(rows[i]["clock"])==c]) for c in clocks},
                diagnosis=diagnose(rows, x), random100=random100, cutoffs=cutoffs, traces=traces,
                replay_seconds=dict(elapsed), features=PROBE_FEATURES, ridge=RIDGE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--device", choices=["cuda", "cpu"], default="cpu")
    args = parser.parse_args()
    torch.set_num_threads(1)
    rows, manifest = load_collection(args.dataset)
    tag = datetime.now().strftime("online-%Y%m%d-%H%M%S-%f")
    run, model = [ROOT/d/tag for d in ("runs", "models")]
    for folder in (run, model):
        folder.mkdir(parents=True, exist_ok=False)
    result = evaluate(rows, args.device, model/"online.pt")
    result.update(dataset=str(args.dataset.resolve()), collection=manifest,
                  device=args.device, torch=str(torch.__version__))
    (run/"report.json").write_text(json.dumps(result, indent=2, allow_nan=False), "utf8")
    print(tag, result["overall"], result["diagnosis"])


if __name__ == "__main__":
    main()
