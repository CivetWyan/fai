"""Plan remote production from overlapping observed fields, reusing the physical bus."""
from math import dist

from faiThink.core.registry import position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.branches import (connect, foundation, outlets_to_protect, reserve,
                                         tech_for)
from faiThink.planners.bus_blocks import extraction, steam_row, tile
from faiThink.planners.bus_layout import choose, ground
from faiThink.planners.field_path import hazards
from faiThink.planners.fluids import intake
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, part

STATION="regional-station"
MAX_AGE=10800


def corridor_area(wm, fb, scans, *, sources=()):
    """The latest sighting wins. Unknown, occupied and dangerous cells stay closed."""
    if wm.surface!="nauvis" or not wm.complete or wm.players or wm.mem.get("shared"):
        raise ValueError("跨区施工需要独立且完整的现场勘察")
    frames=[*scans,wm.view]
    if any(v.get("surface")!=wm.surface or not 0<=wm.tick-v.get("t",-MAX_AGE)<=MAX_AGE or
           v.get("entities_total",0)>len(v.get("entities",())) for v in frames):
        raise ValueError("跨区勘察已过期或不完整")
    safety=max(32,wm.cfg["reflex"]["avoid_radius"])
    danger=[dict(bounds=[x-safety,y-safety,x+safety+1,y+safety+1]) for x,y in map(tile,hazards(wm))]
    area=fb._call("resource_site","site",dict(views=frames,at_tick=wm.tick,max_age=MAX_AGE,
                  hazards=danger,clearance=safety))
    x,y=area["origin"]
    base=foundation(wm)
    waiting=[p for p in wm.mem["factory_bus"].get("spares",()) if p not in sources]
    avoid=reserve(waiting)|outlets_to_protect(base,sources)|Site(wm).busy
    land={(x+i,y+j) for j,row in enumerate(area["rows"]) for i,c in enumerate(row)
          if c=="." and (x+i,y+j) not in avoid}
    area["rows"]=["".join("#" if c=="." and (x+i,y+j) not in land else c
                       for i,c in enumerate(row)) for j,row in enumerate(area["rows"])]
    return area,land


def bank_for(fb, area, land, tech, ore, target, dest, rate, minimum, key):
    """Choose a mine exit facing its consumer, ignoring other, possibly depleted patches."""
    from faiThink.planners.fields import field_options,in_patch
    yield from field_options(fb,area,land,tech,ore,target,dest,minimum,key)
    # A narrow site may not have room for all four exits and a powered route.
    area=in_patch(area,ore,target)
    if not area:
        return
    seen=set()
    for flow in sorted(DELTAS,key=lambda k:dist([a+b for a,b in zip(target,DELTAS[k])],dest)):
        try:
            bank=extraction(fb,area,tech,ore,rate,minimum=minimum,flow=flow)
        except ValueError:
            continue
        if not bank.cells()<=land:
            continue
        port=bank.ports[0]
        coord=tuple(port["feed_from"])
        if coord in seen:
            continue
        seen.add(coord)
        bank.key=port["block"]=key
        port["ore_bank"]=key
        yield bank


