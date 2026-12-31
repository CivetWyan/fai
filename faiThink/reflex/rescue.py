"""Recover lost equipment without feeding repeated casualties or trips into the same ambush."""
from math import dist

from faiThink.skills.military import GUN,arm,ammunition,magazine_count,prepare,reserve,slots


def original_pack(wm):
    """Use our own recorded death locations only. Item pickup still requires one visible matching body."""
    c=wm.mem.get("corpse")
    deaths=wm.mem.get("deaths",())
    if (not c or wm.players or wm.mem.get("shared") or not wm.alive or wm.surface!="nauvis"
            or c.get("surface")!=wm.surface or wm.me.get("remote_view")
            or c.get("later") or len(deaths)<2 or deaths[-1]!=c["tick"]
            or not 0<deaths[-1]-deaths[-2]<=3600
            or not 0<=wm.tick-deaths[-2]<wm.cfg["reflex"]["corpse_timeout_ticks"]
            or wm.mem.get("recovered_death")==deaths[-2]):
        return
    old=next((r for r in reversed(wm.local.get("dangers",())) if r.get("tick")==deaths[-2]
              and r.get("surface")==wm.surface and r.get("pos")),None)
    if not old or not 2*wm.cfg["reflex"]["corpse_match_tiles"]<dist(old["pos"],c["pos"])<=48:
        return
    # Don't make the new target a historical reference back into local.dangers.
    wm.mem["corpse"]=dict(surface=wm.surface,pos=list(old["pos"]),tick=old["tick"],
                          later=dict(pos=list(c["pos"]),tick=c["tick"]),retry_from=wm.tick)


def exposed_trip(wm):
    c=wm.mem.get("corpse")
    return bool(c and c.get("surface")==wm.surface=="nauvis" and wm.mem.get("goal")=="auto"
                and not wm.players and not wm.mem.get("shared") and not wm.me.get("remote_view")
                and wm.alive and wm.local.get("base") and dist(wm.local["base"],c["pos"])>=90
                and wm.mem.get("factory_bus") and "military" in wm.done
                and 0<=wm.tick-c["tick"]<wm.cfg["reflex"]["corpse_timeout_ticks"])


def ready(wm):
    ammo={i:n for i,name,n,*_ in slots(wm,"ammo") if name in
          ("firearm-magazine","piercing-rounds-magazine","uranium-rounds-magazine")}
    return any(name==GUN and ammo.get(i,0)>=8 for i,name,*_ in slots(wm,"guns"))


def prepare_trip(wm):
    """Buy a small escort kit only with existing stocks in the base, never wait for an empty bin."""
    if (not exposed_trip(wm) or not wm.complete or not wm.fresh("self","view","inv","world")
            or wm.me.get("cursor") or wm.queued or dist(wm.pos,wm.local["base"])>112
            or dist(wm.pos,wm.mem["corpse"]["pos"])<38):
        return
    if ready(wm):
        if not any(i==wm.me.get("gun_index",1) and n for i,_,n,*_ in slots(wm,"ammo")):
            step=arm(wm,urgent=True)
            if step and step.name=="select_gun" and wm.tick-wm.mem.get("failures",{}).get(
                    step.key,{}).get("tick",-1800)>=900:
                return step
        return
    c=wm.mem["corpse"]
    age=wm.tick-c.setdefault("kit_start",wm.tick)
    if not 0<=age<7200:
        return
    step=arm(wm)
    if not step and not reserve(wm,GUN):
        step=prepare(wm,GUN,1,"personal-defense","出发取回装备前先补冲锋枪")
    if not step and magazine_count(wm)<8:
        step=ammunition(wm,20,"personal-defense")
    if not step:
        return
    from faiThink.skills.base import approach
    from faiThink.skills.rail_safety import unsafe_stop
    from faiThink.planners.fire_path import reroute
    pos=step.expect.get("destination") or step.expect.get("pos")
    if pos and dist(pos,wm.local["base"])>112:
        return
    if wm.tick-wm.mem.get("failures",{}).get(step.key,{}).get("tick",-1800)<900:
        return
    step=approach(wm,step)
    if step.name=="walk_to":
        step=reroute(wm,step)
        if not step or unsafe_stop(wm,step):
            return
    return step


