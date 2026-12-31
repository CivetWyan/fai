"""Ore-to-plate districts supplying existing, surveyed single-product belts."""
from collections import Counter
from math import dist

from faiThink.core.registry import position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.branches import connect, design, foundation, tech_for
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_blocks import BELT, Block, tile, turn
from faiThink.planners.bus_layout import choose, space
from faiThink.planners.industry_bus import side_tap
from faiThink.planners.regional import bank_for, corridor_area
from faiThink.skills.base import direction

LINES={
    "steel-plate":("iron-ore",90,"钢材",("bus-steel-plate","bus-blue-link-steel-plate-")),
    "copper-plate":("copper-ore",450,"铜板",("bus-second-link-second-copper-plate-",
                       "bus-link-smelting-copper-plate","bus-copper-junction","bus-production",
                       "bus-blue-link-copper-junction-")),
    "iron-plate":("iron-ore",450,"铁板",("bus-second-link-second-iron-plate-",
                       "bus-link-smelting-iron-plate","bus-iron-junction","bus-production",
                       "bus-blue-link-iron-junction-")),
}
HULL_STEEL="regional-hull-steel"
HULL_BELTS=("bus-space-platform-foundation-link-space-platform-foundation-take-steel-plate-",
            "bus-space-platform-foundation-take-steel-plate")
FUEL=("bus-kiln-link-","bus-second-link-","bus-blue-link-smelter-coal-","bus-smelter-coal","bus-kiln-coal")


def contacts(wm,item,*,stage=None):
    """The approach ends at the feed for the workshops, never at a pickup chest."""
    for key in wm.mem["factory_bus"]["jobs"]:
        p=wm.registry.projects[key]
        prefixes=HULL_BELTS if stage==HULL_STEEL else LINES[item][3]
        if p["status"] in ("installed","running") and key.startswith(prefixes):
            yield from (r for r in p["parts"] if r["item"]==BELT and r.get("material")==item)


def interfaces(wm,base,item,land,*,stage=None):
    from faiThink.plan.feed_repair import access
    root=wm.registry.projects.get("steam-1",{}).get("pole")
    consumers=("electronic-circuit","processor-circuits","advanced-circuit","low-density-structure")
    pins={tuple(position(r)) for name in consumers
             for r in wm.registry.projects.get("bus-"+name+"-take-"+item,{}).get("parts",())
             if r["item"].endswith("inserter")} if item in ("iron-plate","copper-plate") else set()
    report=audit([base],root,feeders=pins)
    feeders=set(report.get("upstream",()))
    if report["issues"]:
        raise ValueError(report["issues"][0])
    single={tile(position(r)):materials[0] for r,materials in zip(base.rows,report["materials"])
            if r["item"]==BELT and len(materials)==1}
    def live(rows,material):
        for row in rows:
            pos=position(row)
            if not wm.visible(pos) or single.get(tile(pos))!=material:
                continue
            entity=wm.at(pos,BELT)
            if wm.registry.owns(wm.surface,entity) and entity.get("dir")==direction(row["direction"]):
                yield row
    inlet=Block("existing-"+item)
    def candidates():
        yield from contacts(wm,item,stage=stage)
        # A new plate lane joining after the first circuit tap cannot feed it.
        # Untagged internal lanes are eligible only with a traced route to the tap.
        for prefix in ("bus-","bus-second-"):
            p=wm.registry.projects.get(prefix+item,{})
            if (p.get("status") in ("installed","running") and p.get("owner")=="self"
                    and p.get("kind")=="belt-smelt" and p.get("transport")=="belt"):
                yield from (r for r in p["parts"] if r["item"]==BELT and tile(position(r)) in feeders)
    for x,y,face,_,_ in access(live(candidates(),item),land,2):
        inlet.port("input",item,x,y,turn(face,2),LINES[item][1])
    # Never divert coal from the boilers. Only tap the industrial fuel branches.
    rows=(r for k in wm.mem["factory_bus"]["jobs"] if k.startswith(FUEL)
          for r in wm.registry.projects[k]["parts"] if r["item"]==BELT and r.get("material")=="coal")
    fuel=[tile(position(r)) for r in live(rows,"coal")]
    if not fuel or not inlet.ports:
        raise ValueError("未在现场确认工业煤带与同品种接入口 "+item)
    return fuel,inlet.ports,feeders


