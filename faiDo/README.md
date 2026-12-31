# faiDo · 感知与动作

faiDo 是游戏和控制器之间的接口。它以普通玩家身份连接服务器，维护本地回放镜像，从玩家能看到的区域读取状态，并把上层请求转换为游戏操作。它不选择生产目标。

## 不启动游戏也能用

从仓库根目录运行以下命令。第一条显示命令行接口，第二条列出技能名、参数和说明。

```bash
python3 faiDo/client/hp.py --help
python3 faiDo/client/hp.py skills
```

要了解具体参数，先看[动作与感知手册](ACTIONS.md)。底层动作分为[基本操作](docs/ACTIONS_core.md)和[扩展操作](docs/ACTIONS_adv.md)。其中涉及的历史调试记录不随仓库分发。

## 连接自己的练习服

建议用[根目录的实局启动器](../README.md#在本地游戏里运行)，它会检查客户端版本、安装依赖、编译辅助库，并启动本地服和守护进程。该模式下，在另一个终端查看状态即可。

```bash
export HP_CTL=47965
python3 faiDo/client/hp.py status
python3 faiDo/client/hp.py look
python3 faiDo/client/hp.py state inv
```

`status` 中的 `server_tick` 和 `mirror_tick` 分别表示服务器和本地镜像的帧号。先确认镜像在推进，再解释 `look`。如果视野没有更新，检查 `faiDo/run/FaiPlayer/hpd_47965.log` 和 `faiDo/mirror_live/`。这些文件可能包含本地路径和会话信息。

如已按根目录说明准备好虚拟环境，且另有自己的匹配测试服，以下是独立使用的 Bash 示例。设定 `HP_FACTORIO_EXE` 指向校验过的程序，并确认测试服的版本和模组一致。不要在上层控制器运行时向同一角色发送动作。

```bash
export DOCKER_DEFAULT_PLATFORM=linux/amd64
bash faiDo/mirror/build.sh
export HP_CTL=47800
python faiDo/client/hp.py start 127.0.0.1 34197 Tester
python faiDo/client/hp.py status
python faiDo/client/hp.py stop
```

## 修改接口

| 位置 | 修改时要核对的内容 |
| --- | --- |
| `client/hp.py`、`client/hpd.py` | 命令与返回值、连接状态、并发控制和错误传播 |
| `client/fnet.py`、`client/mirror.py`、`mirror/replaypipe.c` | 网络事件到本地回放的顺序，失步与重连记录 |
| `client/perception.lua`、`client/gamedata.json` | 字段来源、可见范围、时间和缺失值 |
| `client/actions_core.py`、`actions_adv.py`、`skills*.py` | 操作参数、动作前后状态及失败原因 |
| `re/emu.py`、`re/publics.txt` | 特定版本的动作解析器与所需符号子集，游戏程序需本地提供 |

新增字段时检查 [faiView](../faiView/README.md) 和 [faiThink](../faiThink/README.md) 是否能区别未知、空集合与实际零值。涉及 RCON 的测试脚本只可在隔离测试服摆场和核对结果，默认练习服未开放管理端口。
