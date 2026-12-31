"""Recheck an unstarted long belt when automatic railway transport becomes available."""
from copy import copy
from math import dist

from faiThink.core.registry import Registry,position
from faiThink.planners.bus_blocks import Block
from faiThink.skills.base import DELTAS


def eligible(wm,p):
    if (not p.get("regional_mine") or p.get("freight") or not p.get("reserve_ore")
            or p.get("kind")!="belt-mine" or p.get("owner")!="self" or p.get("surface")!=wm.surface
            or p.get("confirmed") or p.get("installed") or p.get("freight_reviewed")
            or p["status"] not in ("building","planned") or wm.mem.get("goal")!="auto"
            or wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or wm.mem.get("cargo") or wm.mem.get("expedition") or wm.local.get("sortie")
            or not {"railway","automated-rail-transportation"}<=wm.done):
        return
    links=[r for r in p["parts"] if r.get("block")=="link" and r.get("material")==p["reserve_ore"]]
    if len(links)<300 or any(e["project"]==p["id"] for e in wm.registry.owned.values()):
        return
    end=links[-1]
    source=[a+b for a,b in zip(position(end),DELTAS[end["direction"]])]
    if dist(source,p["regional_mine"])>=210:
        return source


def without_order(wm,p):
    """Exclude only the unpaid order while preserving all other reservations and receipts."""
    local=copy(wm)
    registry=wm.registry
    old=wm.mem["factory_bus"]
    projects={k:v for k,v in registry.projects.items() if k!=p["id"]}
    bus=dict(old,jobs=[k for k in old["jobs"] if k!=p["id"]],
             spares=[port for port in old.get("spares",()) if port.get("ore_bank")!=p["district"]
                     and not port["block"].startswith(p["district"]+"#")])
    local.mem=dict(wm.mem,projects=projects,factory_bus=bus)
    local.registry=Registry(local.mem)
    return local


def accept(wm,p,blocks,edges):
    from faiThink.plan.feed_repair import validate
    from faiThink.planners.fields import save_outlets
    if not eligible(wm,p) or not edges or not (spec:=edges[0].get("freight")):
        return
    rows=[r for b in blocks for r in b.rows]
    bank=lambda parts:[r for r in parts if r.get("ore_outlet")]
    old=bank(p["parts"])
    if (not old or bank(rows)!=old or spec["rail_line"]!=p["district"]
            or spec["product"]!=p["reserve_ore"] or len(rows)>1.25*len(p["parts"])):
        return
    local=without_order(wm,p)
    validate(local,Block(p["district"],rows),remote=True,edges=edges)
    # Only the haul changes. Keep the original immutable nameplate and all
    # matching unconsumed drill exits. No live belt or mine may be removed.
    bus=wm.mem["factory_bus"]
    updated=local.mem["factory_bus"]
    save_outlets(updated,blocks,edges)
    bus["spares"]=updated["spares"]
    bus["count"]+=len(rows)-len(p["parts"])
    p.update(**spec,freight=True,parts=rows,remaining=len(rows),label="铁路补充原矿 "+p["reserve_ore"],
             bbox=[[fn(r[k] for r in rows) for k in ("x","y")] for fn in (min,max)])
    for key in ("shopping","shopping_left","collecting","field_departure","loading_since"):
        p.pop(key,None)
    return True


