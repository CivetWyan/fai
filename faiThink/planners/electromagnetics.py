"""Island-sized chemical cells. Every feed is a dedicated, owned buffer."""
import math

from faiThink.core.registry import position
from faiThink.planners.fluids import intake
from faiThink.planners.vulcanus import power
from faiThink.planners.site_select import Site, spiral
from faiThink.skills.base import DELTAS, footprint, part
from faiThink.skills.batch import cell_parts
from faiThink.skills.power import rotate

PLATE = "holmium-plate"
EM = "electromagnetic-plant"
ORE = "holmium-ore"
PACK = "electromagnetic-science-pack"


def install(wm, pid, rows, feeds, machine, outlet, near, *, target=None):
    site = Site(wm)
    plan = site.locate(rows,near,radius=46,margin=1,land_only=False)
    if not plan:
        plan = site.locate(rows,near,radius=48,land_only=False)
    if not plan or not site.fits(plan):
        raise ValueError("需要更多已勘探的雷神星陆地")
    return register(wm,pid,plan,feeds,machine,outlet,target)


def register(wm,pid,plan,feeds,machine,outlet,target=None):
    product = plan[machine]["recipe"]
    specs = [dict(item=n,low=1,batch=0,pos=position(plan[i])) for n,i in feeds]
    return wm.registry.register(pid,wm.surface,wm.tick,"batch",plan,product=product,
           recipe=product,machine=position(plan[machine]),outlet=position(plan[outlet]),
           burners=[],inputs=specs,**(dict(target=target) if target else {}))


def plates(wm,near):
    # All three machines face north. One short pipe at each interface, no shared water.
    rows = [part("chemical-plant",.5,.5,recipe="ice-melting"),
            part("pipe",-.5,2.5,fluid="water"),
            part("chemical-plant",.5,4.5,recipe="holmium-solution"),
            part("pipe",-.5,6.5,fluid="holmium-solution"),
            part("assembling-machine-2",-.5,8.5,recipe=PLATE),
            part("steel-chest",-3.5,8.5),part("inserter",-2.5,8.5,"east")]
    feeds=[]
    for name,y in [("ice",.5),(ORE,3.5),("stone",5.5)]:
        feeds.append((name,len(rows)))
        rows.extend([part("steel-chest",-2.5,y),part("inserter",-1.5,y,"west")])
    rows += [part("medium-electric-pole",1.5,2.5),part("medium-electric-pole",1.5,6.5),
             part("medium-electric-pole",-2.5,6.5),part("lightning-rod",.5,2.5),
             part("lightning-rod",1.5,9.5)]
    rows.extend(part("accumulator",x,y) for x in (3,5) for y in (1,3,5,7))
    return install(wm,"fulgora-plates",rows,feeds,4,5,near)


def maker(wm,near):
    rows,_,feeds = cell_parts(EM,"assembling-machine-2",1)
    out = len(rows)-1
    feeds = [(f["item"],f["index"]) for f in feeds]
    rows += [part("medium-electric-pole",-.5,2.5),part("medium-electric-pole",2.5,-.5),
             part("lightning-rod",-1.5,1.5)]
    rows += [part("accumulator",3,y) for y in (2,4)]
    return install(wm,"fulgora-maker",rows,feeds,0,out,near)


def feed(rows,feeds,item,x,y,face):
    dx,dy = DELTAS[face]
    feeds.append((item,len(rows)))
    rows.extend([part("wooden-chest",x+dx,y+dy),part("inserter",x,y,face)])


def pipe(rows,fluid,x,y,dx=0,dy=1,n=1):
    rows.extend(part("pipe",x+i*dx,y+i*dy,fluid=fluid) for i in range(n))


def conductors():
    # Shift the melter two tiles so its second water outlet does not meet the oil inlet.
    rows = [part(EM,0,0,recipe="superconductor"),
            part("steel-chest",.5,3.5),part("fast-inserter",.5,2.5,"north"),
            part("chemical-plant",-4.5,-2.5,recipe="heavy-oil-cracking"),
            part("chemical-plant",-6.5,-6.5,recipe="ice-melting")]
    feeds = []
    feed(rows,feeds,"ice",-4.5,-6.5,"east")
    for i,item in enumerate([PLATE,"copper-plate","plastic-bar"]):
        feed(rows,feeds,item,i-.5,-2.5,"north")
    pipe(rows,"water",-7.5,-4.5,1,0,3)
    pipe(rows,"light-oil",-5.5,-.5)
    pipe(rows,"light-oil",-5.5,.5,1,0,4)
    return rows,feeds,(-3.5,-4.5)


