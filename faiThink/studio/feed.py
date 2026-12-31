"""Broadcast only facts the autonomous player can observe and its explicit decisions."""
import logging
import re
import time
from collections import deque

from faiThink.core.store import Store
from faiThink.plan.milestones import PLAYBOOK
from faiThink.core.registry import contents

STAGES = {
    "M1.1": "备齐 50 石头、20 木材和 5 座石炉",
    "M1.2": "铁、铜、煤、石各启动至少两处热能矿点",
    "M1.3": "研究蒸汽动力与电子学",
    "M1.4": "让蒸汽机实际发电",
    "M1.5": "启动实验室，研究自动化",
    "M1.6": "完成自动化和物流学，连续 10 分钟红瓶每分钟至少 5 个",
    "M1.7": "为铁矿和铜矿各接通一台电力采矿机",
    "M2.1": "将矿带接入集中冶炼，再将铁板、铜板分别送上主带",
    "M2.2": "运行常用建材生产线",
    "M2.3": "连续 10 分钟红瓶和绿瓶各达到 30 个/分",
    "M2.4": "检查基地关键设施",
    "M2.5": "发电容量至少为当前估计负载的 1.3 倍",
    "M3.1": "让钢材生产线实际运行",
    "M3.2": "找到原油并研究原油处理",
    "M3.3": "生产塑料和硫磺",
    "M3.4": "生产高级电路",
    "M3.5": "蓝瓶送入实验室，研究火箭所需科技",
    "M5.1": "接通蓝电路、低密度结构和火箭燃料",
    "M5.2": "传送带自动供应火箭部件",
    "M5.3": "发射起始包，确认轨道平台建成",
    "M5.4": "安装星岩采集器，在轨生产太空科技包",
    "M5.5": "接驳站收货并将太空科技包送入实验室",
    "M5.6": "研究推进器，核验飞船无人往返",
    "M6.2": "载人前往雷神星，回收废料并推进电磁科研",
}


def clean(value, size=96):
    return re.sub(r"(?i)(?:sk-|bearer\s+)[a-z0-9_.-]+", "•••",
                  " ".join(str(value or "").split()))[:size]


def stage(code):
    m = PLAYBOOK.get(code, {})
    return {"id": code, "name": m.get("name", "等待开局"),
            "total": sum(other["phase"] == m.get("phase") for other in PLAYBOOK.values()),
            "phase": m.get("phase"), "goal": STAGES.get(code, m.get("name", ""))}


def voyage_status(w):
    target=w.mem.get("destination")
    if not target:
        return
    name={"fulgora":"雷神星","gleba":"句芒星","vulcanus":"祝融星"}.get(target,target)
    p=next((q for q in w.registry.projects.values() if q.get("kind")=="orbital" and
            q.get("mission",{}).get("planet")==target and not q["mission"].get("returned")),None)
    if not p:
        return
    m=p["mission"]
    silo=w.registry.projects.get(p.get("silo_id"),{})
    launches=sum(d.get("tick",0)>=m["created"] and d.get("index")==p["index"] for d in silo.get("departures",[]))
    vessel=next((q for q in w.frames.get("world",{}).get("platforms",[]) if q["index"]==p["index"]),{})
    stage="补给发射"
    detail=f"已发射 {launches} 批"
    progress=None
    if m.get("complete"):
        goals=[("recycling","回收"),("holmium-processing","钬加工"),("electromagnetic-plant","电磁工厂"),
               ("electromagnetic-science-pack","电磁科技包")]
        stage="地表科研"
        if target=="fulgora":
            detail=next(("下一项 · "+title for key,title in goals if key not in w.done),"电磁科技包已解锁")
        else:
            detail="已完成接驳和物资清点"
    elif m.get("grounded"):
        stage="地表接驳"
        detail="清点登陆物资" if p.get("parcel",{}).get("installed") else "建立着陆接驳站"
    elif w.me.get("cargo_pod"):
        stage="乘坐运载舱"
        detail="等待角色实际着陆" if p.get("visits") else "等待角色登船"
    elif p.get("visits"):
        stage="已抵达轨道"
        detail="检查着陆条件"
    elif vessel.get("connection"):
        stage="载人航行"
        progress=max(0,min(100,round((vessel.get("distance") or 0)*100)))
        detail=f"航程 {progress}%"
    elif m.get("order",{}).get("provisioned"):
        stage="载人出发"
        detail="已登船" if w.me.get("physical_platform_index")==p["index"] else "清点行李和发射准备"
    return dict(destination=clean(name),stage=stage,detail=detail,progress=progress,launches=launches)


