"""Heated bootstrap on a connected part of the ice, before a larger district fits."""
import math

from faiThink.core.registry import position
from faiThink.planners.site_select import Site, spiral
from faiThink.skills.base import footprint, part
from faiThink.skills.frontier import reachable

ICEBERGS=("lithium-iceberg-big","lithium-iceberg-huge")
CRYO="cryogenic-plant"
PACK="cryogenic-science-pack"
PLATE="lithium-plate"


def power_parts():
    # Tile origin is the top-left of the exchanger. The west-facing
    # melter's first output abuts its west water inlet. No cold pipe gaps.
    rows=[part("heating-tower",1.5,4.5),
          part("heat-exchanger",1.5,1),part("steam-turbine",1.5,-2.5),
          part("chemical-plant",-1.5,.5,"west",recipe="ice-melting",block="melt"),
          part("substation",-2,4),
          part("steel-chest",4.5,3.5),part("fast-inserter",3.5,3.5,"east"),
          part("steel-chest",-4.5,-.5),part("fast-inserter",-3.5,-.5,"west")]
    spine=[(x,2) for x in range(-4,4)]+[(3,y) for y in range(-1,2)]+[(-4,1),(-4,0)]
    rows += [part("heat-pipe",x+.5,y+.5) for x,y in spine]
    rows += [part("solar-panel",x+1.5,y+1.5) for x,y in ((-3,-4),(-6,-4),(-6,3),(-3,5))]
    return rows


def place_on_ice(wm,template,near,*,radius=46):
    site=Site(wm)
    within=reachable(wm)
    tiles={c for d in template for c in footprint(d)}
    if len(tiles)!=sum(len(footprint(d)) for d in template):
        raise ValueError("冰面工区存在重叠占地")
    x,y=map(math.floor,near)
    for dx,dy in spiral(radius):
        a,b=x+dx,y+dy
        if all((a+i,b+j) in within and site.free((a+i,b+j))
               and wm.tile([a+i,b+j],"resource_grid") in (".","?") for i,j in tiles):
            return [dict(d,x=d["x"]+a,y=d["y"]+b) for d in template]
    return []


def heat(wm):
    rows=place_on_ice(wm,power_parts(),wm.local["base"])
    if not rows:
        return
    return wm.registry.register("aquilo-core",wm.surface,wm.tick,"preheat",rows,
                hot=position(rows[0]),pole=position(rows[4]),melt=position(rows[3]),
                engine=position(rows[2]),fuel_box=position(rows[5]),ice_box=position(rows[7]))


def furnace(wm,core):
    rows=place_on_ice(wm,[part("steel-furnace",0,0)],core["hot"],radius=20)
    if not rows:
        raise ValueError("没有可达的冰面炉位")
    return wm.registry.register("aquilo-smelt",wm.surface,wm.tick,"ice-cell",rows,
                                machine=position(rows[0]),product=PLATE)


def workshop(wm,core):
    rows=[part("assembling-machine-2",.5,.5,recipe=CRYO)]
    occupied={cell for d in core["parts"] for cell in footprint(d) if d["item"]=="heat-pipe"}
    site=Site(wm)
    choices=[]
    for x,y in sorted(occupied):
        for dx,dy in ((2,0),(-2,0),(0,2),(0,-2)):
            d=dict(rows[0],x=x+dx+.5,y=y+dy+.5)
            dist=max(abs(a-b) for a,b in zip(position(d),core["pole"]))
            if dist<=8 and site.fits([d]):
                choices.append((dist,x,y,dx,dy,d))
    if not choices:
        raise ValueError("供热干线旁没有可通电的车间位置")
    d=min(choices)[-1]
    return wm.registry.register("aquilo-maker",wm.surface,wm.tick,"ice-cell",[d],
                                machine=position(d),product=CRYO)
