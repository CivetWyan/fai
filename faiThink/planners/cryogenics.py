"""Fit a standalone heated district to a real vent and shoreline on Aquilo."""
import math
from collections import Counter

from faiThink.core.registry import position
from faiThink.planners.aquilo import CRYO, PACK, power_parts
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, footprint, part
from faiThink.skills.paving import ICE, OCEAN, SOLID, ground
from faiThink.skills.power import rotate

VENT="fluorine-vent"
FACES=tuple(DELTAS)


def chain(depth=2):
    """Tile coordinates relative to a pumpjack. All three plants share facing.
    The first cold-fluid inlet is directly against the corresponding outlet
    of the preceding plant. The spent fluid has its own heated buffer.
    """
    def at(name,x,y,face="north",**kwargs):
        return part(name,x+.5,y+.5,face,**kwargs)
    rows=[
        at("pumpjack",0,0,role="well"),
        at("chemical-plant",4,0,"south",recipe="ammoniacal-solution-separation",role="split"),
        at("offshore-pump",5,depth,"south",role="sea"),
        at(CRYO,3,-4,recipe="fluoroketone",role="synthesis"),
        at(CRYO,3,-9,recipe="fluoroketone-cooling",role="cooling"),
        at(CRYO,3,-14,recipe=PACK,role="machine"),
        at("fast-inserter",0,-14,"east"),
        at("steel-chest",-1,-14,role="outlet"),
        part("substation",7,-7,role="pole")]
    rows.extend(at("pipe",5,y) for y in range(2,depth))
    rows.extend(at("pipe",1,-17-i) for i in range(5))
    trace={(0,j) for j in range(-21,-1) if j!=-14}
    trace.update({(-1,-13),(-2,-13),(-2,-14),(-2,-15),(-1,-15)})
    trace.update({(-1,-2),(-2,-2),(-2,-1),(-2,0),(-2,1),(-2,2),
                  (-1,2),(0,2),(1,2),(2,2),(2,1),(2,0)})
    if depth>2:
        trace.add((3,2))
        trace.update((4,y) for y in range(2,depth))
    rows.extend(at("heat-pipe",*c) for c in sorted(trace))
    return rows


def district(depth):
    rows=chain(depth)
    # Translate a second copy of the validated heat source to the west.
    # A gap between the two districts accommodates a walking aisle.
    base=power_parts()
    for i,role in {0:"hot",2:"engine",3:"melt",4:"generator_pole",5:"fuel_box",7:"ice_box"}.items():
        base[i]["role"]=role
    rows.extend(dict(d,x=d["x"]-7,y=d["y"]-11) for d in base)
    rows.extend(part("heat-pipe",x+.5,-8.5) for x in range(-3,0))
    return rows


def at_vent(point,turns,depth):
    x,y=point
    def transform(d):
        dx,dy=rotate((d["x"]-.5,d["y"]-.5),turns)
        face=FACES[(FACES.index(d["direction"])+turns)%4]
        return dict(d,x=x+dx,y=y+dy,direction=face)
    return [transform(d) for d in district(depth)]


def vents(wm):
    for r in wm.view.get("resources",[]):
        if r["name"]==VENT:
            for x,y,n,*_ in r["tiles"]:
                if n>0:
                    yield x+.5,y+.5


def seaward(wm,vent,turns,depth):
    x,y=map(math.floor,vent)
    for i in (4,5,6):
        dx,dy=rotate((i,depth+1),turns)
        code=wm.tile([x+dx,y+dy],"fluid_grid")
        if wm.view["fluid_legend"].get(code)!="ammoniacal-solution":
            return False
    return True


def choose(wm):
    site=Site(wm)
    solids=SOLID|ICE
    choices=[]
    for vent in vents(wm):
        for turns in range(4):
            for depth in range(2,17):
                if not seaward(wm,vent,turns,depth):
                    continue
                rows=at_vent(vent,turns,depth)
                use=Counter(c for d in rows for c in footprint(d))
                if max(use.values())!=1:
                    raise ValueError("低温厂区占地重叠")
                if any(c in site.busy or ground(wm,c) not in solids|OCEAN or
                       wm.tile(c) not in (".","w","#") for c in use):
                    continue
                wet=sum(ground(wm,c) in OCEAN for c in use)
                blocked=sum(wm.tile(c)=="#" for c in use)
                score=wet*3+blocked+depth+math.dist(vent,wm.pos)*.1
                choices.append((score,vent,turns,depth,rows,wet))
                break
    if not choices:
        return
    _,vent,turns,depth,rows,wet=min(choices)
    roles={d["role"]:position(d) for d in rows if "role" in d}
    x,y=map(math.floor,vent)
    paving=[[x+i,y+j] for i,j in (rotate((a,depth),turns) for a in (4,6))]
    return wm.registry.register("aquilo-science",wm.surface,wm.tick,"science",rows,
                 product=PACK,target=5,turns=turns,depth=depth,paving=paving,platforms=wet,**roles)
