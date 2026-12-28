"""Disposable SQLite review scores, separate from read-only game history."""
from contextlib import closing
from dataclasses import asdict
from functools import lru_cache
import hashlib
import json
import sqlite3

from analyze import ENGINE, MODES, engine_options
from scoring import FAST, DEEP, Grade, Line, LIMITS
from session import valid_move

# Bump when the interpretation of the search or stored lines changes.
POLICY = 1


@lru_cache(maxsize=4)
def binary_digest(path, size, modified):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def decode(raw):
    line = Line(**raw)
    if (not valid_move(line.move) or type(line.value) is not int
            or type(line.mate) is not bool or not -100000 <= line.value <= 100000
            or (line.reply != "" and not valid_move(line.reply))):
        raise ValueError("Invalid score")
    return line


class ScoreCache:
    def __init__(self, path, game, executable=ENGINE):
        self.path = path
        self.moves = game.moves
        self.failed = False
        try:
            stat = executable.stat()
            engine = binary_digest(executable, stat.st_size, stat.st_mtime_ns)
        except OSError:
            self.failed = True
            engine = None
        options = engine_options(MODES["daily"]._replace(ponder=False), *LIMITS)
        data = [POLICY, FAST, DEEP, options, engine, game.start, game.moves, game.layouts]
        self.key = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def load(self):
        grades = {}
        if self.failed:
            return grades
        try:
            if not self.path.exists():
                return grades
            uri = self.path.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=.1)) as db:
                rows = db.execute("SELECT ply,nodes,lines FROM scores WHERE game=?", (self.key,))
                for ply, nodes, lines in rows:
                    if (type(ply) is not int or not 1 <= ply <= len(self.moves)
                            or type(nodes) is not int or nodes not in (FAST, DEEP)):
                        continue
                    try:
                        best, played = json.loads(lines)
                        grade = Grade(decode(best), decode(played), nodes)
                    except (ValueError, TypeError, RecursionError):
                        continue
                    if grade.played.move == self.moves[ply-1]:
                        grades[ply] = grade
        except (sqlite3.Error, OSError):
            self.failed = True
        return grades

    def save(self, ply, grade):
        if self.failed:
            return
        lines = json.dumps([asdict(grade.best), asdict(grade.played)])
        try:
            with closing(sqlite3.connect(self.path, timeout=.3)) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS scores (
                    game TEXT, ply INTEGER, nodes INTEGER, lines TEXT,
                    PRIMARY KEY(game, ply))""")
                db.execute("""INSERT INTO scores(game,ply,nodes,lines) VALUES (?,?,?,?)
                    ON CONFLICT(game,ply) DO UPDATE SET nodes=excluded.nodes, lines=excluded.lines
                    WHERE excluded.nodes >= scores.nodes""", (self.key, ply, grade.nodes, lines))
        except (sqlite3.Error, OSError):
            self.failed = True
