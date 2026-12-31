"""Protect a remote mine during an inspection, using its own pumped oil span."""
from collections import Counter
from math import dist

from faiThink.core.registry import contents,position,slot_key
from faiThink.plan.economy import hand_bill
from faiThink.planners import flame,oil_route
from faiThink.skills.base import footprint
from faiThink.skills.military import rounds,TOWER


def spans(wm):
    """Keep inlet and discharge separate. The factory-side span belongs to flame.trunk."""
    projects=wm.registry.projects
    key=None
    rows=[]
    for pid in wm.mem["factory_bus"].get("oil_segments",()):
        part=projects.get(pid,{})
        if (part.get("owner")!="self" or part.get("surface")!=wm.surface
                or part.get("status") not in ("running","installed")):
            return
        pipes=[r for r in part["parts"] if r["item"] in oil_route.PIPES]
        if part.get("booster"):
            if rows and key:
                branch=[r for p in projects.values() if p.get("oil_span")==key
                        and p.get("surface")==wm.surface and p.get("status")!="abandoned"
                        for r in p["parts"]]
                yield key,rows+branch
            key=pid
            rows=[r for r in pipes if position(r)==part["end"]]
            if len(rows)!=1:
                return
        elif key:
            rows.extend(pipes)


def candidates(wm):
    bus=wm.mem["factory_bus"]
    sites=[*wm.local.get("breaches",()),*bus.get("siege_sites",())]
    for mid in bus.get("jobs",()):
        mine=wm.registry.projects.get(mid,{})
        pos=mine.get("regional_mine")
        if (not pos or mine.get("owner")!="self" or mine.get("surface")!=wm.surface
                or not mine.get("installed") or mine.get("status")=="abandoned"
                or dist(pos,wm.local["base"])<150 or "flame-"+mid in wm.registry.projects
                or not any(r.get("lost",0)>=10 and r.get("waves",0)>=2 and
                  0<=wm.tick-r["tick"]<144000 and dist(r["pos"],pos)<42 for r in sites)):
            continue
        threat=min((r["pos"] for r in wm.local.get("nests",{}).values()
                    if r["name"].endswith("-spawner") and dist(r["pos"],pos)<=220),
                   key=lambda q:dist(q,pos),default=None)
        if not threat:
            continue
        x,y=[a-b for a,b in zip(threat,pos)]
        u,v=((1 if x>0 else -1),0) if abs(x)>abs(y) else (0,(1 if y>0 else -1))
        for key,rows in spans(wm):
            taps=[position(r) for r in rows if r["item"]=="pipe" and dist(pos,position(r))<=75
                  and (r["x"]-pos[0])*u+(r["y"]-pos[1])*v>=24]
            if taps:
                ideal=[pos[0]+52*u,pos[1]+52*v]
                yield mid,pos,key,rows,sorted(taps,key=lambda q:dist(q,ideal)),u,v


def clear_arc(wm,rows,u,v):
    guns=[position(r) for r in rows if r["item"]==flame.TURRET]
    if not guns:
        return False
    for project in wm.registry.projects.values():
        if project["surface"]!=wm.surface or project["status"]=="abandoned":
            continue
        for r in project["parts"]:
            if (project.get("id","").startswith("counterattack-") and project.get("owner")=="self"
                    and project.get("status")=="degraded" and r["item"]==TOWER
                    and slot_key(wm.surface,position(r)) not in wm.registry.owned
                    and (not wm.visible(position(r)) or not wm.at(position(r),TOWER))):
                # A destroyed post from a finished sortie has no planned
                # rebuild. A surviving post still excludes the entire arc.
                continue
            for gun in guns:
                if dist(position(r),gun)>38:
                    continue
                for x,y in footprint(r):
                    dx,dy=x+.5-gun[0],y+.5-gun[1]
                    ahead=u*dx+v*dy
                    if 3<=ahead<=32 and abs(u*dy-v*dx)<ahead+4:
                        return False
    return True


