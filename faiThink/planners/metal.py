"""Hard ore and copper-science layouts, in observed Vulcanus terrain."""
import math

from faiThink.config import prototypes
from faiThink.core.registry import position
from faiThink.planners.fluids import intake, shore, tile
from faiThink.planners.site_select import Site
from faiThink.planners.vulcanus import power
from faiThink.skills.base import DELTAS, footprint, part

ORE = "tungsten-ore"
PACK = "metallurgic-science-pack"


def hard_site(wm, target, excluded=()):
    """The drill may reach beyond its own footprint. All structures stay in free chunks."""
    site = Site(wm)
    rate = prototypes()["entities"]["big-mining-drill"]
    radius = math.floor(rate["resource_searching_radius"])
    patch = {(x,y):n for r in wm.view.get("resources",[]) if r["name"]==ORE for x,y,n in r["tiles"]}
    other = {(x,y) for r in wm.view.get("resources",[]) if r["name"]!=ORE for x,y,_ in r["tiles"]}
    if not patch:
        return
    choices = []
    # Enumerate the bounding rectangle once rather than visiting each centre 169 times.
    xs,ys = zip(*patch)
    for x in range(min(xs)-radius,max(xs)+radius+1):
        for y in range(min(ys)-radius,max(ys)+radius+1):
            if (x,y) in excluded or not site.free((x,y)):
                continue
            drill = part("big-mining-drill",x+0.5,y+0.5)
            if not site.fits([drill]):
                continue
            cells = {(x+i,y+j) for i in range(-radius,radius+1) for j in range(-radius,radius+1)}
            if other & cells:
                continue
            available = sum(patch[t] for t in cells & patch.keys())
            if available<100:
                continue
            for direction,(u,v) in DELTAS.items():
                chest = part("steel-chest",x+0.5+3*u,y+0.5+3*v)
                if not site.fits([chest]):
                    continue
                score = math.dist(position(drill),target) + 0.4*math.dist(position(chest),wm.pos)
                choices.append((score-min(20,available/300),[dict(drill,direction=direction),chest]))
    if choices:
        return min(choices,key=lambda q:q[0])[1]


def copper_rows():
    """One iron-free production cell, with automatic stone removal."""
    rows = [part("foundry",0.5,6.5,recipe="molten-copper-from-lava"),
            part("foundry",0.5,0.5,recipe=PACK),
            part("pipe",-0.5,3.5,fluid="molten-copper"),
            part("steel-chest",0.5,-3.5),part("fast-inserter",0.5,-2.5,"south"),
            part("steel-chest",4.5,6.5),part("fast-inserter",3.5,6.5,"west")]
    for dx,dy in [(-1,6),(-1,0),(1,0)]:
        rows.extend([part("steel-chest",0.5+dx*4,0.5+dy),
                     part("fast-inserter",0.5+dx*3,0.5+dy,"west" if dx<0 else "east")])
    return rows


def science_plant(wm,near,source):
    """Choose a casting site between the known grid and a visible lava shore."""
    template = copper_rows()
    site = Site(wm)
    for _,pump,port in shore(site,near,"lava")[:3]:
        for ratio in (0.35,0.6,0.15):
            point = [a+ratio*(b-a) for a,b in zip(near,port)]
            rows = site.locate(template,point,margin=1,radius=34)
            if not rows or not site.fits(rows):
                continue
            dest = tile((rows[0]["x"]-1,rows[0]["y"]+3))
            pipes = intake(wm,dest,rows,"lava")
            if not pipes:
                continue
            rows.extend(pipes)
            try:
                power(wm,rows,source)
            except ValueError:
                continue
            tiles = [footprint(d) for d in rows]
            if sum(map(len,tiles))!=len(set().union(*tiles)):
                continue
            groups = [("calcite",7),("tungsten-carbide",9),("tungsten-plate",11)]
            return wm.registry.register("vulcanus-science",wm.surface,wm.tick,"metallurgy",rows,
                    recipe=PACK,product=PACK,machine=position(rows[1]),outlet=position(rows[3]),
                    tailings=position(rows[5]),inputs=[dict(item=k,pos=position(rows[n]),batch=0,low=0)
                                                     for k,n in groups],burners=[],target=10)
    raise ValueError("需要同时看清熔岩岸、供电点和浇铸工地")
