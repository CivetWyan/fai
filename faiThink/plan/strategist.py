"""Optional background advice. The executable queue always exists without a model."""
import asyncio
import logging
import math
import time

from faiThink.llm.client import Client
from faiThink.llm.context import summary
from faiThink.plan.milestones import PLAYBOOK
from faiThink.plan.research_planner import choices


class Strategist:
    def __init__(self, wm, store, scheduler, transport=None):
        self.wm, self.store, self.scheduler = wm, store, scheduler
        self.llm = Client(wm.cfg["llm"], lambda audit: store.commit(wm.tick, "llm", audit),
                          wm.mem, transport)
        self.last = {}
        self.advice = {}
        self.version = -1
        self.mission_key=None
        self.mission_at=None
        if wm.cfg["llm"]["enabled"] and not self.llm.enabled:
            logging.warning("未找到可用的模型密钥，模型指挥模式下将存档退出")

    def current(self):
        return self.wm.mem["plan_version"]

    def preferred(self, kind):
        if kind=="Q9" and (self.mission_at is None or not 0<=self.wm.tick-self.mission_at<2400):
            return None
        if self.version == self.current() and self.advice.get(kind):
            return self.advice[kind][0]
        return None

    def used(self, kind, chosen, default):
        if self.preferred(kind) != chosen or not chosen:
            return
        marker = [kind, self.current(), chosen]
        used = self.wm.mem.setdefault("decisions_used", [])
        if marker in used:
            return
        self.wm.mem["decisions_used"] = (used+[marker])[-80:]
        self.store.commit(self.wm.tick, "advice_used", dict(question=kind, choice=chosen, default=default,
                          changed=chosen != default, version=self.current()))

    async def update(self, kind, options, context=None, cooldown=None):
        if not self.llm.enabled or len(options) < 2:
            return
        version, now = self.current(), time.monotonic()
        if self.version != version:
            self.advice.clear()
            self.scheduler.preferences = []
            self.version = version
        period = cooldown if cooldown is not None else self.wm.cfg["loops"]["strategist_s"]
        # The same completed decision stays valid until progress or a candidate changes.
        board=getattr(self.scheduler,"missions",None) if kind=="Q9" else None
        signature=board.signature() if board else None
        sample=self.wm.tick if board else None
        key = (version, signature or tuple(sorted(x["name"] for x in options)))
        last, previous = self.last.get(kind, (float("-inf"), ()))
        if previous == key and (self.preferred(kind) or now - last < period):
            return
        if now - last < min(period, 15):
            return
        if self.llm.budget.level() >= 0.9 and kind not in ("Q2", "Q4", "Q8"):
            return
        self.last[kind] = now, key
        answer = await self.llm.suggest(kind, context or summary(self.wm, kind), options, version, self.current)
        if version != self.current() or self.last[kind] != (now, key):
            return
        if board:
            if (signature!=board.signature() or not answer or not 0<=self.wm.tick-sample<2400
                    or self.wm.mode!="normal" or self.wm.players or self.wm.mem.get("shared")):
                return
            self.mission_key=signature
            self.mission_at=sample
        self.advice[kind] = [options[i]["name"] for i in answer]
        if kind == "Q1":
            self.scheduler.preferences = self.advice[kind]

    def options(self):
        wm = self.wm
        milestone = wm.mem.get("milestone")
        phase = PLAYBOOK.get(milestone, {}).get("phase", 1)
        cfg = wm.cfg["loops"]
        available = [dict(name=k, title=v["name"]) for k, v in PLAYBOOK.items()
                     if v["phase"] == phase and k not in wm.mem["finished"]]
        if phase in (2,3) and "M2.2" in wm.mem["finished"]:
            yield "Q2", available, cfg["campaign_s"]
        if "M1.2" not in wm.mem["finished"]:
            from faiThink.skills.mining import mining_options
            jobs = []
            for name in mining_options(wm, ahead=True):
                ore = name.removeprefix("starter-").rsplit("-", 1)[0]
                target = wm.registry.projects.get("starter-"+ore+"-1", {}).get("parts", [{}])[0]
                pos = [target.get("x", wm.pos[0]), target.get("y", wm.pos[1])]
                jobs.append(dict(name=name, distance=round(math.dist(wm.pos, pos))))
        else:
            candidates = self.scheduler.candidates
            jobs = [r for r in candidates if r["priority"] == candidates[0]["priority"]]
        yield "Q1", jobs, cfg["strategist_s"]
        board=getattr(self.scheduler,"missions",None)
        if (board and len(board.options)>1 and wm.mem.get("goal")=="auto" and not wm.players
                and not wm.mem.get("shared") and wm.mode=="normal"):
            yield "Q9",[g.choice() for g in board.options],cfg["strategist_s"]
        packs = {"automation-science-pack"} if "automation-science-pack" in wm.done else set()
        packs.update(p.get("product") for p in wm.registry.projects.values()
                     if p.get("product") and p.get("started") and p["surface"] == wm.surface)
        focus = "M1.6" if milestone == "M1.5" else milestone
        goals = PLAYBOOK.get(focus, {}).get("research", [])
        techs = [dict(name=o["tech"], packs=o["packs"], unlocks=o.get("unlocks", []))
                 for o in choices(wm, goals, packs) if not o.get("trigger")]
        yield "Q3", techs[:10], cfg["strategist_s"]
        if any(f["count"] >= wm.cfg["executor"]["retry_limit"] for f in wm.mem["failures"].values()):
            yield "Q4", [dict(name="inspect"), dict(name="resupply"), dict(name="alternate-site")], 120
        if "gun-turret" in wm.done and (wm.local.get("nests") or wm.mem.get("under_attack")):
            yield "Q5", [dict(name="guard"), dict(name="avoid")], 180
        if phase == 6:
            yield "Q8", [dict(name=k, planet=PLAYBOOK[k]["planet"]) for k in PLAYBOOK
                         if k.startswith("M6.") and k not in wm.mem["finished"]], cfg["campaign_s"]

    async def run(self):
        if not self.llm.enabled:
            return
        while True:
            if (not self.wm.mem.get("paused") and self.wm.alive
                    and self.wm.mode == "normal" and "researched" in self.wm.research):
                await asyncio.gather(*(self.update(k, options, cooldown=period)
                                       for k, options, period in self.options()))
            await asyncio.sleep(5)