def eligible(wm,*,finish=False,workshop=False):
    from faiThink.plan.workshop_guard import sheltered
    from faiThink.planners.flame_spur import guarded_finish
    return (wm.surface=="nauvis" and wm.mem.get("goal")=="auto"
            and wm.mem.get("factory_bus",{}).get("oil_connected") and "flamethrower" in wm.done
            and wm.complete and wm.mode=="normal" and not wm.players and not wm.mem.get("shared")
            and not wm.me.get("remote_view") and not wm.mem.get("expedition") and not wm.mem.get("cargo")
            and not wm.local.get("sortie") and wm.fresh("inv","view","world")
            and (not any(e[1]=="unit" and dist(e[2:4],wm.pos)<45 for e in wm.view.get("enemies",()))
                 or workshop and sheltered(wm,wm.mem["factory_bus"])
                 or finish and guarded_finish(wm)))


def rear_sites(wm):
    """Cover a second mine behind an existing battery when attacks repeatedly get in from behind."""
    from faiThink.planners.firewall import axis
    bus=wm.mem.get("factory_bus",{})
    mines=[]
    for pid in bus.get("jobs",()):
        mine=wm.registry.projects.get(pid,{})
        if (mine.get("kind")=="belt-mine" and mine.get("owner")=="self"
                and mine.get("surface")==wm.surface and mine.get("installed")
                and mine.get("status")!="abandoned" and (q:=mine.get("capacity",{}).get("center"))
                and 165<=dist(q,wm.local["base"])<=500):
            mines.append((pid,q))
    if not mines:
        return
    lines=[(line,basis) for line in wm.registry.projects.values() if line.get("kind")=="flame"
           and line.get("owner")=="self" and line.get("surface")==wm.surface
           and line.get("status")!="abandoned" and (basis:=axis(line))]
    for line,(origin,(dx,dy)) in lines:
        if (not line.get("oil_span") or line.get("on_trunk") or line.get("rear_guard")
                or not line.get("front") or line.get("status")!="running"):
            continue
        options=[]
        for mid,q in mines:
            a,b=q[0]-origin[0],q[1]-origin[1]
            deep=-a*dx-b*dy
            if (not 42<=deep<=88 or abs(a*dy-b*dx)>28 or "flame-"+mid in wm.registry.projects
                    or any(face==(-dx,-dy) and dist(g,q)<48 for _,(g,face) in lines)
                    or not any(h.get("lost",0)>=10 and h.get("waves",0)>=2
                       and 0<=wm.tick-h["tick"]<=144000 and dist(q,h["pos"])<=32
                       and (origin[0]-h["pos"][0])*dx+(origin[1]-h["pos"][1])*dy>=deep-20
                       for h in wm.local.get("breaches",()))):
                continue
            options.append((deep,mid,q))
        if options:
            _,mid,q=max(options)
            yield mid,q,line,-dx,-dy


