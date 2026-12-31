"""Public launcher. The default mode uses only the Python standard library."""
import argparse
from contextlib import contextmanager, ExitStack
import hashlib
import math
import os
from pathlib import Path
import shutil
import socket
import subprocess as sp
import sys
import tempfile
from zipfile import ZipFile, BadZipFile

ROOT = Path(__file__).resolve().parent
RE = ROOT / "faiDo/re"
EXE = RE / "factorio-2.1.26-win64.exe"
PROFILE = "sandbox"
CTL = 47965


def demo(args):
    # Separate processes keep the planner's working directory and imports local.
    with ExitStack() as stack:
        for script, options, title in [
            ("faiView/view.py", ["--demo", "--port", str(args.view_port)], "离线视野"),
            ("faiBuild/web.py", ["--preview", str(args.plan_port)], "只读规划"),
        ]:
            proc = sp.Popen([sys.executable, "-u", script, *options], stdout=sp.PIPE,
                            text=True, encoding="utf8")
            stack.enter_context(proc)
            stack.callback(proc.terminate)
            line = proc.stdout.readline()
            if not line:
                raise SystemExit(f"{title}启动失败，请检查端口是否被占用")
            print(line.strip(), flush=True)
        print("离线演示已启动，按 Ctrl+C 关闭两个服务。", flush=True)
        proc.wait()


@contextmanager
def local_game(path):
    """Keep proprietary files outside the checkout, including when using an archive."""
    if not path:
        path = os.getenv("HP_FACTORIO_EXE") or os.getenv("FACTORIO_EXE") or EXE
    path = Path(path).expanduser().resolve()
    if path.is_dir():
        path = path / "bin/x64/factorio.exe"
    if not path.is_file():
        raise SystemExit("请使用 --game 指定自己持有的 Factorio 2.1.26 Windows x64 程序、安装目录或官方 ZIP。")
    with ExitStack() as stack:
        if path.suffix.lower() == ".zip":
            archive = stack.enter_context(ZipFile(path))
            matches = [i for i in archive.infolist()
                       if ("/"+i.filename.lower()).endswith("/bin/x64/factorio.exe")]
            if len(matches) != 1 or matches[0].file_size > 512*1024*1024:
                raise SystemExit("ZIP 中需要唯一的 bin/x64/factorio.exe")
            path = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "factorio.exe"
            with archive.open(matches[0]) as src, path.open("xb") as dst:
                shutil.copyfileobj(src, dst)
        with path.open("rb") as src:
            actual = hashlib.file_digest(src, "sha256").hexdigest()
        if actual != Path(str(EXE)+".sha256").read_text().split()[0]:
            raise SystemExit("游戏文件校验失败。需要与本项目匹配的 Windows x64 2.1.26 版本。")
        print("游戏文件版本校验通过。", flush=True)
        yield path


def verify_mount(image):
    # A remote Docker engine can silently create a different empty directory for -v.
    probe = ROOT / "faiDo/mirror/replaypipe.c"
    proc = sp.run(["docker", "run", "--rm", "--network=none",
                   "--mount", f"type=bind,source={probe},target=/probe,readonly",
                   "--entrypoint", "/bin/cat", image, "/probe"], capture_output=True)
    if proc.returncode or proc.stdout != probe.read_bytes():
        raise SystemExit("Docker 读不到当前仓库。请在本地引擎中共享整个项目目录后再启动。")


def prepare():
    if not shutil.which("docker"):
        raise SystemExit("请先安装 Docker 并启动本地引擎。")
    sp.run(["docker", "info"], stdout=sp.DEVNULL, check=True)
    env = ROOT / ".venv"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        sp.run([sys.executable, "-m", "venv", str(env)], check=True)
    sp.run([str(python), "-m", "pip", "install", "-r", "requirements.txt"], check=True)
    from faiThink.tests.ingame.server import IMAGE
    if sp.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode:
        sp.run(["docker", "pull", IMAGE], check=True)
    verify_mount(IMAGE)
    mirror = ROOT/"faiDo/mirror"
    lib = mirror/"replaypipe.so"
    if not lib.is_file() or lib.stat().st_mtime < (mirror/"replaypipe.c").stat().st_mtime:
        sp.run(["docker", "run", "--rm", "-v", f"{mirror}:/src", "-w", "/src",
                "gcc:12", "gcc", "-shared", "-fPIC", "-O2", "-o", "replaypipe.so",
                "replaypipe.c", "-ldl"], check=True)
    return python


def play(args, exe, key):
    if not key.strip():
        raise SystemExit("实局需要 DEEPSEEK_API_KEY。离线体验请运行 python start.py。")
    from faiThink.tests.ingame.server import PROFILES, server
    if args.task_file:
        from faiBrain.agent import load_task
        load_task(args.task_file)
    elif not args.task or not args.task.strip():
        raise SystemExit("请用 --task 或 --task-file 指定目标。")
    if not math.isfinite(args.minutes) or args.minutes <= 0:
        raise SystemExit("分钟数必须为正数。")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", CTL))
    python = prepare()
    task = ["--task-file", str(args.task_file)] if args.task_file else ["--task", args.task]
    env = dict(os.environ, HP_FACTORIO_EXE=str(exe), DEEPSEEK_API_KEY=key,
               PYTHONPATH=str(ROOT/"faiThink/Mac"))
    server(PROFILE)
    try:
        sp.run([str(python), "-m", "faiThink", "--server", f"127.0.0.1:{PROFILES[PROFILE][0]}",
                "--name", "FaiPlayer", "--ctl", str(CTL), "--slot", PROFILE,
                "--minutes", str(args.minutes), *task], env=env, check=True)
    finally:
        server(PROFILE, stop=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", default="demo", choices=["demo", "check", "play"])
    parser.add_argument("--game", help="本地 Windows 版程序、游戏目录或 ZIP")
    parser.add_argument("--view-port", type=int, default=8765)
    parser.add_argument("--plan-port", type=int, default=8768)
    parser.add_argument("--minutes", type=float, default=10)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--task")
    target.add_argument("--task-file", type=Path)
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        raise SystemExit("需要 Python 3.11 或更新版本。")
    os.umask(0o077)
    os.environ.update(PYTHONUTF8="1", DOCKER_DEFAULT_PLATFORM="linux/amd64")
    key = os.environ.pop("DEEPSEEK_API_KEY", "")
    if args.task_file:
        args.task_file = args.task_file.resolve()
    if args.game:
        args.game = Path(args.game).expanduser().resolve()
    os.chdir(ROOT)
    if args.mode == "demo":
        return demo(args)
    with local_game(args.game) as exe:
        if args.mode == "play":
            play(args, exe, key)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except sp.CalledProcessError as e:
        raise SystemExit(e.stderr or f"{e.cmd[0]} 退出，状态码 {e.returncode}")
    except (OSError, RuntimeError, ValueError, BadZipFile) as e:
        raise SystemExit(str(e))
