"""Finite V2 study. Replay the old grid on CPU and train robust ensembles on CUDA."""
from collections import defaultdict
from pathlib import Path
from statistics import mean, pstdev
import sys
import time

from standby import ROOT, read, save

GRID = ROOT / "grid1-a0a6d8c08edc62d9"
SHARDS = 4
WIDTHS = (32, 64, 128)
CLIPS = (.01, .03, .1)
BATCH = 64


def describe(values):
    return dict(mean=mean(values), sd=pstdev(values), worst=max(values))


def audit(out, shard, folds):
    paths = sorted(GRID.glob("*/result.json"))
    if [int(p.parent.name.split("-")[0]) for p in paths] != list(range(1200)):
        raise ValueError("Incomplete grid")
    for i in range(shard, len(paths), SHARDS):
        dest = out/f"cpu-{i}.json"
        if dest.exists():
            continue
        path = paths[i]
        result = read(path)
        config = result["config"]
        if result["data"] != m.MANIFEST:
            raise ValueError("Wrong data")
        m.CONFIG.update(config)
        losses = {}
        for j, (group, (x, regret)) in enumerate(folds.items()):
            state = torch.load(path.parent/f"fold-{j}.pt", weights_only=True, map_location="cpu")
            if state["excluded"] != group:
                raise ValueError("Wrong fold")
            policy = m.allocate(m.restore(state)(x))
            losses[group] = regret.gather(1, policy[:, None]).mean().item()*100
        overall = sum(losses[g]*len(folds[g][0]) for g in folds)/1893
        if abs(overall-result["overall"]["mlp"]["loss100"]) > 1e-8:
            raise ValueError(f"Replay mismatch {path}")
        save(dest, dict(config=config, groups=losses, overall=overall, timestamp=time.time()))


def train(train_x, target, test, width, clip):
    # One independent parameter slice per seed. Normalize on training rows only.
    mu = train_x.mean(0)
    std = train_x.std(0, unbiased=False).clamp_min(1.)
    x, z = [((a-mu)/std).float().cuda() for a in (train_x, test)]
    y = target.clamp(-clip, clip)
    y = ((y-y.mean())/y.std(unbiased=False).clamp_min(1e-6)).float().cuda()
    torch.manual_seed(20261228)
    def weight(n, k):
        return torch.empty(BATCH, n, k, device="cuda").uniform_(-n**-.5, n**-.5).requires_grad_()
    w, b, v, c = weight(x.size(1), width), weight(1, width), weight(width, 1), weight(1, 1)
    opt = torch.optim.AdamW([w,b,v,c], lr=.003, fused=True)
    def predict(a):
        return (torch.tanh(a @ w + b) @ v + c).squeeze(-1)
    for epoch in range(1, 401):
        opt.zero_grad()
        loss = (predict(x)-y).square().mean(1).sum()
        loss.backward()
        opt.step()
        if epoch in (50, 100, 200, 400):
            with torch.no_grad():
                yield epoch, predict(z).cpu()


def cuda(out, folds):
    for width in WIDTHS:
        for clip in CLIPS:
            for group, (test, regret) in folds.items():
                dest = out/f"gpu-{width}-{clip}-{list(folds).index(group)}.json"
                if dest.exists():
                    continue
                x, r = [torch.cat(parts) for parts in zip(*(v for k,v in folds.items() if k != group))]
                scores = {}
                for epoch, pred in train(x, r[:,0]-r[:,2], test, width, clip):
                    if not torch.isfinite(pred).all():
                        raise ValueError("Nonfinite prediction")
                    def cost(p):
                        policy = m.allocate(torch.stack((p,p), 1))
                        return regret.gather(1, policy[:,None]).mean().item()*100
                    scores[epoch] = dict(ensemble=cost(pred.mean(0)), individual=[cost(p) for p in pred])
                save(dest, dict(group=group, width=width, clip=clip, scores=scores,
                                device=torch.cuda.get_device_name(), peak=torch.cuda.max_memory_allocated(),
                                timestamp=time.time()))


def summary(out, folds):
    cpu, gpu = defaultdict(list), defaultdict(dict)
    for path in out.glob("cpu-*.json"):
        a = read(path)
        c = a["config"]
        cpu[str((c["hidden"], c["epochs"], c["lr"]))].append(a)
    for path in out.glob("gpu-*.json"):
        a = read(path)
        for epoch, scores in a["scores"].items():
            gpu[str((a["width"], epoch, a["clip"]))][a["group"]] = scores
    if len(cpu)!=60 or any(len(v)!=20 for v in cpu.values()) or len(gpu)!=36 or any(set(v)!=set(folds) for v in gpu.values()):
        raise ValueError("Incomplete study")
    def weighted(d):
        return sum(len(folds[g][0])*v for g,v in d.items())/1893
    baseline = {g:r[:,1].mean().item()*100 for g,(_,r) in folds.items()}
    save(out/"summary.json", dict(medium=weighted(baseline), groups=baseline,
         cpu={k:dict(overall=describe([a["overall"] for a in v]),
                     groups={g:describe([a["groups"][g] for a in v]) for g in folds}) for k,v in cpu.items()},
         gpu={k:dict(ensemble=weighted({g:s["ensemble"] for g,s in v.items()}),
                     groups={g:s["ensemble"] for g,s in v.items()},
                     individual=describe([weighted({g:s["individual"][i] for g,s in v.items()})
                                          for i in range(BATCH)])) for k,v in gpu.items()}))


if __name__ == "__main__":
    import train_mlp as m
    import torch
    torch.set_num_threads(1)
    mode, folder = sys.argv[1:]
    out = Path(folder)
    m.checked(m.DATA/"manifest.json", m.MANIFEST)
    rows, _ = m.load_collection(m.DATA)
    if len(rows)!=1893 or len({tuple(r["fen"].split()[:4]) for r in rows})!=1893:
        raise ValueError("Unexpected V2")
    folds = {}
    for g in sorted({r["opening"] for r in rows}):
        folds[g] = tuple(torch.tensor([r[k] for r in rows if r["opening"]==g], dtype=torch.float64)
                         for k in ("x", "regret"))
    if len(folds)!=5:
        raise ValueError("Wrong groups")
    if mode=="gpu":
        cuda(out, folds)
    elif mode=="summary":
        summary(out, folds)
    else:
        audit(out, int(mode), folds)
