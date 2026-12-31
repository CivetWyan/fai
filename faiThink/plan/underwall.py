"""Plan short underground links at a wall, including space for its outward teeth."""
from math import dist
from faiThink.core.registry import position,slot_key
from faiThink.skills.base import DELTAS,direction
from faiThink.planners.rail_conversion import BELT,replace_span
from faiThink.plan.rail_conversion import passage,UNDER

FAST="fast-underground-belt"


def design(wm,key,r,*,gun=False):
    q=position(r)
    x,y=q
    dx,dy=DELTAS[r["face"]]
    if gun:
        x-=9*dx
        y-=9*dy
    mid=wm.registry.owned.get(slot_key(wm.surface,[x,y]),{})
    if mid.get("name")!=BELT:
        return
    link=wm.registry.projects.get(mid.get("project"),{})
    if (link.get("surface")!=wm.surface or link.get("owner")!="self" or link.get("transport")!="belt"
            or link.get("status") in ("abandoned","retired") or link.get("retired_units")):
        return
    face=next((f for f in DELTAS if direction(f)==mid.get("dir")),None)
    if not face or DELTAS[face] not in ((dx,dy),(-dx,-dy)):
        return
    fast=not gun and "logistics-2" in wm.done
    # Inset -9 with three gun tiles. At the wall also bypass all four
    # offsets of the checkerboard with the mouths at -1 and +6.
    offsets=range(-2,3) if gun else range(-1,7 if fast else 2)
    marks=[[x+i*dx,y+i*dy] for i in offsets]
    if DELTAS[face]!= (dx,dy):
        marks.reverse()
    owned=[wm.registry.owned.get(slot_key(wm.surface,a),{}) for a in marks]
    if not all(e.get("project")==link["id"] and e.get("name")==BELT
               and e.get("dir")==direction(face) and e.get("unit") for e in owned):
        return
    span=dict(marks=marks,direction=face,link=link["id"],units=[e["unit"] for e in owned],
              underground=FAST if fast else UNDER,district=key,wall=q,layer="gun" if gun else "wall")
    try:
        replace_span(link["parts"],span)
    except ValueError:
        return
    return span


def scan(wm,key,outline):
    spans=[]
    for r in outline["parts"]:
        if r["layer"]!="wall":
            continue
        for gun in (False,True):
            if span:=design(wm,key,r,gun=gun):
                spans.append(span)
    return spans


def propose(wm,bus,key):
    from faiThink.plan.fortification import resident,can_work
    if (not resident(wm) or not wm.complete or not wm.fresh("view","inv","world","self")
            or wm.mem.get("decision_stop")):
        return
    work=bus.get("wall_crossing")
    if not work:
        zone=bus["enclosures"][key]
        if wm.queued or not wm.stock["stone-wall"]:
            return
        candidates=[]
        for mark in zone.get("crossings",()):
            distance=dist(wm.pos,mark["wall"])
            if (mark.get("retry",0)>wm.tick or mark.get("installed") or not can_work(wm,mark["wall"])
                    or mark["layer"]=="gun" and not zone.get("sealed") and not zone.get("tap")):
                continue
            # Close almost-complete faces first. A farther crossing can
            # wait for a later trip if there is open wall to build here.
            if distance>60 and sum(zone.get("gaps",{}).values())>len(zone["crossings"]):
                continue
            candidates.append((mark["layer"]!="wall",distance,mark))
        if not candidates:
            return
        span=min(candidates,key=lambda row:row[:2])[2]
        work=dict(id="fence-materials",span=span)
        bus["wall_crossing"]=work
    span=work["span"]
    if not work.get("changing") and (span["district"]!=key or not can_work(wm,span["wall"])):
        bus.pop("wall_crossing",None)
        return
    try:
        step=passage(wm,bus,work,span)
    except ValueError:
        if not work.get("changing"):
            span.update(retry=wm.tick+3600)
            bus.pop("wall_crossing",None)
        raise
    if span.get("installed"):
        zone=bus["enclosures"][span["district"]]
        zone.setdefault("passages",[]).append(dict(pos=span["wall"],tick=wm.tick,layer=span["layer"]))
        zone.pop("obstacles",None)
        zone.pop("destination",None)
        bus.pop("wall_crossing",None)
        bus["fence_audit"]=wm.tick-900
    elif not work.get("changing") and not step and not wm.queued:
        bus.pop("wall_crossing",None)
    return step
