# Metis

[简体中文](README.zh-CN.md) · [LAN guide](distributed/README.md) · [GPL-3.0-only](LICENSE)

Play against Stockfish 19 on a Windows desktop, then compare how different thinking times affect its choices. Metis runs locally and has a Chinese-language interface.

- Play either color, undo moves, resume a saved game, or set up a position from FEN.
- Adjust threads, hash memory and pondering. Pause a search or ask for the best move found so far.
- Compare timing policies on 48 positions, or try the experimental three-machine LAN runner.

## Start a game

Use Python 3.10+ with Tkinter, Pillow, and a separately installed [Stockfish 19](https://stockfishchess.org/). The board uses the Windows Segoe UI Symbol font. From the repository root in PowerShell, set the path to your own executable.

```powershell
python -m pip install -r requirements.txt
$env:METIS_ENGINE = 'C:\Tools\Stockfish\stockfish.exe'
python play.py
```

For a five-second command-line analysis with two threads and a 64 MiB hash, run the following command.

```powershell
python analyze.py --mode daily --threads 2 --hash 64 --seconds 5 e2e4 e7e5
```

The desktop defaults to 10 threads, 2048 MiB of hash and up to 30 seconds of pondering. Choose **日常** for 6 threads, 1024 MiB and no pondering, or set lower limits in **高级设置**. Only one game is saved in `.local/session.json`. Avoid running two game windows from the same checkout.

## Thinking time

Budgets are in seconds per move. The fullmove number comes from the position, including custom FENs. A forced move or a ponder hit can give a faster reply.

| Policy | 1–5 | 6–10 | 11–20 | 21–30 | 31–40 | 41+ |
|---|---:|---:|---:|---:|---:|---:|
| 渐进 · Progressive (default) | 0.6 | 1.5 | 3 | 5 | 7 | 9 |
| 均衡 · Balanced | 0.8 | 1.6 | 2.8 | 3.6 | 4.2 | 5 |

Fixed time is configurable from 1 to 300 seconds. Threefold repetition and the fifty-move rule trigger automatic draws. The app has no tournament clock.

## Tests and experiments

```powershell
python -m unittest -v
python smoke_ui.py
python -m unittest discover -s distributed -v
```

Game tests use a real engine and temporary saves. The distributed tests use local sockets. The experimental LAN runner uses plaintext HTTP and is intended for trusted private networks only. Start with `python distributed/real_host.py --local` for a single-machine calibration.

The public benchmark uses [sample.uci](sample.uci), a 104-ply line starting with 1. e4 c5 followed by Stockfish 19 self-play at 25,000 nodes per move on one thread, plus 12 supplemental positions. The following Windows commands run long searches in sequence. The first two use the high profile. Run from the repository root and keep other engines idle.

```powershell
python -X utf8 pace_test.py
python -X utf8 pace_audit.py
python -X utf8 pace_report.py
```

Results go to `pace_results_sample/`. Set `CHESS_PACE_DIR` to a fresh directory for each new configuration. For the separate eight-position extension experiment, run `python dynamic_test.py dynamic_results_01` with an unused directory, then `python dynamic_report.py dynamic_results_01`. These comparisons measure search time and move agreement on a small sample. They do not estimate Elo.

## License

Copyright (C) 2026 TSF2000. Metis is released under the [GNU General Public License, version 3 only](LICENSE), without warranty.

[Stockfish](https://github.com/official-stockfish/Stockfish) is a separate project by the Stockfish developers. Metis starts it as an external process and uses UCI and Stockfish-specific commands. This repository contains no engine binaries or neural network weights.
