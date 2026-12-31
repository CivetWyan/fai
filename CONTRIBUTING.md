# 开发与排错

以下命令从仓库根目录运行。faiWiki 和 faiLauncher 的测试只依赖 Python 3.11+ 标准库，完整回归请先按[根目录说明](README.md)安装开发依赖。

## 选一条最短的验证路径

| 要改的部分 | 本地验证 |
| --- | --- |
| 启动器、端口与退出清理 | `python -m unittest discover -s faiLauncher/tests` |
| Wiki 查询、提取和快照 | `python -m unittest discover -s faiWiki/tests` |
| Wiki 与产线规划器的原型映射 | `python faiBuild/build_reference.py --kb faiWiki --check-wiki` |
| 动作参数与帮助 | `./fai do skills`，对照 [faiDo 动作表](faiDo/ACTIONS.md) |
| 视野显示 | `python start.py`，对比浏览器中的实体和 `/data` 返回值 |
| 规划与布局 | `(cd faiBuild && python -m unittest discover -s tests)` |
| 状态、执行器与技能 | `python -m unittest discover -s faiThink/tests/offline -t .` |
| 模型协议、任务、验收 | `python -m unittest discover -s faiBrain/tests -t .` |

准备提交时运行 `./fai tests`。脚本在 macOS 上加载 `faiThink/Mac/sitecustomize.py`，以复现蓝图样本的压缩格式。如果单跑测试出现压缩字节差异，可在该测试命令前加 `PYTHONPATH="$PWD/faiThink/Mac"`。不需要启动 Docker 或设置模型密钥。只跑明确指定的离线目录，`tests/ingame`、`selftest.sh` 和 `acttest.py` 涉及真实游戏操作。

## 代码约定

- 新的目标、记忆、工具协议和模型循环放在 faiBrain。保持 `faiThink/plan/` 冻结，只修崩溃。避免依赖特定坐标、某个档或某次事故的策略。
- 新工具至少测试成功、失败和看不清三种情况。结果由真实观测判定。把角色死亡、数据缺失、超时和动作失败分开报告。
- 模型只接收经过筛选的结构化状态与记忆。禁止将原始日志、聊天、开发记录或管理端数据拼进提示词。模型不可用时保留状态并安全停止。
- 实局只能使用自己管理或明确获准的服务器。使用独立测试档。测试开始后固定代码，先看守护进程日志的失步和重连次数，两者均为零才采纳。不同存档的进度分开记录。

## 常见问题

| 现象 | 先核对什么 |
| --- | --- |
| 无法导入 tomllib 或找不到 venv | 使用 Python 3.11+，确认系统已安装 Python 的 venv 组件。 |
| 视野空白或始终不动 | 演示是固定样本。实局需传入与控制器相同的 HP_CTL，检查 `hp.py status` 的连接与镜像 tick。 |
| 游戏校验失败 | 对照 [SHA-256 文件](faiDo/re/factorio-2.1.26-win64.exe.sha256)。平台、版本或构建不同都可能导致摘要不同。 |
| Docker 不可用或镜像启动失败 | 用 `docker info` 检查本地引擎，再确认支持 linux/amd64、项目目录可以挂载、能取得 `gcc:12` 和 `factoriotools/factorio:2.1.26`。 |
| 练习服已在运行 | 用 `docker inspect fai-think-sandbox` 在本机核对挂载目录。确认没有控制器仍在工作后，才可运行 `python -m faiThink.tests.ingame.server sandbox --stop`。不要公开 inspect 的原始输出。 |
| 任务提前结束 | 先看模型配置、额度和最近一次动作回读，再检查 `faiThink/run` 下该档的记录。不要通过重复启动覆盖证据。 |

## 提交前的隐私检查

本机配置可另存为 `dev.local.toml`，用 `./fai think --config dev.local.toml ...` 加载。仅提交最少的示例和可复现步骤。先看 `git status --short` 和 `git diff --cached`，再使用 Gitleaks 等工具扫描暂存内容和新增历史。压缩样本要解包核对，提交署名可选 GitHub 的隐私邮箱。

Wiki 下载、媒体和原始数据放在受忽略的 `faiWiki/data/` 中。新快照先输出到 `faiWiki/local/`，检查来源、隐私和压缩包元数据后再更新公开快照。

不要提交 API 密钥、用户目录、设备名、网络地址、Cookie、真实聊天、截图、存档或本地数据库。测试服务默认仅监听回环地址。若凭据已提交，先撤销并更换，再处理历史。
