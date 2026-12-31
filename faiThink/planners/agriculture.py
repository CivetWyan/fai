"""Small orchard workshops, keeping perishable intermediates off long transport belts."""
from faiThink.core.registry import position
from faiThink.planners.fluids import intake, tile, shore
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import part

MIX = "bioflux"
EGG = "pentapod-egg"
FOOD = "nutrients"
PACK = "agricultural-science-pack"
CHAMBER = "biochamber"


def workshop(wm):
    a,b = [wm.registry.projects["farm-"+v]["machine"] for v in ("yumako","jellynut")]
    return [(x+y)/2 for x,y in zip(a,b)]


def mixer_parts():
    def at(name,x,y,face="north",**kw):
        return part(name,x+.5,y+.5,face,**kw)
    rows = [at(CHAMBER,0,0,recipe=MIX),at("fast-inserter",0,2),at("steel-chest",0,3)]
    for x,y,u,v,face,item in [(-1,0,0,1,"west","yumako"), (1,0,0,1,"east","yumako"),
                              (0,-1,1,0,"north","jellynut")]:
        a,b = 4*x,4*y
        rows.extend([at("assembling-machine-2",a,b,recipe=item+"-processing"),
                     at("fast-inserter",2*x,2*y,face),
                     at("fast-inserter",a+u*2,b+v*2,"east" if u else "south"),
                     at("steel-chest",a+u*3,b+v*3,fruit=item)])
    return rows


def mixer(wm,source):
    site = Site(wm)
    template = mixer_parts()
    rows = site.locate(template,source,radius=36)
    if not rows:
        raise ValueError("果园附近找不到能直连三台加工机的空地")
    electrify(wm,rows,[d for d in rows if d["item"] in ("fast-inserter","assembling-machine-2")],source)
    feeds = [dict(item=d["fruit"],pos=position(d)) for d in rows if "fruit" in d]
    return wm.registry.register("gleba-mix",wm.surface,wm.tick,"orchard-cell",rows,
                                product=MIX,machine=position(rows[0]),outlet=position(rows[2]),inputs=feeds)


def cell(wm,product,source):
    recipe = "nutrients-from-bioflux" if product==FOOD else product
    template = [part(CHAMBER,.5,.5,recipe=recipe),part("fast-inserter",.5,2.5),part("steel-chest",.5,3.5)]
    if product==EGG:
        template += [part("fast-inserter",-1.5,.5,"west"),part("steel-chest",-2.5,.5)]
    near = wm.registry.projects["gleba-mix"]["machine"]
    site = Site(wm)
    rows = []
    if product==EGG:
        targets = [port for dist,_,port in shore(site,near) if dist<=39]
        visited = set()
        for x,y in targets[:45]:
            option = site.locate(template,[x,y+3],radius=6)
            if not option:
                continue
            u,v = tile(position(option[0]))
            if (u,v) in visited:
                continue
            visited.add((u,v))
            # The first north-facing intake occupies the left corner.
            link = intake(wm,(u-1,v-2),option)
            if link:
                rows = option+link
                break
    else:
        rows = site.locate(template,near,radius=32,margin=1)
    if not rows:
        raise ValueError("缺少加工场地或淡水接口 "+recipe)
    electrify(wm,rows,[d for d in rows if d["item"]=="fast-inserter"],source)
    return wm.registry.register("gleba-"+product,wm.surface,wm.tick,"science" if product==PACK else "orchard-cell",
                                rows,product=product,machine=position(rows[0]),outlet=position(rows[2]),
                                feed=position(rows[4]) if product==EGG else None,
                                target=10 if product==PACK else None)
