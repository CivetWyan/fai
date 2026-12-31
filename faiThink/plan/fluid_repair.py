"""Separate a polluted single-input header, then let normal construction refill it."""
from math import dist

from faiThink.core.registry import contents,position,slot_key
from faiThink.planners.fluid_guard import PIPES,input_only,redundant
from faiThink.skills.base import Step,walk

KEY="isolate_header"


def wrong(row,fluid):
    return any(k!=fluid and n>0 for k,n in contents(row or {},"fluid").items())


def peers(e):
    yield from e.get("links",{}).values()
    yield from e.get("above",())
    if e.get("pair"):
        yield e["pair"]


def inspect(wm,plant,feed,fluid):
    """Require observed, owned joints. An outside line may touch only a discarded stub."""
    dead={tuple(position(r)) for r in redundant(plant["parts"])}
    if not dead:
        return
    rows={}
    for p in (plant,feed):
        for r in p["parts"]:
            if r["item"] not in PIPES or (p is feed and r.get("fluid")!=fluid):
                continue
            pos=position(r)
            old=wm.registry.owned.get(slot_key(wm.surface,pos))
            if not old or not wrong(old,fluid) and tuple(pos) not in dead:
                continue
            e=wm.at(pos,r["item"])
            if (old.get("project")!=p["id"] or not wm.registry.owns(wm.surface,e)
                    or not e.get("unit") or e.get("summary") or e.get("force") or e.get("deconstruct")
                    or e.get("upgrade_to") or e.get("quality") not in (None,"normal")
                    or not wrong(e,fluid)):
                return
            rows[tuple(pos)]=e
    if not dead<=rows.keys():
        return
    cut=set()
    for pt,e in rows.items():
        for peer in peers(e):
            other=tuple(peer["pos"])
            if other in rows and peer["unit"]==rows[other]["unit"]:
                continue
            outside=wm.at(other,peer["name"])
            if (pt not in dead or not wm.registry.owns(wm.surface,outside)
                    or outside.get("unit")!=peer["unit"] or outside.get("name") not in PIPES
                    or not wrong(outside,fluid)):
                return
            cut.add(pt)
    if not cut:
        return
    order=sorted(rows,key=lambda pt:(pt not in cut,pt not in dead,dist(wm.pos,pt)))
    return dict(plant=plant["id"],feed=feed["id"],fluid=fluid,start=wm.tick,
                joints=[[list(pt),rows[pt]["unit"],pt in dead] for pt in order])


def resume(wm,task):
    plant,feed=(wm.registry.projects.get(task[k]) for k in ("plant","feed"))
    def abort():
        wm.mem.pop(KEY,None)
        if plant:
            plant["header_retry"]=wm.tick+7200
    if (not 0<=wm.tick-task["start"]<5400 or any(not p or p.get("owner")!="self"
            or p["status"]=="abandoned" or p["surface"]!=wm.surface for p in (plant,feed))):
        return abort()
    for pos,unit,dead in task["joints"]:
        if not wm.visible(pos):
            return walk(wm,pos,"回到供液支管检查隔离状态",4,plant["id"])
        if not (e:=wm.at(pos,ghosts=True)):
            continue
        old=wm.registry.owned.get(slot_key(wm.surface,pos),{})
        if (e.get("unit")!=unit or e.get("name") not in PIPES or not wm.registry.owns(wm.surface,e)
                or old.get("project") not in (plant["id"],feed["id"]) or e.get("summary")
                or e.get("deconstruct") or e.get("upgrade_to") or e.get("force")):
            return abort()
        if not dead and not wrong(e,task["fluid"]):
            continue
        action=Step("pickup",dict(entity=unit),dict(kind="absent",name=e["name"],pos=pos),
                    old["project"],"隔断误接支管" if dead else "回收支管中残留异种流体的管件",effects={KEY:task})
        if wm.tick-wm.mem["failures"].get(action.key,{}).get("tick",-900)<600:
            return abort()
        return action
    # Never retire a planned slot on the strength of a pickup request. All
    # obsolete tiles must actually be empty in a complete on-site observation.
    dropped={tuple(pos) for pos,unit,dead in task["joints"] if dead}
    if dropped!={tuple(position(r)) for r in redundant(plant["parts"])}:
        return abort()
    plant["parts"]=[r for r in plant["parts"] if tuple(position(r)) not in dropped]
    for pos in dropped:
        plant.get("confirmed",{}).pop(slot_key(wm.surface,pos),None)
    for r in plant["parts"]:
        if r["item"] in PIPES:
            r.update(fluid=task["fluid"])
    bus=wm.mem["factory_bus"]
    if "count" in bus:
        bus["count"]-=len(dropped)
    for p in (plant,feed):
        p.update(status="building",isolated=wm.tick)
        p["remaining"]=sum(slot_key(wm.surface,position(r)) not in wm.registry.owned for r in p["parts"])
        p.pop("shopping",None)
        p.pop("shopping_left",None)
    wm.mem.pop(KEY,None)


def reconnect(wm):
    """Commission the paid pipe run even if a remote belt is repeatedly hit."""
    from faiThink.skills.district import construct
    from faiThink.plan.progress import safe_shift
    bus=wm.mem["factory_bus"]
    for pid in bus.get("jobs",()):
        p=wm.registry.projects[pid]
        if (not p.get("isolated") or p.get("owner")!="self" or p.get("produced_tick")
                or p["status"] not in ("degraded","building") or p.get("surface")!=wm.surface
                or wm.tick<p.get("header_retry",0)):
            continue
        if not safe_shift(wm,bus):
            return
        p.setdefault("reconnect_start",wm.tick)
        if wm.tick-p["reconnect_start"]>=5400:
            p.update(header_retry=wm.tick+3600)
            p.pop("reconnect_start",None)
            continue
        bus["current"]=pid
        if action:=construct(wm,p):
            if wm.tick-wm.mem["failures"].get(action.key,{}).get("tick",-900)<600:
                p["header_retry"]=wm.tick+1200
                return
            return action
        if p["status"]=="installed":
            p.pop("reconnect_start",None)


def propose(wm):
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.mode!="normal" or wm.local.get("sortie") or wm.me.get("remote_view")
            or not wm.complete or not wm.fresh("view","self","world","inv") or not wm.mem.get("factory_bus")):
        return
    if task:=wm.mem.get(KEY):
        return resume(wm,task)
    from faiThink.plan.pump_station import refit
    if step:=refit(wm):
        return step
    if step:=reconnect(wm):
        return step
    if wm.mem.get("expedition") or wm.frames["inv"]["main"].get("free",0)<2:
        return
    for plant in wm.registry.projects.values():
        if (plant.get("kind")!="belt-line" or plant["surface"]!=wm.surface or plant.get("owner")!="self"
                or plant.get("produced_tick") or plant["status"]=="abandoned" or wm.tick<plant.get("header_retry",0)):
            continue
        feed=wm.registry.projects.get("bus-fluid-"+plant.get("district",""))
        if not feed or feed.get("owner")!="self" or feed["status"]=="abandoned":
            continue
        for r in plant["parts"]:
            if r.get("interface")!="input" or r.get("item")!="pipe":
                continue
            pos=position(r)
            old=wm.registry.owned.get(slot_key(wm.surface,pos))
            if not wrong(old,r.get("fluid")) or not (fluid:=input_only(plant["parts"])):
                continue
            if dist(pos,wm.pos)>14:
                return walk(wm,pos,"检查误接的供液支管",4,plant["id"])
            if task:=inspect(wm,plant,feed,fluid):
                return resume(wm,task)
            plant["header_retry"]=wm.tick+3600
