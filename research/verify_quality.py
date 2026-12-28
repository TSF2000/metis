"""Reconstruct public sample metadata and repeat one search per opening."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sys

import quality as q


def verify(path):
    report = json.loads(path.read_bytes())
    manifest = report["collection"]
    raw = (Path(report["dataset"])/"samples.jsonl").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == manifest["samples_sha256"]
    assert hashlib.sha256(q.ENGINE.read_bytes()).hexdigest() == manifest["sha256"]
    rows = list(map(json.loads, raw.splitlines()))
    pool, sources = q.positions([Path(s["file"]) for s in manifest["sources"]], manifest["per_game"])
    assert sources == manifest["sources"]
    assert len(pool) == len(rows) == manifest["n"] == len(report["policy"])
    for (board, meta), row in zip(pool, rows):
        assert all(row[k] == v for k, v in json.loads(json.dumps(meta)).items())
        assert tuple(p["budget"] for p in row["picks"]) == q.BUDGETS
        assert {p["move"] for p in row["picks"]} == set(row["reviews"])
        for move, review in row["reviews"].items():
            assert board.parse_uci(move) in board.legal_moves
            assert review["move"] == move and review["budget"] == q.JUDGE
            assert 0 < review["score_nodes"] <= review["nodes"]
            assert (review["cp"] is None) != (review["mate"] is None)
            value = (q.chess.engine.Cp(review["cp"]) if review["cp"] is not None
                     else q.chess.engine.Mate(review["mate"]))
            assert value.wdl(model=manifest["wdl"], ply=board.ply()).expectation() == review["utility"]
        if "pv_history" in row["picks"][0]:
            history = row["picks"][0]["pv_history"]
            assert history and all(board.parse_uci(h["move"]) in board.legal_moves for h in history)
            depths = [h["depth"] for h in history]
            assert depths == sorted(set(depths))
        vals = [row["reviews"][p["move"]]["utility"] for p in row["picks"]]
        assert [max(vals)-v for v in vals] == row["regret"]
        assert [v-vals[0] for v in vals] == row["gain"]
    print("games", len({(a["opening"], tuple(a["clock"]), a["white"]) for a in rows}))
    for policy in [report["policy"], [1]*len(rows)]:
        print("actual nodes", sum(a["picks"][i]["nodes"] for a, i in zip(rows, policy)))
    print("model vs medium", [(v["mean_loss_model"], v["mean_loss_fixed"][1])
                              for v in report["by_opening"].values()])
    seen = set()
    with closing(q.Engine("daily", (1, 64), False, executable=q.ENGINE)) as engine:
        for (board, meta), row in zip(pool, rows):
            if meta["opening"] in seen:
                continue
            seen.add(meta["opening"])
            check = q.label(engine, board)
            if "pv_history" not in row["picks"][0]:  # Original 80-position pilot
                check["picks"][0].pop("pv_history")
            for rec in [check, row]:
                for x in rec["picks"] + list(rec["reviews"].values()):
                    x.pop("seconds")
            assert all(row[k] == v for k, v in check.items()), meta
        print("repeat passed", len(seen))
        board = q.chess.Board()
        for m in "f2f3 e7e5 g2g4".split():
            board.push_uci(m)
        result = q.search(engine, board, 5000, board.parse_uci("d8h4"))
        assert result["mate"] == 1 and result["utility"] == 1
        print("black mate passed", result)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    verify(Path(sys.argv[1]))
