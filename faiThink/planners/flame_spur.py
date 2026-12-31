"""Branch from the consumer side of the oil trunk to a nearby exposed mine."""
from collections import Counter
from math import dist

from faiThink.core.registry import contents, position
from faiThink.plan.economy import hand_bill
from faiThink.planners import flame, oil_route
from faiThink.skills.military import TOWER,rounds


def candidates(wm):
    """Require a real breach and a live return point on the inside of the mine."""
    for key in wm.mem["factory_bus"].get("jobs",()):
        mine=wm.registry.projects[key]
        center=mine.get("capacity",{}).get("center")
        if (not center or mine.get("kind")!="belt-mine" or mine.get("surface")!=wm.surface
                or mine.get("owner")!="self" or not mine.get("installed") or mine.get("status")=="abandoned"
                or not 165<=dist(center,wm.local["base"])<=290 or "flame-"+key in wm.registry.projects
                or not any(r.get("lost",0)>=10 and 0<=wm.tick-r["tick"]<=144000 and
                           dist(center,r["pos"])<40 for r in wm.local.get("breaches",()))):
            continue
        if not any(rounds(g)>=8 and dist(center,g["pos"])<=32
                   for g in wm.registry.local(wm.surface,TOWER)):
            continue
        closest=min((e["pos"] for e in wm.local.get("nests",{}).values()
                     if e["name"].endswith("-spawner")),key=lambda q:dist(center,q),default=None)
        if not closest or not 68<=dist(closest,center)<=180:
            continue
        x,y=[b-a for a,b in zip(center,closest)]
        u,v=((1 if x>0 else -1),0) if abs(x)>abs(y) else (0,(1 if y>0 else -1))
        if any((g["pos"][0]-center[0])*u+(g["pos"][1]-center[1])*v>=8
               and dist(center,g["pos"])<46 for g in wm.registry.local(wm.surface,flame.TURRET)):
            continue
        yield key,center,u,v


def plan(wm,center,u,v,*,offset=30,reserve=False):
    """Check both the 320-tile network bound and clear fire beyond the drills."""
    from faiThink.planners.mine_flame import clear_arc
    span=flame.trunk(wm)
    if not span or not flame.connected(span):
        return
    anchor=[center[0]+offset*u,center[1]+offset*v]
    taps=[position(r) for r in span if r["item"]=="pipe" and dist(position(r),anchor)<151]
    for src in sorted(taps,key=lambda q:dist(q,anchor))[:3]:
        pipe=wm.at(src,"pipe")
        if (not pipe or not wm.registry.owns(wm.surface,pipe) or pipe.get("summary")
                or contents(pipe,"fluid")[oil_route.OIL]<=0):
            continue
        for advance in (0,-2,2,-4):
            aim=[anchor[0]+u*advance,anchor[1]+v*advance]
            if not wm.visible(aim):
                continue
            rows=flame.design(wm,aim,u,v,src,oil_route.OIL,count=2)
            if sum(d["item"]==flame.TURRET for d in rows)!=2 or not clear_arc(wm,rows,u,v):
                continue
            from faiThink.planners.pump_station import station,extent,exceeded
            bounds=extent(wm,pipe)
            if not flame.connected(rows,span) or exceeded(bounds,rows):
                split=station(wm,rows,src)
                if not split:
                    continue
                i=split["index"]
                if not flame.connected(rows[:i],span) or exceeded(bounds,rows[:i]):
                    continue
                rows[i:i+1]=split["kit"]
            bill=hand_bill(Counter(r["item"] for r in rows),wm.stock,wm.done)
            if not bill.locked and (not bill.missing or reserve):
                return src,rows


def active(wm,p):
    return (p.get("mine_spur") and p.get("surface")==wm.surface and p.get("owner")=="self"
            and p.get("status") not in ("abandoned","running") and p.get("check_after",0)<=wm.tick
            and (dist(wm.pos,p["source"])<65 or dist(wm.pos,p["mine_spur"])<85))