def unsafe_departure(wm,step):
    """Keep ordinary errands near the depot during triage, and away from a known ambush."""
    if not exposed_trip(wm) or step.project in ("recovery","reflex","start"):
        return False
    dest=step.expect.get("destination") or step.expect.get("pos")
    if not dest:
        return False
    c=wm.mem["corpse"]
    base=wm.local["base"]
    if (not ready(wm) and wm.tick-c.get("kit_start",c["tick"])<7200
            and dist(dest,base)>112 and dist(dest,base)>dist(wm.pos,base)):
        return True
    pos=step.expect.get("pos") or dest
    return bool(wm.tick<max(c.get("safe_after",0),c.get("later",c)["tick"]+1800)
                and dist(pos,c["pos"])<65 and dist(pos,c["pos"])<dist(wm.pos,c["pos"]))


def sheltered_leg(wm,target,*,project="recovery"):
    """After a forced withdrawal, follow the safe side of the whole battery, not just the last impact."""
    from math import floor
    from faiThink.planners.fire_path import firing_arcs,exposed,clearance
    from faiThink.skills.base import walk
    from faiThink.skills.egress import staging_access
    from faiThink.skills.rail_safety import running_track,safe_stop,intersects
    a=wm.pos
    distance=dist(a,target)
    if distance<10 or not wm.complete or not wm.local.get("hot_arc"):
        return
    if not 0<=wm.tick-wm.local["hot_arc"]["tick"]<18000:
        return
    limit=wm.cfg["executor"]["walk_segment"]
    arcs=[(q,d) for q,d in firing_arcs(wm) if dist(a,q)<=limit+56]
    if not arcs:
        return
    def line(p,q,count):
        return [[x+(y-x)*i/count for x,y in zip(p,q)] for i in range(1,count+1)]
    if not any(exposed(pt,arcs,3) for pt in line(a,target,1+round(distance/3))):
        return
    rails=[r for r in running_track(wm) if dist(r["start"],a)<limit+26]
    enemies=[e[2:4] for e in wm.view.get("enemies",()) if e[1] in ("unit","turret","unit-spawner")
             and dist(e[2:4],a)<limit+54]
    options=[]
    u,v=[(y-x)/distance for x,y in zip(a,target)]
    for reach in (limit-1,limit*.74,limit*.50):
        for tilt in (0,-.22,.22,-.45,.45,-.75,.75,-1.15,1.15,-1.8,1.8,-3,3):
            d=min(distance-2,reach/(1+tilt**2)**.5)
            pt=[floor(a[0]+d*(u-v*tilt))+.5,floor(a[1]+d*(v+u*tilt))+.5]
            if (dist(pt,target)>distance-4 or wm.tile(pt)!="." or not safe_stop(pt,rails,1.15)
                    or any(intersects(a,pt,r) for r in rails) or not staging_access(wm,pt)):
                continue
            path=line(a,pt,14)
            if (any(exposed(x,arcs,2) for x in path)
                    or any(clearance(a,pt,q)<min(37,dist(a,q)-.2) for q in enemies)
                    or any(clearance(a,pt,n["pos"])<42 for n in wm.local.get("nests",{}).values())):
                continue
            move=walk(wm,pt,"沿安全一侧绕开整排喷火塔和通车轨道",tol=.8,project=project,detour=False)
            if wm.tick-wm.mem["failures"].get(move.key,{}).get("tick",-1800)<1800:
                continue
            move.expect["destination"]=list(target)
            cost=dist(pt,target)+.28*dist(pt,a)+sum(wm.tile(x)!="." for x in path)*.6
            cost+=3*sum(exposed(x,arcs,3) for x in line(pt,target,1+round(dist(pt,target)/4)))
            if any(intersects(pt,target,r) for r in rails):
                cost+=45
            options.append((cost,move))
    return min(options,key=lambda item:item[0])[1] if options else None