def construction(w):
    bus=w.mem.get("factory_bus")
    if not bus:
        return None
    projects=w.registry.projects
    jobs={*bus["jobs"]}
    for pid in ("bus-materials","bus-tools"):
        if pid in projects: jobs.add(pid)
    have=sum(1 for p in w.registry.owned.values() if p["project"] in jobs)
    total=sum(len(projects[k]["parts"]) for k in jobs)
    active=projects.get(bus.get("current"),{})
    complete=sum(projects[k]["status"] in ("installed","running","commissioning") for k in jobs)
    return dict(placed=have,total=total,sections=len(jobs),done=complete,
                current=clean(active.get("label")),links=len(bus["links"]))


def targets(w, code):
    """Same inventory and running-mine semantics as plan.milestones.met."""
    rows = []
    if code not in ("M1.1", "M1.2", "M1.3", "M1.7"):
        return rows
    for condition in PLAYBOOK[code]["done_when"].get("all", []):
        if "has_item" in condition:
            item = condition["has_item"]["item"]
            count = w.stock[item]+sum(contents(e)[item] for e in w.registry.local(w.surface))
            rows.append([item, count, condition["has_item"]["count"]])
        if "mines" in condition:
            v = condition["mines"]
            count = sum(p.get("resource") == v["ore"] and p.get("status") == "running"
                        and p.get("surface") == w.surface and
                        any(e.get("item") == v.get("type","burner-mining-drill") for e in p.get("parts",[]))
                        for p in w.registry.projects.values())
            rows.append([v["ore"], count, v["count"]])
        if "researched" in condition:
            item = condition["researched"]
            rows.append([item, int(item in w.done), 1])
    return rows


