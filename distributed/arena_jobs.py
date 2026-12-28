"""Fixed LAN profiles. The wire never supplies an executable or arbitrary UCI."""
from contextlib import ExitStack
import platform
import threading

from cluster import encode
from real import MODELS, NETWORK, PATHS
from arena import Clock, play_pair, read_openings, start_engines, summary, validate_pair

ROLES = ("laptop", "mac")


def configured(settings):
    openings = read_openings()
    count, base, inc, limit = (settings[k] for k in ("pairs", "base", "inc", "limit"))
    guard = settings.get("guard", False)
    if type(guard) is not bool:
        raise ValueError("Invalid clock guard")
    indices = settings["openings"]
    if (any(type(n) is not int for n in (count, base, inc, limit))
            or not (1 <= count <= 100 and 3 <= base <= 1800 and 0 <= inc <= 30 and 1 <= limit <= 400)
            or not isinstance(indices, list) or not 1 <= len(indices) <= len(openings)
            or any(type(i) is not int or not 0 <= i < len(openings) for i in indices)):
        raise ValueError("Invalid settings")
    return [dict(kind="arena-v4" if guard else "arena-v3", id=f"pair-{i+1}", pair=i+1, target=ROLES[i%2],
                 opening=openings[indices[i%len(indices)]], base_ms=base*1000, increment_ms=inc*1000,
                 max_plies=limit, full=True, threads=1, hash_mib=64, ponder=False)
            for i in range(count)]


def jobs(full=False):
    if isinstance(full, dict):
        return configured(full)
    openings = read_openings()
    if len(openings) < 2:
        raise ValueError("Need an opening for each worker")
    return [dict(kind="arena-v2", id=f"pair-{i+1}", pair=i+1, target=ROLES[i % 2],
                 opening=moves, base_ms=300000 if full else 12000,
                 increment_ms=2000 if full else 1000, max_plies=400 if full else 2,
                 full=full, threads=1, hash_mib=64, ponder=False)
            for i, moves in enumerate(openings if full else openings[:2])]


def control(case):
    return Clock.fresh(case["base_ms"], case["increment_ms"])


def validate(case, result):
    if (not isinstance(result, dict) or result["id"] != case["id"]
            or result.get("guard", False) is not (case["kind"] == "arena-v4")
            or result["model"] != MODELS[case["target"]]
            or result["engine"] != "Stockfish 19" or result["network"] != NETWORK
            or not isinstance(result["platform"], str) or not isinstance(result["machine"], str)
            or result["ponder"] is not False
            or any(type(result[k]) is not int or result[k] != case[k] for k in ("threads", "hash_mib"))):
        raise ValueError("Unexpected arena worker or settings")
    validate_pair(result["games"], case["pair"], case["opening"], control(case), case["max_plies"])


def run(role, case, cancelled=None):
    threads, memory = case["threads"], case["hash_mib"]
    guard = case["kind"] == "arena-v4"
    if guard or case["kind"] == "arena-v3":
        candidates = configured(dict(guard=guard, pairs=case["pair"], base=case["base_ms"]//1000,
                                     inc=case["increment_ms"]//1000, limit=case["max_plies"],
                                     openings=[read_openings().index(case["opening"])]))
    else:
        candidates = jobs(case["full"])
    if (role not in MODELS or type(threads) is not int or not 1 <= threads <= 12
            or type(memory) is not int or memory not in (64, 128, 256, 512, 1024)
            or not any(encode(dict(c, target=role, threads=threads, hash_mib=memory)) == encode(case)
                       for c in candidates)):
        raise ValueError("Unknown arena job")
    with ExitStack() as stack:
        engines = start_engines(stack, PATHS[role], (threads, memory))
        if cancelled is not None:
            done = threading.Event()

            def watch():
                while not done.wait(.2):
                    if cancelled.is_set():
                        for item in engines.values():
                            if item.process.poll() is None:
                                item.process.kill()
                        return

            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
            stack.callback(watcher.join)
            stack.callback(done.set)
        engine = engines["w"]
        if engine.identity != "Stockfish 19" or engine.network != NETWORK:
            raise ValueError("Unexpected Stockfish version or default network")
        for item in engines.values():
            item.on_info = getattr(cancelled, "on_info", None)
        games = play_pair(engines, case["pair"], case["opening"], control(case), case["max_plies"],
                          getattr(cancelled, "saved", None), getattr(cancelled, "publish", None), guard=guard)
        result = dict(id=case["id"], model=MODELS[role], platform=platform.system(),
                      machine=platform.machine(), engine=engine.identity, network=engine.network,
                      threads=threads, hash_mib=memory, ponder=False, games=games)
        if guard:
            result["guard"] = True
        validate(case, result)
        return result


def report(rows):
    by_role = {role: [] for role in ROLES}
    for row in rows:
        if row["worker"] != row["case"]["target"]:
            raise ValueError("Unexpected worker")
        validate(row["case"], row["result"])
        by_role.setdefault(row["worker"], []).extend(row["result"]["games"])
    return dict(overall=summary([g for group in by_role.values() for g in group]),
                workers={role: summary(group) for role, group in by_role.items()},
                retries=sum(row["attempts"]-1 for row in rows), rows=rows)


if __name__ == "__main__":
    from real_node import main
    main(run, timeout=None, arena=True)
