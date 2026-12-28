"""Offline imitation of observed native Stockfish search time. No engine or network."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from datetime import datetime
import chess
import torch
from torch import nn

FEATURES = ("move", "remaining_fraction", "increment_seconds", "legal", "pieces",
            "in_check", "captures", "previous_native_log_fraction")
EPOCHS = 160


def features(board, left, base, inc, previous):
    moves = list(board.legal_moves)
    return [board.fullmove_number, left / base, inc / 1000, len(moves),
            len(board.piece_map()), int(board.is_check()),
            sum(board.is_capture(m) for m in moves), previous]


def samples(case, game):
    board = chess.Board()
    for uci in case["opening"]:
        board.push_uci(uci)
    base, inc = case["base_ms"], case["increment_ms"]
    clocks = [base, base]
    previous = math.log(.03)
    for i, turn in enumerate(game["trace"]):
        side = 0 if board.turn else 1
        left, ms = clocks[side], turn["elapsed_ms"]
        if turn["side"] != "wb"[side] or not 0 <= ms <= left:
            raise ValueError("Invalid side or time")
        move = turn["move"]
        if move is None:
            if ms != left or game["reason"] != "timeout" or i+1 != len(game["trace"]):
                raise ValueError("Invalid timeout")
            clocks[side] = 0
        else:
            if ms >= left:
                raise ValueError("Move after timeout")
            clocks[side] += inc - ms
        if clocks != list(turn["remaining_ms"]):
            raise ValueError("Clock mismatch")
        if move is None:
            break
        if game[("white", "black")[side]] == "native" and ms and board.legal_moves.count() > 1:
            x = features(board, left, base, inc, previous)
            previous = math.log(ms / left)
            yield dict(opening=" ".join(case["opening"]), base=base, inc=inc,
                       white=game["white"], ply=i, left=left, ms=ms, x=x, y=previous)
        board.push_uci(move)


def dataset(paths):
    rows, sources, seen = [], [], set()
    for path in paths:
        raw = path.read_bytes()
        data = json.loads(raw)
        sources.append(dict(file=str(path), sha256=hashlib.sha256(raw).hexdigest()))
        for row in data["rows"]:
            case = row["case"]
            games = row["result"]["games"]
            key = (tuple(case["opening"]), case["base_ms"], case["increment_ms"])
            if key in seen or [g["white"] for g in games] != ["native", "progressive"]:
                raise ValueError("Duplicate or unpaired games")
            seen.add(key)
            for g in games:
                if g["opening"] != case["opening"] or {g["white"], g["black"]} != {"native", "progressive"}:
                    raise ValueError("Invalid game")
                rows.extend(samples(case, g))
    return rows, sources


def network():
    return nn.Sequential(nn.Linear(len(FEATURES), 16), nn.Tanh(), nn.Linear(16, 1))


def fit(x, y):
    torch.manual_seed(42)
    mean, std = x.mean(0), x.std(0, unbiased=False).clamp_min(1e-5)
    center = y.mean()
    model = network().to(x.device)
    opt = torch.optim.AdamW(model.parameters(), lr=.015)
    z = (x - mean) / std
    for _ in range(EPOCHS):
        opt.zero_grad()
        loss = nn.functional.smooth_l1_loss(model(z).flatten() + center, y)
        loss.backward()
        opt.step()
    if not torch.isfinite(loss):
        raise ValueError("Nonfinite training loss")
    return dict(weights=model.cpu().state_dict(), mean=mean.cpu(), std=std.cpu(),
                center=center.cpu(), features=list(FEATURES))


@torch.no_grad()
def predict(state, x):
    if state["features"] != list(FEATURES):
        raise ValueError("Feature mismatch")
    model = network()
    model.load_state_dict(state["weights"])
    z = (x.cpu() - state["mean"]) / state["std"]
    return (model(z).flatten() + state["center"]).clamp(max=0)


def metrics(y, pred, left):
    return dict(n=len(y), log_mae=(pred-y).abs().mean().item(),
                mae_ms=((pred.exp()-y.exp()).abs()*left).mean().item())


def train(rows, device, out):
    groups = sorted({r["opening"] for r in rows})
    if len(groups) < 2:
        raise ValueError("Need at least two openings")
    x = torch.tensor([r["x"] for r in rows], dtype=torch.float32, device=device)
    y = torch.tensor([r["y"] for r in rows], device=device)
    truth = y.cpu()
    left = torch.tensor([r["left"] for r in rows])
    predictions = {k: torch.full_like(truth, float("nan")) for k in ("mlp", "median", "clock_rule")}
    for group in groups:
        test = torch.tensor([r["opening"] == group for r in rows])
        train_mask = (~test).to(device)
        state = fit(x[train_mask], y[train_mask])
        predictions["mlp"][test] = predict(state, x[test.to(device)])
        predictions["median"][test] = truth[~test].median()
        # Simple alternative: spend the increment plus 1/40 of remaining time.
        inc = torch.tensor([r["inc"] for r in rows])[test]
        predictions["clock_rule"][test] = (.025 + inc / left[test]).clamp(max=1).log()
    def score(mask):
        return {k: metrics(truth[mask], v[mask], left[mask]) for k,v in predictions.items()}
    report = dict(overall=score(slice(None)),
                  by_opening={g:score(torch.tensor([r["opening"] == g for r in rows])) for g in groups},
                  by_clock={str(c):score(torch.tensor([(r["base"],r["inc"]) == c for r in rows]))
                            for c in sorted({(r["base"],r["inc"]) for r in rows})})
    state = fit(x, y)
    torch.save(state, out)
    reloaded = torch.load(out, weights_only=True, map_location="cpu")
    torch.testing.assert_close(predict(state, x), predict(reloaded, x))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, nargs="+")
    parser.add_argument("--root", type=Path, default=Path("F:/Metis"))
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cuda")
    args = parser.parse_args()
    torch.set_num_threads(1)
    rows, sources = dataset(args.results)
    tag = datetime.now().strftime("native-%Y%m%d-%H%M%S-%f")
    data, model, run = [args.root / d / tag for d in ("data","models","runs")]
    for folder in (data, model, run):
        folder.mkdir(parents=True, exist_ok=False)
    with (data/"samples.jsonl").open("w", encoding="utf8") as f:
        for r in rows:
            print(json.dumps(r), file=f)
    report = train(rows, args.device, model/"native.pt")
    report.update(sources=sources, features=FEATURES, epochs=EPOCHS, torch=torch.__version__,
                  device=torch.cuda.get_device_name() if args.device=="cuda" else "cpu",
                  target="log(native elapsed_ms / pre-move remaining_ms)", seed=42)
    (run/"report.json").write_text(json.dumps(report, indent=2, allow_nan=False), "utf8")
    print(tag, report["device"], report["overall"], report["by_clock"])


if __name__ == "__main__":
    main()
