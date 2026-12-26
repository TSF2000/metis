"""Real Stockfish runner. Only locally defined jobs can reach UCI."""
from pathlib import Path
import os
import sys
import platform
import math

HERE = Path(__file__).resolve().parent
if (HERE.parent/"pace_test.py").is_file() and not (HERE/"pace_test.py").is_file():
    sys.path.insert(0, str(HERE.parent))
from analyze import ENGINE
from pace_test import Engine, paired, EXTRA, START, STAGES, ARMS
from match import pace_ms
from cluster import encode

MODELS = {"desktop":"7500F", "mac":"M2", "laptop":"Ultra 5 125H"}
PATHS = {"desktop":ENGINE, "mac":Path("/opt/homebrew/bin/stockfish"),
         "laptop":Path("D:/Tools/stockfish/stockfish-windows-x86-64-universal.exe")}
if os.environ.get("METIS_ENGINE"):
    PATHS = dict.fromkeys(MODELS, ENGINE)
NETWORK = "nn-1a298aa575a0.nnue"


def manifest(role, full=False):
    jobs = []
    for i, (key, fen, legal) in enumerate([
            ("1W", START, 20), ("castle_attack", dict(EXTRA)["castle_attack"], 48)]):
        n = int(fen.split()[-1])
        budgets = dict(fixed=3000, current=pace_ms(n), trial=pace_ms(n, True))
        if not full:
            budgets = {k:v//4 for k,v in budgets.items()}
        jobs.append(dict(id=role+"-"+key, target=role, kind="pace" if full else "calibration",
                         start=fen, moves=[], fen=fen, legal=legal, stage=STAGES[i*2],
                         order=list(ARMS)[::1 if not i else -1], budgets=budgets,
                         reference=15000 if full else 1500, review=12000 if full else 1200,
                         threads=1, hash_mib=64))
    return jobs


def require(ok):
    if not ok:
        raise ValueError("Invalid pace job or result")


def validate(c, r):
    require(isinstance(r, dict) and r["id"] == c["id"] and r["model"] == MODELS[c["target"]])
    require(r["engine"] == "Stockfish 19" and r["network"] == NETWORK)
    require((r["threads"], r["hash_mib"]) == (1,64))
    require(isinstance(r["platform"], str) and isinstance(r["machine"], str))
    results, scores = r["results"], r["scores"]
    require(isinstance(results,dict) and set(results) == set(ARMS)|{"ref"})
    require(isinstance(scores,dict) and set(scores) == {v["best"] for v in results.values() if isinstance(v,dict)})
    def check(v, budget, exact):
        require(isinstance(v,dict) and v["budget"] == budget and v["unit"] in ("cp","mate"))
        require(type(v["value"]) is int and v["bound"] in ("","upperbound","lowerbound"))
        require(not exact or not v["bound"])
        require(isinstance(v["pv"],list) and v["pv"] and v["best"] == v["pv"][0])
        for k in ("nodes","nps","time","depth","ms"):
            require(type(v[k]) in (int,float) and math.isfinite(v[k]) and v[k]>0)
        require(v["ms"] <= budget+15000)
    for a,v in results.items():
        check(v, c["reference"] if a=="ref" else c["budgets"][a], a=="ref")
    for move,v in scores.items():
        check(v, c["review"] if len(scores)>1 else c["reference"], True)
        require(v["best"] == move)


def run(role, c):
    require(any(encode(c)==encode(job) for job in manifest(role,c["kind"]=="pace")))
    engine = Engine("daily", (1,64), False, executable=PATHS[role])
    try:
        require(engine.identity=="Stockfish 19" and engine.network==NETWORK)
        results, scores = paired(engine,c,c["reference"],c["review"])
        r = dict(id=c["id"], model=MODELS[role], platform=platform.system(), machine=platform.machine(),
                 engine=engine.identity, network=engine.network, threads=1, hash_mib=64,
                 results=results, scores=scores)
        validate(c,r)
        return r
    finally:
        engine.close()
