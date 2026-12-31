"""Keep preview services separate from each other's imports, files and credentials."""
from contextlib import ExitStack
from dataclasses import dataclass
import os
import queue
import re
import signal
import socket
import subprocess
import sys
import threading
import webbrowser

from .game import ROOT


@dataclass(frozen=True)
class Service:
    title: str
    flag: str
    port: int
    command: tuple[str, ...]


SERVICES = (
    Service("角色视野（离线样本）", "view", 8765, ("faiView/view.py", "--demo", "--port")),
    Service("产线规划（只读）", "plan", 8768, ("faiBuild/web.py", "--preview")),
    Service("Wiki 知识图谱", "wiki", 8876, ("-m", "faiWiki", "serve", "--port")),
)


def selected(args):
    return [(s, getattr(args, s.flag + "_port")) for s in SERVICES
            if args.mode in ("demo", "doctor", s.flag)]


def check_ports(services):
    # Reserve all requested fixed ports together to catch duplicate settings too.
    with ExitStack() as stack:
        for service, port in services:
            if port == 0:
                continue
            sock = stack.enter_context(socket.socket())
            if os.name != "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
                sock.listen()
            except OSError:
                raise SystemExit(f"{service.title} 端口 {port} 不可用，尝试 --{service.flag}-port 0。") from None


def _stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def _observe(proc, service, events):
    # Drain stdout beyond the ready message so a full pipe cannot hang a service.
    announced = False
    for line in proc.stdout:
        match = re.search(r"http://127[.]0[.]0[.]1:([0-9]+)", line)
        if not announced and match:
            events.put((service, int(match.group(1))))
            announced = True
    proc.wait()
    events.put((service, None))


def launch(args):
    services = selected(args)
    check_ports(services)
    env = dict(os.environ, PYTHONUTF8="1")
    for key in ("DEEPSEEK_API_KEY", "HP_FACTORIO_EXE", "FACTORIO_EXE", "PYTHONPATH"):
        env.pop(key, None)
    events = queue.Queue()
    with ExitStack() as stack:
        # Terminating the launcher should not strand the three HTTP servers.
        if os.name != "nt":
            previous = signal.signal(signal.SIGTERM, signal.default_int_handler)
            stack.callback(signal.signal, signal.SIGTERM, previous)
        urls = []
        for service, port in services:
            cmd = [sys.executable, "-S", "-u", *service.command, str(port)]
            # Child processes follow the parent on Ctrl+C. The parent manages teardown.
            proc = stack.enter_context(subprocess.Popen(
                cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, text=True, encoding="utf-8",
                start_new_session=os.name == "posix"))
            stack.callback(_stop, proc)
            threading.Thread(target=_observe, args=(proc, service, events), daemon=True).start()
            try:
                current, actual = events.get(timeout=30)
            except queue.Empty:
                raise SystemExit(f"{service.title} 启动超时。") from None
            if actual is None or current != service or port not in (0, actual):
                raise SystemExit(f"{current.title} 启动异常，已关闭本次启动的服务。")
            url = f"http://127.0.0.1:{actual}/"
            urls.append(url)
            print(f"{service.title}  {url}", flush=True)
        print("仅供本机访问。按 Ctrl+C 退出。", flush=True)
        if args.open:
            for url in urls:
                webbrowser.open_new_tab(url)
        while True:
            try:
                current, _ = events.get(timeout=1)
            except queue.Empty:
                continue  # Ctrl+C interrupts timed waits on Windows.
            raise SystemExit(f"{current.title} 意外退出，已关闭本次启动的其他服务。")
