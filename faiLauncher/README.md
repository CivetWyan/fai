# faiLauncher · 本地启动器

faiLauncher 统一管理离线视野、只读规划、Wiki 查询和独立练习局。默认启动离线服务。只有显式运行 `play` 才会准备游戏环境并调用模型。

## 开箱使用

安装 Python 3.11 或更高版本。进入仓库根目录后运行以下任意一条命令。

| 目标 | 命令 |
| --- | --- |
| 同时启动三个页面 | `python3 start.py` |
| 启动并在默认浏览器中打开 | `python3 -m faiLauncher demo --open` |
| 检查文件、端口和可选依赖 | `python3 -m faiLauncher doctor` |
| 只看固定的冶炼样本 | `python3 -m faiLauncher view` |
| 只做产线规划 | `python3 -m faiLauncher plan` |
| 只查 Wiki | `python3 -m faiLauncher wiki` |
| 查看所有参数 | `python3 -m faiLauncher --help` |

macOS 可双击 [Start-fai.command](Start-fai.command)，Windows 可双击 [Start-fai.cmd](Start-fai.cmd)。两个快捷入口都会打开离线页面并保留终端。若系统不允许双击，请使用上表中的命令。Windows 可以用 `py -3` 代替 `python3`。

默认地址是 [视野](http://127.0.0.1:8765/)、[规划](http://127.0.0.1:8768/) 和 [Wiki](http://127.0.0.1:8876/)。按 Ctrl+C 会关闭本次启动的服务。端口被占用时不会接管已有进程，可指定其他端口或让系统自动选择。

```bash
python3 start.py --view-port 0 --plan-port 0 --wiki-port 0
```

以终端打印的地址为准。离线服务只监听回环地址，运行时无需联网、安装 Python 包、配置密钥或启动 Docker。Wiki 中的外部来源链接由使用者选择是否访问。

## 从离线转到实局

1. 按[仓库实局说明](../README.md#在本地游戏里运行)准备匹配的 Windows x64 游戏版本、具备 Linux amd64 支持的本地 Docker 和自己的模型账户。
2. 运行 `doctor` 查看环境，再使用下面的 `check` 命令核对游戏文件。支持程序路径、安装目录或官方 ZIP。检查只读取文件，使用 ZIP 时仅在临时目录提取待校验的程序。
3. 确认愿意产生模型费用和本地存档后，在运行环境中设置 `DEEPSEEK_API_KEY`，再执行 `play`。

```bash
python3 start.py check --game "/path/to/factorio.exe"
python3 start.py play --game "/path/to/factorio.exe" --task-file faiBrain/evals/tasks/T1.json --minutes 10
```

`--game` 也可以通过 `HP_FACTORIO_EXE` 设置。启动器会准备仓库内的虚拟环境、校验 Docker 目录挂载、按需构建辅助库，然后交给 [faiThink](../faiThink/README.md) 运行单个任务。正常退出后练习服务器停止，地图和记忆保留在本机。查看本局实时视野请参阅 [faiView](../faiView/README.md)。

## 出错时

- **端口不可用**。给冲突的服务设置 `--wiki-port 0`、`--view-port 0` 或 `--plan-port 0`。已有服务不会被关闭。
- **检查通过但仍不能进游戏**。`doctor` 只检查离线文件与端口，并报告可选依赖是否存在。它不启动 Docker、不验证模型账号，也不测试网络连接。
- **Docker 无法读取仓库**。确认使用本地引擎，已将完整项目目录分享给 Docker，并检查 `docker info`。不要公开包含主机名、路径或网络信息的原始输出。
- **游戏文件校验失败**。检查版本与构建是否匹配 [SHA-256 摘要](../faiDo/re/factorio-2.1.26-win64.exe.sha256)。不要绕过校验或提交游戏程序。

## 继续开发

`cli.py` 负责参数和环境检查，`services.py` 管理端口、子进程与退出清理，`game.py` 负责游戏文件校验和练习服生命周期。`start.py` 与 `python -m faiLauncher` 使用同一实现。Bash 用户也可通过 `./fai launcher` 调用它。

从仓库根目录运行 `python3 -m unittest discover -s faiLauncher/tests`。新增本地服务时，检查端口冲突、启动异常、退出清理与密钥隔离。测试应使用临时端口和夹具，不应连接真实模型或正式存档。
