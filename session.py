"""Local single-game autosave. The Stockfish hash and derived position keys stay in memory."""
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from analyze import check_resources, MODES
from fen import START, validate_fen
from match import Clock, Game
from dataclasses import asdict

SESSION = Path(__file__).resolve().parent / ".local" / "session.json"


def valid_move(value):
    return isinstance(value, str) and re.fullmatch("[a-h][1-8][a-h][1-8][qrbn]?", value)


def load(path):
    if not path or not path.exists():
        return Game(), {}, {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("无法读取存档版本")
    mode, human, seconds = data["mode"], data["human"], data["seconds"]
    if mode not in MODES or human not in ("w", "b"):
        raise ValueError("存档档位或执棋方无效")
    if seconds is not None and (type(seconds) is not int or not 1 <= seconds <= 300):
        raise ValueError("存档思考时间无效")
    dual = data.get("dual", False)
    if type(dual) is not bool:
        raise ValueError("存档双引擎设置无效")
    dynamic = data.get("dynamic", False)
    if type(dynamic) is not bool:
        raise ValueError("存档动态加时设置无效")
    quick = data.get("quick", False)
    if type(quick) is not bool or (quick and seconds is not None):
        raise ValueError("存档用时方案无效")
    limits = {}
    for key, pair in data["limits"].items():
        if key not in MODES or len(pair) != 2 or not all(type(x) is int for x in pair):
            raise ValueError("存档引擎设置无效")
        check_resources(*pair)
        limits[key] = tuple(pair)
    caps = data["caps"]
    for key, cap in caps.items():
        if key not in MODES or type(cap) is not int or not -1 <= cap <= 600:
            raise ValueError("存档预判设置无效")
    moves = data["moves"]
    if not isinstance(moves, list) or not all(valid_move(m) for m in moves):
        raise ValueError("存档走法格式无效")
    prediction = data["prediction"]
    if prediction != "" and not valid_move(prediction):
        raise ValueError("存档预测走法无效")
    start = validate_fen(data["start"])
    clock = None
    raw = data.get("clock")
    if raw is not None:
        base, inc = raw["base"], raw["inc"]
        history = raw["history"]
        if (quick or seconds is not None or type(base) is not int or type(inc) is not int
                or not 1000 <= base <= 7200000 or not 0 <= inc <= 60000
                or base % 1000 or inc % 1000 or not isinstance(history, list)
                or len(history) > len(moves)):
            raise ValueError("存档棋钟设置无效")
        for pair in history + [raw["remaining"]]:
            if (not isinstance(pair, list) or len(pair) != 2 or
                    any(type(t) is not int or not 0 <= t <= base + len(moves)*inc for t in pair)):
                raise ValueError("存档余时无效")
        clock = Clock(base, inc, tuple(raw["remaining"]), tuple(map(tuple, history)))
    paused = bool(clock or moves or start != START or human == "b" or data["paused"])
    return Game(mode, human, seconds, tuple(moves), paused=paused, prediction=prediction,
                start=start, dynamic=dynamic, dual=dual, quick=quick, clock=clock, resources=limits.get(mode),
                ponder_limit=caps.get(mode)), limits, caps


def save(path, game, limits, caps):
    data = dict(version=1, dynamic=game.dynamic, dual=game.dual, quick=game.quick, mode=game.mode, human=game.human, seconds=game.seconds,
                limits=limits, caps=caps, moves=game.moves, prediction=game.prediction,
                start=game.start, paused=game.paused, clock=asdict(game.clock) if game.clock else None)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                            suffix=".tmp", delete=False) as out:
        json.dump(data, out, indent=2)
    os.replace(out.name, path)
