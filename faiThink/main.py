"""Run the autonomous player, or inspect an existing character without issuing actions."""
import argparse
import asyncio
import json
import logging
import re
import sys
from contextlib import nullcontext
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from faiThink.config import settings
from faiThink.core.blackboard import World
from faiThink.core.runtime import Runtime
from faiThink.core.session import control_lease
from faiThink.core.store import Store, save_dir
from faiThink.io.faido import FaiDo
from faiThink.io.perception import Perception


def options(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, help="TOML 配置覆盖项")
    p.add_argument("--server", help="host:port")
    p.add_argument("--name")
    p.add_argument("--ctl", type=int)
    p.add_argument("--slot", help="同一服务器上的独立存档名")
    p.add_argument("--control", choices=("status", "pause", "resume", "stop"),
                   help="从本机读取进度，或向指定角色发出控制请求")
    p.add_argument("--goal", choices=("auto", "brain", "observe", "companion", "gear", "furnaces", "survive",
                                     "defend", "mall", "robots", "materials", "oil", "blue", "circuits",
                                     "advanced", "mobility", "late", "rail", "silo", "collector", "platform",
                                     "landing", "flight", "passenger", "parcel", "voyage", "homecoming", "survey", "outpost",
                                     "metallurgy","electromagnetics","agriculture","cryogenics","convoy",
                                     "cold-flight","district"), default="auto")
    p.add_argument("--destination",choices=("vulcanus","fulgora","gleba"),help="自动远征、试航、载人登陆或双船登陆的目的地")
    p.add_argument("--max-actions", type=int)
    p.add_argument("--minutes", type=float)
    p.add_argument("--until", metavar="M1.6", help="指定里程碑实测达标时退出")
    p.add_argument("--attach", action="store_true", help="仅连接现有的同名守护进程")
    p.add_argument("--keep-daemon", action="store_true", help="退出后保持新启动的角色在线")
    p.add_argument("--allow-remote", action="store_true", help="确认已获服主同意")
    p.add_argument("--llm", action="store_true", help="自动模式由模型指挥，决策失败时保存退出")
    task = p.add_mutually_exclusive_group()
    task.add_argument("--task-file", type=Path, help="含 task 原文和固定 checks 的 JSON 文件")
    task.add_argument("--task", help="由 DeepSeek 自行规划执行的一句话任务，自动选择 brain")
    p.add_argument("--chat", action="store_true", help="允许游戏内聊天")
    args = p.parse_args(argv)
    if args.task_file is not None:
        from faiBrain.agent import load_task
        try:
            data = load_task(args.task_file)
        except (OSError, ValueError) as exc:
            p.error(f"--task-file {exc}")
        args.task, args.checks = data["task"], data["checks"]
    if args.task is not None:
        if not args.task.strip():
            p.error("任务不能为空")
        if args.goal not in ("auto", "brain") or args.llm or args.until or args.control:
            p.error("--task 需要 brain 模式，不能搭配 --llm、--until 或 --control")
        args.goal = "brain"
    if args.goal=="convoy" and not args.destination:
        p.error("双船登陆请同时指定 --goal convoy 和 --destination")
    if args.destination and args.goal not in ("auto","convoy","flight","voyage"):
        p.error("该模式没有行星目的地")
    if args.until:
        from faiThink.plan.milestones import PLAYBOOK
        if args.goal not in ("auto", "brain") or args.until not in PLAYBOOK:
            p.error("--until 需要 --goal auto 或 brain 及有效的里程碑")
    if ((args.minutes is not None and not 0 < args.minutes < float("inf"))
            or (args.max_actions is not None and args.max_actions < 1)):
        p.error("动作数和运行分钟数必须大于 0")
    cfg = settings(args.config)
    s = cfg["server"]
    if args.server:
        host, _, port = args.server.rpartition(":")
        if not host or not port.isdecimal():
            p.error("--server host:port")
        s.update(host=host, port=int(port))
    if args.name:
        s["name"] = args.name
    if args.ctl is not None:
        s["ctl"] = args.ctl
    if not all(re.fullmatch(r"[\w-]+", v) for v in (s["name"], args.slot or "default")):
        p.error("角色和存档名仅支持字母、数字、下划线及短横线")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", s["host"]) or not all(0 < s[k] <= 65535 for k in ("port", "ctl")):
        p.error("服务器地址或端口无效")
    if s["host"] not in ("127.0.0.1", "localhost") and not (s["allow_remote"] or args.allow_remote):
        p.error("外部服务器需要服主同意并指定 --allow-remote")
    if args.llm or args.task is not None:
        cfg["llm"]["enabled"] = True
    if args.chat:
        cfg["social"]["chat"] = True
    return args, cfg


async def main(argv=None):
    args, cfg = options(argv)
    if args.control:
        from faiThink.control import request
        try:
            print(json.dumps(request(cfg["server"],args.slot,args.control), ensure_ascii=False,indent=2))
        except FileNotFoundError:
            raise SystemExit("找不到此服务器、角色及存档的本地记录")
        return
    with nullcontext() if args.goal == "observe" else control_lease(cfg["server"]["ctl"]):
        await play(args, cfg)


async def play(args, cfg):
    client = FaiDo(cfg["server"])
    status = await client.ensure_running(args.attach or args.goal == "observe")
    try:
        if args.goal == "observe":
            wm = World(cfg)
            await Perception(client, wm).start()
            print(json.dumps(wm.summary(), ensure_ascii=False, indent=2))
            return
        if args.goal in ("auto", "brain"):
            from faiThink.core.rewind import resume_directory
            folder = await resume_directory(cfg, client, status, args.slot)
        else:
            folder = save_dir(cfg["server"], status["server_tick"], args.slot)
        logging.info("存档 %s", folder)
        with Store(folder) as store:
            wm = World(cfg, store.load())
            perception = Perception(client, wm)
            await perception.start()
            await Runtime(perception, store, args).run()
    finally:
        if client.started and not args.keep_daemon:
            await client.status()
            await client.send("stop", "stop", {}, 5)


def run():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    run()
