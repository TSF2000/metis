"""Append-only local game snapshots. Replay never needs a running engine."""
from contextlib import closing
from dataclasses import dataclass
import json
import sqlite3

from fen import START, pieces, validate_fen
from session import valid_move


@dataclass(frozen=True)
class Replay:
    start: str
    human: str
    moves: tuple
    layouts: tuple
    result: str

    def labels(self):
        fields = self.start.split()
        number = int(fields[5])
        yield f"起点    第 {number} 回合 · {'黑' if fields[1] == 'b' else '白'}方走"
        for i, move in enumerate(self.moves, start=int(fields[1] == "b")):
            side = "黑" if i % 2 else "白"
            yield f"{number+i//2}.  {side}    {move}"


def save(path, game, pos, result):
    if len(game.previous) != len(game.moves):
        raise ValueError("局面尚未恢复")
    # Position.key retains the exact piece layout even when it normalizes en passant.
    layouts = [key[0] for key in game.previous] + [pos.fen.split()[0]]
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=.3)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS games (
            id INTEGER PRIMARY KEY, saved TEXT DEFAULT (datetime('now','localtime')),
            start TEXT, human TEXT, plies INTEGER, result TEXT, moves TEXT, layouts TEXT)""")
        row = db.execute("""INSERT INTO games(start,human,plies,result,moves,layouts)
                            VALUES (?,?,?,?,?,?)""",
                         (game.start, game.human, len(game.moves), result,
                          json.dumps(game.moves), json.dumps(layouts)))
        return row.lastrowid


def reader(path):
    return closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.3))


def games(path):
    if not path.exists():
        return []
    with reader(path) as db:
        return db.execute("""SELECT id,saved,human,plies,result,start != ?
                             FROM games ORDER BY id DESC""", (START,)).fetchall()


def load(path, game_id):
    with reader(path) as db:
        row = db.execute("SELECT start,human,plies,result,moves,layouts FROM games WHERE id=?",
                         (game_id,)).fetchone()
    if not row:
        raise ValueError("找不到该对局")
    start, human, count, result, moves, layouts = row
    moves, layouts = json.loads(moves), json.loads(layouts)
    start = validate_fen(start)
    if (human not in ("w", "b") or not isinstance(result, str)
            or not isinstance(moves, list) or len(moves) != count
            or not all(valid_move(m) for m in moves)
            or not isinstance(layouts, list) or len(layouts) != count+1
            or layouts[0] != start.split()[0]):
        raise ValueError("对局记录不完整")
    for layout in layouts:
        if not isinstance(layout, str) or layout.split() != [layout]:
            raise ValueError("棋盘格式有误")
        pieces(layout)
    return Replay(start, human, tuple(moves), tuple(layouts), result)
