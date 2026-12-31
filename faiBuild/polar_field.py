"""Heat distribution and foundations for an Aquilo factory plus its own wells."""
from collections import Counter
import math

import district
import geo
import heating
import industry as I
import terrain
import thermal_links
import yard


def _station(e):
    return e["block"]=="factory" and e.get("source_block","").startswith("plant")


def _components(pipes):
    rest=set(pipes)
    while rest:
        chunk=set(thermal_links._walk([min(rest)],rest))
        rest-=chunk
        yield chunk


def _roots(design,area,spines):
    """Select an accessible, short heat path in each connected component."""
    test=dict(design,heat_inlets=sorted(spines))
    taps=heating.taps(test,area)
    choices={tuple(x["pipe"]):tuple(x["connect_from"])for x in taps["required"]}
    selected=set()
    roots=[]
    for component in _components(spines):
        candidates=[p for p in sorted(component)if p in choices and choices[p]not in selected]
        if not candidates:raise ValueError("至少一段热管无法从可见陆地供热，请移动生产区或留出热管通道。")
        if len(candidates)>120:
            candidates=candidates[::math.ceil(len(candidates)/120)]
        def span(p):
            distance=thermal_links._walk([p],component)
            return max(distance.values()),sum(distance.values()),p
        root=min(candidates,key=span)
        selected.add(choices[root])
        roots.append(list(root))
    return roots


def prepare(design,area,land,station):
    rows=design["place"]
    taken={t for e in rows for t in yard.tiles(e)}
    free=land-taken
    reserve=set()
    for p in design["ports"]:
        entrance=district._port(p)
        exit=district._pt(p.get("pipe")or p["belt"])
        a,b=entrance[0]-exit[0],entrance[1]-exit[1]
        reserve.update((exit[0]+i*a,exit[1]+i*b)for i in range(1,5))
    for e in rows:
        if geo.etype(e["item"])=="inserter":
            reserve.update(geo.inserter_ends(dict(n=e["item"],d=I.DIR[e["direction"]],x=e["x"],y=e["y"])))
    free-=reserve
    spines={yard.tiles(e)[0]for e in rows if e["item"]=="heat-pipe"}
    supply={yard.tiles(e)[0]for e in rows if _station(e) and e["item"]=="heat-pipe"}
    if not spines or station and not supply:raise ValueError("生产区缺少可用热管或热源。")
    added=[]
    # A buried inlet can pass under a jacket of pipes, but both exposed
    # pipe ends must have a heated neighbor. Count the new branch as well.
    for e in rows:
        if e.get("duty")!="source_link":continue
        a,b=yard.tiles(e)[0]
        near={(a+u,b+v)for u,v in heating.ADJACENT}
        if near&spines:continue
        choices=near&free
        if not choices:raise ValueError("联接地下管的端点缺少热管落点。")
        pos=min(choices,key=lambda p:(min(abs(x-p[0])+abs(y-p[1])for x,y in spines),p))
        added.append(pos)
        spines.add(pos)
        free.remove(pos)
    # Keep all originally validated heat sources. Around gaps where separate
    # external feeds are feasible, join the reachable components first.
    connected=set(supply)if station else {min(spines)}
    while True:
        warm=thermal_links._walk(connected,spines)
        if len(warm)==len(spines):break
        goal=spines-warm.keys()
        path=thermal_links._join(warm,goal,free)
        if not path:
            if station:raise ValueError("热源无法通过可见陆地接入全部采集区。")
            connected.add(min(goal))
            continue
        free.difference_update(path)
        spines.update(path)
        added.extend(path)
    bp=yard.decode(design["blueprint"])
    for x,y in added:
        bp["entities"].append(dict(entity_number=len(bp["entities"])+1,name="heat-pipe",position=dict(x=x+.5,y=y+.5)))
        rows.append(dict(item="heat-pipe",x=x+.5,y=y+.5,direction="north",block="heat"))
    if station:
        roots=[list(t)for t in sorted(supply)]
        dock=dict(required=[],blocked=[],optional=[],max_hops=max(warm.values()))
    else:
        import outpost
        safe=outpost.exclude(area,terrain.parse(area)-land,None)
        roots=_roots(design,safe,spines)
        dock=heating.taps(dict(design,heat_inlets=roots),safe)
        if dock.get("blocked")or not dock["required"]:raise ValueError("工区缺少外部热源的落点。")
    design.update(heat_inlets=roots,heat_status="routed",heat_connections=dock)
    ents=[dict(n=e["item"],x=e["x"],y=e["y"],d=I.DIR[e["direction"]]) for e in rows]
    tiles=[list(geo.tiles(e)) for e in ents]
    occ={p:j for j,points in enumerate(tiles)for p in points}
    if len(occ)!=sum(map(len,tiles)):raise ValueError("接通热管后发现实体重叠。")
    heating_status=heating.assess(ents,tiles,occ,design)
    if heating_status["uncovered"]:raise ValueError("工区有设备未能接到热网，请检查热管覆盖和建筑间距。")
    design["heating"]=heating_status
    paved=sorted(occ)
    bp["tiles"]=[dict(name="concrete",position=dict(x=x,y=y))for x,y in paved]
    design["blueprint"]=yard.encode(bp)
    design["ground"]=dict(paving="concrete",tiles=[list(t)for t in paved],count=len(paved),
                    note="只在已观测的陆地上铺混凝土，已有地面可以复用。取液口朝向的海面保持畅通。")
    design["footprint"]=yard.bounds(paved)
    x,y,u,v=design["footprint"]
    design["size"]=[u-x,v-y]
    design["clear"]=terrain.to_clear(area,design)
    design["materials"]=dict(I.count_materials(rows),concrete=len(paved))
    load=I.power_draw([e for e in rows if not _station(e)])["heating_mw"]
    return dict(added=len(added),distribution_pipes=len(spines)-len(supply),furthest_hops=dock["max_hops"],
                external=not station,connected=station,thermal_load_mw=load,served=heating_status["entities"],
                inlet_count=len(dock["required"]),check_threshold_c=heating_status["threshold_c"])


def power_budget(parent,dist,bootstrap,extra):
    """Charge actual heat-pipe mass, continuous heat and starter fuel to this station."""
    electricity=parent["electricity"]
    spec=electricity["per_block"]
    growth=max(0,dist["thermal_load_mw"]-spec["external_heat_mw"])
    gross=round(spec["gross_mw"]-growth,6)
    net=round(electricity["net_mw"]-growth,6)
    if net<=0:raise ValueError("电站热功率不足以覆盖新增井区的防冻负荷。")
    mass=spec["heat_capacity_mj_per_k"]+dist["distribution_pipes"]
    seconds=max(bootstrap["preheat_seconds"],math.ceil(mass*535/gross*1.15))
    fuel=Counter(bootstrap["plant_stock"])
    for name,n in fuel.items():
        fuel[name]=max(n,math.ceil(seconds*parent["feed_per_min"][name]/60))
    extra_items=fuel-Counter(bootstrap["plant_stock"])
    idle=round(bootstrap["idle_mw"]+extra["idle_mw"],6)
    # Independent boilers with a burner-fed startup may run from zero.
    drive=bootstrap["external_drive_mw"]
    if drive:drive=round(drive+extra["idle_mw"],6)
    bootstrap.update(plant_stock=dict(fuel),initial_items=dict(Counter(bootstrap["initial_items"])+extra_items),
        preheat_seconds=seconds,external_drive_mw=drive,idle_mw=idle)
    dist.update(warm_mass_mj_per_k=mass,extra_heat_mw=round(growth,6))
    return net
