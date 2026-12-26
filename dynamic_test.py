"""Small serial paired experiment. No writes to the original dataset."""
import json
from pathlib import Path
from pace_test import Engine, cases, search

KEYS = ("castle_attack", "centre", "24B", "open_files", "31W", "minor", "46B", "rooks")


def run(out):
    out.mkdir()
    engine = Engine("daily", (1, 64), False)
    try:
        batch = {c["id"]: c for c in cases(engine)}
        for i, key in enumerate(KEYS):
            c = batch[key]
            order = ["trial", "dynamic"][::1 if i%2 == 0 else -1]
            ms = c["budgets"]["trial"]
            results = {a: search(engine, c, ms, adaptive=a=="dynamic") for a in order}
            results["ref"] = search(engine, c, 8000, exact=True)
            moves = sorted({v["best"] for v in results.values()})
            scores = ({m: search(engine, c, 8000, [m]) for m in moves}
                      if len(moves)>1 else {moves[0]: results["ref"]})
            c.update(order=order, budgets={"trial":ms,"dynamic_cap":ms+2000},
                     results=results, scores=scores, threads=1, hash_mib=64)
            (out/(key+".json")).write_text(json.dumps(c, indent=2), "utf8")
            print(key, results["dynamic"]["extended"], moves, flush=True)
    finally:
        engine.close()


if __name__ == "__main__":
    import sys
    run(Path(sys.argv[1]))
