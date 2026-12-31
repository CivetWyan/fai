"""Protect an exposed launch workshop from a nearby colony behind the existing fuel line."""
from collections import Counter
from math import dist

from faiThink.core.registry import contents,position,slot_key
from faiThink.plan.economy import hand_bill
from faiThink.planners import flame,flame_spur,oil_route
from faiThink.skills.base import craft,transfer,walk
from faiThink.skills.military import TOWER,rounds


def candidates(wm):
    from faiThink.plan.workshop_guard import sites
    from faiThink.plan.supply_chain import missing
    from faiThink.planners.firewall import axis
    projects=wm.registry.projects
    bus=wm.mem["factory_bus"]
    for line,q,_,damaged in sites(wm,bus):
        if (not line.get("installed") or not line.get("robot_done")
                or line.get("oil_retry",0)>wm.tick or "flame-"+line["id"] in projects
                or dist(wm.pos,q)>60):
            continue
        hits={tuple(a["pos"]) for a in wm.local.get("attacks",()) if a.get("pos")
              and a["tick"]>=line["installed"] and 0<=wm.tick-a["tick"]<72000 and dist(q,a["pos"])<18}
        if len(hits)<5 and (not damaged or len(missing(wm,line))<8):
            continue
        guards=[g for g in wm.registry.local(wm.surface,TOWER) if dist(g["pos"],q)<20
                and rounds(g)>=8 and 0<=wm.tick-g.get("last",-7200)<7200]
        if len(guards)<2:
            continue
        nests=[n["pos"] for n in wm.local.get("nests",{}).values() if n["name"].endswith("-spawner")]
        if not nests:
            continue
        nest=min(nests,key=lambda n:dist(n,q))
        if not 50<=dist(nest,q)<=156:
            continue
        x,y=[a-b for a,b in zip(nest,q)]
        u,v=((1 if x>0 else -1),0) if abs(x)>abs(y) else (0,(1 if y>0 else -1))
        offset=12+max((r["x"]-q[0])*u+(r["y"]-q[1])*v for r in line["parts"])
        front=[q[0]+(offset-7)*u,q[1]+(offset-7)*v]
        if (offset>36 or not wm.visible(front) or any(dist(front,n)<37 for n in nests)
                or any(p["kind"]=="flame" and p.get("surface")==wm.surface and p["status"]!="abandoned"
                    and (info:=axis(p)) and info[1]==(u,v) and dist(info[0],front)<=20 for p in projects.values())):
            continue
        yield line,q,u,v,offset


def surplus(wm,pid,amount):
    """Take only stalled excess engines from a completed automatic assembly line."""
    options=[]
    stock=0
    for e in wm.registry.local(wm.surface):
        if (e.get("recipe")!="engine-unit" or e.get("status")!="full_output" or not e.get("unit")
                or not 0<=wm.tick-e["last"]<10800 or dist(wm.pos,e["pos"])>115):
            continue
        line=wm.registry.projects.get(e["project"],{})
        if (not line.get("installed") or line.get("owner")!="self" or line.get("transport")!="belt"
                or line.get("status") not in ("running","installed") or not line.get("produced_tick")):
            continue
        qty=contents(e,"output")["engine-unit"]
        if qty>=2:
            options.append((dist(wm.pos,e["pos"]),e,qty))
            stock+=qty
    if not options or stock<min(4,amount):
        return
    _,e,count=min(options,key=lambda choice:choice[0])
    if not wm.visible(e["pos"]):
        return walk(wm,e["pos"],"复核已满的发动机输出槽",project=pid)
    live=wm.at(e["pos"],e["name"])
    if (wm.registry.owns(wm.surface,live) and live.get("status")=="full_output"
            and live.get("recipe")=="engine-unit" and contents(live,"output")["engine-unit"]>=count):
        return transfer(wm,"take",live,"engine-unit",min(amount,count),pid,"取满槽多余发动机，建设车间外侧喷火防线")


