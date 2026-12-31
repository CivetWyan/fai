"""Small bootstrap cells. Recipe ports use the north-facing 2.1.26 pin layout."""
import math

from faiThink.core.registry import position
from faiThink.planners.fluids import avoid_mixing, link, near, tile
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site, spiral
from faiThink.skills.base import part


def acid_feed(wm,tap,parts,end):
    start = tile(tap)
    site = Site(wm)
    outlets = {start}
    for p in wm.registry.projects.values():
        if p["surface"]!=wm.surface or p["status"]!="running":
            continue
        for d in p["parts"]:
            if d["item"]=="pipe" and d.get("fluid")=="sulfuric-acid":
                row = wm.at(position(d))
                if wm.registry.owns(wm.surface,row) and any(f[0]=="sulfuric-acid" for f in row.get("fluid",[])):
                    outlets.add(tile(position(d)))
    allowed = outlets | {tile(position(r)) for r in parts if r.get("fluid")=="sulfuric-acid"}
    blocked,tunnels = avoid_mixing(site,parts,allow=allowed)
    if end in outlets:
        return []
    starts = set().union(*(near(pt) for pt in outlets))
    for cell in sorted(starts,key=lambda a:(math.dist(a,end),a)):
        if site.free(cell) and cell not in blocked:
            path = link(site,cell,end,"sulfuric-acid",blocked,tunnels)
            if path:
                return path
    return None


def power(wm,rows,source):
    powered = [r for r in rows if r.get("recipe") or r["item"].endswith("inserter")
               or r["item"] in ("steam-turbine","big-mining-drill","electric-mining-drill")]
    electrify(wm,rows,powered,source)
    # Medium poles fit the same sites and cover at least the planned area.
    medium = wm.stock["medium-electric-pole"]
    for d in rows:
        if d["item"]=="small-electric-pole" and medium:
            d["item"] = "medium-electric-pole"
            medium-=1


def steam_from_acid(wm,well,source):
    tap = well["tap"]
    site = Site(wm)
    blocked,_ = avoid_mixing(site,[])
    for i,j in spiral(38):
        x,y = tap[0]+i,tap[1]+j+3
        parts = [part("chemical-plant",x,y,recipe="acid-neutralisation"),
                 part("steel-chest",x-3,y),part("inserter",x-2,y,"west"),
                 part("pipe",x-1,y+2,fluid="steam"),part("steam-turbine",x-1,y+5),
                 part("steam-turbine",x-1,y+10)]
        end = tile([x-1,y-2])
        if (not site.fits(parts) or tile(position(parts[3])) in blocked
                or (end!=tile(tap) and not site.free(end))):
            continue
        pipes = acid_feed(wm,tap,parts,end)
        if pipes is None:
            continue
        parts.extend(pipes)
        power(wm,parts,source)
        return wm.registry.register("vulcanus-turbines",wm.surface,wm.tick,"turbines",parts,
            machine=position(parts[0]),turbines=[position(d) for d in parts[4:6]],
            inputs=[dict(item="calcite",batch=100,low=10,pos=position(parts[1]))])
    raise ValueError("未找到中和发电机组的安全位置")


def metallurgy_pair(wm,near,source):
    """Melt ore in the south foundry. One isolated pipe feeds the northern caster."""
    rows = [part("foundry",0.5,6.5,recipe="iron-ore-melting"),
            part("foundry",0.5,0.5,recipe="big-mining-drill"),
            part("pipe",-0.5,3.5,fluid="molten-iron"),
            part("steel-chest",0.5,-3.5),part("fast-inserter",0.5,-2.5,"south")]
    feeds = [("iron-ore",150,-1,6),("calcite",3,1,6),("electric-mining-drill",1,-1,-1),
             ("tungsten-carbide",20,-1,1),("electric-engine-unit",10,1,-1),("advanced-circuit",10,1,1)]
    for _,_,dx,dy in feeds:
        rows.extend([part("steel-chest",0.5+dx*4,dy+0.5),
                     part("fast-inserter",0.5+dx*3,dy+0.5,"west" if dx<0 else "east")])
    site = Site(wm)
    parts = site.locate(rows,near,radius=45,margin=1) or site.locate(rows,near,radius=45)
    if not parts or not site.fits(parts):
        raise ValueError("没有可用的铁水浇铸工地")
    power(wm,parts,source)
    return wm.registry.register("vulcanus-iron",wm.surface,wm.tick,"batch",parts,
            product="big-mining-drill",recipe="big-mining-drill",machine=position(parts[1]),
            outlet=position(parts[3]),burners=[],inputs=[
                dict(item=k,batch=n,pos=position(parts[5+2*i]),low=1)
                for i,(k,n,_,_) in enumerate(feeds)])