def station(wm,scans,target,source,*,units=10,key=STATION):
    """Steam on the settled bank, a dedicated power line and coal from an outlying patch."""
    fb=FaiBuild()
    area,terrain=corridor_area(wm,fb,scans)
    land,water,resources=ground(wm)
    if not water:
        raise ValueError("本次勘察没有可见取水岸线")
    tech=tech_for(wm)
    free=(land-resources)&terrain
    # Keep the main machines near the defended end of the corridor.
    distance=max(1,dist(target,source))
    goal=tuple(round(a+(b-a)*min(.50,78/distance)) for a,b in zip(source,target))
    problems=[]
    for bank in bank_for(fb,area,terrain,tech,"coal",target,source,30*(units+1),120,"mine-"+key+"-coal"):
        maximum=min(units,int(bank.ports[0]["feed_per_min"]//30))
        for n in sorted({maximum,min(6,maximum),4},reverse=True):
            row=steam_row(n)
            row.key=row.ports[0]["block"]=key
            row.rows[0]=part("pipe",.5,.5)
            for _,plant in choose(row,free-bank.cells(),{"coal":goal},limit=4):
                try:
                    made,edges=connect(wm,fb,tech,terrain,[bank,plant],[],
                                       [(bank.key,key,"coal")],key)
                    spot=plant.rows[0]
                    other=[r for b in made for r in b.rows if r is not spot]
                    water_run=intake(wm,tile(position(spot)),other,allow={tile(position(plant.rows[1]))})
                    if not water_run:
                        continue
                    plant.rows=plant.rows[1:]+water_run
                    # Coal must be on the belt before bringing the generator row online.
                    made.remove(plant)
                    made.append(plant)
                    return made,edges
                except ValueError as exc:
                    problems.append(str(exc))
    raise ValueError("跨区电站需要新煤矿出口、岸线或可供电走廊 "+str(problems[:1]))

def mine_link(wm,scans,target,source,ore,index,key,*,shared=None):
    """Join a new ore belt to an observed in-service inlet, never replacing a tile."""
    from faiThink.planners.bus_blocks import Block, turn
    from faiThink.plan.feed_repair import access,live_belts
    from faiThink.planners.fields import outlets,reuse
    fb=FaiBuild()
    tech=tech_for(wm)
    for port,owners in outlets(wm,ore,target=target):
        if shared and shared["outlet"]!=port["block"]:
            continue
        _,free=corridor_area(wm,fb,scans,sources=[port])
        if route:=reuse(wm,fb,tech,free,port,owners,ore,index,near=source,key=key,shared=shared):
            return route
    if shared:
        raise ValueError("无法核实原矿出口、共线站场和两端接驳带")
    area,land=corridor_area(wm,fb,scans)
    choices=[]
    for x,y,face,u,v in access(live_belts(wm,ore,index),land,1):
        if dist((x,y),source)>66:
            continue
        end=Block("existing-inlet")
        end.port("input",ore,x,y,turn(face,2),450)
        choices.append(end.ports[0])
    if not choices:
        raise ValueError("当前视野未确认同矿种的可用接入口 "+ore)
    attempts=[]
    rate=450 if ore in ("iron-ore","copper-ore") else 300 if ore=="coal" else 180
    for trial,bank in enumerate(bank_for(fb,area,land,tech,ore,target,source,rate,rate*.5,key)):
        start=bank.ports[0]["feed_from"]
        if not trial and dist(start,source)>=210:
            from faiThink.planners.rail_haul import haul
            if result:=haul(wm,fb,tech,land,bank,choices,ore,key):
                return result
        from faiThink.planners.rail_haul import underpasses
        paths=[]
        for project in wm.registry.projects.values():
            if (project.get("kind")=="rail-network" and project.get("surface")==wm.surface
                    and project.get("owner")=="self" and project.get("status") in ("installed","running")):
                paths.extend(underpasses(wm,dict(rails=[],shared_with=project["id"]),land-bank.cells()))
        for port in sorted(choices,key=lambda p:dist(p["feed_from"],start))[:5]:
            try:
                made,edges=connect(wm,fb,tech,land,[bank],[port],[(key,port["block"],ore)],key,
                                   underpasses=paths)
                return made,edges
            except ValueError as exc:
                attempts.append(str(exc))
    raise ValueError("未找到跨区矿带 "+ore+" "+str(attempts[:1]))



def silo_ports(wm):
    """Reserve the three finished product outlets before the long-distance survey."""
    from faiThink.planners.industry_bus import CPU, FUEL, LDS
    supplies={port["item"]:port for port in wm.mem["factory_bus"].get("spares",())
              if port["kind"]=="output" and not port.get("fluid") and
              port["block"]==port["item"] and port["item"] in (CPU,FUEL,LDS)}
    if len(supplies)==3:
        return [supplies[item] for item in (CPU,LDS,FUEL)]


def silo(wm,scans):
    """Route to a common silo when the three suppliers cannot share a local frame."""
    from faiThink.planners.bus_layout import space
    from faiThink.planners.industry_bus import drawing,technology
    fb=FaiBuild()
    tech=technology(wm)
    ports=silo_ports(wm)
    if not ports or "rocket-silo" not in wm.done:
        raise ValueError("发射井需要三个独立的成品出口和已研究的配方")
    area,land=corridor_area(wm,fb,scans,sources=ports)
    patch={(x,y) for deposit in area["resources"] for x,y,n in deposit["tiles"]}
    patch.update(map(tuple,area["unknown_resources"]))
    goals={q["item"]:tile(q["feed_from"]) for q in ports}
    if not all(g in land for g in goals.values()):
        raise ValueError("无法确认发射井三条原料带的延伸位置")
    name="rocket-silo"
    block=drawing(fb,tech,name)
    links=[(q["block"],name,q["item"]) for q in ports]
    problems=[]
    free=land-patch-reserve(ports)
    for _,site in choose(block,free,goals,limit=15):
        if any(q in space(site) for q in goals.values()):
            continue
        try:
            made,edges=connect(wm,fb,tech,land,[site],ports,links,name)
            # All three inputs must be in place when the expensive silo is paid for.
            made.remove(site)
            made.append(site)
            return made,edges
        except ValueError as exc:
            problems.append(str(exc))
    raise ValueError("跨区发射井接线失败 "+str(problems[:1]))


def laboratory(wm,scans,stage):
    """Route solid science inputs and a return belt across recent overlapping surveys."""
    from faiThink.planners import industry_bus as ib
    if stage not in (ib.YELLOW,ib.PURPLE):
        raise ValueError("跨区科研只接受黄瓶或紫瓶工单")
    fb=FaiBuild()
    tech=ib.technology(wm)
    base=foundation(wm)
    rate,items=ib.LINES[stage]
    ports=[p for p in wm.mem["factory_bus"].get("spares",()) if not p.get("fluid") and (
        p["kind"]=="output" and p["item"] in items or
        p["kind"]=="input" and p["item"]==stage and p["block"]=="chemical-labs")]
    if not any(p["kind"]=="input" for p in ports):
        raise ValueError("缺少实验室专用回流口")
    area,land=corridor_area(wm,fb,scans,sources=ports)
    x,y=area["origin"]
    surveyed={(x+i,y+j) for j,row in enumerate(area["rows"]) for i,c in enumerate(row) if c not in "? "}
    protected={(a,b) for deposit in area["resources"] for a,b,_ in deposit["tiles"]}
    protected.update(map(tuple,area["unknown_resources"]))
    return ib.workshop(wm,stage,fb,tech,base,land-protected,rate,surveyed=surveyed)
