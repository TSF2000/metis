# Metis

[简体中文](README.zh-CN.md) · [Development status (中文)](docs/development-plan.md) · [LAN guide](distributed/README.md) · [GPL-3.0-only](LICENSE)

Play against Stockfish 19 on a Windows desktop, then compare how different thinking times affect its choices. Metis runs locally and has a Chinese-language interface.

![White to move on move 15 with the c2 knight selected and four legal destinations marked](docs/images/play.png)

In the [sample game](sample.uci), Black just played 14…Qb6. Select the knight on c2 to see its four legal destinations. The highlighted **渐进** setting gives the engine three seconds for its reply on move 15.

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

The desktop defaults to 10 threads, 2048 MiB of hash and up to 30 seconds of pondering. Choose **日常** for 6 threads, 1024 MiB and no pondering, or set lower limits in **高级设置**. The most recent game is autosaved in `.local/session.json`. Avoid running two game windows from the same checkout.

### Optional dual-engine play

Enable **双引擎增强实战** under **高级设置**. Stockfish 19 uses the CPU while Lc0 BT4 uses CUDA FP16 and GPU memory. Set `METIS_LC0` and `METIS_BT4` to point to local files. The first move may finish during warm-up. Pausing, disabling the option or closing Play releases Lc0. The setting persists in saves and defaults to off for older saves.

Stockfish never waits for BT4. When the engines disagree and time permits, Stockfish rechecks only the two legal candidates within the remaining window. Native clock searches keep their original time allocation. Short clocks, unavailable files and late or invalid votes leave the decision to Stockfish. Book moves and forced moves bypass comparison. Review grades are independent. One public position confirmed the comparison path. Playing strength remains unmeasured.

## Save and replay games

Before starting another game, click **保存本局** (save game). Each click adds a separate snapshot to `.local/history.sqlite3`, even mid-game. Resuming after a restart still uses `.local/session.json`. Existing game files are never imported automatically.

Open **对局历史** (game history) and choose a game, listed newest first. Click a move to jump there, use **← / →** to step one ply at a time, or press **Home / End** for the starting or final position. Replay preserves your orientation, custom starting position and move numbers. Replay is read-only. Searches in the main window continue unless you click **停止搜索** (pause) first.

### Evaluate moves and find mistakes

Click **整局评分** (analyze game), then **下一处失误** (next flagged move) to cycle through both sides’ mistakes. Below the board, compare the recommended move with the move played and a possible reply. Scores are in pawns from the mover’s perspective. Positive values favor the mover. M+1 means mate in one for the mover and M-1 means the opponent can mate on the next move.

- Each search uses a 25,000-node budget. Select a move and click **加深本手** for 250,000 nodes per search. You can stop and resume. Switching games stops the job. Each completed ply is saved to `.local/review_scores.sqlite3`. Reopening the same game restores scores. **继续评分** fills gaps and keeps deeper results.
- The cache key covers the starting position, full move list and layouts, engine binary and scoring policy. If the viewer reports **缓存不可用·仅内存**, new scores may only last until the window closes. To reset the cache, close Metis and move that file aside. Scoring rebuilds it without changing history or autosave.
- Metis searches the original position, then restricts a second search to the played move if it differs. It uses the latest fully scored principal variation. Losses of at least 0.50, 1.00 and 2.00 pawns flag inaccuracies, mistakes and blunders respectively. Missed mates and allowing forced mate are flagged separately. Both sides’ counts include inaccuracies.
- Review uses a separate local engine with one thread and 64 MiB of hash. Shallow searches can misjudge a move. If the restricted search scores higher, **建议复查** suggests a closer look.

### Optional Lc0 second opinion

Select a move and click **对比本手** to compare first choices before that move, including the preceding move history. Metis uses the current Stockfish 19 grade when available or searches 25,000 nodes separately. Lc0 BT4 targets 128 nodes with CUDA FP16. Disagreement does not affect grades, flags or live play.

During active play, including the human turn, scoring and comparison release their engines. Pause or finish the game to resume pending review work. You can cancel while waiting.

