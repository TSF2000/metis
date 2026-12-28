"""V9. Fixed V2 quotas for offline comparison on public exploratory rows."""
from datetime import datetime
import json
from statistics import mean, median
from time import perf_counter, perf_counter_ns

import chess
import torch
from torch import nn

from quality import BUDGETS, FEATURES, features
from style import DATA, MANIFEST, ROOT, checked
from train_online import metrics
from train_quality import RIDGE, allocate, fit, load_collection, predict

CONFIG = dict(version="v2-board-7", features=FEATURES, budgets=list(BUDGETS),
              seed=42, hidden=16, epochs=100, lr=.01, decay=.01,
              optimizer="AdamW", activation="tanh", ridge=RIDGE,
              target="regret_low - regret_[medium,high]")


def network(config):
    return nn.Sequential(nn.Linear(len(config["features"]), config["hidden"]),
                         nn.Tanh(), nn.Linear(config["hidden"], 2))


def train(x, y, device):
    torch.manual_seed(CONFIG["seed"])
    ridge = fit(x, y)
    z = ((x-ridge["mean"])/ridge["scale"]).float().to(device)
    center = y.mean(0).float()
    scale = y.std(0, unbiased=False).clamp_min(1e-6).float()
    target = ((y.float()-center)/scale).to(device)
    model = network(CONFIG).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=CONFIG["lr"], weight_decay=CONFIG["decay"])
    for _ in range(CONFIG["epochs"]):
        opt.zero_grad()
        loss = nn.functional.mse_loss(model(z), target)
        loss.backward()
        opt.step()
    with torch.no_grad():
        reference = model(z).cpu()*scale+center
    return dict(config=CONFIG, ridge=ridge, center=center, scale=scale,
                weights=model.cpu().state_dict()), reference


def restore(state):
    if state["config"] != CONFIG:
        raise ValueError("Incompatible model")
    model = network(state["config"])
    model.load_state_dict(state["weights"])
    model.eval()
    norm = state["ridge"]

    @torch.inference_mode()
    def infer(x):
        z = ((x-norm["mean"])/norm["scale"]).float()
        return model(z)*state["scale"]+state["center"]
    return infer


def rule(x):
    # More captures and being in check first, then more legal moves.
    score = (x[:, 4]+x[:, 3])*256+x[:, 1]
    return torch.stack((score, score), 1)


def latency(fn, x):
    for v in x[:32]:
        fn(v)
    times = []
    for v in x:
        start = perf_counter_ns()
        fn(v)
        times.append((perf_counter_ns()-start)/1000)
    return dict(n=len(times), median_us=median(times), p95_us=sorted(times)[int(.95*len(times))])


def evaluate(rows, device, folder):
    groups = sorted({r["opening"] for r in rows})
    if len(groups)<2 or len({tuple(r["fen"].split()[:4]) for r in rows}) != len(rows):
        raise ValueError("Need unique positions and multiple groups")
    x = torch.tensor([r["x"] for r in rows], dtype=torch.float64)
    loss = torch.tensor([r["regret"] for r in rows], dtype=torch.float64)
    y = loss[:, :1]-loss[:, 1:]
    actions = {k:[1]*len(rows) for k in ("medium", "rule", "ridge", "mlp")}
    folds, checks = {}, {}

    def summarize(ids):
        result = {k:metrics(rows, ids, a, False) for k,a in actions.items()}
        if any(m["planned"] != len(ids)*BUDGETS[1] for m in result.values()):
            raise ValueError("Unequal budget")
        return result

    for j, group in enumerate(groups):
        held = torch.tensor([r["opening"] == group for r in rows])
        ids = held.nonzero().flatten().tolist()
        state, ref = train(x[~held], y[~held], device)
        state["excluded"] = group
        path = folder/f"fold-{j}.pt"
        torch.save(state, path)
        saved = torch.load(path, weights_only=True, map_location="cpu")
        infer = restore(saved)
        back = infer(x[~held])
        torch.testing.assert_close(back, ref, atol=1e-6, rtol=1e-5)
        checks[group] = dict(file=path.name, train=len(back),
                             max_abs=float((back-ref).abs().max()))
        test = x[held]
        scores = dict(mlp=infer(test), ridge=predict(saved["ridge"], test), rule=rule(test))
        for name, pred in scores.items():
            for i,a in zip(ids, allocate(pred).tolist(), strict=True):
                actions[name][i] = a
        folds[group] = summarize(ids)
    macro = {k:mean(f[k]["loss100"] for f in folds.values()) for k in actions}
    return dict(overall=summarize(range(len(rows))), by_opening=folds, equal_loss100=macro,
                actions=actions, cpu_reload=checks)


def main():
    torch.set_num_threads(1)
    checked(DATA/"manifest.json", MANIFEST)
    rows, meta = load_collection(DATA)
    if len(rows)!=1893 or any(features(chess.Board(r["fen"])) != r["x"] for r in rows):
        raise ValueError("Unexpected V2 inputs")
    tag = datetime.now().strftime("mlp-%Y%m%d-%H%M%S-%f")
    run, folder = ROOT/"runs"/tag, ROOT/"models"/tag
    run.mkdir()
    folder.mkdir()
    torch.cuda.reset_peak_memory_stats()
    start = perf_counter()
    result = evaluate(rows, "cuda", folder)
    result.update(seconds=perf_counter()-start, gpu=torch.cuda.get_device_name(),
                  peak_allocated=torch.cuda.max_memory_allocated(),
                  peak_reserved=torch.cuda.max_memory_reserved(),
                  torch=str(torch.__version__), config=CONFIG, dataset=str(DATA),
                  manifest=MANIFEST, samples=meta["samples_sha256"])
    state = torch.load(folder/"fold-0.pt", weights_only=True, map_location="cpu")
    x = torch.tensor([r["x"] for r in rows], dtype=torch.float64)
    result["cpu_single"] = dict(mlp=latency(restore(state), x),
                                ridge=latency(lambda v: predict(state["ridge"], v), x))
    (run/"report.json").write_text(json.dumps(result, indent=2, allow_nan=False), "utf8")
    print(tag)
    for k,v in result.items():
        if k not in ("actions", "by_opening"):
            print(k, v)
    for g,f in result["by_opening"].items():
        print(g, [round(m["loss100"], 4) for m in f.values()])


if __name__ == "__main__":
    main()
