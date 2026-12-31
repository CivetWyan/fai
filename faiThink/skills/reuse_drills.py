"""Reclaim verified spent drills for a planned mine. Never mine a working outlet."""
from math import dist

from faiThink.core.registry import slot_key
from faiThink.skills.base import Step

DRILL="electric-mining-drill"


def valid(wm,row,target):
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.me.get("remote_view") or wm.me.get("cursor") or wm.me.get("driving")
            or wm.mem.get("cargo") or wm.mem.get("expedition") or wm.mode!="normal"
            or not wm.complete or not wm.fresh("world","self","view","inv")
            or wm.frames["inv"]["main"]["free"]<3 or not row or not row.get("unit")
            or row.get("name")!=DRILL or row.get("status")!="no_minable_resources"
            or row.get("force") or row.get("modules") and (
                not isinstance(row["modules"],dict) or row["modules"].get("slots"))
            or not wm.registry.owns(wm.surface,row)):
        return False
    key=slot_key(wm.surface,row["pos"])
    owned=wm.registry.owned[key]
    source=wm.registry.projects.get(owned["project"],{})
    site=wm.registry.projects.get(target,{})
    return bool(owned.get("status")=="no_minable_resources" and source.get("id")!=target
                and source.get("confirmed",{}).get(key)==DRILL and source.get("installed")
                and source.get("status") in ("running","installed") and not source.get("freight")
                and (site.get("regional_mine") or site.get("installed") and target.startswith("bus-mine-regional-"))
                and site.get("status") in ("building","degraded")
                and all(p.get("owner")=="self" and p.get("surface")==wm.surface
                        and p.get("kind")=="belt-mine" and p.get("transport")=="belt"
                        and p.get("id") in wm.mem.get("factory_bus",{}).get("jobs",())
                        for p in (source,site)))


def reclaim(wm,target):
    if wm.queued or dist(wm.pos,wm.local["base"])>108:
        return
    options=[]
    for e in wm.registry.local(wm.surface,DRILL):
        if (e.get("status")!="no_minable_resources" or dist(wm.pos,e["pos"])>70
                or not wm.visible(e["pos"])):
            continue
        row=wm.at(e["pos"],DRILL)
        if not valid(wm,row,target):
            continue
        if any(v[1] in ("unit","turret") and dist(e["pos"],v[2:4])<48 for v in wm.view.get("enemies",())):
            continue
        step=Step("pickup",dict(entity=e["unit"]),dict(kind="absent",pos=e["pos"],name=DRILL,
                  spent_drill=e["project"]),target,"回收已枯竭矿点的闲置矿机")
        if 0<=wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-3600)<3600:
            continue
        options.append((dist(wm.pos,e["pos"]),e["unit"],step))
    if options:
        return min(options)[2]