The model loads on demand. Changing moves or games or clicking **停止对比** discards pending results. Comparison engines exit after 60 seconds of inactivity or when review closes. Normal scoring remains available without Lc0. Set `METIS_LC0` and `METIS_BT4` to override the local executable and weights paths in [lc0_uci.py](lc0_uci.py).

## Try the position above

Open **自定义棋局** (position editor), paste this FEN and click **载入** (load). You can adjust the pieces, side to move and castling rights. **取消** (cancel) returns to your game. **开始对弈** (start) replaces your game and autosave, with move history starting from this position.

```text
r1b1k2r/pp2b1pp/1q6/3pPp2/5P2/8/PPNB2PP/R2QK2R w KQkq - 3 15
```

<details>
<summary>View the position editor</summary>

![Position editor with piece palette, castling rights and FEN input](docs/images/editor.png)

</details>

## Thinking time

Budgets are in seconds per move. The fullmove number comes from the position, including custom FENs. A forced move or a ponder hit can give a faster reply.

| Policy | 1–5 | 6–10 | 11–20 | 21–30 | 31–40 | 41+ |
|---|---:|---:|---:|---:|---:|---:|
| 渐进 · Progressive (default) | 0.6 | 1.5 | 3 | 5 | 7 | 9 |
| 均衡 · Balanced | 0.8 | 1.6 | 2.8 | 3.6 | 4.2 | 5 |

Fixed time is configurable from 1 to 300 seconds. Threefold repetition and the fifty-move rule trigger automatic draws.

### Stockfish clock and paired games

In **高级设置 → 棋钟**, choose 1–7200 seconds per side and 0–60 seconds added after each completed move (initial suggestion 300+2). Progressive remains the default. Stockfish receives both remaining times and increments via UCI and allocates its own search time. Pondering stays off while the clock is active. The human clock runs during settings and promotion choices. Pause before opening settings if needed.

The app charges engine search time, excluding setup and board validation. A forced engine move uses zero search time. Running out of time loses, including positions where tournament rules might award a draw. Undo restores the clock snapshot, reopening a saved game pauses it, and starting a game, enabling the clock or changing the time control resets both clocks. A main-window pace button exits clock mode.

Run a local pair from the first eight plies of [sample.uci](sample.uci) with a new output filename.

```powershell
python -B -X utf8 arena.py pair.jsonl --seconds 300 --increment 2 --plies 8
```

Each prefix length in `--plies 0 4 8` produces two games with colors reversed. These are related starting positions from one game. Each side uses a separate local Stockfish process with pondering disabled. Each engine defaults to one thread and 64 MiB of hash. Both engines reset before each game. The progressive side keeps its original per-move targets under the same clock. JSONL records settings, openings, moves, elapsed and remaining milliseconds, results and a final native-side W/D/L summary. Timeouts are also counted by losing policy. The default 400-ply limit after the opening (`--max-plies`) marks unfinished games with `*` and excludes them from W/D/L. Short clocks can exhaust progressive budgets quickly, especially at nine seconds per move. Timeout wins alone cannot establish playing strength.

Use `--threads` and `--hash` to set the thread count and hash size in MiB per engine. Optional `--guard` caps the progressive target at 5% of the remaining clock with a 1 ms minimum and reserves time to stop. It defaults to off and cannot guarantee that the engine will finish in time. Keep all three settings unchanged when resuming.

Run `python -B -X utf8 arena.py .local/arena.jsonl --openings` for [five public openings](openings.uci), or supply a file with one UCI line per opening after `--openings`. Each complete pair atomically replaces the checkpoint. Repeat the command with `--resume` to retry an interrupted pair from scratch. Use one writer per file. Resume checks the new format, openings, settings, engine name and default network ID. The final row gives completed pairs and per-policy turn count, total, median and maximum charged milliseconds, including zero for forced moves and the remaining time on a flag. See the [two-worker setup](distributed/README.md).

For one offline acceptance pass, run `python -B -X utf8 stage_check.py`. It runs the root tests and hidden UI check once, then plays both colors from a Sicilian and a Queen’s Gambit Declined at 12+1. Each game stops after six additional plies. It checks colors, clocks and timeouts, prints median and maximum move times and leaves a fresh `.local/stage-*/games.jsonl`. All four games should be unfinished. This checks responsiveness and accounting only. The script exits without scheduling another run.

