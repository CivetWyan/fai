"""Separate an outlying oil branch before its guns can disable the whole refinery."""
from math import dist

from faiThink.core.registry import position
from faiThink.planners import oil_route
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS,part,footprint
from faiThink.skills.electric import nearest_pole

OIL=oil_route.OIL
UNDER="pipe-to-ground"


def upstream(rows):
    for r in rows:
        if r["item"]=="pump":
            return
        if r["item"] in (*oil_route.PIPES,"flamethrower-turret"):
            yield r


def extent(wm,pipe):
    net=pipe and pipe.get("fluid_net")
    if net:
        return next((n.get("extent") for n in wm.view.get("fluid_networks",())
                     if n["id"]==net and OIL in n.get("fluids",())),None)


def exceeded(bounds,rows=()):
    if not bounds:
        return False
    x,y,a,b=bounds
    for r in rows:
        if r["item"]=="pump":
            break
        for i,j in footprint(r):
            x,y,a,b=min(i,x),min(j,y),max(a,i+1),max(b,j+1)
    return max(a-x,b-y)>320


def station(wm,rows,src,*,installed=False):
    """Replace a single upstream underground mouth by a pump and shorter pair."""
    if (not rows or rows[0]["item"]!="pipe" or dist(src,position(rows[0]))!=1
            or any(r["item"]=="pump" for r in rows)):
        return
    free=Site(wm)
    for i in range(1,min(6,len(rows)-1)):
        before,r,other=rows[i-1:i+2]
        if before["item"]!="pipe" or r["item"]!=UNDER or other["item"]!=UNDER:
            continue
        dx,dy=DELTAS[other["direction"]]
        at=position(r)
        def ahead(d):
            return [at[0]+dx*d,at[1]+dy*d]
        if (position(before)!=ahead(-1) or DELTAS[r["direction"]]!=(-dx,-dy)
                or position(other) not in [ahead(n) for n in range(4,11)]):
            continue
        pump=part("pump",*ahead(.5),other["direction"],fluid=OIL)
        mouth=part(UNDER,*ahead(2),r["direction"],fluid=OIL)
        cells=footprint(pump)|footprint(mouth)
        if installed:
            cells-=footprint(r)
        if not all(free.free(t) for t in cells):
            continue
        power=nearest_pole(wm,at,wm.mem.get("power",{}).get("network"))
        if not power or dist(at,power)>32 or not wm.visible(power):
            continue
        tail=[mouth,*rows[i+1:]]
        if not oil_route.audit(tail,position(mouth),position(tail[-1])):
            continue
        kit=[pump,mouth]
        try:
            electrify(wm,kit,[pump],power,forbidden=set().union(*(footprint(d) for d in rows)))
        except ValueError:
            continue
        return dict(index=i,old=r,joint=position(other),kit=kit,source=power)