def carbide(wm,well,source):
    """One carbon machine feeds one assembler. Both share pumped sulfuric acid."""
    tap = well["tap"]
    site = Site(wm)
    attempts = 0
    for i,j in spiral(40):
        x,y = tap[0]+i+2,tap[1]+j+2
        rows = [part("chemical-plant",x,y,recipe="carbon"),
                part("assembling-machine-2",x+4,y,recipe="tungsten-carbide"),
                part("fast-inserter",x+2,y,"west"),
                part("steel-chest",x-3,y),part("fast-inserter",x-2,y,"west"),
                part("steel-chest",x+4,y+3),part("fast-inserter",x+4,y+2,"south"),
                part("steel-chest",x+7,y),part("fast-inserter",x+6,y,"west")]
        end = tile([x-1,y-2])
        rows.extend(part("pipe",x+dx,y-2,fluid="sulfuric-acid") for dx in range(5))
        if not site.fits(rows) or (end!=tile(tap) and not site.free(end)):
            continue
        attempts+=1
        if attempts>16:
            break
        supply = acid_feed(wm,tap,rows,end)
        if supply is None:
            continue
        rows.extend(supply)
        electrify(wm,rows,[rows[k] for k in (0,1,2,4,6,8)],source)
        inputs = [dict(item=item,pos=position(rows[k]),batch=100,low=2)
                  for item,k in [("coal",3),("tungsten-ore",5)]]
        return wm.registry.register("vulcanus-carbide",wm.surface,wm.tick,"batch",rows,
            product="tungsten-carbide",recipe="tungsten-carbide",inputs=inputs,
            machine=position(rows[1]),outlet=position(rows[7]),burners=[])
    raise ValueError("未找到碳化钨车间或独立的硫酸管路")


def first_foundry(wm,near,source):
    """Unbarrel lubricant locally. Fed via four separate input chests."""
    rows = [part("assembling-machine-2",0.5,0.5,recipe="foundry"),
            part("assembling-machine-2",0.5,-3.5,recipe="empty-lubricant-barrel"),
            part("pipe",0.5,-1.5,fluid="lubricant"),
            part("steel-chest",-2.5,-3.5),part("inserter",-1.5,-3.5,"west"),
            part("steel-chest",3.5,-3.5),part("inserter",2.5,-3.5,"west"),
            part("steel-chest",0.5,3.5),part("inserter",0.5,2.5,"north")]
    for x,face,dx in [(-2.5,"west",1),(3.5,"east",-1)]:
        for y in (0.5,1.5):
            rows.extend([part("steel-chest",x,y),part("fast-inserter",x+dx,y,face)])
    parts = Site(wm).locate(rows,near,radius=42)
    if not parts:
        raise ValueError("铸造厂装配工地不足")
    feeds = [("lubricant-barrel",1),("steel-plate",50),("electronic-circuit",30),
             ("refined-concrete",20),("tungsten-carbide",50)]
    inputs = [dict(item=item,batch=n,low=1,pos=position(parts[k]))
              for k,(item,n) in zip((3,9,11,13,15),feeds)]
    electrify(wm,parts,[r for r in parts if r.get("recipe") or r["item"].endswith("inserter")],source)
    return wm.registry.register("vulcanus-foundry",wm.surface,wm.tick,"batch",parts,
        product="foundry",recipe="foundry",inputs=inputs,machine=position(parts[0]),
        outlet=position(parts[7]),burners=[])