## Single-machine options

Progressive remains the default. In **高级设置**, the light preset selects 2 threads, 256 MiB hash and no pondering. The 6-thread preset uses 1024 MiB and caps pondering at 3 seconds. Both change the current profile when applied. On a 6-core, 12-thread, 32 GB desktop, start light for concurrent work. These settings do not pin cores or establish an optimal thread count. When shrinking hash and changing threads together, Metis shrinks first to limit reallocation. An unchanged pause and resume can reuse one capped prediction that already covered the whole move budget. A new game clears it.

Optional **动态加时** adds 50% (at most 1.5 seconds) once for a check with multiple replies or an available promotion with alternatives. It applies only to progressive and balanced timing. Native clock games pass actual times to Stockfish and request a stop up to 100 ms early, at most a quarter of the remaining time. The actual reply time decides a flag. In arena summaries, native-side `wins` and `losses` include timeouts. `non_timeout_wins` and `non_timeout_losses` exclude them. `native_timeouts` and `progressive_timeouts` identify the side that flagged.

### Optional local chess data

Set either variable in PowerShell before starting the desktop app. Omit the second line unless the directory contains local Syzygy files. Close any previous instance first to avoid sharing its save.

```powershell
$env:METIS_BOOK = "$PWD/openings.uci"
$env:METIS_SYZYGY = "$PWD/.local/single-tb"
python play.py
```

Unset the variables or use a fresh shell to disable both. The [five-line example](openings.uci) uses the first eight plies of sample.uci and four common openings. Supply one space-separated UCI line per variation. Up to 64 plies are indexed per line. The first legal continuation matching the exact standard-start history plays immediately. Other positions use normal search. The app passes a single directory with .rtbw (outcome) and optional .rtbz (distance to zeroing) files to Stockfish. Uncovered positions still use search. Invalid paths can prevent startup of a game. The app downloads nothing. Arena and review ignore both options.

For the optional local test, place KQvK and KRvK files from Lichess [WDL](https://tablebase.lichess.ovh/tables/standard/3-4-5-wdl/) and [DTZ](https://tablebase.lichess.ovh/tables/standard/3-4-5-dtz/) in `.local/single-tb`. Without that directory the probe test skips. It checks legal moves and positive UCI `tbhits` for both endings. This limited sample cannot establish a strength gain.

### Optional screened openings and paired games

Use an ordered UCI file you trust. The following example assumes a local engine and a writable `.local` directory. Choose fresh output names on repeat runs.

```powershell
New-Item -ItemType Directory -Force .local
python screen_book.py openings.uci .local/demo.book.json --plies 12 --nodes 12000 --margin 25
python book_arena.py openings.uci .local/demo.book.json .local/demo.jsonl --pairs 4 --seed 19
$env:METIS_BOOK = "$PWD/.local/demo.book.json"
python play.py
```

The compiler uses one Stockfish thread, 64 MiB hash and up to five unrestricted principal variations per position. It uses the last complete iteration and keeps legal source moves within the specified centipawn margin of the top score. Missing scores and a leading mate score defer to live search. The desktop samples uniformly among eligible moves in a `.book.json` file. Plain UCI files still use the first legal move. Shallow scores can miss tactics.

The arena samples distinct two-ply prefixes from the source and swaps colors. Each side uses a separate engine with the same node budget off book. Pondering, clocks and tablebases are off. Output reports wins, losses, draws and unfinished games from the screened side. The seed controls prefix and book selection. In one local run on a larger public repertoire, 32 pairs at 5,000 nodes per search and a 180-ply cap produced 21 wins, 21 losses, 10 draws and 12 unfinished games. This provides no evidence of a strength gain. No downloaded books, tablebases or game logs are bundled.

## Tests and experiments

[GitHub Actions](.github/workflows/tests.yml) checks syntax, FEN validation, timing boundaries, queue handling, pairing and worker packaging on Windows and Linux without an engine. For the full suite including real searches and the desktop UI, run these commands on Windows with your engine configured.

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
