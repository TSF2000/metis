# Metis 本机研究环境与重建指南

[开发进度](development-plan.md) · [实验记录](../research/README.md)

## 使用已安装的环境

本机已有 Python 3.12.10 虚拟环境和 PyTorch 2.16.0+cu132。桌面版继续用 E 盘 Python 3.10，双引擎复盘通过 UCI 调用本地程序，不要求桌面环境安装 PyTorch 或 python-chess。

```powershell
. F:/Metis/Enter-Metis.ps1
Set-Location E:/Projects/metis
```

| 用途 | 现有路径 |
|---|---|
| 研究解释器 | `F:/Metis/.venv/Scripts/python.exe` |
| Lc0 v0.32.1 | `F:/Metis/lc0-0321/lc0.exe`，可用 `METIS_LC0` 指定 |
| BT4 权重 | `F:/Metis/models/BT4-1024x15x32h-swa-6147500.pb.gz`，可用 `METIS_BT4` 指定 |
| 数据、权重和报告 | `F:/Metis/data/`、`F:/Metis/models/`、`F:/Metis/runs/` |

RTX 5080 已通过 CUDA FP16 的直接 UCI 检查，见 `F:/Metis/runs/guard-20261228-000654/fp16.log`。复盘入口见[操作说明](../README.zh-CN.md#可选的-lc0-第二意见)。

## S6 监控依赖

仅研究环境使用 psutil 7.2.2 和 nvidia-ml-py 13.620.70（导入名 pynvml）。已校验的 Windows 安装包保存在 `F:/Metis/Downloads/monitoring/`。桌面端用标准库发送活动信号。采样和参数见[资源管理说明](single-machine.md#s6-统一资源管理)。

## 重建参考

以下为初次安装时的环境快照、选包依据和重建步骤。现有机器日常运行无需重装。重建前先检查本地资源，任何下载均须先说明内容、用途和来源并获得用户在对话中的明确确认。

适用环境为 Windows x64、RTX 5080、独立 Python 3.12 x64。只做观战界面时，无需下载下面的训练依赖。研究时间管理时先安装数据分析包，开始训练 MLP 或 GRU 时再安装 PyTorch。

## 1. 安装前的资源快照

| 项目 | 检查结果 | 建议 |
|---|---|---|
| F 盘 | 可用约 253 GiB，检查时 F:\Metis 尚不存在 | 初期预留 30～50 GiB，数据集增长后再评估 |
| Python | E:\Py\python310\python.exe，64 位，含 venv | 保留给原项目。在 F 盘另装 Python 3.12 |
| GPU | RTX 5080，驱动 610.62，CUDA UMD 13.3 | 先保留驱动，装好后运行第 5 节测试 |
| 现有 Python 包 | NumPy 2.2.6、ONNX Runtime 1.23.2、Pillow 12.3.0 | 新环境默认隔离，按需在新环境中安装 |
| 工程与引擎 | E:\Projects\metis 和 E:\Projects\stockfish | 沿用现有路径，比赛继续使用原解释器 |

安装前的桌面解释器未列出 torch、chess、pandas、scikit-learn、LightGBM、PyArrow、Matplotlib 或 TensorBoard。pip 的 wheel 缓存列表及已检查的下载目录中没有找到匹配的 torch 安装包或 Python 3.12 安装器。此检查未覆盖所有磁盘和 HTTP 缓存。

## 2. 下载哪些包

先创建 F:\Metis\downloads，手动保存 [Python 3.12.10 Windows x64 安装程序](https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe)（25.7 MB）。其余文件建议由第 4 节命令自动下载。无需再下载旧指南中的 cu128 包。

[Python 3.12.10 发布页](https://www.python.org/downloads/release/python-31210/)提供传统安装程序。根据 [Python 官方后续版本说明](https://www.python.org/downloads/release/python-31212/)，3.12.10 是该系列最后提供常规 Windows 安装程序的版本，缺少后续安全补丁。若要长期处理外部不可信数据，建议另选仍提供更新安装包的 Python 分支，并重新匹配 torch 的 Python 标签。

下面列出直接依赖。建议用第 4 节的 pip 命令获取兼容版本及其依赖，无需逐个手动下载。手动查看文件时可打开对应 PyPI 页面，选择 Download files。

| 批次 | 安装名 | 用途 | 官方地址 |
|---|---|---|---|
| 首批 | numpy | 数组与数值运算 | <https://pypi.org/project/numpy/> |
| 首批 | pandas | 汇总棋钟与搜索记录 | <https://pypi.org/project/pandas/> |
| 首批 | scikit-learn | 按开局分组切分、基线与评价指标 | <https://pypi.org/project/scikit-learn/> |
| 首批 | chess | 使用 python-chess 解析 PGN、SAN 和局面 | <https://pypi.org/project/chess/> |
| GPU 训练 | torch | 训练小型神经网络 | <https://download.pytorch.org/whl/cu132/torch/> |
| 按需 | lightgbm | 树模型对照实验 | <https://pypi.org/project/lightgbm/> |
| 按需 | pyarrow | 读写 Parquet 数据 | <https://pypi.org/project/pyarrow/> |
| 按需 | matplotlib | 绘制耗时和得分曲线 | <https://pypi.org/project/matplotlib/> |
| 按需 | tensorboard | 查看训练日志 | <https://pypi.org/project/tensorboard/> |
| 部署阶段 | onnxruntime | 验证 CPU 推理 | <https://pypi.org/project/onnxruntime/> |
| 运行现有界面时 | Pillow | 满足项目 requirements.txt 中的 Pillow>=10 | <https://pypi.org/project/pillow/> |

### RTX 5080 应选哪个文件

在 [官方 cu132 索引](https://download.pytorch.org/whl/cu132/torch/) 中查找以下文件。cp312 表示 Python 3.12，win_amd64 表示 Windows x64。

    torch-2.16.0+cu132-cp312-cp312-win_amd64.whl

本机 RTX 5080 计算能力为 12.0，驱动支持 CUDA 13.3，可运行 CUDA 13.2 构建。参见 [NVIDIA 兼容性说明](https://docs.nvidia.com/deploy/cuda-compatibility/minor-version-compatibility.html)。常规训练先用预编译包，无需单独安装 CUDA Toolkit、cuDNN、torchvision 或 torchaudio。实际运行以第 5 节验收为准。

## 3. F 盘目录规划

| 路径 | 内容 |
|---|---|
| F:\Metis\Python312 | 独立基础解释器 |
| F:\Metis\.venv | 研究用 Python 和第三方包 |
| F:\Metis\pip-cache | pip 下载缓存 |
| F:\Metis\temp | 当前 PowerShell 会话的临时文件 |
| F:\Metis\downloads | 手动保存的安装包，可留空 |
| F:\Metis\data | 训练样本和特征 |
| F:\Metis\models | 模型权重与 PyTorch 缓存 |
| F:\Metis\runs | 日志、实验结果和依赖版本记录 |

## 4. 安装步骤

以下命令供确认后手动执行。使用同一个新开的 PowerShell 窗口，避免改动正在运行比赛的终端。请先保存上面的 Python 安装程序。第二步起会联网下载软件包及其依赖。若由助手执行，下载前仍须另行明确确认。

### 第一步　设置路径并创建环境

~~~powershell
$root = 'F:\Metis'
$py = "$root\.venv\Scripts\python.exe"
foreach ($name in 'pip-cache','temp','downloads','data','models','runs') {
    New-Item -ItemType Directory -Force -Path "$root\$name" | Out-Null
}
$env:PIP_CACHE_DIR = "$root\pip-cache"
$env:TEMP = "$root\temp"
$env:TMP = $env:TEMP
$env:TORCH_HOME = "$root\models\torch"
$base = "$root\Python312\python.exe"
if (!(Test-Path -LiteralPath $base)) {
    $exe = "$root\downloads\python-3.12.10-amd64.exe"
    $sig = Get-AuthenticodeSignature $exe
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'Python Software Foundation') { throw 'Check installer signature' }
    $options = '/passive InstallAllUsers=0 TargetDir=F:\Metis\Python312 PrependPath=0 AppendPath=0 Include_launcher=0 AssociateFiles=0 Shortcuts=0 Include_test=0 Include_pip=1'
    $proc = Start-Process -FilePath $exe -ArgumentList $options -Wait -PassThru
    if ($proc.ExitCode -ne 0) { throw "Installer exit code $($proc.ExitCode)" }
}
if (!(Test-Path -LiteralPath $base)) { throw 'Python missing' }
if (!(Test-Path -LiteralPath $py)) {
    & $base -m venv "$root\.venv"
    if ($LASTEXITCODE) { throw 'venv failed' }
}
& $py -c "import sys,struct; print(sys.executable); assert sys.version_info[:2]==(3,12) and struct.calcsize('P')==8 and sys.base_prefix.lower()==r'F:\Metis\Python312'.lower()"
if ($LASTEXITCODE) { throw 'Check Python version and path' }
& $py -m pip cache dir
~~~

[Windows 安装参数说明](https://docs.python.org/3.12/using/windows.html)中列出了这些选项。此配置不修改 PATH，但 py 默认解释器可能随注册版本变化，比赛仍可显式调用 E:\Py\python310\python.exe。确认最后两行输出分别指向 F:\Metis\.venv\Scripts\python.exe 和 F:\Metis\pip-cache 后再继续。关闭窗口后变量失效，下次可重跑第一步。数据、权重和日志的保存位置还要在训练程序中指定。

### 第二步　安装首批数据分析包

~~~powershell
& $py -m pip install --index-url https://pypi.org/simple numpy pandas scikit-learn chess
& $py -c "import numpy, pandas, sklearn, chess; print('Imports OK')"
~~~

### 第三步　需要 GPU 训练时再安装

~~~powershell
& $py -m pip install --index-url https://download.pytorch.org/whl/cu132 "torch==2.16.0+cu132"
~~~

若已手动把上面的 wheel 保存到 downloads，改用下列命令即可。缺少的依赖仍会从 PyPI 下载。

~~~powershell
& $py -m pip install --index-url https://pypi.org/simple "$root\downloads\torch-2.16.0+cu132-cp312-cp312-win_amd64.whl"
~~~

可选包按需单独安装。例如首次需要 Parquet 时执行以下命令。

~~~powershell
& $py -m pip install --index-url https://pypi.org/simple pyarrow
~~~

## 5. 验收与版本记录

在比赛结束或设备空闲时运行。以下测试只执行一次小矩阵运算。

~~~powershell
& $py -m pip check
& $py -c "import torch; print(torch.__version__, torch.version.cuda); assert torch.cuda.is_available(), 'CUDA unavailable'; print(torch.cuda.get_device_name(0)); x=torch.ones((32,32),device='cuda'); print((x@x)[0,0].item())"
& $py -m pip freeze | Set-Content -Encoding ascii "$root\runs\requirements-installed.txt"
~~~

通过标准为 pip 未报告依赖冲突，输出包含 2.16.0+cu132、13.2 和 RTX 5080，最终数值为 32.0。若 CUDA 不可用，先检查解释器路径、torch 版本与 nvidia-smi 输出，再决定是否需要更换安装包或驱动。保留本指南中的 GPU 索引地址，方便日后按版本记录重建环境。
