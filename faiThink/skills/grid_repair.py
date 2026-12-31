"""Observe the actual grid after construction. Pole reach alone is not a connection."""
from math import dist, floor

from faiThink.core.registry import slot_key
from faiThink.planners.power_poles import bridge
from faiThink.planners.site_select import Site
from faiThink.skills.base import part
from faiThink.skills.district import construct


def gap(site, left, right, reach):
    """Join two *different* observed networks, even for adjacent saturated poles."""
    if dist(left,right)>reach:
        return bridge(site,left,right,reach)
    x,y=[floor((u+v)/2) for u,v in zip(left,right)]
    candidates=[]
    for i in range(x-6,x+7):
        for j in range(y-6,y+7):
            pos=[i+.5,j+.5]
            a,b=dist(left,pos),dist(right,pos)
            if max(a,b)<=reach and site.free((i,j)):
                candidates.append((max(a,b),a+b,pos))
    if candidates:
        return [part("small-electric-pole",*min(candidates)[-1])]
    return []


def restore_relay(wm):
    """Oil relays also feed distant drills. Rebuild paid spans after well commissioning."""
    from faiThink.core.registry import position
    from faiThink.skills.build import build_list

    bus=wm.mem.get("factory_bus",{})
    if (not bus.get("oil_connected") or wm.surface!="nauvis" or wm.mem.get("goal")!="auto"
            or wm.players or wm.mem.get("shared") or wm.mem.get("cargo") or wm.mem.get("expedition")
            or wm.me.get("remote_view") or wm.mode!="normal" or wm.local.get("sortie")
            or not wm.complete or not wm.fresh("inv","view","world","self")
            or any(u[1]=="unit" and dist(wm.pos,u[2:4])<36 for u in wm.view.get("enemies",()))):
        return
    for pid,p in wm.registry.projects.items():
        if (not pid.startswith("well-1-relay-") or p.get("status")!="degraded"
                or p.get("surface")!=wm.surface or p.get("owner")!="self" or p.get("kind")!="relay"
                or not p.get("parts") or wm.tick<p.get("relay_retry",0)):
            continue
        if any(r["item"] not in ("small-electric-pole","medium-electric-pole")
               or p.get("confirmed",{}).get(slot_key(wm.surface,position(r)))!=r["item"]
               for r in p["parts"]):
            continue
        # A timber trip may leave the broken pole out of sight. build_list
        # rechecks ownership and any ghost before placing on the original mark.
        if not 0<=wm.tick-p.setdefault("relay_start",wm.tick)<10800:
            p.pop("relay_start",None)
            p["relay_retry"]=wm.tick+3600
            continue
        from faiThink.skills.gather import extra_timber
        if dist(wm.pos,wm.local["base"])>100 and (step:=extra_timber(wm,pid)):
            return step
        ready,step=build_list(wm,p)
        if ready:
            p.pop("relay_start",None)
            p["status"]="running"
            continue
        if step:
            step.reason="恢复跨区输电 · "+step.reason
            return step


