"""Offline clock stress tests on fixed public trajectories. All durations in ms."""
from collections import deque, Counter
from datetime import datetime
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from statistics import mean, median
import sys

import chess
from train_quality import BUDGETS, ROOT, load_collection


def timeline(rows, meta):
    index = {(r["opening"], tuple(r["clock"]), r["white"], r["ply"]): i
             for i, r in enumerate(rows)}
    games = []
    for source in meta["sources"]:
        raw = Path(source["file"]).read_bytes()
        if sha256(raw).hexdigest() != source["sha256"]:
            raise ValueError("Changed arena source")
        for pair in json.loads(raw)["rows"]:
            c = pair["case"]
            clock = (c["base_ms"], c["increment_ms"])
            for game in pair["result"]["games"]:
                board = chess.Board()
                for move in c["opening"]:
                    board.push_uci(move)
                turns = []
                for ply, turn in enumerate(game["trace"]):
                    if turn["move"] is None:
                        break
                    key = (" ".join(c["opening"]), clock, game["white"], ply)
                    i = index.pop(key, None)
                    side = "w" if board.turn else "b"
                    forced = board.legal_moves.count() == 1
                    if side != turn["side"] or (i is not None and
                            (forced or rows[i]["fen"] != board.fen())):
                        raise ValueError("Misaligned sample")
                    turns.append((side, i, forced))
                    board.push_uci(turn["move"])
                games.append((clock, turns))
    if index or [i for _, turns in games for _, i, _ in turns if i is not None] != list(range(len(rows))):
        raise ValueError("Incomplete or unordered samples")
    return games


class Clock:
    def __init__(self, base, inc):
        self.left, self.inc = base, inc
        self.rates = deque(maxlen=5)
        self.lags = deque(maxlen=5)

    def choose(self, action):
        speed = median(self.rates) if self.rates else 1000
        margin = 2 + max(self.lags, default=0)
        allowance = min(self.left - margin, self.inc + self.left / 25 - margin)
        while action and BUDGETS[action] / speed > allowance:
            action -= 1
        return action

    def charge(self, elapsed, lag, nodes):
        self.left -= elapsed + lag
        if self.left <= 0:
            return False
        self.left += self.inc
        if nodes:
            self.rates.append(nodes / elapsed)
        self.lags.append(lag)
        return True


def simulate(rows, games, actions, guard, config, fill):
    base, inc, speed, lag, spike, ponder = config
    flags, spent, completed = [], [], {}
    drops = attempts = 0
    for gid, (original, turns) in enumerate(games):
        clocks = {s: Clock(*(original if base is None else (base, inc))) for s in "wb"}
        for ply, (side, i, forced) in enumerate(turns):
            if i is None and not fill:
                continue
            clock = clocks[side]
            nodes = 0
            if i is None:
                elapsed = 0 if forced else 18 / speed
            else:
                target = actions[i]
                a = clock.choose(target) if guard else target
                attempts += 1
                drops += a < target
                pick = rows[i]["picks"][a]
                elapsed, nodes = 1000 * pick["seconds"] / speed, pick["nodes"]
            delay = lag + (spike if (ply + gid) % 17 == 0 else 0)
            saved = min(ponder, elapsed) if ply and (ply // 2 + gid) % 4 == 0 else 0
            spent.append(elapsed - saved + delay)
            # Ponder hits are excluded from throughput estimation.
            if not clock.charge(elapsed - saved, delay, 0 if saved else nodes):
                flags.append(dict(game=gid, ply=ply, side=side, missing=i is None))
                break
            if i is not None:
                completed[i] = rows[i]["regret"][a]
    return dict(flags=flags, timeouts=len(flags), attempts=attempts, drops=drops,
                completed=len(completed), p99=sorted(spent)[ceil(.99*len(spent))-1],
                max_ms=max(spent), total_ms=sum(spent)), completed


SCENARIOS = dict(original=(None, None, 1, 0, 0, 0), short=(1000, 0, 1, 2, 0, 0),
                 increment=(150, 18, 1, 2, 0, 0), slow=(150, 18, .65, 2, 0, 0),
                 jitter=(150, 18, 1, 2, 35, 0), combined=(150, 18, .65, 2, 35, 0),
                 ponder=(150, 18, .65, 2, 35, 10), critical=(20, 0, 1, 2, 0, 0))


def compare(rows, games, actions, config, fill):
    metrics, losses = {}, {}
    for name, trace in actions.items():
        for guard in (False, True):
            k = name + ("_guard" if guard else "")
            metrics[k], losses[k] = simulate(rows, games, trace, guard, config, fill)
    ids = sorted(set.intersection(*(set(x) for x in losses.values())))
    for k, values in losses.items():
        metrics[k].update(common_n=len(ids), large=sum(values[i] >= .1 for i in ids),
                          loss100=100*mean(values[i] for i in ids) if ids else None)
    return metrics


def main(path, dataset):
    raw = path.read_bytes()
    report = json.loads(raw)
    rows, meta = load_collection(dataset)
    if meta != report["collection"]:
        raise ValueError("Wrong V5 collection")
    games = timeline(rows, meta)
    actions = {"medium": [1]*len(rows)}
    for name, trace in report["traces"].items():
        actions[name] = [d["action"] for d in trace]
        if len(trace) != len(rows) or any(a not in range(3) for a in actions[name]):
            raise ValueError("Invalid trace")
    coverage = Counter("sample" if i is not None else "forced" if forced else "missing"
                       for _, turns in games for _, i, forced in turns)
    result = dict(source=str(path), sha256=sha256(raw).hexdigest(), coverage=coverage,
                  games=len(games), scenarios=SCENARIOS)
    for fill in (False, True):
        result["filled" if fill else "sampled"] = {
            s: compare(rows, games, actions, cfg, fill) for s, cfg in SCENARIOS.items()}
    for k, ref in report["overall"].items():
        m = result["sampled"]["original"][k]
        if (m["completed"] != len(rows) or abs(m["loss100"]-ref["loss100"]) > 1e-9
                or abs(m["total_ms"]-1000*ref["seconds"]) > 1e-6):
            raise ValueError("Baseline mismatch")
    folder = ROOT/"runs"/datetime.now().strftime("clock-%Y%m%d-%H%M%S-%f")
    folder.mkdir()
    (folder/"report.json").write_text(json.dumps(result, indent=2, allow_nan=False), "utf8")
    print(folder, coverage)
    for s, group in result["sampled"].items():
        print(s, [m["timeouts"] for m in group.values()],
              [m["timeouts"] for m in result["filled"][s].values()])
        print([(m["common_n"], round(m["loss100"] or 0, 4), m["drops"], round(m["p99"],1))
               for m in list(group.values())[:4]])


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