async def review(wm,store):
    from faiThink.plan.regional import survey_fields,centre,corridor,MAX_AGE
    from faiThink.planners.survey_worker import propose
    bus=wm.mem.get("factory_bus",{})
    if (not bus or bus.get("mine_crew") or bus.get("metal_crew") or bus.get("silo_crew")
            or bus.get("regional_crew") or not wm.complete or not wm.fresh("world","view","self")):
        return
    for pid in bus["jobs"]:
        p=wm.registry.projects[pid]
        if not (source:=eligible(wm,p)):
            continue
        from faiThink.plan.security import passing_ammo
        if action:=passing_ammo(wm):
            return action
        start=p.setdefault("freight_survey",wm.tick)
        try:
            if not 0<=wm.tick-start<2*MAX_AGE:
                raise ValueError("选线超时，保留原矿带")
            target=p["regional_mine"]
            points=corridor(target,source,1)
            if points[-1]!=centre(source):
                points.append(centre(source))
            scans,step=survey_fields(wm,pid,points,"货运站位和沿线净空")
            if scans is None:
                return step
            spec=dict(regional="mine",scans=scans,ore=p["reserve_ore"],index=p["exhausted"],
                      key=p["district"],target=target,source=source)
            blocks,edges=await propose(without_order(wm,p),wm,store.folder,stage=spec,timeout=28)
            if wm.mem.get("paused") or not wm.alive or not wm.complete or not wm.fresh("view","world"):
                return
            if not accept(wm,p,blocks,edges):
                raise ValueError("保留已核验的矿带和矿机位置")
            message=dict(length=p["length"],parts=len(p["parts"]),stations=p["stops"])
        except ValueError as exc:
            message=dict(reason=str(exc))
        p.update(freight_reviewed=wm.tick)
        wm.field_scans={}
        store.commit(wm.tick,"freight_review",dict(project=pid,**message),wm.mem)
        return


def arrivals(wm,bus):
    """Check the first real discharge even while a different workshop has the crew."""
    from faiThink.plan.progress import safe_shift
    from faiThink.skills.base import walk
    from faiThink.skills.freight import delivered,project
    if (wm.surface!="nauvis" or wm.me.get("remote_view") or wm.players or wm.mem.get("shared")
            or wm.mem.get("goal")!="auto" or not wm.complete or not wm.fresh("view","world","self")):
        return
    trains={tr["id"]:tr for tr in wm.frames["world"].get("trains",()) if tr.get("surface")==wm.surface}
    for k in bus.get("jobs",()):
        p=wm.registry.projects[k]
        if p.get("status")!="installed" or not p.get("auto_tick") or not project(p):
            continue
        if delivered(wm,p):
            p.update(status="running",started=wm.tick,produced_tick=wm.tick)
            continue
        # A remote train window can prompt an inspection but cannot certify
        # the cargo, owners or belt. Never idle waiting for the train itself.
        tr=trains.get(p.get("train_id"))
        if not tr or tr.get("manual") or tr.get("station")!=p["names"][1]:
            continue
        if (wm.visible(p["outlet"]) or dist(wm.pos,p["outlet"])>152
                or wm.tick<p.get("inspect_after",0) or not safe_shift(wm,bus,transit=True)):
            continue
        def inspect(p=p):
            p["inspect_after"]=wm.tick+4500
            return walk(wm,p["outlet"],"核对到站矿车的卸货带",34,p["id"])
        return inspect


def assignment(wm,bus):
    """Let a paid field crew finish a run without holding up a nearby rescue."""
    from faiThink.plan.progress import safe_shift
    from faiThink.skills.railway import cursor
    from faiThink.skills.freight import project
    if (wm.surface!="nauvis" or wm.me.get("remote_view") or wm.players or wm.mem.get("shared")
            or wm.mem.get("goal")!="auto" or not wm.complete or not wm.fresh("view","inv","self","world")):
        return
    for k in bus.get("jobs",()):
        p=wm.registry.projects[k]
        if not project(p):
            continue
        if p.get("held") and cursor(wm)==p["held"]:
            return p,729
        if (p.get("status") not in ("building","planned","degraded") or not safe_shift(wm,bus,transit=True)
                or bus.get("mine_crew") or bus.get("metal_crew") or bus.get("silo_crew")):
            continue
        # Reserve two minutes in a three-minute cycle. While laying the
        # actual line, avoid needless walks back to the depot between spans.
        away=dist(wm.pos,wm.local["base"])>108
        # Crossing the depot radius during a confirmed pickup should not
        # reverse the same walk back toward the mine for a logging errand.
        active=wm.mem.get("active_job",{})
        collecting=(p.get("collecting") and bus.get("current")==k and active.get("name")=="freight-build"
                    and 0<=wm.tick-active.get("last",-1800)<1200 and 0<=wm.tick-active.get("at",-9000)<7200)
        if away or collecting or (wm.tick-p.get("freight_reviewed",p["created_tick"]))%10800<7200:
            return p,726 if away or collecting else 725


def service(wm,p):
    from faiThink.skills.district import construct
    wm.mem["factory_bus"]["current"]=p["id"]
    return construct(wm,p)
