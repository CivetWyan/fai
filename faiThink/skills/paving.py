"""Lay a floor on Aquilo or fill an observed water tile on an owned perimeter."""
import math

from faiThink.skills.base import Step, footprint, walk

SOLID = {"concrete","refined-concrete","hazard-concrete-left","hazard-concrete-right",
         "refined-hazard-concrete-left","refined-hazard-concrete-right"}
ICE = {"ice-platform","ice-rough","ice-smooth","snow-patchy","snow-lumpy","snow-crests","snow-flat"}
OCEAN = {"ammoniacal-ocean","ammoniacal-ocean-2","brash-ice"}


def ground(wm,cell):
    return wm.view.get("ground_legend",{}).get(wm.tile(cell,"ground"))


def coverage(p):
    cells=set(map(tuple,p.get("paving",())))
    for d in p["parts"]:
        cells.update(footprint(d))
    return cells


def brush(x,y,size):
    r=size//2
    a,b=math.floor(x),math.floor(y)
    return {(i,j) for i in range(a-r,a+r+1) for j in range(b-r,b+r+1)}


def water(wm,cell):
    return (wm.surface=="nauvis" and wm.tile(cell)=="w"
            and ground(wm,cell) in {"water","deepwater","water-green","deepwater-green","water-shallow","water-mud"})


def wall_site(wm,step):
    """No area brush, unseen water or service buildings on a defensive crossing."""
    from faiThink.social.ownership import may_build
    from faiThink.plan.fortification import resident
    a=step.args
    p=wm.registry.projects.get(step.project) or {}
    loc=[a.get("x"),a.get("y")]
    zones=wm.mem.get("factory_bus",{}).get("enclosures",{})
    z=zones.get(p.get("perimeter"),{})
    if (not resident(wm) or not wm.complete or not wm.fresh("view","inv","self")
            or p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("status")=="abandoned"
            or not z or z.get("blocked") or p.get("outline")!=z.get("bounds")
            or a.get("size")!=1 or a.get("item")!="landfill" or not wm.stock["landfill"] or "landfill" not in wm.done
            or not all(type(c) in (int,float) and c%1==.5 for c in loc)
            or step.expect!={"kind":"floor","pos":loc}
            or not water(wm,loc) or wm.at(loc,ghosts=True)):
        return False
    cell=tuple(map(math.floor,loc))
    return may_build(wm,{cell}) and any(cell in footprint(row) and row.get("layer") in ("wall","teeth","gun","oil")
                                          for row in p["parts"])


def fill_water(wm,p,row):
    from faiThink.skills.logistics_self import supply
    if "landfill" not in wm.done or not p.get("perimeter") or wm.surface!="nauvis":
        return
    for x,y in sorted(footprint(row)):
        pos=[x+.5,y+.5]
        if not water(wm,pos):
            continue
        if not wm.stock["landfill"]:
            if not wm.queued["landfill"]:
                return supply(wm,{"landfill":1},p["id"])[1]
            return
        step=Step("place_tile",dict(item="landfill",x=pos[0],y=pos[1],size=1),
                  dict(kind="floor",pos=pos),p["id"],"只填补已核实的防线水面缺口")
        if wall_site(wm,step):
            return step


def permitted(wm,step):
    if step.args.get("item")=="landfill":
        return wall_site(wm,step)
    from faiThink.social.ownership import may_build
    p=wm.registry.projects.get(step.project)
    if (not p or p["surface"]!=wm.surface or wm.surface!="aquilo" or wm.players or
            wm.mem.get("shared") or not wm.complete or p["owner"]!="self" or
            not wm.fresh("view","inv","self") or wm.me.get("remote_view")):
        return False
    a=step.args
    if a.get("size") not in (1,3,5) or a.get("item") not in ("concrete","ice-platform"):
        return False
    if a["x"]%1!=.5 or a["y"]%1!=.5 or step.expect!={"kind":"floor","pos":[a["x"],a["y"]]}:
        return False
    allowed=OCEAN if a["item"]=="ice-platform" else ICE
    cells=brush(a["x"],a["y"],a["size"])
    return (cells<=coverage(p) and wm.stock[a["item"]]>=len(cells) and may_build(wm,cells)
            and all(ground(wm,c) in allowed and wm.tile(c) in (".","w") for c in cells))


def observed(wm,step):
    a=step.args
    if a["item"]=="landfill":
        return (wm.surface=="nauvis" and wm.complete and a.get("size")==1
                and wm.tile([a["x"],a["y"]])=="." and ground(wm,[a["x"],a["y"]])=="landfill")
    allowed=ICE if a["item"]=="ice-platform" else {"concrete"}
    return wm.complete and wm.surface=="aquilo" and all(
        ground(wm,c) in allowed for c in brush(a["x"],a["y"],a["size"]))


def pave(wm,p):
    if p.get("paved") and p["status"]!="degraded":
        return True,None
    todo=set()
    for c in coverage(p):
        if not wm.visible(c):
            return False,walk(wm,[c[0]+.5,c[1]+.5],"勘察冰面",project=p["id"])
        tile=ground(wm,c)
        if tile not in SOLID and not ((p.get("bridge") or list(c) in p.get("access",())) and tile in ICE):
            todo.add(c)
    if not todo:
        p["paved"]=wm.view["t"]
        return True,None
    possible=[]
    for x,y in sorted(todo):
        if ground(wm,(x,y)) in OCEAN:
            name="ice-platform"
        elif ground(wm,(x,y)) in ICE:
            name="concrete"
        else:
            raise ValueError("不能在未知地面铺地")
        for size in (5,3,1):
            if size>1 and p.get("bridge"):
                continue
            area=brush(x+.5,y+.5,size)
            if not (area<=todo and all(ground(wm,c) in (OCEAN if name=="ice-platform" else ICE)
                                      for c in area)):
                continue
            if wm.stock[name]>=len(area):
                possible.append((-size,math.dist(wm.pos,(x+.5,y+.5)),x,y,name))
                break
    if not possible:
        raise ValueError("冰平台或混凝土不足")
    size,_,x,y,name=min(possible)
    step=Step("place_tile",dict(item=name,x=x+.5,y=y+.5,size=-size),
              dict(kind="floor",pos=[x+.5,y+.5]),p["id"],"铺设冰面地基")
    return False,step
