# Stockfish 19 真实节点校准

每台机器可用环境变量 METIS_ENGINE 指定引擎可执行文件的完整路径。启动前按实际设备修改 real.py 中的 MODELS 标签，再构建节点包。默认标签只是测试配置，不会自动识别 CPU。三机真实搜索仍处于试验阶段。

只在可信的同一 /24 私网使用，HTTP 明文，主机 TCP 8765 只对两台副机开放。配对码是本轮访问凭证，不要分享给其他人。每次主机启动都会更换，旧模拟凭证不适用。面板仅监听主机回环地址。

1. 主机双击 Start-Host.cmd。若有多个网卡，从列出的地址中输入局域网 IPv4。窗口显示主机地址和本轮配对码。主机自动参加，可在本机 http://127.0.0.1:8766/ 查看、暂停或导出。保留窗口。
2. 先在 distributed 目录运行 python -B build_node.py 生成离线包，再将 ChessNode.zip 各复制一份到两台副机并完整解压。包内只有项目源码和启动脚本，使用副机已有的 Python 3.10+ 与 Stockfish。Windows 双击 Start-Windows.cmd，Mac 双击 Start-Mac.command。若系统拦截脚本，请记录提示，勿关闭系统保护。
3. 各自自动打开的本机网页填同一主机 IPv4 和配对码，点“加入实测”。页面提示配对成功后可关网页，保留启动窗口。每台只启动一次。浏览器只负责输入连接信息，Python 调用本机引擎。配对失败可返回重填。
4. 主机显示 Completed 6 时，在窗口所示 .local/pace-时间/ 查看 results.json，包含按硬件及阶段分组的数据和逐组原始结果。面板随本轮结束关闭。中断或一小时未完成时保留 jobs.sqlite 和 manifest.json，不生成完整报告。主机未退出时副机可重连，租约 60 秒，20 秒续约，过期任务仍由原角色领取。主机重开将创建新一轮。

## 范围与验证

- real.py 本地固定两个局面（标准开局、castle_attack）。三个角色各做完全相同的两组。角色对应桌面 7500F、Windows 笔记本 Ultra 5 125H、Mac M2，硬件名称按已知设备指定，另记系统和架构。Windows 副机路径 D:\Tools\stockfish\stockfish-windows-x86-64-universal.exe，Mac 路径 /opt/homebrew/bin/stockfish。启动时检查 UCI 标识 Stockfish 19 和默认网络 nn-1a298aa575a0.nnue，未对网络文件内容做哈希校验。
- 每角色串行一个任务，1 线程、64 MiB Hash、关闭预判。调用 pace_test.paired，在同一进程完成固定、渐进、均衡、参考和分歧复核。各次清 Hash。校准预算为正式值的 1/4，参考 1.5 秒，分歧每着 1.2 秒。对照同局面同方案的 ms、nodes、nps、depth，不从两组校准推断棋力。节点数取最终所选首着的搜索信息，可能早于 bestmove。
- 每轮清单独立保存，节点只执行匹配本地白名单的任务。主机检查合法首着、候选集合、引擎、配置、评分及计时字段。独立本机验证命令为 python -B real_host.py --local。加 --full 使用正式预算、15 秒参考、12 秒逐着复核，仍只测这两个局面。直接运行旧 pace_test.py 的 48 局面流程不受影响。
- 修改脚本后在此目录用 python -B build_node.py 重新生成离线包。测试真实节点接口用 python -B -m unittest test_real。以下为旧模拟说明，与本轮分开。

## 三机演练

以下用 192.168.1.20 代表示例主机地址，请换成主机实际局域网 IPv4。
仅限可信私网，HTTP 明文传输，持有密钥的人能领取和提交任务。不要映射公网端口。
如需配置防火墙，仅允许两台节点在专用网络访问主机 TCP 8765。

主机 PowerShell 生成临时密钥，私下复制给其他终端，勿提交到仓库。

    $env:CHESS_TOKEN = python -c "import secrets; print(secrets.token_hex(24))"
    $env:CHESS_TOKEN
    python cluster.py serve --bind 192.168.1.20 --count 300

主机第二个 PowerShell 窗口和 Windows 笔记本分别运行，笔记本把 desktop 改成 laptop。

    $env:CHESS_TOKEN = '换成同一密钥'
    python cluster.py worker --url http://192.168.1.20:8765 --name desktop

Mac 终端运行

    export CHESS_TOKEN='换成同一密钥'
    python3 cluster.py worker --url http://192.168.1.20:8765 --name mac

主机另开 PowerShell，设置相同环境变量后查询。导出只含已完成项，必须使用与启动相同的 count。

    python cluster.py status --url http://192.168.1.20:8765
    python cluster.py export --count 300 > demo-results.json

每个节点默认一个工作线程，可用 --slots 调整模拟并发。Ctrl+C 停止节点，重新启动即可加入。
每 20 秒续约，60 秒过期后其他节点可重领。断网可能导致重复计算，只有有效提交计入一次。
主机 Ctrl+C 停止，原命令重启续跑。新一轮用新的 --db 文件名，导出时也指定同一文件。
验收时看 done 是否为 300、三个节点是否都有记录，并核对导出的任务 ID。

## 主机 Web 面板

先按上文启动新版 cluster.py serve，在主机另开终端进入 distributed 后执行

    python panel.py

浏览器访问 http://127.0.0.1:8766/ 。自定义数据库时加 --db 并指定与调度器相同的文件。
面板只绑定本机，不要转发此端口。本机用户可控制模拟队列。关闭面板不会停止调度。

- 每 3 秒刷新。最近 60 秒联系过的节点标为活跃，最近 5 分钟的图表每格 10 秒。
- 全局暂停和单机暂停只阻止领取，已派发的任务仍能续约和提交。暂停状态跨重启保留。
- 未收到联系的节点可能已经退出。面板读本地数据库，不检测调度进程，也不显示硬件 CPU 占用。
- 导出只含已完成项。旧记录缺少时间戳时不计入速度。每轮用新数据库，避免混用结果。
- 用 python -B -m unittest discover 在本目录运行全部模拟测试。
## 浏览器一键加入模拟联调

主机在 distributed 目录运行 python -B lan_demo.py 192.168.1.20（替换为本机专用局域网 IPv4，当前实现适用于 /24）。同一轮只启动一次。
复制终端的 Join 网址给副机，或手输 http://主机地址:8767/ 和 # 后的六位配对码。不要分享 Temporary demo code 行。
两台副机各打开一个标签页，检查设备类型，点击加入并保持前台。主机本地访问 http://127.0.0.1:8766/ 查看进度。
三台到齐自动开始。默认 180 个模拟任务，完成后主机 .local/lan-时间.json 记录三机计数和 passed。
等待上限一小时。重开一轮会换配对码。重复加入请先退出原标签页，或关页等 15 秒。未交回的任务最多等 60 秒重领。
仅用于可信私网，HTTP 明文。两个副机须有不同 IPv4 地址，不能开启访客网络隔离。
浏览器完成的是模拟任务收发，不能直接调用本机 Stockfish。不要同时在同一副机启动命令行节点。
