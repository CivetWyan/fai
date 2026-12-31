# faiBrain · 模型决策、工具与任务验收

faiBrain 把玩家目标交给 DeepSeek，根据当前可见事实组织工具调用，记录执行结果，再决定下一步。任务是否完成由程序根据游戏状态判定。API 不可用、预算耗尽或连续格式错误时，控制器会保留状态并停止继续决策。

## 写一个可以验收的任务

例如下面的 [T1](evals/tasks/T1.json) 要求持有 5 座石炉。使用游戏内部的物品 ID，任务文件的顶层只有 `task` 和 `checks`。

```json
{
  "task": "准备 5 座石炉",
  "checks": [
    {"kind": "has_item", "name": "stone-furnace", "count": 5}
  ]
}
```

在开发环境中从根目录运行 `./fai task faiBrain/evals/tasks/T1.json` 检查格式、条件字段和原型名称。它不会开游戏或联系模型。若需要实际执行，按照[实局说明](../README.md#在本地游戏里运行)准备环境后运行下面的命令。

```bash
python start.py play --game "/path/to/factorio.exe" --task-file faiBrain/evals/tasks/T1.json --minutes 10
```

想让模型自行制定计划时，使用 `--task "准备 5 座石炉"` 代替文件参数。持有物品与持续自动生产是不同的验收目标。对照 [T7](evals/tasks/T7.json) 与 [T6](evals/tasks/T6.json) 可以看到条件的区别。

## 读代码的顺序

| 文件 | 用途 |
| --- | --- |
| `agent.py` | 任务校验、决策循环、工具回读与完成判定 |
| `state.py`、`prompt.py` | 筛选当前事实、定义工具参数、组装模型输入 |
| `intent.py`、`lines.py` | 将工具请求交给可执行技能和产线操作 |
| `notebook.py` | 管理查询结果、观察到的变化和经过筛选的笔记 |
| `flow.py` | 采样生产变化，检查持续生产和手工干预 |
| `model.py`、`model.toml` | 响应校验、重试、预算与安全停车 |

模型名和超时来自 [faiThink 配置](../faiThink/config.toml)。`model.toml` 中 `daily_yuan` 默认 10，按本地记录估算滚动 24 小时的预算。费率是可维护的配置，实际账单以服务商为准。API 密钥由本地环境提供。

## 添加测试

优先使用 `python -m unittest faiBrain.tests.test_task_cli` 验证参数，完整模块用 `python -m unittest discover -s faiBrain/tests -t .`。新增条件时同时覆盖合法输入、缺字段、观测过期与反例。若需要核查已停止的会话，运行 `python -m faiBrain.evals.summary /path/to/world.sqlite`，仅在本机查看输出。不要用模型回复替代验收证据。
