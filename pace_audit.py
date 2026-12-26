"""Sensitivity check. Run after pace_test.py, never alongside it."""
import json
import time
from pace_report import OUT
from pace_report import records, fmt
from pace_test import search, other_cpu
from match import Engine


def main():
    cases = [json.loads(p.read_text(encoding="utf8")) for p in OUT.glob("*.json")]
    assert len(cases)==48
    dest = OUT/"audit"
    dest.mkdir(exist_ok=True)
    e = Engine("high", ponder=False)
    try:
        for c in cases:
            if not any((x["loss_cp"] or 0)>=50 or x["mate_class_drop"] for x in records(c)):
                continue
            path = dest/(c["id"]+".json")
            if not path.exists():
                while True:
                    before = other_cpu(e)
                    scores = {}
                    for m in reversed(c["scores"]):
                        print(c["id"],m,flush=True)
                        scores[m] = search(e,c,30000,[m])
                    if before==other_cpu(e):
                        break
                    time.sleep(15)
                path.write_text(json.dumps(scores,indent=2),encoding="utf8")
            scores = json.loads(path.read_text())
            print(c["id"],{m:fmt(v) for m,v in scores.items()},flush=True)
    finally:
        e.close()


if __name__ == "__main__":
    main()
