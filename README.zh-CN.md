# Metis

[English](README.md) · [局域网测试](distributed/README.md) · [GPL-3.0-only](LICENSE)

Metis 是一款 Windows 本地国际象棋应用。你可以与 Stockfish 19 对弈，也可以在相同局面下比较不同思考时间对着法的影响。界面使用简体中文。

![第 15 回合，白方选中 c2 马，圆点标出合法落点](docs/images/play.png)

[公开样本](sample.uci)中，黑后刚从 a5 走到 b6。轮到白方，选中 c2 的马可以看到四个落点。右侧显示渐进用时，本回合引擎预算为 3 秒。

## 开始对弈

准备带 Tkinter 的 Python 3.10 或更新版本、Windows 的 Segoe UI Symbol 字体，以及单独安装的 [Stockfish 19](https://stockfishchess.org/)。在项目根目录打开 PowerShell，将示例路径换成本机的引擎路径。

```powershell
python -m pip install -r requirements.txt
$env:METIS_ENGINE = 'C:\Tools\Stockfish\stockfish.exe'
python play.py
```

- 支持执白或执黑、点击或拖动、回退和自定义 FEN。重启后点「继续对弈」恢复最近一局。新局会替换最近一局的自动存档，请勿同时打开两个写入同一目录的窗口。
- 默认高性能档使用 10 线程、2048 MiB 缓存，后台预判上限 30 秒。需要降低负载时可选择「日常」，或在「高级设置」中减少线程和缓存。
- 「停止搜索」暂停对局。「立即走棋」让引擎走出目前找到的最佳着法。只有一步合法棋或预判命中时可能提前应手。
- 三次重复与五十回合按自动和棋处理。

| 每步预算（秒） | 1–5 | 6–10 | 11–20 | 21–30 | 31–40 | 41 起 |
|---|---:|---:|---:|---:|---:|---:|
| 渐进（默认） | 0.6 | 1.5 | 3 | 5 | 7 | 9 |
| 均衡 | 0.8 | 1.6 | 2.8 | 3.6 | 4.2 | 5 |

按 FEN 回合号分段，也可固定为每步 1–300 秒。只想快速分析时，可运行以下命令。

```powershell
python analyze.py --mode daily --threads 2 --hash 64 --seconds 5 e2e4 e7e5
```

## 原生棋钟与本机配对对战

首次启动仍默认渐进。在「高级设置 → 棋钟」中设置每方 1–7200 秒、每步加 0–60 秒，初始建议值为 300+2。程序通过 UCI 把双方余时和加秒交给 Stockfish 自行分配。棋钟模式暂时关闭预判。玩家打开设置或选择升变棋子时仍计时，需要时请先暂停。

引擎按实际搜索耗时扣时，启动和局面校验不计时，唯一合法应手按零搜索耗时处理。落子后加秒，超时直接判负，未细分正式比赛中对手无法将死时的例外。回退恢复对应余时，读档后暂停。新局、启用棋钟或修改时限会重置双方余时。点击主界面其他用时按钮可退出棋钟模式。

用[公开样本](sample.uci)前 8 个半回合做一组交换黑白的对局，输出文件名须未被占用。

```powershell
python -B -X utf8 arena.py pair.jsonl --seconds 300 --increment 2 --plies 8
```

可用 `--plies 0 4 8` 跑三组，每个起点两局。这些起点来自同一盘棋，彼此相关。双方各用独立的本机 Stockfish 进程，单线程、64 MiB 缓存、关闭预判，每局前重置引擎。双方时限相同，渐进方沿用原有的每步预算。JSONL 记录配置、起点、逐手走法、耗时和余时（毫秒）、结果及原生方的胜和负，按策略另计超时。起点后默认最多走 400 个半回合（`--max-plies`），到上限仍未结束记为 `*`，不计入胜和负。短时限下渐进方容易耗尽余时，尤其是每步预算 9 秒的后期。超时胜不能单独证明棋力提高。

运行 `python -B -X utf8 stage_check.py` 可做一次离线阶段验收。脚本依次运行根目录单测和隐藏窗口检查，再从西西里防御、后翼弃兵拒绝式各交换黑白走两局，每方 12 秒、每步加 1 秒。每局从起点再走 6 个半回合即停，预期四局均为未完。脚本核对换色、余时与超时，输出每步耗时中位数和最大值，记录留在新建的 `.local/stage-*/games.jsonl`。仅检查响应与计时，不评估胜率。结束后不会自动重跑。

## 保存与复盘

开新局前点 **保存本局**。每点一次都会把当前进度作为一条新记录写入 `.local/history.sqlite3`，未完的棋局也能保存。重启续局仍使用 `.local/session.json`，旧棋谱不会自动导入。

点 **对局历史**，从最新保存的记录中选一局。点击着法可直接跳转，按 **← / →** 逐手回放，按 **Home / End** 回到起点或跳到末手。复盘保留执棋视角、自定义起点和原回合号。复盘窗口只读。主窗口的搜索仍会继续，想让当前棋局停在原处，可先点 **停止搜索**。

### 评分和失误识别

在复盘窗口点 **整局评分**，再点 **下一处失误** 循环查看双方被标记的着法。棋盘下方显示推荐着法、实战着法及对手可能的应手。分数以这一步的落子方为准，正值有利，1.00 表示一个兵的评分单位。M+1 表示本方一步将杀，M-1 表示对手下一步可以将杀。

- 每次搜索预算为 2.5 万节点。选中某手后可单独点 **加深本手**，用 25 万节点复查。整局评分跳过已评的着法。可随时停止、继续，切局会停止当前任务。评分只保留到复盘窗口关闭。
- 引擎从同一局面搜索首选，若实战不同，再限定实战着法搜索。采用最近一条有完整评分的主变化。按首选与实战的评分差，达到 0.50、1.00、2.00 兵分别标记「不精确」「失误」「严重失误」。错过将杀或让对方获得将杀机会单独标记。双方统计均包含不精确。
- 复盘另开本地引擎，使用 1 线程、64 MiB 缓存。浅搜可能误判，限定着法搜索也可能给出更高分，此时提示「建议复查」。标记只用于筛选值得回看的着法。

## 试走图中的局面

点 **自定义棋局**，粘贴以下 FEN 并点 **载入**。可在编辑器里调整棋子、行棋方和易位权。点 **取消** 返回原局。点 **开始对弈** 会替换当前对局和自动存档，只从这个局面开始记录着法。

```text
r1b1k2r/pp2b1pp/1q6/3pPp2/5P2/8/PPNB2PP/R2QK2R w KQkq - 3 15
```

<details>
<summary>查看局面编辑器</summary>

![局面编辑器中的棋子、易位权与 FEN 输入框](docs/images/editor.png)

</details>

## 单机选项

默认仍为渐进。「高级设置」的轻载方案使用 2 线程、256 MiB Hash、关闭预判。六线程方案使用 1024 MiB，预判上限 3 秒。点击应用后只覆盖当前档位。6 核 12 线程、32 GB 机器同时做其他工作时建议先用轻载。两个方案都不绑核，尚未测出最优线程数。同时减少缓存和调整线程时先缩小 Hash，降低重建线程池的分配开销。预判到达上限且已覆盖本手预算时，原样暂停再继续可复用一条结果。新局清空。

「动态加时」默认关闭。被将军或有升变机会且有多种合法走法时，渐进和均衡预算增加一半，每手只加一次，最多加 1.5 秒。固定用时和棋钟不叠加。棋钟仍将真实余时交给引擎，最迟在余时耗尽前预留最多 100 毫秒发出停止请求，预留不超过余时四分之一。以实际收到应手的耗时判超时。配对摘要按原生方视角统计，`wins`、`losses` 含超时，`non_timeout_wins`、`non_timeout_losses` 排除超时，`native_timeouts`、`progressive_timeouts` 分别记录两方超时次数。

### 可选本地棋库

启动对弈前在 PowerShell 中设置，可任选一项。没有本地残局文件时省略第二行。先正常关闭旧窗口，避免共用存档。

```powershell
$env:METIS_BOOK = "$PWD/openings.uci"
$env:METIS_SYZYGY = "$PWD/.local/single-tb"
python play.py
```

清除变量或换用新终端即可关闭。[开局示例](openings.uci) 取自 sample.uci 前八个半回合及四条常见开局。每行一个变化，UCI 坐标用空格分隔，每行最多索引前 64 个半回合。只在标准开局逐手历史完全匹配时立即走第一条合法候选，脱库或自定义局面正常搜索。残局库使用单个目录，包含 .rtbw 胜和负表及可选 .rtbz 距离下次清零步数表，由 Stockfish 探测。未覆盖局面仍可搜索。路径错误可能导致对局启动失败。程序不自动下载，配对和复盘不读取这两项。

可选实测使用 Lichess 的 [胜和负表](https://tablebase.lichess.ovh/tables/standard/3-4-5-wdl/) 和 [清零距离表](https://tablebase.lichess.ovh/tables/standard/3-4-5-dtz/) 中 KQvK、KRvK 共四个文件，放入 `.local/single-tb`。缺少目录时跳过该项。测试要求两种残局走法合法且 UCI 的 `tbhits` 大于零，小样本不能证明棋力提升。

### 可选开局筛选和换色对战

从可信的 UCI 开局文件离线生成筛选库，以下示例使用项目自带的小样本。重复运行请换用新的输出文件名。

```powershell
New-Item -ItemType Directory -Force .local
python screen_book.py openings.uci .local/demo.book.json --plies 12 --nodes 12000 --margin 25
python book_arena.py openings.uci .local/demo.book.json .local/demo.jsonl --pairs 4 --seed 19
$env:METIS_BOOK = "$PWD/.local/demo.book.json"
python play.py
```

筛选时使用 Stockfish 单线程、64 MiB Hash，每个局面不限候选范围搜索最多五条主变化。取最后一轮完整评分，仅保留原库中与首选相差不超过指定厘兵数的合法着法。缺少完整评分或首选为将杀评分时交回正常搜索。对弈时从 `.book.json` 的合格候选中等概率选择。普通 UCI 文件仍取第一条合法走法。浅层评分可能漏掉战术。

对战从原库随机抽取不同的两个半回合起点，每个起点换色两局。双方使用独立引擎，脱库后使用相同节点预算，关闭预判、棋钟和残局库。随机种子控制起点和候选选择。一次较大公开开局库的本机试验中，32 组对局每手搜索 5,000 节点，起点后最多 180 个半回合。筛选方 21 胜、21 负、10 和、12 局未完，尚无证据表明棋力提升。仓库不附下载棋库及逐局记录。

## 验证与实验

[GitHub Actions](.github/workflows/tests.yml) 在 Windows 和 Linux 上检查语法、FEN、用时分段、局域网任务分配、配对和节点打包。工作流无需引擎。要验证真实搜索与图形界面，请在配置好引擎的 Windows 本机运行以下命令。

```powershell
python -m unittest -v
python smoke_ui.py
python -m unittest discover -s distributed -v
```

对弈测试使用真实引擎和临时存档。局域网测试需要本机回环连接。建议先运行 `python distributed/real_host.py --local` 校准单机。多机功能仍在试验中，仅限可信私网。

公开样本由 [104 个半回合的自弈记录](sample.uci) 与 12 个补充局面组成。自弈从 1. e4 c5 开始，之后由 Stockfish 19 单线程每步搜索 25,000 个节点。完整实验耗时较长，前两步使用高性能档，请在 Windows 上依次运行并避免其他引擎同时搜索。

```powershell
python -X utf8 pace_test.py
python -X utf8 pace_audit.py
python -X utf8 pace_report.py
```

48 个局面的结果默认写入 `pace_results_sample/`。变更实验配置时用 `CHESS_PACE_DIR` 指定新目录。单独测试动态加时可用 `python dynamic_test.py dynamic_results_01`，再用 `python dynamic_report.py dynamic_results_01` 生成报告。请选择尚不存在的目录。小样本结果不能换算为 Elo。

## 许可与致谢

Metis 采用 [GNU GPL 第 3 版](LICENSE)（仅此版本）。感谢 [Stockfish 开发团队](https://github.com/official-stockfish/Stockfish)。Metis 通过独立进程调用引擎，仓库不包含引擎程序及神经网络权重。