def guarded_finish(wm):
    """An idle sentry beyond the mine must not recall a crew already in gun cover."""
    from faiThink.core.registry import slot_key
    if (wm.me.get("health",0)<.9*wm.me.get("max_health",250)
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<30 for e in wm.view.get("enemies",()))
            or not any(rounds(g)>=8 and dist(wm.pos,g["pos"])<14 and 0<=wm.tick-g.get("last",-240)<240
                       for g in wm.registry.local(wm.surface,TOWER))):
        return False
    for p in wm.registry.projects.values():
        if not active(wm,p) or p.get("installed") or not p.get("parts"):
            continue
        guns=[position(r) for r in p["parts"] if r["item"]==flame.TURRET]
        if (not guns or any(dist(wm.pos,g)>18 for g in guns)
                or any(e[1] in ("unit","turret","unit-spawner") and dist(g,e[2:4])<28
                       for g in guns for e in wm.view.get("enemies",()))):
            continue
        if all(r["item"]==flame.TURRET or
               wm.registry.owned.get(slot_key(wm.surface,position(r)),{}).get("project")==p["id"]
               for r in p["parts"]):
            return True
    return False


def interrupted(wm,p):
    """Protect and refit a partially commissioned spur after a real loss."""
    from faiThink.core.registry import slot_key
    return (p.get("mine_spur") and p.get("surface")==wm.surface and p.get("owner")=="self"
            and p.get("status") in ("building","degraded","installed")
            and p.get("check_after",0)<=wm.tick and p.get("relief_after",0)<=wm.tick
            and any(r["item"]==flame.TURRET and
                    p.get("confirmed",{}).get(slot_key(wm.surface,position(r)))==flame.TURRET and
                    slot_key(wm.surface,position(r)) not in wm.registry.owned for r in p["parts"]))


def dispatch(wm,lines):
    from faiThink.plan.progress import survey_in_progress
    bus=wm.mem["factory_bus"]
    if bus.get("mine_relief"):
        return True
    return (not survey_in_progress(bus) and dist(wm.pos,wm.local["base"])<120
            and not wm.queued and any(interrupted(wm,p) for p in lines))


