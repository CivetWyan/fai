"""Carry a pipe kit and extend the trunk only across observed terrain."""
from math import ceil, dist

from faiThink.core.registry import position
from faiThink.planners.oil_route import OIL, booster, connect, extent, previous
from faiThink.plan.economy import hand_bill
from faiThink.skills.base import craft, walk
from faiThink.skills.district import construct
from faiThink.skills.logistics_self import fetch, pending_materials, supply


def pipe_order(distance, buried):
    """Allow a few short crossings and bends in each 40-tile link."""
    if not buried:
        return {"pipe":min(1200,ceil(distance*1.25))}
    return {"pipe-to-ground":min(144,2*ceil(distance/9)), "pipe":min(160,ceil(distance/5))}


def prefabricate(wm, distance):
    """Queue only paid pairs, leaving enough straight pipe to join the next span."""
    if distance<38:
        return
    from faiThink.skills.batch import available
    stock=wm.stock
    buried=available(wm,"pipe-to-ground")
    target=pipe_order(distance,buried)
    cap=wm.cfg["executor"]["max_craft"]
    if set(wm.queued)-{"pipe-to-ground"}:
        return
    if buried and not wm.queued and stock["pipe-to-ground"]<14:
        # Recipe consumes loose pipes before plates. Queue a short batch
        # to leave time for the exposed joints before the next span.
        missing=target["pipe-to-ground"]-stock["pipe-to-ground"]
        # Automatic intermediate pipes are reserved by the hand queue.
        # Limit this to ~12 seconds near a work face. A large batch can
        # otherwise hold up the one loose pipe just downstream of a pump.
        cap_pairs=min(10,(24+stock["pipe"])//11)
        count=min(cap,cap_pairs,ceil(missing/2),(stock["iron-plate"]+stock["pipe"])//15,
                  stock["iron-plate"]//5)
        if count>0:
            return craft(wm,"pipe-to-ground",count,"oil-trunk","沿途预制地下管道")
    if stock["pipe"]<10:
        qty=min(18-stock["pipe"],stock["iron-plate"],cap)
        if qty>0:
            return craft(wm,"pipe",qty,"oil-trunk","预制管道接头")


def stage(wm, pumps, distance):
    """Wait for real engine production only when the surveyed route requires a pump."""
    bus=wm.mem["factory_bus"]
    if pumps and wm.stock["pump"]<pumps:
        if wm.stock["engine-unit"]+wm.stock["pump"]<pumps:
            from faiThink.plan.security import engine_pickup
            wm.mem["waiting"]="原油干管需要加压泵，先接通发动机取料点"
            if step:=engine_pickup(wm,early=True):
                return False,step
            if wm.registry.projects.get("defense-engines",{}).get("status") not in ("installed","running"):
                return False,None
        return supply(wm,{"pump":pumps},"oil-trunk")
    home=wm.local.get("base")
    city=home and dist(home,wm.pos)<115
    if (city and distance>150 and bus.get("pipe_departure") and
            wm.tick-bus["pipe_departure"]>5400 and wm.stock["iron-plate"]<150 and not wm.queued):
        bus.pop("pipe_departure",None)
    if not bus.get("pipe_departure"):
        from faiThink.skills.batch import available
        kit=pipe_order(distance,available(wm,"pipe-to-ground"))
        # A trip for timber can cross the home perimeter. Keep that order
        # until the poles are paid for so the next waypoint cannot reverse it.
        if pumps and wm.stock["small-electric-pole"]<2*pumps:
            if step:=supply(wm,{"small-electric-pole":2*pumps},"oil-trunk")[1]:
                return False,step
        unpaid=pending_materials(wm,kit)
        missing=hand_bill(unpaid,wm.stock,wm.done).missing["iron-plate"]
        if missing and wm.frames["inv"]["main"]["free"]>wm.cfg["executor"]["free_slots"]+1:
            # A running pipe assembler can pay most of the underground bill.
            # Convert its output to pairs while collecting the rest of the kit.
            if (buried:=kit.get("pipe-to-ground")) and not wm.queued and wm.stock["pipe"]>=50:
                count=min(10,wm.cfg["executor"]["max_craft"],wm.stock["pipe"]//10,
                          max(0,(wm.stock["iron-plate"]-25)//5),(buried-wm.stock["pipe-to-ground"])//2)
                if count>0:
                    return False,craft(wm,"pipe-to-ground",count,"oil-trunk","将管道库存预制成地下管道")
            iron=None
            if any(dist(src["pos"],wm.pos)<=20 for src in wm.registry.sources(wm.surface,"iron-plate",wm.pos)):
                iron=fetch(wm,"iron-plate","oil-trunk",count=missing,minimum=min(40,missing))
                if iron and iron.name=="take" and dist(iron.expect.get("pos",wm.pos),wm.pos)<=20:
                    return False,iron
            if missing>=40 and city:
                if step:=fetch(wm,"pipe","oil-trunk",count=min(200,missing),minimum=40):
                    return False,step
            if iron or (iron:=fetch(wm,"iron-plate","oil-trunk",count=missing,minimum=min(40,missing))):
                return False,iron
            # One empty chest must not send the builder 500 tiles away with
            # a third of the bill. Let the rest of the campus progress while
            # the taps refill. Fall back to incremental construction if needed.
            if distance>220 and city and missing>max(60,distance*.22):
                since=bus.setdefault("pipe_loading",wm.tick)
                if 0<=wm.tick-since<10800:
                    wm.mem["waiting"]="等待管道和铁板到货，继续其他工地"
                    return False,None
        bus.pop("pipe_loading",None)
        bus["pipe_departure"]=wm.tick
    if step:=prefabricate(wm,distance):
        return False,step
    return True,None


def feed(wm):
    bus=wm.mem["factory_bus"]
    projects=wm.registry.projects
    start=projects["well-1"]["tap"]
    header=[position(r) for r in projects["bus-petrochem"]["parts"] if r.get("fluid")==OIL]
    target=position(next(r for r in projects["bus-petrochem"]["parts"] if r.get("tap")==OIL))
    for pid in bus.setdefault("oil_segments",[]):
        p=projects[pid]
        if p["status"] not in ("installed","running"):
            # If a shortfall or an attack took us back to the factory, refill
            # for the whole remaining distance before resuming this segment.
            distance=dist(start,target)
            if (distance>155 and dist(wm.pos,wm.local.get("base",start))<106 and
                    (not bus.get("pipe_departure") or wm.tick-bus["pipe_departure"]>=5400)
                    and not p.get("installed")):
                if not wm.queued and wm.stock["iron-plate"]<150:
                    bus.pop("pipe_departure",None)
                if not bus.get("pipe_departure"):
                    ready,step=stage(wm,0,distance)
                    if not ready:
                        return False,step
            step=construct(wm,p)
            if step or p["status"] not in ("installed","running"):
                return False,step
        start=p["end"]
    if dist(start,target)==1:
        bus.setdefault("oil_connected",wm.tick)
        return True,None
    bus.pop("oil_connected",None)
    wm.mem["waiting"]="铺设油田至炼油厂的原油管"
    active=previous(wm)
    cells=[position(r) for r in active]
    span=extent(cells)
    total=extent([*cells,*header,target])
    pumps=max(0,ceil((total-296)/218))
    ready,step=stage(wm,pumps,dist(start,target))
    if not ready:
        return False,step
    if not wm.visible(start) or dist(wm.pos,start)>16:
        return False,walk(wm,start,"前往原油管道接头",project="oil-trunk")
    boost=bool(pumps and span>=150)
    proposal=booster(wm,start,target) if boost else None
    if boost and not proposal and span>=272:
        raise ValueError("输油泵需要近旁供电和三格直线")
    if not proposal:
        boost=False
        proposal=connect(wm,start,target,active)
    if not proposal:
        raise ValueError("原油管道需复勘可达岸线和供电走廊")
    path,end=proposal
    pid="bus-oil-"+str(len(bus["oil_segments"])+1)
    p=wm.registry.register(pid,wm.surface,wm.tick,"pipe-line",path,end=end,booster=boost,
                           label="原油中继泵" if boost else "原油干管",district="oil",transport="belt")
    bus["oil_segments"].append(pid)
    bus["jobs"].append(pid)
    bus["count"]+=len(path)
    return False,construct(wm,p)
