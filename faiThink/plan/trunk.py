"""Recover previously built exits even when a deposit is still being expanded."""
from math import dist

from faiThink.core.registry import contents,position,slot_key
from faiThink.plan.supply_chain import missing,starved
from faiThink.skills.base import walk,place,footprint
from faiThink.skills.logistics_self import fetch

BELT="transport-belt"
DRILL="electric-mining-drill"
ORE={"coal":"煤","iron-ore":"铁","copper-ore":"铜","stone":"石"}


def cold(wm):
    """Count a loaded but fuel-starved smelter separately from an empty one."""
    return sum(e.get("status")=="no_fuel" and 0<=wm.tick-e["last"]<10800
               and bool(contents(e,"input")["iron-ore"]) for e in wm.registry.local(wm.surface)
               if e["name"] in ("steel-furnace","stone-furnace"))


def order(wm,bus):
    if (not bus.get("oil_connected") or wm.surface!="nauvis" or wm.mem.get("goal")!="auto"
            or wm.players or wm.mem.get("shared") or wm.me.get("remote_view") or wm.me.get("driving")
            or wm.local.get("sortie") or wm.mem.get("expedition") or wm.mem.get("cargo")):
        return
    jobs=[]
    for key in bus.get("jobs",()):
        p=wm.registry.projects.get(key,{})
        if getattr(wm,"trunk_target",None) not in (None,key):
            continue
        ore=p.get("reserve_ore") or p.get("resource")
        if (p.get("kind")!="belt-mine" or p.get("surface")!=wm.surface or p.get("owner")!="self"
                or p.get("transport")!="belt" or p.get("rail_project") or p.get("replaced_by")
                or p.get("freight") or ore not in ORE or p.get("status") not in ("building","degraded","installed")
                or not p.get("missing_units") or wm.tick<p.get("trunk_retry",0)):
            continue
        marks=[r for r in missing(wm,p) if r["item"]==BELT
               and slot_key(wm.surface,position(r)) in p["missing_units"]]
        if not marks:
            continue
        live=sum(e.get("status") in ("working","waiting_for_space_in_destination","low_power")
                 for e in wm.registry.local(wm.surface,DRILL) if e["project"]==key)
        # A simultaneous cut in the feeder and in the power line can
        # leave zero active drills. Require an installed, damaged mine
        # and actual starvation downstream before offering this repair.
        if not live and not (ore in ("iron-ore","copper-ore") and p.get("installed")
                and any(r["item"] in (DRILL,"small-electric-pole","medium-electric-pole")
                        for r in missing(wm,p)) and starved(wm,ore.removesuffix("-ore")+"-plate")):
            continue
        d=min(dist(wm.pos,position(r)) for r in marks)
        if (5400<=wm.tick-p.get("trunk_at",-7200)<7200 and p.get("trunk_left",0)<=len(marks)
                and wm.mem.get("active_job",{}).get("name")=="restore-trunk"
                and p.get("trunk_nearest",0)-d<8):
            continue
        jobs.append((d+(0 if ore=="coal" else 75),key,ore,marks))
    if jobs:
        _,key,ore,marks=min(jobs)
        return key,ore,marks


def restore(wm,bus):
    from faiThink.skills.district import clear_of_fire
    from faiThink.skills.belt_runs import straight,staging
    from faiThink.skills.placement import series
    from faiThink.skills.gather import clear
    from faiThink.plan.director import observed_shift
    if (not wm.complete or not wm.alive or not wm.fresh("view","self","world","inv")
            or not observed_shift(wm) or wm.me.get("cursor") or wm.frames["inv"].get("cursor_bp")
            or not (offer:=order(wm,bus)) or wm.me.get("health",0)<200):
        return
    pid,ore,marks=offer
    p=wm.registry.projects[pid]
    near=min(dist(position(r),wm.pos) for r in marks)
    if (len(marks)!=p.get("trunk_left") or wm.tick-p.get("trunk_at",-7200)>=7200
            or p.get("trunk_nearest",1e6)-near>=8):
        p.update(trunk_left=len(marks),trunk_at=wm.tick,trunk_nearest=near)
    if not wm.stock[BELT] or (wm.stock[BELT]<min(len(marks),30) and dist(wm.pos,wm.local["base"])<75):
        if step:=fetch(wm,BELT,pid,count=max(100,min(200,len(marks))),minimum=min(20,len(marks))):
            return step
    if not wm.stock[BELT]:
        return
    corpse=wm.mem.get("corpse") or {}
    blocked=corpse.get("surface")==wm.surface and wm.tick<corpse.get("safe_after",0)
    rows=[r for r in clear_of_fire(wm,marks)
          if (not blocked or dist(position(r),corpse["pos"])>=74)
          and all(dist(position(r),n["pos"])>=45 for n in wm.local.get("nests",{}).values())
          and all(e[1]!="unit" or dist(position(r),e[2:4])>=30 for e in wm.view.get("enemies",()))
          and wm.tick-wm.mem["failures"].get(place(r,pid,"").key,{}).get("tick",-1200)>900]
    if not rows:
        return
    bus["current"]=pid
    head=min(rows,key=lambda r:dist(position(r),wm.pos))
    if not wm.visible(position(head)):
        return walk(wm,position(head),"恢复已建"+ORE[ore]+"矿断带",project=pid)
    if wm.tile(position(head))!=".":
        if step:=clear(wm,footprint(head),pid):
            return step
    return (straight(wm,p,rows,head) or series(wm,p,rows,head) or staging(wm,p,rows,head)
            or place(head,pid,"恢复已铺矿带，暂缓扩矿"))
