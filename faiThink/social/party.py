"""Trusted, bounded in-game requests. Models cannot grant permissions or invent commands."""
import math
import re
from collections import deque

from faiThink.plan.milestones import PLAYBOOK
from faiThink.planners.defense import fortify
from faiThink.planners.site_select import Site
from faiThink.skills.base import Step, part, transfer, walk
from faiThink.skills.build import build_list
from faiThink.skills.electric import nearest_pole
from faiThink.skills.logistics_self import supply

WORDS = {
    "stop": ("停下", "停止", "别动", "停", "stop", "pause"),
    "resume": ("继续", "开工", "恢复", "resume", "continue"),
    "come": ("过来", "到我这里", "来我这里", "come", "come here"),
    "follow": ("跟着我", "跟我", "跟随", "follow", "follow me"),
    "status": ("现状", "汇报", "状态", "在干嘛", "你在干嘛", "status", "progress"),
    "defend": ("防守", "我这边被打了", "defend"),
    "help": ("帮忙", "帮助", "help"),
    "confirm": ("确认", "同意", "confirm"),
    "cancel": ("取消", "cancel"),
}
GOODS = {"铁板": "iron-plate", "铜板": "copper-plate", "煤": "coal", "石头": "stone",
         "木头": "wood", "齿轮": "iron-gear-wheel", "传送带": "transport-belt",
         "机械臂": "inserter", "绿电路": "electronic-circuit"}
LINES = {"齿轮": ("iron-gear-wheel", "iron-plate"), "红瓶": ("automation-science-pack", "iron-plate,copper-plate"),
         "绿电路": ("electronic-circuit", "iron-plate,copper-plate")}


def parse(text):
    text = text.strip().lower().strip(" ！!?？。")
    for kind, terms in WORDS.items():
        if text in terms:
            return dict(kind=kind)
    if m := re.fullmatch(r"(?:给我|give)\s*([1-9]\d{0,2})\s*(?:个|块)?\s*([\w-]+)", text):
        item = GOODS.get(m[2], m[2])
        if int(m[1]) <= 200 and item in GOODS.values():
            return dict(kind="give", item=item, count=int(m[1]))
    if m := re.fullmatch(r"(?:帮我)?(?:建|造)(?:一条)?(齿轮|红瓶|绿电路)(?:生产)?线(?:\s*(\d{1,2})(?:个)?/分)?", text):
        item, base = LINES[m[1]]
        rate = int(m[2] or 12)
        if 1 <= rate <= 60:
            return dict(kind="line", item=item, base=base, rate=rate)
    return None