class StudioStore(Store):
    """Capture small public events only after normal durable action logging."""
    def __init__(self, folder):
        super().__init__(folder)
        self.events = deque(maxlen=14)
        self.last = self.result = self.switch = self.advice = None
        self.calls = self.used = 0

    def commit(self, tick, kind, data, state=None):
        row = super().commit(tick, kind, data, state)
        try:
            self.record(tick, kind, data)
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            # A display-only event must never interrupt an action or its cancellation.
            logging.warning("直播台跳过无法显示的事件 %s", kind)
        return row

    def record(self, tick, kind, data):
        text = None
        if kind in ("intent", "result") and data.get("control"):
            if kind == "result":
                text = "已停止移动和采集" if data.get("verified") else "等待停止动作回读"
                kind = "control"
        elif kind == "intent" and data.get("step"):
            step = data["step"]
            self.last = dict(name=clean(step.get("name")), reason=clean(step.get("reason")),
                             project=clean(step.get("project")), tick=tick)
        elif kind == "result":
            ok = data.get("verified") is True
            self.result = dict(ok=ok, tick=tick, reason=self.last["reason"] if self.last else "恢复上次动作",
                               failure=clean(data.get("failure")))
            text = self.result["reason"] + ("" if ok else " · 未确认")
            kind = "ok" if ok else "retry"
        elif kind == "switch":
            self.switch = dict(job=clean(data.get("job")), reason=clean(data.get("reason")), tick=tick)
            text = self.switch["job"]
        elif kind=="district":
            text=f"总线方案已核对 · {data['parts']} 件，{data['links']} 条跨区连接"
        elif kind in ("defer", "blocked","idle","survey_failed"):
            text = clean(data.get("reason"))
        elif kind == "milestone":
            text = stage(data.get("milestone"))["name"]
        elif kind in ("local_pause", "local_resume", "start", "stop"):
            text = {"local_pause":"暂停工作", "local_resume":"继续工作",
                    "start":"机器人已连接", "stop":"已保存检查点"}[kind]
        elif kind == "llm":
            self.calls += 1
            # Chat and model response bodies never go to the browser.
            if data.get("question") != "Q6":
                self.advice = {"reason": clean(data.get("reason")), "error": clean(data.get("error")),
                               "chars": data.get("prompt_chars"), "tick": tick}
        elif kind == "advice_used" and data.get("question") != "Q6":
            self.used += 1
            text = clean(data.get("choice"))
        if text:
            self.events.appendleft(dict(tick=tick, kind=kind, text=text,
                                        at=time.strftime("%H:%M:%S")))

    def public(self, runtime):
        w = runtime.wm
        mem = w.mem
        finished = mem.get("finished", [])
        code = mem.get("milestone") or next((k for k in PLAYBOOK if k not in finished), None)
        project = mem.get("projects", {})
        active = runtime.executor.active
        action = (dict(name=clean(active.name), reason=clean(active.reason), project=clean(active.project),
                       item=clean(active.args.get("item") or active.args.get("target")),
                       count=active.args.get("count"), start=mem.get("pending",{}).get("tick"))
                  if active else None)
        defense_job=mem.get("active_job",{}).get("name","") in {
            "repair-base","repair-near","weapon","personal-defense","ammunition","ammunition-patrol",
            "breach","preparedness","counterattack","sortie","patrol","fishing","perimeter",
            "guard-power","rebuild-guards","military-research","defense","engine-stock","arsenal","flame-defense"}
        power = mem.get("power", {})
        now_research = w.research
        rates = []
        for p in project.values():
            r = p.get("rates", {})
            if r and r.get("measured") is not None:
                rates.append(dict(product=clean(p.get("product")), rate=round(r["measured"], 2),
                                  window=r.get("window_s"), tick=r.get("at_tick")))
        stock = {k: v for k, v in w.stock.items() if v}
        cameras = sum(bool(p.get("connected") and p.get("spectator"))
                      for p in w.frames.get("world", {}).get("players", []))
        return dict(tick=w.tick, lag=w.lag, health=w.me.get("health"), maxHealth=w.me.get("max_health"),
                    position=w.pos, surface=clean(w.surface), mode=w.mode, connected=runtime.ready,
                    paused=bool(mem.get("paused")), stage=stage(code), targets=targets(w,code),
                    cameras=cameras, finished=list(finished),
                    defending=bool(defense_job or active and active.project=="reflex"),
                    defense=w.local.get("defense_report"),sortie=clean(w.local.get("sortie_result")),
                    deaths=len(mem["deaths"]), stock=stock, queue=dict(w.queued),
                    job=clean(mem.get("active_job", {}).get("name")), action=action, result=self.result,
                    switch=self.switch, events=list(self.events), blocker=clean(mem.get("blocker")),
                    stall=clean(mem.get("industrial",{}).get("alert")),
                    voyage=voyage_status(w),bus=construction(w),waiting=clean(mem.get("waiting")), shortage=mem.get("shortage") or {}, tech=clean(now_research.get("current")),
                    progress=now_research.get("progress", 0), researched=len(w.done),
                    capacity=power.get("capacity_kw"), load=power.get("load_kw"), projects=len(project),
                    running=sum(p.get("status")=="running" for p in project.values()), rates=rates,
                    actions=w.counters["actions"], verified=w.counters["verified"],
                    calls=self.calls, used=self.used, advice=self.advice)
