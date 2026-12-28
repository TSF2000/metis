"""Compare held-out allocation policies on one immutable collection."""
import argparse
import json
import math
from pathlib import Path

from quality import BUDGETS
from train_quality import load_collection


def summarize(rows, indices, policy, probe):
    total = planned = actual = elapsed = 0
    large = 0
    for i in indices:
        row = rows[i]
        tier = policy[i]
        loss = row["regret"][tier]
        total += loss
        large += loss >= .1
        # Initial search is kept when possible. A restart is charged in full.
        for j in ([0, tier] if probe and tier else [tier]):
            pick = row["picks"][j]
            planned += pick["budget"]
            actual += pick["nodes"]
            elapsed += pick["seconds"]
    return dict(n=len(indices), loss=total/len(indices), large=large, planned=planned,
                actual=actual, seconds=elapsed)


def compare(rows, board, probe):
    n = len(rows)
    groups = {g:[i for i,r in enumerate(rows) if r["opening"] == g]
              for g in sorted({r["opening"] for r in rows})}
    policies = {"medium": ([1]*n, False), "board": (board["policy"], False)}
    for tier in (1, 2):
        key = str(tier)
        for name, gains in [("matched", board["predicted_gain"]),
                            ("probe", probe["predicted_gain"]),
                            ("oracle", [r["gain"][1:] for r in rows])]:
            policy = [0]*n
            for indices in groups.values():
                quota = len(indices)*(BUDGETS[1]-BUDGETS[0])//BUDGETS[tier]
                order = sorted(indices, key=lambda i: gains[i][tier-1], reverse=True)
                for i in order[:quota]:
                    policy[i] = tier
            if name == "probe" and policy != probe["policies"][key]:
                raise ValueError("Reported allocation does not match held-out predictions")
            policies[f"{name}_{tier}"] = (policy, True)
    def aggregate(indices):
        return {k:summarize(rows, indices, p, cost) for k,(p,cost) in policies.items()}
    overall = aggregate(range(n))
    by_opening = {g:aggregate(ix) for g,ix in groups.items()}
    for fold in by_opening.values():
        if any(v["planned"] > fold["medium"]["planned"] for v in fold.values()):
            raise ValueError("Opening budget exceeded")
    for name, expected in [("board", board["overall"]["mean_loss_model"]),
                           ("medium", board["overall"]["mean_loss_fixed"][1]),
                           ("probe_1", probe["overall"]["1"]["loss"]),
                           ("probe_2", probe["overall"]["2"]["loss"])]:
        if not math.isclose(overall[name]["loss"], expected, abs_tol=1e-12):
            raise ValueError(f"Loss mismatch for {name}")
    for k in ("1", "2"):
        if overall["probe_"+k]["actual"] != probe["overall"][k]["actual_nodes"]:
            raise ValueError("Probe cost mismatch")
    return dict(overall=overall, by_opening=by_opening,
                by_clock={str(clock):aggregate([i for i,r in enumerate(rows)
                                               if tuple(r["clock"]) == clock])
                          for clock in sorted({tuple(r["clock"]) for r in rows})})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    parser.add_argument("probe", type=Path)
    args = parser.parse_args()
    board, probe = [json.loads(path.read_bytes()) for path in (args.board, args.probe)]
    rows, manifest = load_collection(Path(board["dataset"]))
    if not board["collection"] == manifest == probe["collection"]:
        raise ValueError("Different datasets")
    summary = compare(rows, board, probe)
    summary.update(board=str(args.board.resolve()), probe=str(args.probe.resolve()),
                   samples_sha256=manifest["samples_sha256"])
    path = args.probe.with_name("comparison.json")
    with path.open("x", encoding="utf8") as out:
        json.dump(summary, out, indent=2, allow_nan=False)
    print(path)
    for k, v in summary["overall"].items():
        print(k, v)


if __name__ == "__main__":
    main()