class Party:
    def __init__(self, wm, tactics, strategy):
        self.wm, self.tactics, self.strategy = wm, tactics, strategy
        self.cfg = wm.cfg["social"]
        self.outbox = deque(maxlen=8)
        self.unknown = deque(maxlen=3)
        self.introduced = False
        self.last = []
        self.request = None
        self.offer = None

    def say(self, text):
        if self.cfg["chat"] and text and not text.startswith("/") and "\n" not in text:
            self.outbox.append(text[:120])

    def handle(self, e):
        player, text = e.get("player"), e.get("message", "").strip()
        if (not player or player == self.wm.me.get("name") or player not in self.cfg["trusted_players"]
                or not text or len(text) > 160 or text.startswith("/")):
            return
        tag = self.wm.me.get("name", "")
        text = re.sub(r"^@?" + re.escape(tag) + r"[,，:：\s]+", "", text, flags=re.I)
        req = parse(text)
        if req:
            self.accept(player, req)
        elif self.cfg["share_chat_context"] and self.cfg["chat"]:
            self.unknown.append((player, text, self.strategy.current()))

    def accept(self, who, req):
        w = self.wm
        kind = req["kind"]
        if kind in ("stop", "cancel", "resume"):
            self.request = self.offer = None
            self.unknown.clear()
            self.outbox.clear()
            w.mem["paused"] = kind == "stop"
            self.say("已停下。" if kind == "stop" else "继续自主工作。")
            return
        if kind == "status":
            m = w.mem.get("milestone")
            goal = PLAYBOOK.get(m, {}).get("name", "观察周围")
            self.say(f"我是 AI 玩家，当前{'已暂停' if w.mem.get('paused') else goal}。研究 {w.research.get('current') or '空闲'}。")
            return
        if kind == "help":
            self.say("可以叫我停下、继续、过来、跟着你、汇报，或请求建线和交货。")
            return
        if kind == "confirm":
            if not self.offer or self.offer["player"] != who or self.offer["expiry"] < w.tick:
                return
            self.request, self.offer = self.offer, None
            self.request["expiry"] = w.tick + 60*3600
            w.mem["paused"] = False
            self.say("已确认，我开始准备。")
            return
        req.update(player=who, expiry=w.tick + 60*3600, id=f"help-{w.tick}")
        if kind in ("line", "give", "defend"):
            if not self.cfg["allow_help"] or not self.cfg["chat"]:
                self.say("本局未开启物资交付和代建。")
                return
            req["expiry"] = w.tick + 3600
            self.offer = req
            what = (f"{req['item']} {req['rate']}/分产线" if kind == "line" else
                    f"{req['count']} 个 {req['item']}" if kind == "give" else "防护设施")
            self.say(f"{who}，准备在空地安排{what}，请在一分钟内回复确认。")
        elif kind in ("follow", "come"):
            self.request = req
            w.mem["paused"] = False

    async def language(self):
        if self.unknown and self.strategy.llm.enabled:
            player, text, version = self.unknown.popleft()
            opts = ["unknown", "status", "help"]
            ids = await self.strategy.llm.decide("Q6", {"message": text}, opts, version, self.strategy.current)
            if self.strategy.current() == version and ids and ids[0]:
                self.accept(player, dict(kind=opts[ids[0]]))

    def message(self):
        w = self.wm
        if not self.cfg["chat"] or not w.players:
            return None
        if not self.introduced:
            self.introduced = True
            self.outbox.appendleft(self.cfg["greet"])
        self.last = [t for t in self.last if w.tick-t < 3600]
        if not self.outbox or len(self.last) >= self.cfg["chat_per_min"]:
            return None
        self.last.append(w.tick)
        text = self.outbox.popleft()
        return Step("chat", {"text": text}, dict(kind="chat", tick=w.tick), "chat", "游戏内回应", "chat")

    def finish(self, msg):
        self.say(msg)
        self.request = None

    async def assist(self):
        req = self.request
        w = self.wm
        if not req:
            return None
        player = next((p for p in w.players if p["name"] == req["player"]), None)
        if not player or w.tick > req["expiry"]:
            self.finish("本次协作请求已结束。")
            return None
        if not w.fresh("world") or player.get("surface") != w.surface or not player.get("pos"):
            return None
        pt, pid = player["pos"], req["id"]
        if req["kind"] in ("come", "follow"):
            if math.dist(w.pos, pt) > 6:
                return walk(w, pt, "走向队友", tol=4, project=pid)
            if req["kind"] == "come":
                self.finish("我到了。")
            return None
        p = w.registry.projects.get(pid)
        if not p and not w.visible(pt):
            return walk(w, pt, "查看协作地点", project=pid)
        if req["kind"] == "give":
            if not p:
                rows = Site(w).locate([part("wooden-chest", 0.5, 0.5)], pt, radius=24)
                if not rows:
                    self.finish("附近没有不干扰其他设施的空地。")
                    return
                p = w.registry.register(pid, w.surface, w.tick, "gift", rows, box=[rows[0]["x"], rows[0]["y"]])
            ready, action = build_list(w, p)
            if not ready:
                return action
            if w.mem.get("gift_sent") == pid:
                self.finish(f"交货箱在 {p['box'][0]}, {p['box'][1]}。")
                return
            item, count = req["item"], req["count"]
            ready, action = supply(w, {item: count}, pid)
            if not ready:
                return action
            if not w.visible(p["box"]):
                return walk(w, p["box"], "返回交货箱", project=pid)
            row = w.at(p["box"])
            if w.registry.owns(w.surface, row):
                step = transfer(w, "insert", row, item, count, pid, "交付约定物资")
                step.expect["delta"] = -count
                step.effects["gift_sent"] = pid
                return step
        if req["kind"] == "defend":
            target = min((q for q in w.registry.projects.values() if q["surface"] == w.surface
                          and q["kind"] != "defense"), key=lambda q: math.dist(q["bbox"][0], pt), default=None)
            if target and "gun-turret" in w.done:
                if step := fortify(w, target):
                    return step
                if w.registry.projects.get("defense-"+target["id"], {}).get("status") == "running":
                    self.finish("附近自建工程的防护已就绪。")
            else:
                self.finish("附近缺少可维护工程或前置研究。")
        if req["kind"] == "line":
            source = nearest_pole(w, pt)
            if not source or math.dist(source, pt) > 70:
                self.finish("附近没有可用的自建供电点。")
                return
            if p and p.get("started"):
                self.finish(f"产线已投料，收货箱在 {p['outlet'][0]}, {p['outlet'][1]}。")
                return
            return await self.tactics.line(pid, req["item"], req["rate"], req["base"], source, anchor=pt)
