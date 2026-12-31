# faiThink · 运行控制与执行

faiThink 维持一次游戏会话。它把 faiDo 读到的背包、视野和研究进度合并成世界状态，调度工具，保存动作回执和检查点。任务模式的目标与计划来自 [faiBrain](../faiBrain/README.md)。历史规划代码保留用于兼容和回归。

## 查看接口与状态

在仓库根目录激活开发环境，先运行 `python -m faiThink --help`。初次实局使用[练习服启动器](../README.md#在本地游戏里运行)。运行期间，另开终端查看对应角色的进度。

```bash
python -m faiThink --server 127.0.0.1:34265 --name FaiPlayer --ctl 47965 --slot sandbox --control status
```

将最后的 `status` 改为 `pause`、`resume` 或 `stop` 可请求暂停、恢复或停止。端口、名称和档位要与正在运行的实例一致。每个角色只由一个控制器下达行动。

已有独立的 faiDo 守护进程时，可用以下示例做一次只读观察。按实际角色调整参数。

```bash
python -m faiThink --goal observe --attach --server 127.0.0.1:34197 --name Tester --ctl 47800
```

## 调试一条动作

| 顺序 | 文件 | 检查内容 |
| --- | --- | --- |
| 1 | `io/faido.py`、`io/perception.py` | 角色身份、帧号、连接和视野更新 |
| 2 | `core/blackboard.py`、`core/registry.py` | 当前可见实体与历史记录的区别 |
| 3 | `core/runtime.py`、`exec/executor.py` | 动作是被执行、被打断，还是仍在等待回读 |
| 4 | `skills/`、`reflex/`、`io/faibuild.py` | 技能参数、安全反射和规划结果 |
| 5 | `core/store.py`、`core/rewind.py` | 存档身份、持久化与恢复点 |

基础设置见 [config.toml](config.toml)。可用 `--config dev.local.toml` 覆盖已有键，默认模型和聊天均关闭。`--task` 或 `--task-file` 会启用模型并选择 brain 模式。不要同时传 `--llm`。

本地记忆位于 `faiThink/run/`，按服务器、角色和档位分开。练习地图位于 `run/tests/sandbox/`。地图与记忆需要配套保存。不要把这些目录加入版本控制。

## 开发入口

在根目录运行 `python -m unittest faiThink.tests.offline.test_game_connection` 验证连接状态处理。离线样本在 `tests/fixtures/`，游戏内脚本在 `tests/ingame/`。扩展感知或技能时保留成功与失败的原始语义，不改动冻结的 `plan/` 策略。可选的 `studio/` 是本地展示工具，另有依赖和平台要求，不参与默认演示。
