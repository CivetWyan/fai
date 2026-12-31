"""Revisit a paid, connected field before the high-volume refinery orders."""
from math import dist

from faiThink.core.registry import position
from faiThink.planners.branches import foundation
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_blocks import Block
from faiThink.planners.oil_field import infill
from faiThink.skills.base import walk
from faiThink.skills.district import construct, short_batch
from faiThink.skills.logistics_self import fetch, pending_materials, supply

PID="bus-oil-infill"


def expansion_order(wm):
    bus=wm.mem["factory_bus"]
    p=wm.registry.projects.get("well-1")
    if (not p or p.get("status")!="running" or not bus.get("oil_connected")
            or PID in wm.registry.projects or "advanced-circuit" not in bus["stages"]
            or wm.tick<bus.get("infill_retry",0)):
        return
    known=max((r["count"] for r in wm.local["resources"].get("crude-oil",{}).values()
               if dist(r["pos"],p["drill"])<=44),default=0)
    pumps=known-len(p.get("wells",[p["drill"]]))
    if pumps<1:
        return
    target=p["drill"]
    need=max(1,9200-p.get("forecast",{}).get("horizon_per_min",0))
    return dict(created=wm.tick,point=target,demand=need,
                kit={"pipe":min(200,16*pumps),"small-electric-pole":4+2*pumps,"pumpjack":pumps})


def resurvey(wm,store):
    """Pre-assemble the field kit, then account for only a newly checked layout."""
    bus=wm.mem["factory_bus"]
    if wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or not wm.complete:
        return False,None
    order=bus.get("infill_order") or expansion_order(wm)
    if not order:
        return False,None
    bus["infill_order"]=order
    target=order["point"]
    def postpone(reason):
        bus.pop("infill_order",None)
        bus["infill_retry"]=wm.tick+21600
        store.commit(wm.tick,"survey_failed",dict(stage=PID,reason=reason,target=target),wm.mem)
        return False,None
    if wm.tick-order["created"]>=36000:
        return postpone("油田补采现场或备料超时")
    if not order.get("departed"):
        wm.mem["waiting"]="准备已有油田的扩采设备"
        kit=order["kit"]
        unpaid=pending_materials(wm,kit)
        # Finish the poles and auto-fed pipes before leaving town. The last
        # few pumpjacks can be assembled while walking to the field.
        loading=all(wm.stock[k]>=n for k,n in unpaid.items())
        if not loading and not wm.queued:
            remaining=max(0,kit["pumpjack"]-wm.stock["pumpjack"])
            for item,count in (("electronic-circuit",remaining*5),("iron-gear-wheel",remaining*10)):
                if count-wm.stock[item]>=12 and wm.frames["inv"]["main"]["free"]>12:
                    if step:=fetch(wm,item,PID,count=count-wm.stock[item],minimum=12):
                        return True,step
        if not loading:
            ready,step=supply(wm,kit,PID)
            if not ready:
                if step and step.name=="craft":
                    step=short_batch(wm,step)
                return True,step
        order["departed"]=wm.tick
    if not wm.visible(target) or dist(wm.pos,target)>32:
        return True,walk(wm,target,"核对油田余量和第一段输油管",tol=8,project=PID)
    if not wm.fresh("world","view","inv"):
        return True,None
    if not {"automation-2","oil-gathering"}<=wm.done:
        return postpone("当前科技不支持扩采")
    try:
        result=infill(wm,order["demand"])
        if not result:
            return postpone("已采油井附近没有互通的原油支线")
        rows,info=result
        root=wm.registry.projects.get("steam-1",{}).get("pole")
        report=audit([foundation(wm),Block(PID,rows)],root)
        if report["issues"]:
            return postpone(report["issues"][0])
    except ValueError as exc:
        return postpone(str(exc))
    p=wm.registry.register(PID,wm.surface,wm.tick,"well",rows,resource="crude-oil",
                           district="oil-infill",stage="oil-infill",**info)
    bus["jobs"].append(PID)
    bus["count"]+=len(rows)
    bus["stages"]["oil-infill"]=[PID]
    bus["current"]=PID
    bus.pop("infill_order",None)
    bus.pop("installed",None)
    wm.mem["plan_version"]+=1
    store.commit(wm.tick,"extension",dict(stage=PID,parts=len(rows),wells=info["wells"],
                 forecast=info["forecast"],joins=info["joins"]),wm.mem)
    return True,construct(wm,p)
