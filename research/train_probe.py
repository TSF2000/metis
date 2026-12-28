"""Evaluate an initial Stockfish search as a source of allocation features."""
import argparse
from datetime import datetime
import json
from pathlib import Path

import torch

from quality import BUDGETS, FEATURES, ROOT
from train_quality import RIDGE, fit, predict, load_collection

PROBE_FEATURES = FEATURES + [
    "depth_capped", "pv_switches", "late_switches", "last_move_mismatch",
    "abs_cp", "near_equal", "mate", "recent_cp_range", "last_cp_jump",
]


def probe_features(x, first):
    """Only the pre-move board and the cheapest search are available here."""
    if first["budget"] != BUDGETS[0]:
        raise ValueError("Invalid probe budget")
    history = first["pv_history"]
    if not history:
        raise ValueError("Missing probe history")
    def cp(pv):
        if pv["mate"]:
            return 500 if pv["value"] > 0 else -500
        return min(500, max(-500, pv["value"]))
    recent = [cp(pv) for pv in history[-4:]]
    changes = [a["move"] != b["move"] for a, b in zip(history, history[1:])]
    last = history[-1]
    return x + [min(24, last["depth"]), sum(changes), sum(changes[-3:]),
                int(first["move"] != last["move"]), abs(recent[-1]),
                int(abs(recent[-1]) <= 100), int(last["mate"]),
                max(recent)-min(recent), abs(recent[-1]-recent[-2]) if len(recent)>1 else 0]


def allocate_probe(gain, tier):
    """Independent restarts. Every position pays the initial probe once."""
    extra = len(gain)*(BUDGETS[1]-BUDGETS[0])
    quota = extra//BUDGETS[tier]
    result = torch.zeros(len(gain), dtype=torch.long)
    order = gain.argsort(descending=True, stable=True)
    result[order[:quota]] = tier
    return result


def measure(rows, loss, policy):
    index = torch.arange(len(rows))
    selected = loss[index, policy]
    delta = selected-loss[:, 1]
    planned, actual, seconds = 0, 0, 0.
    for row, tier in zip(rows, policy.tolist()):
        for i in ([0, tier] if tier else [0]):
            item = row["picks"][i]
            planned += item["budget"]
            actual += item["nodes"]
            seconds += item["seconds"]
    if planned > len(rows)*BUDGETS[1]:
        raise ValueError("Allocation exceeds budget")
    return dict(counts=policy.bincount(minlength=3).tolist(), planned_nodes=planned,
                actual_nodes=actual, search_seconds=seconds, loss=selected.mean().item(),
                better=int((delta < 0).sum()), worse=int((delta > 0).sum()),
                large_losses=int((selected >= .1).sum()))


def evaluate(rows, device, out):
    groups = sorted({r["opening"] for r in rows})
    keys = {" ".join(r["fen"].split()[:4]) for r in rows}
    if len(groups) < 2 or len(keys) != len(rows):
        raise ValueError("Need distinct positions and multiple openings")
    x = torch.tensor([probe_features(r["x"], r["picks"][0]) for r in rows], dtype=torch.float64)
    loss = torch.tensor([r["regret"] for r in rows], dtype=torch.float64)
    y = loss[:, :1] - loss[:, 1:]
    pred = torch.empty_like(y)
    policies = {tier: torch.zeros(len(rows), dtype=torch.long) for tier in (1, 2)}
    folds = {}
    for group in groups:
        mask = torch.tensor([r["opening"] == group for r in rows])
        held = [r for r in rows if r["opening"] == group]
        state = fit(x[~mask].to(device), y[~mask].to(device), PROBE_FEATURES)
        pred[mask] = predict(state, x[mask])
        means = loss[mask].mean(0)
        fold = dict(n=len(held), fixed=means.tolist())
        for tier, policy in policies.items():
            chosen = allocate_probe(pred[mask, tier-1], tier)
            policy[mask] = chosen
            result = measure(held, loss[mask], chosen)
            ratio = result["counts"][tier]/len(held)
            result["random_loss"] = float((1-ratio)*means[0] + ratio*means[tier])
            fold[str(tier)] = result
        folds[group] = fold
    overall = dict(n=len(rows), fixed=loss.mean(0).tolist(),
                   fixed_medium_nodes=sum(r["picks"][1]["nodes"] for r in rows),
                   fixed_medium_seconds=sum(r["picks"][1]["seconds"] for r in rows),
                   fixed_medium_large_losses=int((loss[:, 1] >= .1).sum()),
                   gain_mae=(pred-y).abs().mean(0).tolist())
    for tier, policy in policies.items():
        k = str(tier)
        result = measure(rows, loss, policy)
        result["random_loss"] = sum(f["n"]*f[k]["random_loss"] for f in folds.values())/len(rows)
        result["wins_vs_medium"] = sum(f[k]["loss"] < f["fixed"][1] for f in folds.values())
        overall[k] = result
    state = fit(x.to(device), y.to(device), PROBE_FEATURES)
    torch.save(state, out)
    saved = torch.load(out, map_location="cpu", weights_only=True)
    torch.testing.assert_close(predict(state, x), predict(saved, x))
    return dict(overall=overall, by_opening=folds, predicted_gain=pred.tolist(),
                policies={str(k): v.tolist() for k,v in policies.items()},
                features=PROBE_FEATURES, ridge=RIDGE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    args = parser.parse_args()
    torch.set_num_threads(1)
    rows, manifest = load_collection(args.dataset)
    tag = datetime.now().strftime("probe-%Y%m%d-%H%M%S-%f")
    run, model = [ROOT/d/tag for d in ("runs", "models")]
    for folder in (run, model):
        folder.mkdir(parents=True, exist_ok=False)
    report = evaluate(rows, args.device, model/"probe.pt")
    report.update(dataset=str(args.dataset.resolve()), collection=manifest,
                  torch=str(torch.__version__), device=args.device)
    (run/"report.json").write_text(json.dumps(report, indent=2, allow_nan=False), "utf8")
    print(tag, report["overall"])


if __name__ == "__main__":
    main()
