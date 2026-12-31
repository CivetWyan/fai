"""Carry verified current services and measured return intervals into new rail plans."""
from collections import Counter
from math import dist

from faiThink.core.registry import position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.bus_blocks import Block,tile,turn
from faiThink.planners.rail_network import equipment
from faiThink.planners.railway import face,point
from faiThink.skills.base import part
from faiThink.skills.freight import receipt


def commissioned(wm,p):
    """Accept a service only after independent stop, delivery and equipment receipts."""
    from faiThink.planners.rail_audit import reproduce
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or p.get("owner")!="self"
            or p.get("kind")!="rail-network" or p.get("status")!="running" or p.get("interrupted")
            or p.get("surface")!=wm.surface or not p.get("train_id") or not p.get("auto_tick")
            or not p.get("produced_tick") or p.get("trial_fuel") or p.get("switch_hold")
            or len(p.get("names",()))!=3 or len(set(p["names"]))!=3
            or any(n not in p.get("visits",{}) for n in p["names"][:2])):
        raise ValueError("复用前须核实双线运行、两站到访和实物到货")
    q=reproduce(p)
    if any(not receipt(wm,p,position(r),r["item"]) for r in p["parts"]):
        raise ValueError("原站台或物流设备受损")
    return q


def track_receipts(wm,sites):
    linked={e["unit"] for p in sites for r in p["rails"] if (e:=receipt(wm,p,position(r),r["item"]))}
    if len(linked)!=sum(len(p["rails"]) for p in sites):
        raise ValueError("原线路缺轨")
    for p in sites:
        for row in p["stops"]+p["signals"]:
            check=p.get("rail_checks",{}).get(row.get("role",str(position(row))),{})
            device=receipt(wm,p,position(row),row["item"])
            if (not device or device["unit"]!=check.get("unit") or not check.get("rails")
                    or not set(check["rails"])<=linked):
                raise ValueError("原线路信号与轨道接入回执不完整")
        if any(p["rail_checks"].get(role,{}).get("name")!=name
               for role,name in zip(("load","drop","fuel"),p["names"])):
            raise ValueError("原线路车站名称已变化")


def verified(wm,p):
    """Only cut a new branch into an independently commissioned trunk."""
    if p.get("shared_with") or p.get("extension"):
        raise ValueError("已接岔的干线需按全部车次复核")
    q=commissioned(wm,p)
    track_receipts(wm,[p])
    return q


def corridor(wm,p):
    """Account for all services of one trunk, including trains serving other goods."""
    projects=wm.registry.projects
    if p.get("shared_with"):
        child=p
        p=projects.get(child["shared_with"],{})
        if p.get("extension",{}).get("project")!=child.get("id"):
            raise ValueError("支线未获得正线的接入确认")
    if not p.get("extension"):
        return verified(wm,p),[p]
    parent=commissioned(wm,p)
    ext=p["extension"]
    branch=projects.get(ext.get("project"),{})
    if (not branch.get("connected") or branch.get("shared_with")!=p["id"]
            or branch.get("shared_seed")!=ext.get("seed") or branch.get("shared_order")!=ext.get("order")
            or branch.get("train_id")==p["train_id"] or branch.get("extension")):
        raise ValueError("正线的所有列车须完成独立通车确认")
    child=commissioned(wm,branch)
    if (set(branch["names"][:2]).intersection(p["names"]) or branch["names"][2]!=p["names"][2]
            or branch.get("rail_checks",{}).get("fuel")!=p.get("rail_checks",{}).get("fuel")):
        raise ValueError("各车次只可共享已核实的燃料站")
    sites=[p,branch]
    track_receipts(wm,sites)
    _,change=expansion(ext["seed"],ext["order"])
    net=change["network"]
    for key in ("rail","stops","equipment","services"):
        if parent[key]+child[key]!=net[key]:
            raise ValueError("接入后的铁路与实物不一致 "+key)
    # The new signals can interleave the original ones along each track.
    actual=parent["signals"]+child["signals"]
    if len(actual)!=len(net["signals"]) or any(r not in actual for r in net["signals"]):
        raise ValueError("正线与支线的信号尚未全部切换")
    return net,sites


