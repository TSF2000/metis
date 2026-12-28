"""Read-only public inputs, rebuildable local SQLite index. No engine or ML imports."""
import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
import math
from pathlib import Path
import sqlite3

ROOT = Path("F:/Metis")
DB = ROOT / "runs/experiments.sqlite3"
# Explicit public run IDs. Never discover reports by walking a user's drive.
PUBLIC = """
native-20261227-225110-575118
quality-20261227-230024-610452
quality-20261227-231134-275711
probe-20261227-231136-950114
reuse-20261227-232121-104231
online-20261227-232211-556382
online-20261227-232214-379352
online-20261227-232259-877399
online-20261227-232302-810431
direct-20261227-233111-920150
direct-20261227-233114-760219
public-20261227-233219-132025
tactical-20261227-233541-142994
tactical-20261227-233543-968668
clock-20261227-233834-286961
clock-20261227-233906-930254
style-20261227-234529-736824
style-20261227-234604-008334
style-20261227-234617-921887
mlp-20261227-234841-043643
syzygy-20261227-235202-672658
guard-20261228-000654
relabel-compare-20261228-025416-37d75260
""".split()
REPORTS = [ROOT / "runs" / name / "report.json" for name in PUBLIC] + [
    ROOT / "runs/standby/robust-22731f327613b892/summary.json"]
CONFIG = set("device torch config features ridge epochs seed target thresholds scenarios policy method".split())
SOURCES = set("dataset collection source sources manifest manifest_sha256 samples sha256 source_new source_old".split())


def numbers(data, prefix=""):
    # Lists usually contain per-ply decisions, not comparable scalar summaries.
    for key, value in data.items():
        name = prefix + key
        if isinstance(value, dict):
            yield from numbers(value, name + ".")
        elif type(value) in (int, float) and math.isfinite(value):
            yield name, value


def sync(db, paths=REPORTS):
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("""CREATE TABLE IF NOT EXISTS runs(
        id TEXT PRIMARY KEY, family TEXT, path TEXT UNIQUE, digest TEXT,
        config TEXT, models TEXT, sources TEXT, progress TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS metrics(
        run TEXT REFERENCES runs(id) ON DELETE CASCADE, name TEXT, value REAL,
        PRIMARY KEY(run,name))""")
    db.execute("CREATE INDEX IF NOT EXISTS metric_name ON metrics(name)")
    counts = Counter()
    with db:
        for path in paths:
            run = path.parent.name
            old = db.execute("SELECT path,digest,models FROM runs WHERE id=?", (run,)).fetchone()
            if old and old[0] != str(path):
                raise ValueError(f"Conflicting report paths for {run}")
            try:
                raw = path.read_bytes()
            except FileNotFoundError:
                counts["missing"] += 1
                db.execute("DELETE FROM runs WHERE id=?", (run,))
                continue
            digest = sha256(raw).hexdigest()
            data = json.loads(raw)
            if not isinstance(data, dict) or not data:
                raise ValueError(str(path))
            models = sorted(str(p) for p in (ROOT / "models" / run).glob("*.pt"))
            if data.get("model"):
                models.append(data["model"])
            model_json = json.dumps(models)
            if old and old[1:] == (digest, model_json):
                counts["unchanged"] += 1
                continue
            progress = {"state": "partial" if data.get("complete") is False else "reported"}
            for key in ("traces", "rows", "by_opening", "cpu", "gpu", "experiments"):
                if isinstance(data.get(key), (list, dict)):
                    progress[key] = len(data[key])
            config = {k: v for k, v in data.items() if k in CONFIG}
            sources = {k: v for k, v in data.items() if k in SOURCES}
            db.execute("DELETE FROM runs WHERE id=?", (run,))
            db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?)",
                       (run, run.split("-")[0], str(path), digest, json.dumps(config),
                        model_json, json.dumps(sources), json.dumps(progress)))
            values = {k: v for k, v in data.items() if k not in CONFIG | SOURCES}
            db.executemany("INSERT INTO metrics VALUES (?,?,?)",
                           ((run, k, v) for k, v in numbers(values)))
            counts["updated" if old else "added"] += 1
    return counts


def compare(db, family, name):
    rows = db.execute("""SELECT id,value FROM runs JOIN metrics ON id=run
                         WHERE family=? AND name=? ORDER BY id""", (family, name)).fetchall()
    if not rows:
        raise ValueError("No matching metric")
    values = [v for _, v in rows]
    return dict(metric=name, runs=dict(rows), count=len(rows), minimum=min(values),
                maximum=max(values), mean=math.fsum(values)/len(values))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="action", required=True)
    cmds.add_parser("import")
    cmds.add_parser("list").add_argument("family", nargs="?")
    show = cmds.add_parser("show")
    show.add_argument("run")
    show.add_argument("--prefix", default="")
    comparison = cmds.add_parser("compare")
    comparison.add_argument("family")
    comparison.add_argument("metric")
    args = parser.parse_args()
    with closing(sqlite3.connect(DB if args.action == "import" else DB.as_uri()+"?mode=ro",
                                 uri=True)) as db:
        if args.action == "import":
            result = sync(db)
        elif args.action == "compare":
            result = compare(db, args.family, args.metric)
        elif args.action == "list":
            result = {k: json.loads(v) for k, v in db.execute(
                "SELECT id,progress FROM runs WHERE ? IS NULL OR family=? ORDER BY id",
                (args.family, args.family))}
        else:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM runs WHERE id=?", (args.run,)).fetchone()
            if row is None:
                parser.error("Unknown run")
            result = dict(row)
            for key in ("config", "sources", "models", "progress"):
                result[key] = json.loads(result[key])
            result["metrics"] = {k: v for k, v in db.execute(
                "SELECT name,value FROM metrics WHERE run=? ORDER BY name", (args.run,))
                if k.startswith(args.prefix)}
        print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
