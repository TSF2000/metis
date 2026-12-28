"""Opening-held-out offline evaluation of search allocation."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path

import torch

from quality import ROOT, BUDGETS, FEATURES, JUDGE

RIDGE = 10.0


def fit(x, y, features=FEATURES):
    mean, scale = x.mean(0), x.std(0, unbiased=False).clamp_min(1.)
    z = (x-mean)/scale
    intercept = y.mean(0)
    penalty = RIDGE * torch.eye(x.shape[1], device=x.device, dtype=x.dtype)
    weights = torch.linalg.solve(z.T @ z + penalty, z.T @ (y-intercept))
    return dict(mean=mean.cpu(), scale=scale.cpu(), weights=weights.cpu(),
                intercept=intercept.cpu(), features=features, budgets=list(BUDGETS))


def predict(state, x):
    return ((x.cpu()-state["mean"])/state["scale"]) @ state["weights"] + state["intercept"]


def allocate(pred):
    # 8 low + 3 high cost exactly 11 medium searches. Leave remainder at medium.
    blocks = len(pred)//11
    order = pred[:, 1].argsort(stable=True)
    policy = torch.ones(len(pred), dtype=torch.long)
    if blocks:
        policy[order[:8*blocks]] = 0
        policy[order[-3*blocks:]] = 2
    assert sum(BUDGETS[i] for i in policy.tolist()) == len(pred)*BUDGETS[1]
    return policy


def metrics(regret, policy):
    chosen = regret.gather(1, policy[:, None]).flatten()
    counts = policy.bincount(minlength=3)
    random_loss = regret.mean(0) @ (counts.double()/len(policy))
    return dict(n=len(policy), counts=counts.tolist(),
                mean_loss_fixed=regret.mean(0).tolist(),
                mean_loss_model=chosen.mean().item(), mean_loss_random=random_loss.item())


def train(rows, device, out):
    groups = sorted({r["opening"] for r in rows})
    if len(groups) < 2 or len({" ".join(r["fen"].split()[:4]) for r in rows}) != len(rows):
        raise ValueError("Need distinct positions and multiple openings")
    x = torch.tensor([r["x"] for r in rows], dtype=torch.float64)
    loss = torch.tensor([r["regret"] for r in rows], dtype=torch.float64)
    y = loss[:, :1]-loss[:, 1:]
    pred = torch.empty_like(y)
    policy = torch.empty(len(rows), dtype=torch.long)
    folds = {}
    random_total = 0.
    for group in groups:
        test = torch.tensor([r["opening"] == group for r in rows])
        state = fit(x[~test].to(device), y[~test].to(device))
        pred[test] = predict(state, x[test])
        policy[test] = allocate(pred[test])
        fold = metrics(loss[test], policy[test])
        folds[group] = fold
        random_total += fold["mean_loss_random"]*fold["n"]
    overall = metrics(loss, policy)
    overall["mean_loss_random"] = random_total/len(rows)
    overall["gain_mae"] = (pred-y).abs().mean(0).tolist()
    overall["zero_gain_mae"] = y.abs().mean(0).tolist()
    overall["better"] = (y > 0).sum(0).tolist()
    overall["worse"] = (y < 0).sum(0).tolist()
    overall["changed"] = sum(len(r["reviews"]) > 1 for r in rows)
    state = fit(x.to(device), y.to(device))
    torch.save(state, out)
    saved = torch.load(out, map_location="cpu", weights_only=True)
    torch.testing.assert_close(predict(state, x), predict(saved, x))
    return dict(overall=overall, by_opening=folds, predicted_gain=pred.tolist(),
                policy=policy.tolist(), ridge=RIDGE)


def load_collection(dataset):
    manifest = json.loads((dataset/"manifest.json").read_bytes())
    raw = (dataset/"samples.jsonl").read_bytes()
    rows = [json.loads(line) for line in raw.splitlines()]
    if (hashlib.sha256(raw).hexdigest() != manifest["samples_sha256"] or
            len(rows) != manifest["n"] or manifest["features"] != FEATURES or
            manifest["budgets"] != list(BUDGETS) or manifest["judge"] != JUDGE or
            manifest["wdl"] != "sf16.1"):
        raise ValueError("Incompatible or damaged collection")
    return rows, manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    args = parser.parse_args()
    torch.set_num_threads(1)
    rows, manifest = load_collection(args.dataset)
    tag = datetime.now().strftime("quality-%Y%m%d-%H%M%S-%f")
    run, model = [ROOT/d/tag for d in ("runs", "models")]
    for folder in (run, model):
        folder.mkdir(parents=True, exist_ok=False)
    report = train(rows, args.device, model/"quality.pt")
    report.update(dataset=str(args.dataset.resolve()), collection=manifest,
                  torch=str(torch.__version__), device=args.device)
    (run/"report.json").write_text(json.dumps(report, indent=2, allow_nan=False), "utf8")
    print(tag, report["overall"])


if __name__ == "__main__":
    main()