def relief(wm):
    """Stage a complete pair and its gun escort before leaving the builder depot."""
    from faiThink.core.registry import slot_key
    from faiThink.plan.fire_crew import stock
    from faiThink.plan.firewall import supply
    from faiThink.plan.progress import survey_in_progress
    from faiThink.planners import defense
    from faiThink.planners.firewall import WALL,axis
    from faiThink.skills.base import craft,walk
    from faiThink.skills.logistics_self import fetch
    from faiThink.skills.military import AP,reserve
    bus=wm.mem["factory_bus"]
    crew=bus.get("mine_relief")
    if not crew:
        if (wm.queued or dist(wm.pos,wm.local["base"])>=120 or survey_in_progress(bus)
                or wm.local.get("staging_raid") or wm.me.get("cursor")):
            return
        p=next((p for p in wm.registry.projects.values() if interrupted(wm,p)),None)
        if not p:
            return
        crew=bus["mine_relief"]=dict(site=p["id"],start=wm.tick)
    p=wm.registry.projects.get(crew["site"])
    def leave(cooldown):
        bus.pop("mine_relief",None)
        if p:
            p["relief_after"]=wm.tick+cooldown
    if (not p or p.get("owner")!="self" or p.get("surface")!=wm.surface or not p.get("mine_spur")
            or p["status"] in ("running","abandoned") or not 0<=wm.tick-crew["start"]<10800):
        return leave(7200)
    pid=p["id"]
    center,(u,v)=axis(p)
    missing=Counter(r["item"] for r in p["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned)
    if not crew.get("departed"):
        if wm.queued or wm.frames["inv"]["main"].get("free",0)<5:
            return
        if missing.total()>18 or wm.tick-crew["start"]>6000:
            return leave(3600)
        if reserve(wm,AP)<55:
            return fetch(wm,AP,pid,count=100,minimum=55-reserve(wm,AP)) or leave(5400)
        if step:=stock(wm,p,missing,missing[flame.TURRET]):
            return step
        if wm.stock["iron-plate"]<90:
            return fetch(wm,"iron-plate",pid,count=180,minimum=60) or leave(3600)
        if wm.stock["copper-plate"]<12 and not wm.stock[TOWER]:
            return fetch(wm,"copper-plate",pid,count=60,minimum=12) or leave(3600)
        if wm.stock[WALL]<16 and not crew.get("wall_attempt"):
            if step:=supply(wm,pid,48-wm.stock[WALL]):
                return step
            crew["wall_attempt"]=wm.tick
        bill=hand_bill(missing+Counter({TOWER:1}),wm.stock,wm.done)
        if bill.missing or bill.locked:
            return leave(3600)
        if not wm.stock[TOWER]:
            return craft(wm,TOWER,1,pid,"预制矿区喷火炮塔侧翼火力")
        need=missing[flame.TURRET]-wm.stock[flame.TURRET]
        if need>0:
            return craft(wm,flame.TURRET,need,pid,"在基地备齐矿场喷火炮塔")
        crew["departed"]=wm.tick
        p.pop("spur_work",None)
    if dist(wm.pos,center)>22:
        rear=[center[0]-u*14,center[1]-v*14]
        return walk(wm,rear,"携带喷火炮塔和穿甲弹赶往矿区内侧",4,pid)
    # The rear post cannot always hit spitters attacking the outermost gun.
    # Stand beside the turret row to cover its short-range blind spot.
    if (wm.stock[TOWER] or "guard-"+pid in wm.registry.projects) and reserve(wm,AP)>=25:
        q=[center[0]+4*u,center[1]+4*v]
        if step:=defense.cover(wm,"guard-"+pid,q,-u,-v,1,radius=9):
            return step
    step=flame.service(wm,p)
    if p["status"]=="running":
        leave(5400)
    return step


def propose(wm):
    if step:=relief(wm):
        return step
    if wm.mem["factory_bus"].get("mine_relief"):
        return
    from faiThink.plan.extensions import survey_target
    for p in wm.registry.projects.values():
        if active(wm,p):
            # Returning through the first pipe does not mean the crew
            # has the replacement kit. Only relief() can start a refit.
            if (p.get("relief_after",0)>wm.tick or interrupted(wm,p)):
                continue
            now=len(p.get("confirmed",{}))
            clock=p.get("spur_work",{})
            if clock.get("parts")!=now:
                clock=p["spur_work"]=dict(tick=wm.tick,parts=now)
            if not 0<=wm.tick-clock["tick"]<4500:
                p.pop("spur_work",None)
                p["check_after"]=wm.tick+5400
                return
            return flame.service(wm,p)
    if (wm.queued or wm.tick<wm.local.get("spur_retry",0) or wm.local.get("staging_raid")
            or wm.stock[flame.TURRET]+wm.stock["engine-unit"]//5<2
            or wm.stock["pipe"]+5*wm.stock["pipe-to-ground"]<120
            or wm.stock["steel-plate"]<30*max(0,2-wm.stock[flame.TURRET])):
        return
    for key,center,u,v in candidates(wm):
        if dist(wm.pos,center)>85:
            continue
        mine=wm.registry.projects[key]
        # Restore the power plant's feed before extending the perimeter.
        if mine.get("status") not in ("installed","running"):
            continue
        anchor=[center[0]+30*u,center[1]+30*v]
        taps=sorted((position(r) for r in flame.trunk(wm) if r["item"]=="pipe"
                     and dist(position(r),anchor)<151),key=lambda q:dist(q,anchor))
        if not taps or not (spot:=flame.survey_center(taps[0],anchor)):
            continue
        if not 0<=wm.tick-mine.setdefault("spur_visit",wm.tick)<2400:
            mine.pop("spur_visit",None)
            wm.local["spur_retry"]=wm.tick+5400
            continue
        if not wm.visible(anchor) or not wm.visible(taps[0]):
            if step:=survey_target(wm,spot,"煤矿外侧喷火防线和供油支管",field=True):
                return step
        mine.pop("spur_visit",None)
        wm.local["spur_retry"]=wm.tick+3600
        if proposed:=plan(wm,center,u,v):
            src,rows=proposed
            p=wm.registry.register("flame-"+key,wm.surface,wm.tick,"flame",rows,
                    front=True,oil_span="delivery",mine_spur=center,on_trunk=True,
                    oil=oil_route.OIL,transport="pipe",source=src,label="矿场外侧双炮及供油支路")
            return flame.service(wm,p)
        return