def crossing(wm,first,second,*,turns=None,available=None):
    """Compute the full staging bill from all trains of both physical corridors."""
    from faiThink.skills.rail_traffic import observations
    a,one=corridor(wm,first)
    b,two=corridor(wm,second)
    sites=one+two
    if (len({p["train_id"] for p in sites})!=len(sites)
            or set(n for p in one for n in p["names"]).intersection(n for p in two for n in p["names"])):
        raise ValueError("交叉线路存在重复机车或同名车站")
    fb=FaiBuild()
    center=fb._call("rail_corridor","midpoint",a,b)
    measured=observations(wm,sites,center)
    return fb._call("projects","plan",dict(kind="rail_join",first=a,second=b,
                    observations=measured,researched=sorted(wm.done),turns=turns,available=available))


def expansion(seed,order):
    fb=FaiBuild()
    base=fb._call("rail_network","design",**seed)
    train=dict(order)
    single=train.pop("load_siding_only",False)
    return base,fb._call("rail_network","extend",base,[train],load_siding_only=single)


def from_seed(seed,order):
    """Reproduce only the new service and its switches, without cloning the trunk."""
    base,proposal=expansion(seed,order)
    after=proposal["network"]
    n=proposal["kept_rail"]
    sections=[dict(r,first=r["first"]-n) for r in after["sections"] if r["first"]>=n]
    net=dict(rail=proposal["added_rail"],signals=proposal["add_signals"],sections=sections,
             services=after["services"][-1:],stops=after["stops"][proposal["kept_stops"]:],
             equipment=proposal["add_equipment"])
    if after.get("load_siding_only"):
        net["platform_tracks"]=[r for r in base["rail"] if r["item"]=="straight-rail"
            and any(dist(position(r),pt)<=4 for stop in net["stops"] if stop["role"]=="drop"
                    for pt in [stop["engine"],*(port["center"] for port in stop["ports"])])]
    return base,net,proposal["remove_signals"]


def branch(wm,p,order):
    """Design an additional service only after the original delivery is proven."""
    net=verified(wm,p)
    # Preserve all switches being installed by another construction order.
    if any(c.get("shared_with")==p["id"] and c.get("status")!="abandoned"
           for c in wm.registry.projects.values()):
        raise ValueError("这段正线已有接入作业或并行服务")
    seed={k:net[k] for k in ("origin","heading","length","spacing","name","threshold","through","bypass")}
    if net.get("exit_length"):
        seed["exit_length"]=net["exit_length"]
    seed["trains"]=[dict(id=s["id"],wagons=[c["item"] for c in s["manifest"]]) for s in net["services"]]
    base,extra,removed=from_seed(seed,order)
    if base["rail"]!=net["rail"] or extra["services"][0]["fuel"]!=p["service"]["fuel"]:
        raise ValueError("既有双线或燃料站与拟接入方案不一致")
    return seed,extra,removed


def light_traffic(wm,p):
    """Allow one extra inline drop only with recent, unqueued, low-frequency operation."""
    log=p.get("traffic_log",{})
    if any(0<=wm.tick-t<10800 and speed==0 for t,_,_,speed in log.get("track",())):
        return False
    windows=[series[-3:] for field,stamp in (("line_cycles","line_sample"),("cycles","cycle_sample"))
             if (series:=log.get(field,())) and len(series)>=3
             and 0<=wm.tick-log.get(stamp,-10800)<10800]
    # Keep the worst 30 s drop dwell below two thirds of the observed headway.
    return bool(windows and min(min(r) for r in windows)>=45)


