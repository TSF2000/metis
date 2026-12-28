"""Offline paired evaluation. No engine launches, no live or user game input."""
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from statistics import mean
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arena import Clock, summary, validate_pair

ROOT = Path("F:/Metis")
MANIFEST = ROOT / "data/quality-20261227-230340-968599/manifest.json"
DIGEST = "6bdd072b6ebb826e167bd35d8c61cbe3d126570b5b6a87cb70ab33a81c610e75"


def verified(path, digest):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"Source changed: {path}")
    return json.loads(raw)


def elo(score):
    return 400 * math.log10(score / (1-score)) if 0 < score < 1 else None


def estimate(scores, independent=False):
    """Each observation is a swapped pair's mean score, bounded by [0,1]."""
    if any(not 0 <= value <= 1 for value in scores):
        raise ValueError("Pair scores must be in [0, 1]")
    score = mean(scores) if scores else None
    result = dict(score=score, score_ci95=None, elo=None, elo_ci95=None)
    if not independent or not scores:
        return result
    # Two-sided Hoeffding bound. No normal approximation or per-game independence.
    margin = math.sqrt(math.log(40) / (2 * len(scores)))
    bounds = [max(0, score-margin), min(1, score+margin)]
    result.update(score_ci95=bounds, elo=elo(score), elo_ci95=list(map(elo, bounds)))
    return result


def evaluate(pairs, independent=False):
    games, scores, clean, openings, ids, settings = [], [], [], set(), set(), set()
    environments = set()
    clock = None
    for case, pair in pairs:
        key = tuple(case["opening"])
        control = case["base_ms"], case["increment_ms"]
        if key in openings or case["pair"] in ids or clock not in (None, control):
            raise ValueError("Duplicate pair/opening or mixed clocks")
        openings.add(key)
        ids.add(case["pair"])
        clock = control
        if independent:
            environments.add(tuple(case.get(k) for k in
                                   ("target", "engine", "network", "kind", "arena_version")))
        settings.add((case["threads"], case["hash_mib"], case["ponder"],
                      case["max_plies"], case.get("guard", False)))
        validate_pair(pair, case["pair"], case["opening"], Clock.fresh(*clock), case["max_plies"])
        games.extend(pair)
        if any(g["result"] == "*" for g in pair):
            continue
        # validate_pair enforces native as White first and Black second.
        white = {"1-0": 1, "1/2-1/2": .5, "0-1": 0}
        score = (white[pair[0]["result"]] + 1 - white[pair[1]["result"]]) / 2
        scores.append(score)
        if all(g["reason"] != "timeout" for g in pair):
            clean.append(score)
    if independent and len(scores) != len(ids):
        raise ValueError("Incomplete pairs cannot support inference")
    if independent and (len(settings) > 1 or len(environments) > 1):
        raise ValueError("Mixed settings cannot be rated together")
    return dict(clock_ms=clock, settings=sorted(settings), all_games=summary(games),
                complete_pairs=len(scores), native=estimate(scores, independent),
                pairs_without_flags=len(clean), native_score_without_flags=mean(clean) if clean else None)


def votes(records):
    rows = list(records)
    valid = [(a, b, t) for a, b, t in rows if a and b]
    times = [t for _, _, t in valid if t is not None]
    disagreements = sum(a != b for a, b, _ in valid)
    return dict(comparable=len(valid), missing=len(rows)-len(valid),
                disagreements=disagreements, rate=disagreements/len(valid) if valid else None,
                mean_seconds=mean(times) if times else None)


def historical():
    reports = {}
    for source in verified(MANIFEST, DIGEST)["sources"]:
        path = Path(source["file"])
        rows = verified(path, source["sha256"])["rows"]
        reports[str(path)] = evaluate((r["case"], r["result"]["games"]) for r in rows)
    for name in ("baseline", "guard"):
        path = ROOT / f"runs/guard-20261228-000654/{name}.jsonl"
        header, *games, totals = map(json.loads, path.read_bytes().splitlines())
        if len(games) != 2*len(header["openings"]) or summary(games) != totals:
            raise ValueError("Incomplete checkpoint")
        reports[str(path)] = evaluate((dict(header, pair=i+1, opening=opening), games[2*i:2*i+2])
                                      for i, opening in enumerate(header["openings"]))
    logs = ROOT / "runs/play-dual-20261228"
    play = (logs / "play.log").read_text("utf-8-sig")
    review = (logs / "review.log").read_text("utf-8-sig")
    for name, pattern, log in [
        ("play", r"^result \S+ SF (\S+) / BT4 (\S+) .* ([\d.]+)$", play),
        ("review", r"^([\d.]+) Stockfish 19\s+(\S+)\s+Lc0 BT4\s+(\S+)$", review)]:
        matches = re.findall(pattern, log, re.M)
        if not matches:
            raise ValueError(f"Unrecognized {name} log")
        if name == "review":
            matches = [(a, b, t) for t, a, b in matches]
        records = [(a, b, float(t)) for a, b, t in matches]
        if name == "review":
            records += [(None, None, None)] * review.count("未找到 Lc0 或 BT4")
        reports[str(logs / (name+".log"))] = votes(records)
    return reports


if __name__ == "__main__":
    print(json.dumps(historical(), indent=2, ensure_ascii=False))