def feeder_chain(wm,grid,drills,recent,live):
    """Recover several consecutive confirmed losses, starting at the live end."""
    from collections import deque
    from faiThink.core.registry import position
    from faiThink.plan.district import rebuilding
    from faiThink.plan.economy import hand_bill
    from faiThink.skills.base import craft,place,walk
    from faiThink.social.ownership import own_rebuild

    if (wm.mem.get("goal")!="auto" or wm.mode!="normal" or wm.me.get("health",0)<200
            or wm.local.get("staging_raid") or wm.local.get("sortie") or wm.me.get("cursor")
            or wm.me.get("driving") or max(drills.values(),default=0)<18):
        return
    starts=[q for net,q,_ in recent if net==grid]
    ends=[(q,net) for net,q,_ in recent if net!=grid and drills[net]>=18]
    if not starts or not ends:
        return
    item="small-electric-pole"
    options=[]
    for pid in wm.mem["factory_bus"]["jobs"]:
        p=wm.registry.projects[pid]
        if (not rebuilding(p) or p.get("owner")!="self" or p.get("surface")!=wm.surface
                or p.get("kind")!="belt-mine" or p.get("transport")!="belt" or not p.get("installed")
                or not p.get("regional_mine") or wm.tick<p.get("power_trip_retry",0)):
            continue
        lost=[]
        for r in p["parts"]:
            if r["item"]!=item:
                continue
            pos=position(r)
            key=slot_key(wm.surface,pos)
            if (key in wm.registry.owned or p.get("confirmed",{}).get(key)!=item
                    or not p.get("missing_units",{}).get(key) or dist(wm.pos,pos)>560):
                continue
            if wm.visible(pos):
                row=wm.at(pos,ghosts=True)
                if (not row and wm.tile(pos)!=".") or (row and not own_rebuild(wm,pid,row,item)):
                    continue
            lost.append((pos,r))
        if len(lost)<2:
            continue
        # A remembered endpoint justifies inspection. Every actual placement
        # still needs a live powered neighbour and its own original mark.
        paths=deque([[i] for i,(pos,_) in enumerate(lost) if any(dist(q,pos)<=7.5 for q in starts)])
        seen={path[0] for path in paths}
        while paths:
            path=paths.popleft()
            pos=lost[path[-1]][0]
            net=next((net for q,net in ends if dist(q,pos)<=7.5),None)
            if net is not None:
                if len(path)>1:
                    first,r=lost[path[0]]
                    options.append((-drills[net],len(path),dist(wm.pos,first),pid,first,r,net))
                break
            if len(path)>=10:
                continue
            for i,(q,_) in enumerate(lost):
                if i not in seen and dist(q,pos)<=7.5:
                    seen.add(i)
                    paths.append([*path,i])
    for neg,n,d,pid,pos,row,net in sorted(options,key=lambda option:option[:4]):
        p=wm.registry.projects[pid]
        bill=hand_bill({item:n},wm.stock,wm.done)
        if bill.locked or bill.missing:
            continue
        if not 0<=wm.tick-p.setdefault("power_trip",wm.tick)<9000:
            p.pop("power_trip",None)
            p["power_trip_retry"]=wm.tick+5400
            continue
        if d>62 or not wm.visible(pos):
            return walk(wm,pos,"核实矿场连续断开的输电线",tol=5,project=pid)
        if not any(net==grid and dist(q,pos)<=7.5 for net,q in live):
            continue
        step=place(row,pid,f"沿通电端逐根复接矿场输电线 · 余 {n} 杆，影响 {-neg} 台矿机")
        if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-1800)<1800:
            continue
        wm.mem["factory_bus"]["span_route"]=dict(pid=pid,net=net,at=wm.tick,grid=grid)
        if wm.stock[item]:
            return step
        if not wm.queued and wm.frames["inv"]["main"]["free"]>wm.cfg["executor"]["free_slots"]:
            return craft(wm,item,bill.crafts[item],pid,"一次备齐矿场断线抢修电杆")