def pickup_stance(wm,c):
    """Stay at the edge of pickup reach on the side opposite a gathering group."""
    from math import floor
    from faiThink.social.ownership import own_corpse
    from faiThink.skills.rail_safety import workplace,safe_stop,intersects
    from faiThink.planners.fire_path import clearance,firing_arcs,exposed
    from faiThink.skills.egress import staging_access
    if (not wm.complete or not wm.fresh("view","world","self") or not (body:=own_corpse(wm))
            or not ready(wm) or wm.me.get("health",0)<.92*wm.me.get("max_health",250)):
        return
    pos=body["pos"]
    hostiles=[e[2:4] for e in wm.view.get("enemies",()) if e[1] in ("unit","turret","unit-spawner")
              and dist(e[2:4],pos)<54]
    if (not hostiles or min(dist(q,pos) for q in hostiles)<31
            or any(dist(e["pos"],pos)<10 and e.get("type")=="fire" for e in wm.view["entities"])):
        return
    rows=workplace(wm,pos)
    arcs=firing_arcs(wm)
    reach=min(5.95,(wm.me.get("reach") or 10)-2)
    radius=45 if len(hostiles)>=18 else 35
    def clear(pt,tol):
        return (safe_stop(pt,rows,tol) and not exposed(pt,arcs,2)
                and all(dist(q,pt)>=radius+tol for q in hostiles))
    if dist(wm.pos,pos)<=reach and clear(wm.pos,0):
        return list(wm.pos)
    x,y=map(floor,pos)
    points=([i+.5,j+.5] for i in range(x-6,x+7) for j in range(y-6,y+7))
    candidates=(pt for pt in points if 3.5<=dist(pt,pos)<=reach-.65 and wm.tile(pt)=="."
                and clear(pt,.65) and not any(intersects(wm.pos,pt,r) for r in rows)
                and all(clearance(wm.pos,pt,q)>=radius for q in hostiles))
    for pt in sorted(candidates,key=lambda p:dist(p,wm.pos)-2*min(dist(p,q) for q in hostiles)):
        if staging_access(wm,pt):
            return pt


def stand_down(wm,c,overrun=False):
    """Do not repeat a long approach just because a hostile group left the viewport."""
    c["last_threat"]=wm.tick
    if wm.tick>=c.get("safe_after",0):
        c["approach_failures"]=c.get("approach_failures",0)+1
        c["safe_after"]=wm.tick+min(10800,2700*c["approach_failures"])
    if overrun:
        c["safe_after"]=max(c["safe_after"],wm.tick+7200)


def observe_ambush(wm):
    """Record a visible ambush even when a reflex cancels the walk before its next decision."""
    c=wm.mem.get("corpse")
    if (not c or not c.get("guarded_return") or not exposed_trip(wm)
            or not wm.fresh("view") or not wm.view.get("enemies")):
        return
    units=[e for e in wm.view["enemies"] if e[1] in ("unit","turret") and dist(e[2:4],c["pos"])<31]
    if units:
        stand_down(wm,c,len(units)>=10)


def wait_for_cover(wm,c):
    if not exposed_trip(wm):
        return False
    if c.get("later") or any(dist(c["pos"],n["pos"])<90 for n in wm.local.get("nests",{}).values()):
        if c.get("later") and wm.tick-c["later"]["tick"]<1800:
            return True
        c["guarded_return"]=True
        c.pop("stance",None)
        failures=c.get("approach_failures",0)
        if failures>=2 and dist(wm.pos,c["pos"])>70:
            from faiThink.plan.district import power_damage
            bus=wm.mem["factory_bus"]
            if power_damage(wm):
                return True
            # If the previous two trips both met an ambush, preserve
            # committed work. Seeing the site along the way is still useful.
            if not wm.visible(c["pos"]) and (
                    any(turn and 0<=wm.tick-turn.get(start,-ttl)<ttl for turn,start,ttl in (
                        (bus.get("port_shift"),"at",14400),(bus.get("front_repair"),"start",8400),
                        (bus.get("mission"),"start",10800),(bus.get("turret_delivery"),"at",4200)))
                    or failures>=3 and wm.tick-c.get("last_threat",wm.tick)<36000):
                return True
        if any(e[1] in ("unit","turret") and dist(e[2:4],c["pos"])<42
               for e in wm.view.get("enemies",())):
            point=pickup_stance(wm,c)
            if not point:
                stand_down(wm,c,overrun=sum(e[1]=="unit" and dist(e[2:4],c["pos"])<31
                                             for e in wm.view.get("enemies",()))>=10)
                return True
            c["stance"]=point
        if wm.tick<c.get("safe_after",0):
            # Crossing the edge of vision cannot by itself clear a swarm.
            # Cut the cooldown only after seeing all approaches, not just
            # the one tile where the inventory lies.
            if wm.tick-c.get("last_threat",wm.tick)<300 or not all(wm.visible([c["pos"][0]+x,c["pos"][1]+y]) for x,y in
                       ((-35,0),(35,0),(0,-35),(0,35))) or not wm.complete or not wm.fresh("view"):
                return True
            c.pop("safe_after",None)
    return (dist(wm.pos,c["pos"])>38 and not ready(wm)
            and wm.tick-c.get("kit_start",c["tick"])<7200)