def aprons(wm,p,ore,key,*,load_siding_only=False):
    """Feed a separate solid-material siding. The original vehicle never loads this ore."""
    order=dict(id=key,wagons=[ore])
    if load_siding_only:
        order["load_siding_only"]=True
    seed,q,removed=branch(wm,p,order)
    service=q["services"][0]
    if service["manifest"][0]["wagon"]!="cargo-wagon":
        raise ValueError("液体需要泵和独立管路")
    ends=[]
    spec=dict(origin=p["origin"],heading=p["heading"],length=p["length"],spacing=p["spacing"],
              shared_with=p["id"],shared_seed=seed,shared_order=order,remove_signals=removed,
              traffic="right",product=ore,transport="belt",label="共用双线专属装卸支线 "+ore,
              rails=q["rail"],sections=q["sections"],stops=q["stops"],signals=q["signals"],
              service=service,rolling=service["rolling"],rail_cost=sum(r["cost"] for r in q["rail"]))
    for role in ("drop","load"):
        stop=next(z for z in q["stops"] if z["role"]==role)
        sign=1 if role=="load" else -1
        heading=[sign*v for v in p["heading"]]
        side=face(*heading)
        port=stop["ports"][0]
        b=Block(key+"-"+role)
        for r in equipment(q):
            if (r.get("platform")==stop["title"] or position(r)==position(stop)
                    or role=="drop" and r["item"] in ("rail-signal","rail-chain-signal")):
                b.rows.append(r)
        def at(u,v):
            return point(port["center"],heading,u,v)
        for k in range(6):
            b.rows.append(part("transport-belt",*at(k-2.5,4.5),side,material=ore))
        edge=at(-2.5*sign,4.5)
        spec["inlet" if role=="load" else "outlet"]=edge
        b.port("input" if role=="load" else "output",ore,*tile(edge),side,450)
        for offset in (-3.5,3.5,8.5):
            b.rows.append(part("medium-electric-pole",*at(offset,2.5)))
        ends.append(b)
    # A field-side locomotive takes its first charge with the construction
    # kit. Subsequent trips use the original automatic coal depot.
    if load_siding_only:
        spec["initial_coal"]=20
    else:
        station=next(z for z in q["stops"] if z["role"]=="drop")
        heading=[-a for a in p["heading"]]
        starter=Block(key+"-starter")
        facing=face(*heading)
        starter.rows.append(part("fast-inserter",*point(station["engine"],heading,.5,1.5),
                                 turn(facing,1),material="coal",refuel=True))
        fuel=point(station["engine"],heading,.5,2.5)
        starter.rows.append(part("transport-belt",*fuel,turn(facing,-1),material="coal"))
        starter.port("input","coal",*tile(fuel),turn(facing,-1),12)
        spec["fuel_belt"]=fuel
        ends.append(starter)
    import rail_network
    trunk=set().union(*(rail_network.clearance(r) for r in p["rails"]))
    # Shared switch approaches overlap the main line's *clearance*, never
    # the centre of an already placed rail or a piece of station equipment.
    if {tuple(position(r)) for r in p["rails"]}&{tuple(position(r)) for r in q["rail"]}:
        raise ValueError("接岔位置与既有轨道重叠")
    reserved=set().union(*(rail_network.clearance(r) for r in q["rail"]))-trunk
    spec.update(reserved_cells=sorted(map(list,reserved)),materials=dict(Counter(
        r["item"] for b in ends for r in b.rows)))
    return ends,spec,reserved


def candidates(wm,free,source,target,ore,key):
    """Prefer existing full loops if the new stops leave short, routable local connections."""
    proposals=[]
    distance=dist(source,target)
    for p in wm.registry.projects.values():
        # Two independent deposits of the same ore can use different
        # station pairs on the same track. The service ID owns the slots.
        if p.get("kind")!="rail-network" or p.get("service",{}).get("id")==key:
            continue
        for single in (False,True):
            if single and not light_traffic(wm,p):
                continue
            try:
                ends,spec,reserved=aprons(wm,p,ore,key,load_siding_only=single)
                cells=set().union(*(b.cells() for b in ends))
            except ValueError:
                continue
            if not reserved|cells<=free:
                continue
            a=dist(source,spec["outlet"])
            b=dist(target,spec["inlet"])
            # A commissioned trunk has already paid for its track. Allow
            # slightly longer station leads when they still save a full
            # block of belts. No extra loop is charged to this route.
            if a+b>min(distance*.9,distance-48) or max(a,b)>distance*.59:
                continue
            # Try the separate unloading track first. Only constrain the
            # main line if terrain or belt routing prevents that alternative.
            proposals.append(((single,a+b+.08*spec["rail_cost"]),ends,spec,reserved))
    for _,ends,spec,reserved in sorted(proposals,key=lambda q:q[0]):
        yield ends,spec,reserved