def furnace_line(fb,tech,item,flow,*,starter=False):
    """A stone bootstrap uses the same mine and half the feed until upgraded."""
    tier=1 if starter and item=="steel-plate" else 2
    ore,rate,_,_=LINES[item]
    return design(fb,tech,item,rate*flow/450*tier/2,[ore,"coal"],tier=tier,extension=5)


def mine_inputs(wm,fb,scans,area,land,tech,target,source,ore,key):
    """Commission an unused parallel belt on the surveyed deposit before siting more drills."""
    from faiThink.planners.fields import outlets
    from faiThink.planners.branches import reserved_mine
    from faiThink.planners.rail_supply import taps
    yield from taps(wm,[*scans,wm.view],land,ore,target,source,key)
    choices=sorted(outlets(wm,ore,300,target=target),key=lambda q:(
                   -min(450,q[0]["feed_per_min"]),dist(q[0]["belt"],source)))
    for port,_ in choices:
        # Opening just one reserved mouth leaves the other parallel
        # lanes intact, even when rerouting a new line alongside them.
        _,opened=corridor_area(wm,fb,scans,sources=[port])
        if bank:=reserved_mine(wm,opened,ore,300,"mine-"+key,outlet=port):
            yield bank,opened
    for bank in bank_for(fb,area,land,tech,ore,target,source,450,300,"mine-"+key):
        yield bank,land


def smelter(wm,scans,target,source,item,*,stage=None,starter=False):
    """Design one full ore lane and route its output back into the production district."""
    if not {"fast-inserter","advanced-material-processing"}<=wm.done:
        raise ValueError("缺少钢炉或高速机械臂科技")
    fb=FaiBuild()
    area,land=corridor_area(wm,fb,scans)
    base=foundation(wm)
    tech=sorted(set(tech_for(wm))|{"advanced-material-processing"})
    key=stage or "regional-"+item
    if key!="regional-"+item and (key!=HULL_STEEL or item!="steel-plate"):
        raise ValueError("冶炼阶段与所需原料不一致")
    fuel,ports,feeders=interfaces(wm,base,item,land,stage=key)
    ore=LINES[item][0]
    poles=[position(r) for r in base.rows if r["item"]=="small-electric-pole"]
    patch={(x,y) for deposit in area["resources"] for x,y,n in deposit["tiles"]}
    patch.update(map(tuple,area["unknown_resources"]))
    free={t for t in land-patch if dist(t,source)<=110}
    failures=Counter()
    inputs=mine_inputs(wm,fb,scans,area,land,tech,target,source,ore,key)
    for bank,routable in inputs:
        flow=min(450,bank.ports[0]["feed_per_min"])
        plant=furnace_line(fb,tech,item,flow,starter=starter)
        plant.key=key
        for p in plant.ports:
            p["block"]=key
        goals={ore:tile(bank.ports[0]["feed_from"]),"coal":min(fuel,key=lambda q:dist(source,q))}
        reserved=space(bank)
        for j,(_,work) in enumerate(choose(plant,free-reserved,goals,sinks={item:source},limit=6)):
            feeds={p["item"]:tile(p["feed_from"]) for p in work.ports}
            remaining=routable-space(work)-reserved
            usable=sorted((p for p in ports if tile(p["feed_from"]) in remaining),
                          key=lambda p:dist(p["feed_from"],feeds[item])-(64 if tile(p["belt"]) in feeders else 0))
            if not usable:
                continue
            port=usable[j%min(len(usable),4)]
            remaining.discard(tile(port["feed_from"]))
            try:
                tap=side_tap(key,"coal",fuel,feeds["coal"],remaining,poles,j%3)
                edges=[(bank.key,key,ore),(tap.key,key,"coal"),(key,port["block"],item)]
                feed=[bank,tap,work]
                made,edges=connect(wm,fb,tech,routable,feed,[port],edges,key)
                # Start ore transit before installing the furnaces.
                made.remove(work)
                made.insert(next(i for i,b in enumerate(made) if b.key==key+"-link-"+key+"-"+item),work)
                return made,edges
            except ValueError as exc:
                failures[str(exc)]+=1
        if sum(failures.values())>=10:
            break
    raise ValueError("跨区冶炼区无法闭合 "+str(failures.most_common(2)))