def restore_span(wm):
    """Rebuild a verified lost pole which can rejoin a live grid to dark machines."""
    from collections import Counter
    from faiThink.core.registry import position
    from faiThink.plan.district import rebuilding
    from faiThink.plan.economy import hand_bill
    from faiThink.skills.base import craft,place
    from faiThink.social.ownership import own_rebuild

    bus=wm.mem.get("factory_bus",{})
    grid=wm.mem.get("power",{}).get("network")
    if (not grid or "blue" not in bus.get("stages",{}) or not wm.complete
            or wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or wm.mem.get("expedition") or wm.mem.get("cargo") or not wm.fresh("view","world","inv","self")
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<30 for e in wm.view.get("enemies",()))):
        return
    poles=("small-electric-pole","medium-electric-pole")
    dark=Counter()
    drills=Counter()
    outages=Counter()
    banks={}
    pumps=set()
    powered=set()
    recent=[]
    live=[]
    jobs=set(bus["jobs"])
    for e in wm.registry.local(wm.surface):
        net=e.get("electric_net")
        if not net:
            continue
        # A mine may be hundreds of tiles beyond the severed feeder.
        # Keep recent direct observations as a reason to inspect the gap.
        # Both endpoint poles and the empty mark must still be visible now.
        age=wm.view["t"]-e["last"]
        if (e["name"] in ("electric-mining-drill","pump") and net!=grid
                and 0<=age<72000 and e["project"] in jobs
                and wm.registry.projects[e["project"]].get("owner")=="self"):
            if e.get("status")=="no_power":
                if e["name"]=="electric-mining-drill":
                    outages[net]+=1
                    if age<36000:
                        banks.setdefault(net,set()).add(e["project"])
                    if age<10800:
                        drills[net]+=1
                elif e["project"] in bus.get("oil_segments",()):
                    pumps.add(net)
            elif age==0 and e.get("status")=="working":
                powered.add(net)
        if e["name"] in poles and 0<=wm.view["t"]-e["last"]<36000:
            recent.append((net,e["pos"],age))
        if e["last"]!=wm.view["t"]:
            continue
        if e["name"] in poles:
            live.append((net,e["pos"]))
        elif net!=grid and e.get("status")=="no_power" and e["project"] in jobs:
            dark[net]+=1
    # A long round trip for timber can outlast the short mine observation.
    # Only extend it for a large shared outage with a separate oil-pump
    # reading. A live machine reporting power supersedes the old evidence.
    for net in pumps-powered:
        if outages[net]>=12:
            drills[net]=outages[net]
    # Independent banks can share the last pole of a long feeder. Keep
    # the observed outage long enough to return with its replacement.
    for net,count in outages.items():
        if net not in powered and count>=18 and len(banks.get(net,()))>=2:
            drills[net]=count
    for net in powered:
        drills.pop(net,None)
    for net,count in drills.items():
        if count>=6:
            dark[net]=max(dark[net],count)
    # Rebuilding the pole is only the first half of a remote repair.
    # Check freshly observed drills on that network before crediting it.
    for pid in bus["jobs"]:
        p=wm.registry.projects[pid]
        if "power_trip" not in p or not (receipt:=p.get("power_check")):
            continue
        pos=receipt["pos"]
        pole=wm.registry.owned.get(slot_key(wm.surface,pos))
        if (not pole or pole.get("project")!=pid or pole.get("electric_net")!=grid
                or pole["last"]!=wm.view["t"] or pole["last"]<receipt["tick"]):
            continue
        bank=[e for key in receipt["drills"] if (e:=wm.registry.owned.get(key))
              and e.get("electric_net")==grid and e["last"]==wm.view["t"] and e["name"]=="electric-mining-drill"
              and e.get("status") in ("working","waiting_for_space_in_destination")]
        if not bank:
            continue
        p["power_restored"]=dict(tick=wm.view["t"],grid=grid,unit=pole["unit"],
                observed=len(bank),working=sum(e.get("status")=="working" for e in bank))
        if len(bank)==len(receipt["drills"]):
            p.pop("power_check",None)
            p.pop("power_trip",None)
    if not dark or max(dark.values())<3:
        return
    options=[]
    visits=[]
    for pid in bus["jobs"]:
        p=wm.registry.projects[pid]
        if (not rebuilding(p) or p.get("owner")!="self" or p.get("surface")!=wm.surface
                or p.get("transport")!="belt"):
            continue
        for r in p["parts"]:
            if r["item"] not in poles:
                continue
            pos=position(r)
            key=slot_key(wm.surface,pos)
            if key in wm.registry.owned or p.get("confirmed",{}).get(key)!=r["item"]:
                continue
            if not wm.visible(pos) or dist(wm.pos,pos)>62:
                remote=(p.get("kind")=="belt-mine" and p.get("regional_mine")
                        and p.get("missing_units",{}).get(key) and wm.mem.get("goal")=="auto"
                        and wm.mode=="normal" and wm.fresh("self") and wm.me.get("health",0)>=200
                        and wm.tick>=p.get("power_trip_retry",0) and dist(wm.pos,pos)<=560)
                if (not wm.queued and (remote or dist(wm.pos,pos)<=145 and dist(pos,wm.local["base"])<=150)
                        and max(drills.values(),default=0)>=12 and not wm.local.get("staging_raid")
                        and not wm.local.get("sortie")):
                    adjacent={net for net,point,age in recent if dist(point,pos)<=7.5 and (remote or age<7200)}
                    count=sum(drills[net] for net in adjacent)
                    if grid in adjacent and count>=(18 if remote else 12):
                        if remote and not 0<=wm.tick-p.setdefault("power_trip",wm.tick)<9000:
                            p.pop("power_trip",None)
                            p["power_trip_retry"]=wm.tick+5400
                            continue
                        visits.append((-count,dist(wm.pos,pos),pid,pos,r["item"]))
                continue
            adjacent={net for net,point in live if dist(point,pos)<=7.5}
            count=sum(dark[net] for net in adjacent)
            if grid not in adjacent or count<3:
                continue
            entity=wm.at(pos,ghosts=True)
            if (not entity and wm.tile(pos)!=".") or (entity and not own_rebuild(wm,pid,entity,r["item"])):
                continue
            step=place(r,pid,f"补回断网电杆，尝试为 {count} 台设备恢复供电")
            if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-1800)<1800:
                continue
            if p.get("kind")=="belt-mine" and p.get("regional_mine") and count>=6:
                keys=[slot_key(wm.surface,e["pos"]) for e in wm.registry.local(wm.surface,"electric-mining-drill")
                      if e.get("electric_net") in adjacent-{grid} and e.get("status")=="no_power"
                      and e["last"]==wm.view["t"] and e.get("project") in jobs]
                if keys:
                    p.setdefault("power_trip",wm.tick)
                    p["power_check"]=dict(tick=wm.view["t"],pos=pos,drills=keys)
            options.append((-count,dist(wm.pos,pos),r["item"],step))
    for _,_,item,step in sorted(options,key=lambda opt:opt[:2]):
        if wm.stock[item]:
            return step
        if not wm.queued and wm.frames["inv"]["main"]["free"]>wm.cfg["executor"]["free_slots"]:
            bill=hand_bill({item:1},wm.stock,wm.done)
            if not bill.missing and not bill.locked:
                return craft(wm,item,1,step.project,"就地制作断网抢修电杆")
    if step:=feeder_chain(wm,grid,drills,recent,live):
        return step
    for _,_,pid,pos,item in sorted(visits):
        from faiThink.skills.base import walk
        bill=hand_bill({item:1},wm.stock,wm.done)
        if bill.missing or bill.locked:
            continue
        leg=walk(wm,pos,"核查远端矿机停电的跨区电杆",tol=5,project=pid)
        if wm.tick-wm.mem["failures"].get(leg.key,{}).get("tick",-1800)>=1800:
            return leg


