"""Site a continuous wall and four staggered rows inside an oil battery's firing arc."""
from math import dist, floor

from faiThink.core.registry import contents, position, slot_key
from faiThink.planners.flame import TURRET
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, direction, part

WALL="stone-wall"


def axis(line):
    towers=[r for r in line["parts"] if r["item"]==TURRET]
    if not towers:
        return
    face=towers[0]["direction"]
    if face not in DELTAS or any(r["direction"]!=face for r in towers):
        return
    center=[sum(r[k] for r in towers)/len(towers) for k in ("x","y")]
    return center,DELTAS[face]


def armed(wm,line):
    """Check all turret identities, orientation and actual fuel at the site."""
    for r in line["parts"]:
        if r["item"]!=TURRET:
            continue
        pos=position(r)
        gun=wm.at(pos,TURRET)
        if (not gun or not wm.registry.owns(wm.surface,gun)
                or wm.registry.owned[slot_key(wm.surface,pos)]["project"]!=line["id"]
                or gun.get("dir")!=direction(r["direction"]) or not contents(gun,"fluid")[line["oil"]]):
            return False
    return True


def layout(center,face,depth,half=8):
    """A clear lane separates the solid line from the first row of teeth."""
    u,v=face
    x,y=center
    def point(i,d):
        return [floor(x+d*u+(i+.5)*v)+.5,floor(y+d*v+(i+.5)*u)+.5]
    layers=[[point(i,depth) for i in range(-half,half)]]
    for row in range(4):
        layers.append([point(i,depth+2+row) for i in range(-half+row%2,half,2)])
    return layers


def plan(wm,line,*,hub=None):
    """Reserve a complete line. Reject an obstructed or enclosed approach instead of filling holes."""
    from faiThink.planners.branches import foundation,outlets_to_protect,reserve
    if not axis(line) or not armed(wm,line):
        return
    center,face=axis(line)
    # A robot project may collect bricks while a fire dies out. Final paste
    # still checks may_build on every wall cell, including all active fires.
    site=Site(wm,plan_after_fire=hub is not None)
    risks=list(wm.local.get("nests",{}).values())
    # Keep walkers outside the normal avoidance circle. A construction
    # robot may work inside it only when the whole wall stays clear of
    # known worms and is covered by this particular construction network.
    if hub is not None:
        if (hub.get("name")!="roboport" or not wm.registry.owns(wm.surface,hub)
                or not hub.get("construction_radius") or not line.get("workshop_spur")):
            return
        site.risks=[]
    else:
        site.risks=[n["pos"] for n in risks]
    bus=wm.mem.get("factory_bus",{})
    if bus.get("surface")==wm.surface and "lanes" in bus:
        site.busy.update(reserve(bus.get("spares",())))
        site.busy.update(outlets_to_protect(foundation(wm),[]))
    def cell(q):
        return tuple(map(floor,q))
    walls={cell(e["pos"]) for e in wm.registry.local(wm.surface,WALL)
           if wm.registry.projects.get(e["project"],{}).get("owner")=="self"
           and wm.registry.owns(wm.surface,wm.at(e["pos"],WALL))}
    resources={(x,y) for patch in wm.view.get("resources",()) for x,y,*_ in patch.get("tiles",())}
    def free(q):
        return (cell(q) not in resources and site.free(cell(q))
                and wm.tile(q,"resource_grid") in (".","?"))

    best=None
    for half in (8,7,6):
        for depth in ((9,8,7) if hub is not None else (9,10,8,11,12,13)):
            rows=layout(center,face,depth,half)
            if hub is not None:
                if any(max(abs(x-y) for x,y in zip(q,hub["pos"]))>hub["construction_radius"]-1
                       for row in rows for q in row):
                    continue
                def keep_clear(n):
                    name=n.get("name","")
                    if name.endswith("-spawner"):
                        return 26
                    return {"small-worm-turret":25.5,"medium-worm-turret":31,
                            "big-worm-turret":39}.get(name,50)
                if any(dist(q,n["pos"])<=keep_clear(n) for n in risks if dist(n["pos"],center)<86
                       for row in rows for q in row):
                    continue
            existing=[q for row in rows for q in row if cell(q) in walls]
            if not all(cell(q) in walls or free(q) for row in rows for q in row):
                continue
            u,v=face
            # Inside maintenance lane and two bypasses for the character.
            left,right=rows[0][0],rows[0][-1]
            gates=[[x+d*u+s*v,y+d*v+s*u] for (x,y),s in ((left,-1),(right,1)) for d in range(-2,7)]
            lane=[[x-2*u,y-2*v] for x,y in rows[0]]
            if not all(free(q) for q in gates+lane):
                continue
            # Empty cells of the comb must also remain open, or adjacent
            # old walls and other machines would turn it into a solid block.
            gaps=[[x+d*u,y+d*v] for i,(x,y) in enumerate(rows[0])
                  for d in range(1,6) if d==1 or i%2!=d%2]
            if not all(free(q) for q in gaps):
                continue
            parts=[part(WALL,*q,rank=i) for i,row in enumerate(rows) for q in row if cell(q) not in walls]
            score=(len(existing),half,-abs(depth-9))
            if parts and (best is None or score>best[0]):
                best=score,dict(parts=parts,shared_walls=existing,center=center,face=list(face),
                                reserved_cells=[list(cell(q)) for q in gates+lane+gaps],
                                depth=depth,width=2*half,flame_wall=line["id"])
    return best[1] if best else None
