"""The frozen planner uses module-level layout state. Serialize its read-only calls."""
import asyncio
import importlib
import sys
import threading

from faiThink.config import BUILD

_LOCK = threading.Lock()


class FaiBuild:
    def __init__(self, folder=BUILD):
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))

    @staticmethod
    def _call(module, name, /, *args, **kwargs):
        with _LOCK:
            return getattr(importlib.import_module(module), name)(*args, **kwargs)

    async def plan(self, request):
        try:
            return await asyncio.to_thread(self._call, "projects", "call", request)
        except Exception as exc:
            return dict(status="blocked", error=f"{type(exc).__name__}: {exc}")

    async def next(self, goal, state=None, checkpoint=None, observe_only=True):
        try:
            result = await asyncio.to_thread(self._call, "foreman", "call", request=goal,
                                             state=state, checkpoint=checkpoint, observe_only=observe_only)
        except Exception as exc:
            return dict(stage="blocked", reason=f"{type(exc).__name__}: {exc}", writes_to_game=False)
        if result.get("writes_to_game") is not False:
            raise ValueError("无法确认规划器为只读模式")
        return result

    async def design(self, item, per_min, origin, **kwargs):
        return await asyncio.to_thread(self._call, "fb", "design", item, per_min, origin=origin, **kwargs)

    async def knowhow(self, item):
        return await asyncio.to_thread(self._call, "fb", "knowhow", item)

    @staticmethod
    def state_from_wm(wm):
        if not wm.fresh("self", "inv", "view", "research") or not wm.complete:
            raise ValueError("感知不完整或已过期")
        research = wm.research
        if "researched" not in research or len(research["researched"]) != research.get("researched_count"):
            raise ValueError("等待完整研究快照")
        inv = wm.frames["inv"].copy()
        main = inv["main"].copy()
        main["slots"] = [r if len(r) >= 4 else [*r, "normal"] for r in main.get("slots", [])]
        inv["main"] = main
        return {"self": wm.me, "inv": inv, "research": research, "view": wm.view,
                "charted": wm.frames.get("charted"), "tick": wm.tick}