def science():
    # North-facing EM ports. Heavy oil enters the western pin, solution the
    # eastern one. A single electrolyte header feeds both downstream plants.
    rows = [part(EM,3,10,recipe=PACK),
            part("steel-chest",6.5,10.5),part("fast-inserter",5.5,10.5,"west"),
            part(EM,-1,0,recipe="electrolyte"),part(EM,3,3,recipe="supercapacitor"),
            part("chemical-plant",7.5,-3.5,recipe="holmium-solution"),
            part("chemical-plant",7.5,-7.5,recipe="ice-melting"),
            part("steel-chest",2.5,6.5),part("fast-inserter",2.5,5.5,"north"),
            part("fast-inserter",2.5,7.5,"north")]
    feeds = []
    feed(rows,feeds,"ice",5.5,-7.5,"west")
    feed(rows,feeds,ORE,5.5,-4.5,"west")
    feed(rows,feeds,"stone",5.5,-3.5,"west")
    feed(rows,feeds,"stone",-3.5,-1.5,"west")
    for i,item in enumerate((PLATE,"superconductor","electronic-circuit","battery")):
        feed(rows,feeds,item,5.5,1.5+i,"east")
    feed(rows,feeds,"accumulator",5.5,11.5,"east")
    pipe(rows,"water",6.5,-5.5)
    pipe(rows,"holmium-solution",6.5,-1.5)
    pipe(rows,"holmium-solution",1.5,-.5,1,0,7)
    pipe(rows,"holmium-solution",7.5,.5,n=10)
    pipe(rows,"holmium-solution",5.5,9.5,1,0,2)
    pipe(rows,"electrolyte",-.5,2.5)
    pipe(rows,"electrolyte",.5,2.5,n=5)
    # Bypass side ports of a neighbouring factory. In particular the
    # superconductor foundry may expose a light-oil inlet on this side.
    rows.extend([part("pipe-to-ground",.5,7.5,"north",fluid="electrolyte"),
                 part("pipe-to-ground",.5,9.5,"south",fluid="electrolyte"),
                 part("pipe",.5,10.5,fluid="electrolyte")])
    return rows,feeds,(-3.5,.5)


def orientations(rows,tap):
    dirs = list(DELTAS)
    for turn in range(4):
        plan = []
        for r in rows:
            x,y = rotate(position(r),turn)
            face = dirs[(dirs.index(r["direction"])+turn)%4]
            plan.append(dict(r,x=x,y=y,direction=face))
        yield plan,rotate(tap,turn)


def oil_cell(wm,near,*,final):
    template,feeds,tap = science() if final else conductors()
    site = Site(wm)
    x,y = map(math.floor,near)
    free = {}
    def available(point):
        if point not in free:
            free[point] = site.free(point)
        return free[point]
    candidates = []
    for layout,(a,b) in orientations(template,tap):
        cells = set().union(*(footprint(d) for d in layout))
        cells.add((math.floor(a),math.floor(b)))
        for i,j in spiral(48):
            u,v = x+i,y+j
            if all(available((u+m,v+n)) for m,n in cells):
                row = [dict(d,x=d["x"]+u,y=d["y"]+v) for d in layout]
                if site.fits(row):
                    candidates.append((math.hypot(i,j),row,(math.floor(a+u),math.floor(b+v))))
                if len(candidates)>=24:
                    break
    for _,rows,inlet in sorted(candidates,key=lambda c:c[0])[:24]:
        oil = intake(wm,inlet,rows,"heavy-oil")
        if not oil:
            continue
        rows.extend(oil)
        try:
            power(wm,rows,None)
        except ValueError:
            continue
        pid = "fulgora-science" if final else "fulgora-conductor"
        p = register(wm,pid,rows,feeds,0,1,10 if final else None)
        if final:
            p["parts"][0].pop("recipe")
            p["capacitors"] = position(rows[7])
            stones = [f for f in p["inputs"] if f["item"]=="stone"]
            stones[0]["key"] = "solution-stone"
            stones[1]["key"] = "electrolyte-stone"
        return p
    raise ValueError("没有带独立重油入口的电磁工地")
