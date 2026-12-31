"""Local daemon client. One control port per process, including the watchdog."""
import asyncio
import importlib
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

from faiThink.config import CLIENT


@dataclass
class Receipt:
    ok: bool
    data: dict
    error: str | None
    exec_tick: int | None
    secs: float


class FaiDo:
    def __init__(self, server, client_dir=CLIENT):
        self.server, self.path = server, client_dir
        self.started = False
        self.ctl = int(server["ctl"])
        os.environ["HP_CTL"] = str(self.ctl)
        os.environ.setdefault("HP_COMPACT", "1")
        sys.path.insert(0, str(client_dir))
        self.hp = importlib.import_module("hp")
        if self.hp.CTL != self.ctl:
            raise ValueError("每个进程只能控制一个 faiDo 角色")
        self.watchdog = self.hp.Watchdog(**{k: server[k] for k in ("host", "port", "name")})

    async def call(self, cmd, timeout=10, **args):
        return await asyncio.to_thread(self.hp.call, cmd, timeout=timeout, **args)

    async def status(self):
        status = await self.call("status")
        cfg = self.server
        if not status.get("name") or not status.get("server") or status.get("error"):
            # No identity means no writes. Reconnect using the watchdog and re-check it.
            raise ConnectionError(f"控制端口 {self.ctl} 暂未返回完整身份")
        if (status.get("name"), status.get("server")) != (
                cfg["name"], f"{cfg['host']}:{cfg['port']}"):
            raise RuntimeError(f"控制端口 {self.ctl} 属于其他角色或服务器，拒绝接管")
        return status

    async def ensure_running(self, attach_only=False):
        if not await asyncio.to_thread(self.hp.alive):
            if attach_only:
                raise ConnectionError(f"未找到守护进程 {self.ctl}")
            cfg = self.server
            proc = await asyncio.to_thread(
                subprocess.run, [sys.executable, "-X", "utf8", str(self.path / "hp.py"),
                                 "start", cfg["host"], str(cfg["port"]), cfg["name"]],
                cwd=self.path, capture_output=True, timeout=260, check=True)
            if not await asyncio.to_thread(self.hp.alive):
                raise ConnectionError(proc.stdout.decode("utf-8", "replace")[-500:])
            self.started = True
        return await self.status()

    async def state(self, *kinds):
        result = await self.call("state", kinds=list(kinds))
        if result.get("error"):
            raise ConnectionError("感知暂时不可用")
        return result

    async def recall(self, x, y, r, surface=None):
        return await self.call("recall", x=x, y=y, r=r, surface=surface)

    async def map(self, x, y, r, surface=None):
        return await self.call("map", x=x, y=y, r=r, surface=surface)

    async def send(self, channel, name, args, timeout_s):
        started = time.monotonic()
        try:
            if channel in ("do", "act"):
                r = await self.call(channel, name=name, args=args, timeout=timeout_s)
            elif channel in ("chat", "stop_walk", "resync", "stop"):
                r = await self.call(channel, **args, timeout=timeout_s)
            else:
                raise ValueError(channel)
        except TimeoutError:
            r = {"error": "timeout awaiting daemon"}
        except (OSError, ValueError) as exc:
            r = {"error": f"disconnected: {exc}"}
        ok = r.get("ok", r.get("queued", False)) and not r.get("error")
        return Receipt(bool(ok), r, r.get("error"), r.get("exec_tick"),
                       round(time.monotonic() - started, 3))

    async def do(self, name, args, timeout_s=110):
        return await self.send("do", name, args, timeout_s)

    async def act(self, name, args, timeout_s=20):
        return await self.send("act", name, args, timeout_s)

    async def cancel(self):
        # cancel is a skill. There is no top-level "cancel" command in dispatch.
        try:
            return await self.do("cancel", {}, 5)
        finally:
            await self.send("stop_walk", "stop_walk", {}, 5)

    async def subscribe(self, kinds=None, since=None):
        """Bridge hp.subscribe without holding up shutdown on its blocking socket."""
        loop = asyncio.get_running_loop()
        mailbox = asyncio.Queue()
        stopped = threading.Event()

        def listen():
            try:
                for event in self.hp.subscribe(kinds, since):
                    if stopped.is_set():
                        return
                    loop.call_soon_threadsafe(mailbox.put_nowait, event)
            except (OSError, ValueError):
                pass
            finally:
                if not stopped.is_set() and not loop.is_closed():
                    loop.call_soon_threadsafe(mailbox.put_nowait, None)

        threading.Thread(target=listen, daemon=True, name="faiDo-events").start()
        try:
            while (event := await mailbox.get()) is not None:
                if event.get("kind") != "keepalive":
                    yield event
        finally:
            stopped.set()
