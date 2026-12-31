"""Entry points shared by start.py, ./fai and python -m faiLauncher."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import BadZipFile

from . import game
from .services import SERVICES, check_ports, launch, selected


def port_number(value):
    port = int(value)
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError("端口应在 0 到 65535 之间")
    return port


def parse(argv):
    parser = argparse.ArgumentParser(description="fai 启动器，默认运行三个本地离线服务。")
    parser.add_argument("mode", nargs="?", default="demo",
                        choices=["demo", "view", "plan", "wiki", "doctor", "check", "play"],
                        help="单独开启视野、规划或 Wiki，检查开发环境、校验程序或运行练习局")
    parser.add_argument("--open", action="store_true", help="服务就绪后在浏览器打开")
    for service in SERVICES:
        parser.add_argument(f"--{service.flag}-port", type=port_number, default=service.port,
                            help=f"{service.title} 默认端口 {service.port}，0 自动分配")
    parser.add_argument("--game", type=Path, help="匹配的 Windows x64 程序、游戏目录或 ZIP")
    parser.add_argument("--minutes", type=float, default=10, help="实局时长上限，默认 10 分钟")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--task", help="实局目标")
    target.add_argument("--task-file", type=Path, help="实局任务 JSON")
    args = parser.parse_args(argv)
    if args.game and args.mode not in ("check", "play", "doctor"):
        parser.error("--game 需要 check、play 或 doctor 模式。")
    if args.mode != "play" and (args.task is not None or args.task_file is not None):
        parser.error("只有 play 模式会执行任务。")
    if args.mode == "play" and not (args.task or args.task_file):
        parser.error("play 需要 --task 或 --task-file。")
    return args


def doctor(args):
    """Only report presence. Do not print absolute paths, API keys or environment values."""
    from faiWiki.graph.snapshot import read_graph
    nodes, edges, names = read_graph()
    if names.get("铁板") not in nodes or not edges:
        raise ValueError("Wiki 快照不完整。")
    for relative in ("faiBuild/data/index.json", "faiDo/client/gamedata.json",
                     "faiThink/tests/fixtures/furnaces.json.gz", "faiView/index.html",
                     "faiBrain/evals/tasks/T1.json"):
        if not (game.ROOT / relative).is_file():
            raise SystemExit(f"缺少仓库文件 {relative}")
    check_ports(selected(args))
    print(f"离线检查通过 · Python {sys.version_info.major}.{sys.version_info.minor} · "
          f"Wiki {len(nodes)} 个实体 / {len(edges)} 条关系 · 端口可用")
    checks = {
        "Docker 命令": bool(shutil.which("docker")),
        "本地游戏文件或目录": (args.game or Path(os.getenv("HP_FACTORIO_EXE") or
                                             os.getenv("FACTORIO_EXE") or game.EXE)).expanduser().exists(),
        "模型密钥环境变量": bool(os.getenv("DEEPSEEK_API_KEY", "").strip()),
    }
    print("实局可选组件，仅检查是否存在")
    for label, exists in checks.items():
        print(f"  {label}  {'已找到' if exists else '未找到'}")


@contextmanager
def game_environment(args):
    # Only the game controller needs the key. Do not send it to pip or Docker.
    cwd = Path.cwd()
    before = {k: os.environ.get(k) for k in ("PYTHONUTF8", "DOCKER_DEFAULT_PLATFORM", "DEEPSEEK_API_KEY")}
    try:
        if args.task_file:
            args.task_file = args.task_file.expanduser().resolve()
        args.game = args.game or os.getenv("HP_FACTORIO_EXE") or os.getenv("FACTORIO_EXE")
        if args.game:
            args.game = Path(args.game).expanduser().resolve()
        os.environ.update(PYTHONUTF8="1", DOCKER_DEFAULT_PLATFORM="linux/amd64")
        key = os.environ.pop("DEEPSEEK_API_KEY", "")
        os.chdir(game.ROOT)
        yield key
    finally:
        os.chdir(cwd)
        for name, value in before.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def main(argv=None):
    if sys.version_info < (3, 11):
        raise SystemExit("需要 Python 3.11 或更新版本。")
    args = parse(argv)
    old_mask = os.umask(0o077)
    try:
        if args.mode == "doctor":
            return doctor(args)
        if args.mode not in ("play", "check"):
            return launch(args)
        with game_environment(args) as key, game.local_game(args.game) as exe:
            if args.mode == "play":
                game.play(args, exe, key)
    except KeyboardInterrupt:
        return 0
    except subprocess.CalledProcessError as exc:
        raise SystemExit(exc.stderr or f"{exc.cmd[0]} 退出，状态码 {exc.returncode}") from None
    except (OSError, RuntimeError, ValueError, BadZipFile) as exc:
        raise SystemExit(str(exc)) from None
    finally:
        os.umask(old_mask)
