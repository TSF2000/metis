# Metis

[English](README.md) · [局域网测试](distributed/README.md) · [GPL-3.0-only](LICENSE)

Metis 是一款 Windows 本地国际象棋应用。你可以与 Stockfish 19 对弈，也可以在相同局面下比较不同思考时间对着法的影响。界面使用简体中文。

## 开始对弈

准备带 Tkinter 的 Python 3.10 或更新版本、Windows 的 Segoe UI Symbol 字体，以及单独安装的 [Stockfish 19](https://stockfishchess.org/)。在项目根目录打开 PowerShell，将示例路径换成本机的引擎路径。

```powershell
python -m pip install -r requirements.txt
$env:METIS_ENGINE = 'C:\Tools\Stockfish\stockfish.exe'
python play.py
```

- 支持执白或执黑、点击或拖动、回退和自定义 FEN。重启后点「继续对弈」恢复最近一局。新局会替换旧存档，请勿同时打开两个写入同一目录的窗口。
- 默认高性能档使用 10 线程、2048 MiB 缓存，后台预判上限 30 秒。需要降低负载时可选择「日常」，或在「高级设置」中减少线程和缓存。
- 「停止搜索」暂停对局。「立即走棋」让引擎走出目前找到的最佳着法。只有一步合法棋或预判命中时可能提前应手。
- 三次重复与五十回合按自动和棋处理，未实现比赛棋钟。

| 每步预算（秒） | 1–5 | 6–10 | 11–20 | 21–30 | 31–40 | 41 起 |
|---|---:|---:|---:|---:|---:|---:|
| 渐进（默认） | 0.6 | 1.5 | 3 | 5 | 7 | 9 |
| 均衡 | 0.8 | 1.6 | 2.8 | 3.6 | 4.2 | 5 |

按 FEN 回合号分段，也可固定为每步 1–300 秒。只想快速分析时，可运行以下命令。

```powershell
python analyze.py --mode daily --threads 2 --hash 64 --seconds 5 e2e4 e7e5
```

## 验证与实验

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
