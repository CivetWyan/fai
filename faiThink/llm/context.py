"""Bounded decision context. Names, chat logs, server addresses and raw views stay local."""
from faiThink.plan.milestones import PLAYBOOK


def summary(wm, kind="Q1"):
    milestone = wm.mem.get("milestone")
    item = PLAYBOOK.get(milestone, {})
    ctx = {"目标": item.get("name", "开局")}
    if kind=="Q9":
        stock=wm.stock
        bus=wm.mem.get("factory_bus",{})
        if task:=bus.get("mission"):
            ctx["在途及未推进秒数"]=[task["job"],max(0,wm.tick-task["progress"])//60]
        if results:=bus.get("mission_results"):
            ctx["上次工单及耗时秒"]=results[-1]
        ctx["缺燃料锅炉数"]=sum(e.get("status")=="no_fuel" and 0<=wm.tick-e.get("last",-36000)<36000
                            for e in wm.registry.local(wm.surface,"boiler"))
        ctx.update(随身矿机=stock["electric-mining-drill"],随身钢板=stock["steel-plate"],
                   随身铁板=stock["iron-plate"],随身喷火塔=stock["flamethrower-turret"],
                   工厂发射次数=len(wm.registry.projects.get("silo-1",{}).get("departures",())))
    elif kind == "Q3":
        ctx.update(正在研究=wm.research.get("current"), 候选末列="总瓶数")
    elif kind == "Q4":
        ctx["最近失败"] = [f["failure"] for f in list(wm.mem["failures"].values())[-3:]]
    elif kind == "Q5":
        ctx.update(生命=wm.me.get("health"), 虫巢=len(wm.local.get("nests", {})), 死亡=len(wm.mem["deaths"]))
    else:
        inv = wm.stock
        ctx.update(铁板=inv["iron-plate"], 铜板=inv["copper-plate"], 煤=inv["coal"])
        if wm.mem.get("shortage"):
            ctx["缺料"] = dict(list(wm.mem["shortage"].items())[:3])
        if kind == "Q1":
            ctx["候选末列"] = "距离（格）"
    return ctx
