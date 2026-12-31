"""Small, capped builder pickups. These are sinks only, never production inputs."""
from itertools import product as pairs
from math import dist

from faiThink.core.registry import position
from faiThink.planners.bus_blocks import IRON,COPPER,GREEN,tile
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS,footprint,part,walk
from faiThink.skills.district import construct

TOOLS=("iron-gear-wheel","transport-belt","inserter")


def taps(wm,sources,*,limits,long_arm=False):
    """Find a free inserter facing the actual output. Never replace or cross a belt."""
    site=Site(wm)
    if bus:=wm.mem.get("factory_bus"):
        from faiThink.planners.branches import reserve,plate
        ports=list(bus.get("spares",[]))
        if bus.get("lanes") and "bus-production" in wm.registry.projects:
            ports.extend(plate(wm,k) for k in (IRON,COPPER))
        site.busy.update(reserve(ports))
    poles=[position(r) for p in wm.registry.projects.values() if p["surface"]==wm.surface
           for r in p["parts"] if r["item"] in ("small-electric-pole","medium-electric-pole")]
    parts=[]
    bins={}
    for product,points in sources.items():
        candidates=[]
        arms=[("inserter",1)]
        if long_arm:
            from faiThink.skills.batch import available
            if available(wm,"long-handed-inserter"):
                arms.append(("long-handed-inserter",2))
        for name,reach in arms:
            if candidates:
                break
            for (x,y), (face,(u,v)) in pairs(sorted(points), DELTAS.items()):
                dx,dy=reach*u,reach*v
                arm=part(name,x-dx+.5,y-dy+.5,face)
                sink=part("wooden-chest",x-2*dx+.5,y-2*dy+.5,limit=limits[product])
                if not site.fits([arm,sink]):
                    continue
                extra=[]
                if not any(max(abs(a-arm["x"]),abs(b-arm["y"]))<=2 for a,b in poles):
                    cells=[part("small-electric-pole",arm["x"]+i,arm["y"]+j)
                           for i in range(-2,3) for j in range(-2,3)]
                    pole=next((r for r in cells if site.fits([arm,sink,r]) and
                               any(dist(position(r),a)<=7.5 for a in poles)),None)
                    if not pole:
                        continue
                    extra.append(pole)
                candidates.append((len(extra),dist(position(arm),wm.pos),sink,arm,extra))
        if not candidates:
            raise ValueError(f"自用建材 {product} 取料点缺少可接电的两格空地")
        _,_,sink,arm,extra=min(candidates,key=lambda c:c[:2])
        bins[product]=dict(pos=position(sink),arm=len(parts)+1,index=len(parts),limit=limits[product])
        parts.extend([sink,arm,*extra])
        for d in [sink,arm,*extra]:
            site.busy.update(footprint(d))
        poles.extend(map(position,extra))
    return parts,bins


def circuit_stock(wm):
    """Build one optional capped tap while at the green line. Never wait for it."""
    pid="builder-circuits"
    bus=wm.mem["factory_bus"]
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or
            "blue" not in bus.get("stages",{}) or wm.tick<bus.get("chip_retry",0)):
        return
    p=wm.registry.projects.get(pid)
    if p and p["status"] in ("installed","running"):
        return
    key="electronic-circuit"
    if not p:
        line=wm.registry.projects.get("bus-"+GREEN,{})
        if not line.get("produced_tick"):
            return
        cells=set().union(*(footprint(r) for r in line["parts"] if r.get("recipe")==key))
        if not cells or not all(wm.visible(q) for q in cells) or min(dist(q,wm.pos) for q in cells)>60:
            return
        try:
            rows,bins=taps(wm,{key:cells},limits={key:1},long_arm=True)
        except ValueError:
            bus["chip_retry"]=wm.tick+36000
            return
        p=wm.registry.register(pid,wm.surface,wm.tick,"pickup",rows,bins=bins,
                               transport="belt",label="施工用电路板",anchor=position(rows[0]))
    if wm.visible(p["anchor"]) and dist(p["anchor"],wm.pos)<65:
        if step:=construct(wm,p):
            bus["current"]=pid
            return step


def sources(wm,materials):
    if materials:
        trunk=wm.registry.projects["bus-production"]
        return {item:{tile(position(r)) for r in trunk["parts"] if r.get("material")==item
                      and r["item"]=="transport-belt"} for item in (IRON,COPPER)}
    line=wm.registry.projects["bus-"+GREEN]
    return {item:set().union(*(footprint(r) for r in line["parts"] if r.get("recipe")==item))
            for item in TOOLS}


def commission(wm,materials):
    pid="bus-materials" if materials else "bus-tools"
    p=wm.registry.projects.get(pid)
    if not p:
        points=sources(wm,materials)
        cells=set().union(*points.values())
        if not cells or any(not v for v in points.values()):
            raise ValueError("缺少可取料的总线或组装机")
        if not all(wm.visible(c) for c in cells):
            center=[sum(v)/len(cells) for v in zip(*cells)]
            return False,walk(wm,center,"定位建材支线",project=pid)
        limits={IRON:3,COPPER:2} if materials else {k:1 for k in TOOLS}
        parts,bins=taps(wm,points,limits=limits)
        p=wm.registry.register(pid,wm.surface,wm.tick,"pickup" if materials else "mall",parts,
               bins=bins,transport="belt",label="施工取料点",anchor=position(parts[0]))
    if (not materials and "blue" in wm.mem["factory_bus"].get("stages",{}) and not wm.players and
            not wm.mem.get("shared") and p.get("transport")=="belt"):
        # A long branch can need hundreds of belts before the next trip home.
        # Increase the existing chest bar, preserving its unit and its contents.
        for item,limit in (("transport-belt",3),("iron-gear-wheel",2),("inserter",2)):
            slot=p.get("bins",{}).get(item)
            if not slot or slot.get("limit",1)>=limit or "index" not in slot:
                continue
            row=p["parts"][slot["index"]]
            if (row["item"]=="wooden-chest" and position(row)==slot["pos"] and
                    wm.visible(slot["pos"]) and wm.registry.owns(wm.surface,wm.at(slot["pos"]))):
                row["limit"]=slot["limit"]=limit
                p["status"]="building"
    if p["status"] in ("building","degraded"):
        return False,construct(wm,p)
    return True,None