def rear_guard(wm):
    """Design on site only. Keep the pump span, a loaded escort and a clear arc beyond the mine."""
    from faiThink.planners.firewall import armed
    from faiThink.planners.pump_station import extent,exceeded
    if (reserve_train(wm) or wm.queued or wm.me.get("cursor") or wm.local.get("staging_raid") or wm.me.get("health",0)<225
            or wm.tick<wm.local.get("rear_retry",0) or wm.stock[flame.TURRET]+wm.stock["engine-unit"]//5<2):
        return
    for mid,center,line,u,v in rear_sites(wm):
        if (dist(wm.pos,center)>65 or not armed(wm,line)
                or wm.registry.projects[mid].get("status") not in ("running","installed")
                or not any(rounds(g)>=8 and dist(g["pos"],center)<25 and 0<=wm.tick-g["last"]<600
                           for g in wm.registry.local(wm.surface,TOWER))):
            continue
        span=next((rows for key,rows in spans(wm) if key==line["oil_span"]),None)
        if not span or any(slot_key(wm.surface,position(r)) not in wm.registry.owned for r in span):
            continue
        aim=[center[0]+22*u,center[1]+22*v]
        if (not wm.visible(aim) or any(e[1] in ("unit","turret","unit-spawner") and dist(e[2:4],aim)<42
                                      for e in wm.view.get("enemies",()))):
            continue
        taps=sorted((position(r) for r in span if r["item"]=="pipe" and dist(position(r),aim)<100),
                    key=lambda x:dist(x,aim))
        wm.local["rear_retry"]=wm.tick+1800
        for src in taps[:3]:
            pipe=wm.at(src,"pipe")
            if (not pipe or not wm.registry.owns(wm.surface,pipe) or pipe.get("summary")
                    or contents(pipe,"fluid")[oil_route.OIL]<=0):
                continue
            rows=flame.design(wm,aim,u,v,src,oil_route.OIL,count=2)
            if (sum(r["item"]==flame.TURRET for r in rows)!=2 or not clear_arc(wm,rows,u,v)
                    or not flame.connected(rows,span) or exceeded(extent(wm,pipe),rows)):
                continue
            bill=hand_bill(Counter(r["item"] for r in rows),wm.stock,wm.done)
            if bill.locked or bill.missing:
                continue
            p=wm.registry.register("flame-"+mid,wm.surface,wm.tick,"flame",rows,
                    rear_guard=line["id"],source=src,oil_span=line["oil_span"],on_trunk=False,
                    front=True,transport="pipe",oil=oil_route.OIL,label="矿区背侧喷火防线")
            return flame.service(wm,p)
        return


def reserve_train(wm):
    """Don't spend the last locomotive engines on a new front while commissioning a branch."""
    return (not wm.stock["locomotive"] and any(p.get("kind")=="rail-network" and p.get("shared_with")
            and p.get("surface")==wm.surface and p.get("owner")=="self" and p.get("connected")
            and not p.get("cars") and not p.get("auto_tick") and p.get("status")!="abandoned"
            for p in wm.registry.projects.values()))


def stock_for_visit(wm,target,bins):
    """Only top up from the usual capped depots on an already scheduled trip."""
    if not eligible(wm):
        return
    rear=not reserve_train(wm) and any(dist(pos,target)<60 for _,pos,*_ in rear_sites(wm))
    if not rear and not any(dist(pos,target)<60 for _,pos,*_ in candidates(wm)):
        return
    bins.setdefault("defense-engines",{}).update({"engine-unit":20,"pipe":150 if rear else 100})
    bins.setdefault("bus-metals",{})["steel-plate"]=120
    bins.setdefault("bus-pickup-regional-steel-plate",{})["steel-plate"]=120


def pack_defence(wm,pid):
    """Stock the western mine's current repair trip, never send a second crew for an empty chest."""
    if (not eligible(wm) or wm.queued or wm.frames["inv"]["main"].get("free",0)<8
            or dist(wm.pos,wm.local["base"])>115 or wm.local.get("staging_raid")):
        return
    p=wm.registry.projects[pid]
    center=p.get("capacity",{}).get("center")
    rear=bool(center and not reserve_train(wm) and
              any(dist(q,center)<50 for _,q,*_ in rear_sites(wm)))
    if p.get("installed") is None or not rear and (not p.get("regional_mine") or
            not any(mid==pid for mid,*_ in candidates(wm))):
        return
    from faiThink.skills.base import transfer,walk
    from faiThink.skills.military import AP,reserve
    since=p.setdefault("defence_kit",wm.tick)
    if wm.tick-since>36000:
        p["defence_kit"]=wm.tick
    elif not 0<=wm.tick-since<7200:
        return
    need=max(0,2-wm.stock[flame.TURRET])
    bins=(("defense-engines","engine-unit",need*5,20),
          ("defense-engines","pipe",need*10+(100 if rear else 16),150 if rear else 80),
          ("bus-pickup-regional-steel-plate","steel-plate",need*30+30,120),
          ("bus-metals","steel-plate",need*30+30,120),
          ("bus-pickup-"+AP,AP,50,100))
    choices=[]
    for key,item,minimum,target in bins:
        have=reserve(wm,AP) if item==AP else wm.stock[item]
        if have>=minimum:
            continue
        depot=wm.registry.projects.get(key,{})
        pos=depot.get("bins",{}).get(item,{}).get("pos")
        if (not pos or depot.get("owner")!="self" or depot.get("transport")!="belt"
                or depot.get("surface")!=wm.surface or depot["status"] not in ("running","installed")):
            continue
        old=wm.registry.owned.get(slot_key(wm.surface,pos))
        if not old or old["project"]!=key:
            continue
        visible=wm.visible(pos)
        row=wm.at(pos) if visible else old
        if (not row or visible and (row.get("type")!="container" or not wm.registry.owns(wm.surface,row))
                or not visible and wm.tick-old["last"]>21600):
            continue
        n=min(target-have,contents(row)[item])
        if n<minimum-have:
            continue
        choices.append((dist(pos,wm.pos),item,key,pos,n,visible))
    if choices:
        _,item,key,pos,n,visible=min(choices)
        if not visible:
            return walk(wm,pos,"为受袭矿场备齐喷火防线组件 "+item,4,pid)
        return transfer(wm,"take",wm.at(pos),item,n,pid,"装载矿场掩护物资 "+item)


def resupply(wm,mine,target):
    """Add materials for a destroyed, already plumbed battery to the same mine trip."""
    from faiThink.plan.fire_crew import stock
    from faiThink.plan.supply_chain import missing
    from faiThink.planners.firewall import axis
    if (not eligible(wm) or wm.queued or dist(wm.pos,wm.local["base"])>105
            or wm.frames["inv"]["main"].get("free",0)<6 or wm.me.get("cursor")):
        return
    for line in wm.registry.projects.values():
        if (line.get("kind")!="flame" or line.get("owner")!="self" or line.get("surface")!=wm.surface
                or not line.get("oil_span") or line.get("workshop_spur") or line.get("mine_spur")
                or not line.get("installed") or line.get("status") not in ("degraded","building")
                or not (basis:=axis(line)) or dist(basis[0],target)>85):
            continue
        need=Counter(r["item"] for r in missing(wm,line))
        if not need[flame.TURRET] or need.total()>12 or set(need)-{flame.TURRET,"pipe","pipe-to-ground"}:
            continue
        step=stock(wm,mine,need,need[flame.TURRET])
        if step and step.name=="take":
            return step


def servicing_mine(wm,project):
    """Do not interrupt this repair with a depot trip for a turret that is not in the bag."""
    from faiThink.plan.supply_chain import missing
    if not wm.stock["electric-mining-drill"] or not project.get("installed") or wm.stock[flame.TURRET]:
        return False
    for pid in wm.mem["factory_bus"].get("jobs",()):
        p=wm.registry.projects.get(pid,{})
        if (p.get("kind")=="belt-mine" and p.get("owner")=="self" and p.get("installed")
                and p.get("surface")==wm.surface and p.get("status") in ("degraded","building")
                and any(r["item"]=="electric-mining-drill" and dist(wm.pos,position(r))<90
                        for r in missing(wm,p))):
            return True
    return False


def rearm(wm,line,*,preview=False):
    """Take replacement guns to a previously supplied oil span, then verify fuel."""
    from faiThink.plan.fire_crew import stock
    from faiThink.plan.supply_chain import missing
    from faiThink.planners.firewall import axis
    from faiThink.skills.base import craft,walk
    from faiThink.skills.military import MAGAZINES,reserve
    if (line.get("kind")!="flame" or not line.get("oil_span") or line.get("workshop_spur")
            or line.get("mine_spur") or line.get("owner")!="self" or line.get("surface")!=wm.surface
            or line.get("status") not in ("building","degraded","installed") or not line.get("front")
            or not line.get("installed") or not line.get("source") or not line.get("oil")
            or not eligible(wm) or wm.me.get("cursor") or wm.tick<line.get("check_after",0)
            or not (basis:=axis(line)) or wm.frames["inv"]["main"].get("free",0)<4):
        return
    mid=line["id"].removeprefix("flame-")
    mine=wm.registry.projects.get(mid,{})
    center=basis[0]
    site=mine.get("regional_mine") or line.get("rear_guard") and mine.get("capacity",{}).get("center")
    if (mid not in wm.mem["factory_bus"].get("jobs",()) or mine.get("kind")!="belt-mine"
            or mine.get("owner")!="self" or not mine.get("installed") or mine.get("surface")!=wm.surface
            or mine.get("status")=="abandoned" or not site
            or dist(center,site)>85 or not 155<dist(wm.local["base"],center)<520
            or sum(reserve(wm,k) for k in MAGAZINES)<16 or wm.me.get("health",0)<230
            or (wm.queued and not wm.queued[flame.TURRET])
            or any(e[1] in ("unit","turret","unit-spawner") and dist(center,e[2:4])<45
                   for e in wm.view.get("enemies",()))):
        return
    need=Counter(r["item"] for r in missing(wm,line))
    if need.total()>14 or set(need)-{flame.TURRET,"pipe","pipe-to-ground"}:
        return
    n=need[flame.TURRET]
    if not 1<=n<=2:
        return
    distance=dist(wm.pos,center)
    if distance>60 and dist(wm.pos,wm.local["base"])>118 and not wm.stock[flame.TURRET]+wm.queued[flame.TURRET]:
        return
    bill=hand_bill(need,wm.stock+wm.queued,wm.done)
    if bill.locked:
        return
    pickup=None
    if bill.missing:
        if wm.queued or dist(wm.pos,wm.local["base"])>105:
            return
        pickup=stock(wm,line,need,n)
        if not pickup or len(bill.missing)>1:
            return
        if (pickup.name=="take" and pickup.args.get("count",0)<bill.missing.get(pickup.args["item"],1)):
            return
    if preview:
        return n,round(distance)
    if pickup:
        return pickup
    pid=line["id"]
    if wm.stock[flame.TURRET]+wm.queued[flame.TURRET]<n and not wm.queued:
        return craft(wm,flame.TURRET,n-wm.stock[flame.TURRET],pid,"成对备齐已接油矿区的受损喷火炮塔")
    if distance>40:
        return walk(wm,line["source"],"携喷火塔回到矿区油管内侧",tol=6,project=pid)
    step=flame.service(wm,line)
    if step and step.name in ("walk_to","craft","place","place_series","mine","rotate","pickup"):
        return step


def propose(wm):
    if not eligible(wm,finish=True):
        return
    from faiThink.planners import flame_spur
    from faiThink.plan.progress import survey_in_progress
    # A nearby half-built fortification must not send a surveyor to a
    # distant depot. That just reverses the walk at the edge of the site.
    if survey_in_progress(wm.mem.get("factory_bus",{})):
        return
    if step:=flame_spur.propose(wm):
        return step
    if dist(wm.pos,wm.local["base"])<130:
        return
    for project in wm.registry.projects.values():
        if (project.get("oil_span") and not project.get("mine_spur") and not project.get("workshop_spur")
                and project["surface"]==wm.surface and project.get("owner")=="self"
                and project["status"] not in ("running","abandoned") and dist(wm.pos,project["source"])<85
                and wm.tick>=project.get("check_after",0)):
            if servicing_mine(wm,project):
                lost=Counter(r["item"] for r in project["parts"]
                             if slot_key(wm.surface,position(r)) not in wm.registry.owned)
                if lost[flame.TURRET] and not wm.queued[flame.TURRET]:
                    lost[flame.TURRET]=1
                    bill=hand_bill(lost,wm.stock,wm.done)
                    if bill.missing or bill.locked:
                        continue
            return flame.service(wm,project)
    if step:=rear_guard(wm):
        return step
    if (wm.queued or wm.tick<wm.local.get("field_flame_retry",0)
            or wm.stock[flame.TURRET]+wm.stock["engine-unit"]//5<2):
        return
    for mid,pos,key,span,taps,u,v in candidates(wm):
        if (dist(wm.pos,pos)>70 or not any(rounds(g)>=5 and dist(g["pos"],pos)<28
                                         for g in wm.registry.local(wm.surface,TOWER))):
            continue
        if any(slot_key(wm.surface,position(r)) not in wm.registry.owned for r in span):
            continue
        for source in taps[:3]:
            pipe=wm.at(source,"pipe")
            anchor=[source[0]+10*u,source[1]+10*v]
            if (not pipe or not wm.registry.owns(wm.surface,pipe) or pipe.get("summary")
                    or contents(pipe,"fluid")[oil_route.OIL]<=0 or not wm.visible(anchor)):
                continue
            rows=flame.design(wm,anchor,u,v,source,oil_route.OIL,count=2)
            if not rows or not clear_arc(wm,rows,u,v) or not flame.connected(rows,span):
                continue
            bill=hand_bill(Counter(r["item"] for r in rows),wm.stock,wm.done)
            if bill.missing or bill.locked:
                continue
            p=wm.registry.register("flame-"+mid,wm.surface,wm.tick,"flame",rows,oil=oil_route.OIL,
                    source=source,oil_span=key,on_trunk=False,front=True,transport="pipe",label="矿区侧翼喷火防线")
            return flame.service(wm,p)
        wm.local["field_flame_retry"]=wm.tick+1200
        break