def propose(wm):
    from faiThink.plan.fire_crew import stock
    from faiThink.planners.mine_flame import eligible
    from faiThink.plan.progress import survey_in_progress
    bus=wm.mem.get("factory_bus",{})
    if (not eligible(wm,workshop=True) or wm.me.get("cursor") or wm.local.get("staging_raid") or survey_in_progress(bus)
            or "space-platform-foundation" not in bus.get("stages",{}) or wm.me.get("health",0)<200
            or wm.frames["inv"]["main"].get("free",0)<4 or dist(wm.pos,wm.local["base"])>145):
        return
    work=next((p for p in wm.registry.projects.values() if p.get("workshop_spur")
               and p["surface"]==wm.surface and p["owner"]=="self"
               and p.get("status") not in ("running","abandoned")),None)
    if not work and not wm.queued:
        for line,q,u,v,offset in candidates(wm):
            line["oil_retry"]=wm.tick+7200
            plan=flame_spur.plan(wm,q,u,v,offset=offset,reserve=True)
            if not plan:
                return
            src,rows=plan
            # Check the final positions after the planner's parallel shifts.
            if any(dist(position(r),e["pos"])<36 for r in rows if r["item"]==flame.TURRET
                   for e in wm.local.get("nests",{}).values()):
                return
            work=wm.registry.register("flame-"+line["id"],wm.surface,wm.tick,"flame",rows,
                    workshop_spur=line["id"],oil_span="delivery",front=True,on_trunk=True,
                    oil=oil_route.OIL,transport="pipe",source=src,label="受袭车间外侧喷火双炮")
            break
    if not work or work.get("check_after",0)>wm.tick:
        return
    pid=work["id"]
    if (work.get("robot_gun") and work.get("pasted") and not work.get("robot_done")
            and 0<=wm.tick-work["pasted"]["at"]<3600):
        return
    todo=Counter(r["item"] for r in work["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned)
    progress=work.get("workshop_watch",{})
    if progress.get("left")!=todo.total():
        progress=work["workshop_watch"]=dict(left=todo.total(),at=wm.tick)
    elif not 0<=wm.tick-progress["at"]<9000:
        work.pop("workshop_watch",None)
        # A turret can finish at the end of a long supply run. Allow
        # one short delivery extension before releasing the assignment.
        if (not progress.get("delivery") and todo.total()==todo[flame.TURRET] and
                (wm.stock[flame.TURRET] or wm.queued[flame.TURRET])):
            work["workshop_watch"]=dict(left=todo.total(),at=wm.tick-5400,delivery=True)
        elif (progress.get("delivery") and not progress.get("arrival") and wm.stock[flame.TURRET]
              and todo.total()==todo[flame.TURRET]==1 and any(
                  r["item"]==flame.TURRET and dist(wm.pos,position(r))<=24
                  and slot_key(wm.surface,position(r)) not in wm.registry.owned for r in work["parts"])):
            work["workshop_watch"]=dict(left=1,at=wm.tick-7800,delivery=True,arrival=True)
        else:
            work["check_after"]=wm.tick+5400
            return
    if (wm.queued[flame.TURRET] and not wm.stock[flame.TURRET] and todo[flame.TURRET]
            and todo.total()==todo[flame.TURRET]):
        # Stay behind the gun line while finishing the paid turret.
        from faiThink.planners.firewall import axis
        center,(u,v)=axis(work)
        point=[center[0]-9*u,center[1]-9*v]
        if dist(wm.pos,point)>12:
            return walk(wm,point,"携在制喷火塔返回受袭车间内侧",tol=3,project=pid)
        return
    if todo[flame.TURRET] and wm.stock[flame.TURRET] and todo.total()==todo[flame.TURRET]:
        # One paid gun can already cover the feeder while the next is still unfunded.
        return flame.service(wm,work)
    if not wm.queued and todo:
        bill=hand_bill(todo,wm.stock,wm.done)
        if (bill.missing or bill.seconds>90) and (step:=stock(wm,work,todo,todo[flame.TURRET])):
            return step
        if (todo[flame.TURRET] in (1,2) and not wm.stock[flame.TURRET]
                and not bill.missing and not bill.locked):
            # Start the pair on the way to the pipes. The first completed
            # turret can cover the crew as the second one finishes.
            return craft(wm,flame.TURRET,todo[flame.TURRET],pid,"提前制作喷火炮塔，封闭受袭车间外侧缺口")
        need=bill.missing["engine-unit"]
        if need and (step:=surplus(wm,pid,need)):
            return step
        if need and not any(r["item"]=="pipe" and wm.stock["pipe"] and
                            slot_key(wm.surface,position(r)) not in wm.registry.owned for r in work["parts"]):
            work["check_after"]=wm.tick+1800
            return
    return flame.service(wm,work)
