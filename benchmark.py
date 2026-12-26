"""Measure real player latency on fixed positions, without touching a saved game."""
import time
from match import Game, Player, START, Engine
from pace_test import sample_moves


def run(seconds=None):
    p = Player()
    cases = [
        ("forced", "rnbqkbnr/ppppp1pp/5p2/7Q/4P3/8/PPPP1PPP/RNB1KBNR b KQkq - 1 2", "w"),
        ("mate", "rnb4k/pppp1p2/5KQ1/8/8/8/PPPPP3/RNB5 w - - 0 42", "b"),
        ("opening", START, "b"),
        ("move 7", "r1bq1rk1/ppp2ppp/2np1n2/2b1p3/2B1P3/2PP1N2/PP3PPP/RNBQ1RK1 w - - 0 7", "b"),
    ]
    moves = sample_moves()
    engine = Engine("daily", (1, 64), False)
    try:
        for n in (15, 24, 35, 42):
            pos = engine.position(moves[:2*n-1])
            cases.append((f"move {n}", pos.fen, "w"))
    finally:
        engine.close()
    p.start()
    try:
        for revision, (name, fen, human) in enumerate(cases):
            game = Game(start=fen, human=human, seconds=seconds)
            p.requests.put((revision, game, True))
            depth = nps = 0
            begin = None
            while True:
                rev, kind, *data = p.events.get(timeout=25)
                if rev != revision:
                    continue
                if kind == "error":
                    raise RuntimeError(data)
                if kind == "depth":
                    depth, nps = data[:2]
                if kind == "board":
                    current, pos, result, state = data
                    if not current.moves:
                        begin = time.perf_counter()
                        continue
                    elapsed = (time.perf_counter()-begin)*1000
                    print(f"{name:9} {current.moves[0]} {elapsed:6.0f} ms  depth {depth} nps {nps} {result}", flush=True)
                    if name == "forced":
                        assert current.moves == ("g7g6",)
                    if name == "mate":
                        assert result.startswith("将死")
                    break
    finally:
        p.requests.put(None)
        p.join()


if __name__ == "__main__":
    run()