def isolated_port(wm,p):
    """A logistics network ID may exist even on a grid with no generation."""
    if (not p or p.get("kind")!="logistics" or p.get("owner")!="self" or p.get("surface")!=wm.surface
            or not p.get("hub") or wm.players or wm.mem.get("shared") or not wm.complete
            or wm.me.get("remote_view") or not wm.fresh("view","world")):
        return False
    hub=wm.at(p["hub"],"roboport")
    if (not wm.registry.owns(wm.surface,hub)
            or hub.get("status") not in ("low_power","no_power","not_connected_to_electric_network")):
        return False
    net=hub.get("electric_net")
    power=wm.mem.get("power",{})
    return bool(net and power.get("network") and net!=power["network"] and any(
                n.get("id")==net and n.get("generation_kw")==0 for n in power.get("networks",())))


def affordable(wm,count):
    from faiThink.plan.economy import hand_bill
    if not 0<count<=4:
        return False
    bill=hand_bill({"small-electric-pole":count},wm.stock,wm.done)
    return not bill.missing and not bill.locked


def local_bridge(wm):
    """Wire a completed workshop despite unrelated damage on a distant belt."""
    from faiThink.core.registry import position
    power=wm.mem.get("power",{})
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or "blue" not in bus.get("stages",{})
            or not power.get("network") or not wm.complete or wm.mode!="normal" or wm.queued
            or wm.players or wm.mem.get("shared") or wm.mem.get("cargo") or wm.mem.get("expedition")
            or wm.me.get("remote_view") or wm.local.get("sortie") or wm.frames["inv"].get("cursor_bp")
            or not wm.fresh("view","world","inv","self")
            or any(e[1]=="unit" and dist(e[2:4],wm.pos)<40 for e in wm.view.get("enemies",()))):
        return
    old=wm.registry.projects.get(bus.get("bridging"),{})
    if old and old.get("status") not in ("running","installed"):
        if (old.get("owner")!="self" or old.get("surface")!=wm.surface
                or old.get("district")!="reconnect"):
            return
        missing=[r for r in old["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned]
        if missing and (any(dist(wm.pos,position(r))>38 for r in missing)
                        or not affordable(wm,len(missing))):
            return
        return construct(wm,old)
    # Only repair observed islands. Never join two independently powered
    # grids, and allow robots to finish laying the original pole row first.
    cold={n["id"] for n in power.get("networks",()) if not n.get("generation_kw") and n.get("load_kw")}
    if cold:
        from faiThink.skills.wiring import repair
        if action:=repair(wm,cold):
            return action
    if cold and affordable(wm,1):
        return reconnect(wm,local=cold)


def reconnect(wm,*,port=None,local=None):
    bus=wm.mem["factory_bus"]
    grid=wm.mem.get("power",{}).get("network")
    if not wm.complete or not grid or not wm.fresh("view","world"):
        return
    pid=bus.get("bridging")
    if pid:
        p=wm.registry.projects[pid]
        if p["status"] not in ("installed","running"):
            return construct(wm,p)
        if wm.view["t"]<=p.get("installed",0):
            return
        bus.pop("bridging",None)
    poles={}
    dry=set()
    if port:
        if not isolated_port(wm,port):
            return
        dry.add(wm.at(port["hub"],"roboport")["electric_net"])
    for e in wm.registry.local(wm.surface):
        net=e.get("electric_net")
        if not net or wm.view["t"]!=e["last"]:
            continue
        if e["name"] in ("small-electric-pole","medium-electric-pole"):
            poles.setdefault(net,[]).append(e["pos"])
        elif (not port and e.get("status")=="no_power" and net!=grid and e["project"] in bus["jobs"]
              and wm.tick-e["first"]>600):
            if local is not None:
                p=wm.registry.projects[e["project"]]
                if (net not in local or not p.get("installed") or p.get("owner")!="self"
                        or p["status"] not in ("installed","running","commissioning")
                        or dist(wm.pos,e["pos"])>38):
                    continue
            dry.add(net)
    # Keep a short reservation through the view lag after each pole.
    # Do not register a second bypass for the very island being reconnected.
    route=bus.get("span_route")
    if route and not port:
        mine=wm.registry.projects.get(route["pid"],{})
        if (route["grid"]==grid and 0<=wm.tick-route["at"]<600
                and 0<=wm.tick-mine.get("power_trip",-9000)<9000 and mine.get("owner")=="self"
                and mine.get("surface")==wm.surface and mine.get("kind")=="belt-mine"):
            dry.discard(route["net"])
        else:
            bus.pop("span_route",None)
    if not dry or not poles.get(grid):
        return
    site=Site(wm)
    from faiThink.planners.branches import reserve
    site.busy.update(reserve(bus.get("spares",[])))
    pairs=sorted((dist(a,b),a,b) for net in dry for a in poles.get(net,()) for b in poles[grid])
    for distance,a,b in pairs[:12]:
        if distance>24: # main backbone can still be under construction
            break
        key=slot_key(wm.surface,a)
        if wm.tick-bus.get("last_bridge",{}).get(key,-100000)<3600:
            continue
        try:
            poles_needed=gap(site,a,b,wm.cfg["factory"]["pole_reach"])
        except ValueError:
            continue
        if not poles_needed or (local is not None and
                (dist(wm.pos,a)>38 or not affordable(wm,len(poles_needed)))):
            continue
        pid="bus-reconnect-"+str(len(bus["jobs"]))
        p=wm.registry.register(pid,wm.surface,wm.tick,"district",poles_needed,transport="belt",
                               district="reconnect",label="接通缺电工区",from_grid=a,to_grid=b)
        bus.setdefault("last_bridge",{})[key]=wm.tick
        bus["jobs"].append(pid)
        bus["count"]+=len(poles_needed)
        bus.update(bridging=pid,current=pid)
        return construct(wm,p)
