"""Order coherent frames and ignore out-of-order responses to concurrent polls."""
import asyncio

FULL = ("self", "inv", "view", "world", "research", "research_full", "radar", "charted")
ACTIVE = FULL[:6]


class Perception:
    def __init__(self, client, wm):
        self.client, self.wm = client, wm
        self.lock = asyncio.Lock()
        self.reset = False

    async def refresh(self, *kinds):
        async with self.lock:
            status, frame = await asyncio.gather(
                self.client.status(), self.client.state(*(kinds or ACTIVE)))
            if status.get("net_state") != 7 or not status.get("mirror_tick"):
                raise ConnectionError("等待游戏连接与镜像")
            if status["server_tick"] < self.wm.mem.get("tick", 0):
                self.reset = True
                raise RuntimeError("检测到游戏时钟回退，需切换存档目录")
            self.wm.observe(status, frame)
            return self.wm

    async def start(self, timeout=100):
        async with asyncio.timeout(timeout):
            while True:
                try:
                    w = await self.refresh(*FULL)
                    if w.fresh(*ACTIVE[:5]) and w.view and "researched" in w.research:
                        return
                except (ConnectionError, OSError):
                    pass
                await asyncio.sleep(0.5)
