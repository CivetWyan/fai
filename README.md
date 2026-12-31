# fai · 让 AI 玩异星工厂

fai 是一个面向《异星工厂》Space Age 的实验性 AI 玩家项目。DeepSeek 根据角色看到的情况制定计划，调用工具走路、制作和建造，再根据游戏回读判断是否完成。你可以单独研究某一层，也可以在自己的本地测试服上让五个模块一起工作。

当前适配 **Factorio 2.1.26 + Space Age**。自主建线和长时间游玩仍在开发中，尚未验证能从任意新档通关。

## 第一次运行

装好 Python 3.11 或更新版本，打开终端运行下面三行。在 Windows 上可以把最后一行换成 `py -3 start.py`。

```bash
git clone https://github.com/CivetWyan/fai.git
cd fai
python3 start.py
```

这个命令不安装依赖、不连接游戏、不请求模型。看到两条本地地址后，分别在浏览器中打开。

| 地址 | 能做什么 |
| --- | --- |
| [离线视野](http://127.0.0.1:8765/) | 查看冶炼样本中的角色、设备和地面。画面固定，不含历史大地图。 |
| [产线规划](http://127.0.0.1:8768/) | 选择产品和目标产量，查看原料、机器数量和方案。预览服务不能向游戏下指令。 |
| [工程示例](http://127.0.0.1:8768/projects) | 从示例请求了解布局、供料、运输等规划接口。 |

按 Ctrl+C 关闭服务。端口被占用时运行 `python3 start.py --view-port 8865 --plan-port 8868`，以终端显示的地址为准。只想计算每分钟 60 个齿轮的产线，运行 `python3 faiBuild/fb.py plan iron-gear-wheel 60`。

## 五个模块怎么协作

| 模块 | 职责 | 建议从这里开始 |
| --- | --- | --- |
| [faiDo](faiDo/README.md) | 连接游戏、读取角色视野、执行单个动作并回报结果 | `client/hp.py` 和[动作表](faiDo/ACTIONS.md) |
| [faiView](faiView/README.md) | 将同一份视野和已知地图画到浏览器 | `view.py` 和 `index.html` |
| [faiBuild](faiBuild/README.md) | 计算配比、空间布局、运输和工程可行性 | `fb.py` 和 `projects.py` |
| [faiThink](faiThink/README.md) | 管理运行循环、感知状态、动作执行、安全反射和持久化 | `main.py` 和 `core/runtime.py` |
| [faiBrain](faiBrain/README.md) | 将目标交给模型，组织工具调用、记忆和任务验收 | `agent.py` 和 `prompt.py` |

以“准备 5 座石炉”为例，faiBrain 读取任务和验收条件，faiThink 将当前背包等事实提供给它。模型可以查询配方或调用制作工具，faiDo 负责执行。最终按背包回读验收。需要建线时可调用 faiBuild，开发者可用 faiView 核对角色当时看见了什么。

## 在本地游戏里运行

实局和上面的离线演示相互独立。实局需要自己的游戏许可、匹配的 **Windows x64 2.1.26** 程序、支持 Linux amd64 容器且已共享整个仓库目录的本地 Docker 和 DeepSeek API 密钥。即使在 macOS 或 Linux 上，动作解析器也读取这个特定版本的 Windows 程序。[官方许可](https://www.factorio.com/terms-of-service)限制游戏再分发，仓库没有附带游戏、DLC 或玩家存档。请从[官方渠道](https://www.factorio.com/download)取得自己的版本。

1. 启动 Docker。用下方第一条命令检查本地文件。路径可以是 `factorio.exe`、包含 `bin/x64/factorio.exe` 的目录或官方 ZIP。只有 SHA-256 匹配才会继续。
2. 在本地环境或密码管理器中设置 `DEEPSEEK_API_KEY`。使用 Bash 时可运行 `read -rs -p 'DeepSeek key ' DEEPSEEK_API_KEY && export DEEPSEEK_API_KEY`，按提示输入。不要将密钥写进仓库、命令参数或截图。
3. 第二条命令会下载 Python 依赖和所需容器镜像、编译镜像辅助库、创建或续用独立练习档并调用模型。**实局会消耗 API 额度并更新本地存档**。首次准备镜像的时间不计入任务时长。

```bash
python3 start.py check --game "/path/to/factorio.exe"
python3 start.py play --game "/path/to/factorio.exe" --task-file faiBrain/evals/tasks/T1.json --minutes 10
```

也可将 `--task-file ...` 换为 `--task "准备 5 座石炉"`。设置好 `HP_FACTORIO_EXE` 可省略 `--game`。练习服使用本机 UDP 34265，角色控制端口 47965，不开放 RCON。正常退出会停止练习服并保留数据。实局期间另开终端运行 `HP_CTL=47965 python3 faiView/view.py` 查看当前视野，先关闭占用同一端口的演示。

## 继续开发

使用 macOS 或 Linux 的 Bash，在仓库根目录运行以下命令。Windows 用户可以先体验标准库演示。完整回归中的本地控制器和检查点使用 POSIX 文件锁。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
./fai help
./fai task faiBrain/evals/tasks/T1.json
./fai tests
```

[贡献与排错](CONTRIBUTING.md)说明了如何缩小测试范围、查看运行结果以及避免在提交中带入隐私数据。游戏内测试、直播功能和重新生成资料库各有额外依赖，均非离线演示的前置条件。

## 数据和授权

公开版保留了运行所需的结构化原型表、规划参考、动作接口和精选离线样本。个人蓝图库、原始蓝图集合、运行目录、密钥、数据库和游戏程序不随仓库分发。部分规划参考来自 Factorio Wiki，原署名、来源与许可见 [NOTICE.md](NOTICE.md)。本项目与 Wube Software 无隶属关系。
