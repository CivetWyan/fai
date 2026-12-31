"""Put private repair coverage behind a damaged front, within reach of the most original ghosts."""
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.planners.fire_path import exposed,firing_arcs
from faiThink.planners.site_select import Site,spiral
from faiThink.skills.base import footprint,part

PRIMARY="robot-port-1"
PREFIX="workshop-port-"
BOX="passive-provider-chest"
PORT="roboport"
# Spares are construction materials only. Never restock fuel, science,
# weapons, factory ingredients, cargo or the silo by hand.
SPARES=("transport-belt","pipe","pipe-to-ground","small-electric-pole","medium-electric-pole",
        "underground-belt","splitter","inserter","fast-inserter","long-handed-inserter",
        "assembling-machine-2","steel-furnace","chemical-plant","burner-inserter","stone-wall")


def distance(a,b):
    return max(abs(a[0]-b[0]),abs(a[1]-b[1]))


def losses(wm):
    """Only previously installed parts of private factories, never new plans or retired miners."""
    for pid,p in wm.registry.projects.items():
        if (p.get("owner")!="self" or p.get("surface")!="nauvis" or not p.get("missing_units")
                or p.get("status")=="abandoned" or not p.get("installed") or p.get("freight")
                or not (p.get("transport")=="belt" or p.get("kind")=="flame" or p.get("robot_wall"))):
            continue
        for r in p["parts"]:
            if r["item"] not in SPARES:
                continue
            pos=position(r)
            key=slot_key("nauvis",pos)
            if (key in p["missing_units"] and key not in wm.registry.owned
                    and p.get("confirmed",{}).get(key)==r["item"] and key not in p.get("dry_slots",{})
                    and dist(wm.local["base"],pos)<177):
                yield pid,r,key


def demand(wm):
    hubs=[p["hub"] for p in wm.registry.projects.values() if p.get("kind")=="logistics" and
          p.get("hub") and p.get("surface")=="nauvis" and p.get("status")!="abandoned"]
    primary=wm.registry.projects[PRIMARY]
    record=wm.registry.owned.get(slot_key(wm.surface,primary["hub"]),{})
    radius=min(54,(record.get("construction_radius") or 55)-1)
    sites=[]
    for pid,r,_ in losses(wm):
        pt=position(r)
        if any(distance(pt,h)<=radius for h in hubs):
            continue
        valuable=pid.startswith(("bus-processing-unit","bus-rocket-","bus-low-density-structure",
                                 "bus-regional-station","bus-processor-circuits","flame-"))
        sites.append((pt,1+int(valuable)+int(r["item"] not in ("transport-belt","pipe"))))
    if len(sites)<55:
        return
    base=wm.local["base"]
    # Search the covered square, not a centroid in the no-man's-land
    # between two groups of destroyed machines.
    best=None
    for i in range(-96,97,8):
        for j in range(-96,97,8):
            q=[round(base[0])+i,round(base[1])+j]
            if any(distance(q,h)<61 for h in hubs) or dist(q,base)>112:
                continue
            weights=[weight for (x,y),weight in sites if abs(x-q[0])<=radius-4 and abs(y-q[1])<=radius-4]
            if len(weights)<48:
                continue
            score=sum(weights)-dist(q,base)*.3
            if not best or score>best[0]:
                best=score,q
    if best:
        return best[1],radius,sites,hubs


def layout(wm,request):
    target,radius,sites,hubs=request
    main=wm.mem.get("power",{}).get("network")
    if not main or not wm.visible(target):
        return
    poles=[e for e in wm.registry.local("nauvis") if e["name"] in
           ("medium-electric-pole","small-electric-pole","substation") and e.get("electric_net")==main
           and dist(e["pos"],target)<43 and wm.registry.owns(wm.surface,wm.at(e["pos"],e["name"]))]
    if not poles:
        return
    site=Site(wm)
    arcs=firing_arcs(wm)
    hostile=[e[2:4] for e in wm.view.get("enemies",()) if e[1] in ("unit","turret","unit-spawner")]
    risks=[h["pos"] for h in wm.local.get("breaches",()) if h.get("lost",0)>=5 and 0<=wm.tick-h["tick"]<54000]
    options=[]
    for dx,dy in spiral(26):
        x,y=target[0]+dx,target[1]+dy
        q=[x,y]
        if (not site.free((x,y)) or not wm.visible([x-3,y-3]) or not wm.visible([x+3,y+3])
                or any(distance(q,h)<56 for h in hubs) or exposed(q,arcs,5)
                or any(dist(q,h)<41 for h in hostile) or any(dist(q,h)<15 for h in risks)):
            continue
        hub=part(PORT,x,y)
        if not site.fits([hub]):
            continue
        weights=[wt for pt,wt in sites if distance(q,pt)<=radius]
        if len(weights)<40:
            continue
        src=min(poles,key=lambda e:dist(q,e["pos"]))
        if dist(q,src["pos"])>10:
            continue
        # Both chests must be within one reach of the port, with an
        # accessible rear aisle. No new belt, fluid or rail crossing.
        for u,v in ((-1,0),(1,0),(0,1),(0,-1)):
            box=[x+2.5*u+.5*v,y+2.5*v+.5*u]
            storage=[x+2.5*u-.5*v,y+2.5*v-.5*u]
            parts=[hub,part(BOX,*box),part("storage-chest",*storage)]
            if (not site.fits(parts) or any(wm.tile(c,"resource_grid") not in (".","?")
                                           for r in parts for c in footprint(r))
                    or not site.free((int(x+3*u),int(y+3*v)))):
                continue
            score=sum(weights)-dist(q,target)*.45-dist(box,wm.local["base"])*.1
            options.append((score,parts,src,len(weights)))
            break
    for _,parts,src,count in sorted(options,key=lambda row:-row[0])[:5]:
        # Use existing live coverage when possible. Otherwise bring in a
        # medium pole (no dependency on cutting trees during recovery).
        point=src["pos"]
        spans={"small-electric-pole":2.5,"medium-electric-pole":3.5,"substation":9}
        if any(distance([x+.5,y+.5],point)<spans[src["name"]] for x,y in footprint(parts[0])):
            return parts,count
        from faiThink.planners.power_poles import electrify
        try:
            electrify(wm,parts,parts[:1],point)
        except ValueError:
            continue
        for r in parts[3:]:
            r["item"]="medium-electric-pole"
        if len(parts)<=5:
            return parts,count
