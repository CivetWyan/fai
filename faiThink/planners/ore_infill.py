"""One local seam check before placing the first drill on a remote feeder."""
from math import dist,floor

from faiThink.core.registry import position,slot_key
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.branches import foundation,outlets_to_protect,reserve
from faiThink.planners.bus_blocks import Block
from faiThink.planners.fields import DRILL,in_patch,ledger,stamp
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site


def proposal(wm,p,drills):
    fb=FaiBuild()
    area=fb._call("resource_site","site",wm.view)
    ore=p["resource"]
    patch=in_patch(area,ore,p["regional_mine"])
    if not patch:
        return
    ore_tiles={(x,y) for q in patch["resources"] if q["name"]==ore for x,y,n in q["tiles"] if n}
    def square(pos,r):
        x,y=map(floor,pos)
        return {(x+i,y+j) for i in range(-r,r+1) for j in range(-r,r+1)}
    known=set().union(*(square(position(r),2) for r in drills))
    if not ore_tiles-known:
        return []
    candidates=set().union(*(square(position(r),11) for r in drills))
    blocked={tuple(a) for a in patch.get("unknown_resources",())}
    blocked.update((x,y) for q in patch["resources"] if q["name"]!=ore for x,y,n in q["tiles"])
    blocked.update((x,y) for spots in area.get("liquids",{}).values() for x,y in spots)
    for x,y,radius in area.get("working_drills",()):
        ore_tiles-=square((x,y),radius)
    source=wm.mem["factory_bus"]
    base=foundation(wm)
    keep=reserve(source.get("spares",()))|outlets_to_protect(base,[])
    site=Site(wm)
    land={q for q in candidates-keep if site.free(q)}
    blocked.update(q for q in candidates if not wm.visible(q))
    rows=fb._call("ore_infill","extend",p["parts"],ore,ore_tiles,land,blocked)
    if not rows:
        return []
    poles=[position(r) for r in p["parts"] if r["item"] in ("medium-electric-pole","small-electric-pole")]
    active=[r for r in rows if r["item"]==DRILL]
    if not poles or not active:
        return []
    source=min(poles,key=lambda q:min(dist(q,position(r)) for r in active))
    electrify(wm,rows,active,source,forbidden=keep)
    from faiThink.plan.feed_repair import validate
    validate(wm,Block("field-extension",rows))
    return rows


def complete_seam(wm,p):
    """Revise only a pending design. Previously paid drills keep their original rating."""
    target=p.get("regional_mine")
    if (not target or p.get("field_checked") or p.get("installed") is not None or p.get("rail_project")
            or p.get("ore_source") or wm.surface!="nauvis" or p.get("kind")!="belt-mine"
            or p.get("owner")!="self" or p.get("surface")!=wm.surface or wm.players
            or wm.mem.get("shared") or wm.me.get("remote_view") or wm.mem.get("goal")!="auto"
            or not wm.complete or not wm.fresh("view","world") or dist(wm.pos,target)>48
            or p["id"] not in wm.mem.get("factory_bus",{}).get("jobs",())):
        return
    drills=[r for r in p["parts"] if r["item"]==DRILL]
    if not 1<=len(drills)<15 or any(slot_key(wm.surface,position(r)) in p.get("confirmed",{}) or
            not all(wm.visible([r["x"]+dx,r["y"]+dy]) for dx in (-11,11) for dy in (-11,11))
            for r in drills):
        return
    try:
        rows=proposal(wm,p,drills)
    except ValueError as exc:
        p["field_checked"]=dict(tick=wm.tick,issue=str(exc)[:220])
        return
    if rows is None:
        return
    p["field_checked"]=dict(tick=wm.tick,added=len(rows))
    if not rows:
        return
    p["parts"].extend(rows)
    p["bbox"]=[[fn(r[axis] for r in p["parts"]) for axis in ("x","y")] for fn in (min,max)]
    for key in ("capacity","shopping","shopping_left"):
        p.pop(key,None)
    stamp(p)
    bus=wm.mem["factory_bus"]
    bus["count"]+=len(rows)
    bus["fields"]=ledger(wm.mem)
