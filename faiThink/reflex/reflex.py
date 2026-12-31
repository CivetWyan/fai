"""Short, event-driven emergency actions. Ignore crash fire and remote alerts."""
import math
import time

from faiThink.skills.base import DELTAS, Step, walk
from faiThink.social.ownership import own_corpse


def nearby_hostiles(wm, radius):
    return [r for r in wm.view.get("enemies", []) if r[1] in ("unit", "turret", "segmented-unit")
            and math.dist(wm.pos, r[2:4]) <= radius]


def running_fire(wm, target):
    """Only a personal bullet weapon can use the enemy-only firing key on retreat."""
    if (wm.surface != "nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or not wm.fresh("view", "inv", "self") or not isinstance(target,list)
            or len(target)!=2 or not all(type(c) in (int,float) and math.isfinite(c) for c in target)):
        return False
    selected = wm.me.get("gun_index")
    inv = wm.frames["inv"]
    if not any(i == selected and name == "submachine-gun" for i,name,*_ in inv.get("guns",{}).get("slots",[])):
        return False
    if not any(i == selected and name in ("firearm-magazine","piercing-rounds-magazine",
            "uranium-rounds-magazine") and count for i,name,count,*_ in inv.get("ammo",{}).get("slots",[])):
        return False
    return math.dist(target,wm.pos)<=18 and any(
        r[1]=="unit" and math.dist(r[2:4],target)<=6 for r in nearby_hostiles(wm,18))


def strength(name):
    weight = next((n for size, n in [("small", 1), ("medium", 4), ("big", 15), ("behemoth", 50)]
                   if name.startswith(size)), 100)
    return weight * (3 if "worm" in name else 0.8 if "spitter" in name else 1)


def defend(wm, hp, attackers):
    if hp < wm.cfg["reflex"]["caution_hp"] or not attackers or wm.mode != "normal":
        return None
    inv = wm.frames.get("inv", {})
    selected = wm.me.get("gun_index")
    gun = next((r[1] for r in inv.get("guns", {}).get("slots", []) if r[0] == selected), None)
    ammo = next((r[2] for r in inv.get("ammo", {}).get("slots", []) if r[0] == selected), 0)
    power = {"pistol": 3, "submachine-gun": 7}.get(gun, 0)
    if not ammo or not power or any(e[1] != "unit" for e in attackers):
        return None
    target = min(attackers, key=lambda e: math.dist(wm.pos, e[2:4]))
    distance = math.dist(wm.pos, target[2:4])
    # The retreat radius used to exceed the firing threshold. Spitters could
    # shoot the factory forever while a loaded SMG stepped in and out of range.
    smg = gun == "submachine-gun"
    if distance > (17.9 if smg else 14):
        return None
    if (smg and distance>=11 and hp>=.85 and ammo>=10
            and all(e[0]=="small-spitter" for e in attackers)):
        power=14
    if (smg and hp>=.9 and ammo>=10 and distance>=10 and wm.surface=="nauvis"
            and wm.mem.get("factory_bus") and all(e[0]=="small-biter" for e in attackers)
            and any(r[1] in ("heavy-armor","modular-armor","power-armor","power-armor-mk2","mech-armor")
                    for r in inv.get("armor",{}).get("slots",[]))):
        power=18 if distance>=12 and any(
            e.get("ammo") and math.dist(pos,wm.pos)<30
            for e in wm.registry.local(wm.surface,"gun-turret") if (pos:=e.get("pos"))) else 10
    if (smg and hp>=.92 and ammo>=20 and 12<=distance<=17.9 and wm.surface=="nauvis"
            and wm.mem.get("factory_bus") and len(attackers)<=3 and not wm.players and not wm.mem.get("shared")
            and all(e[0] in ("small-biter","medium-biter") for e in attackers)
            and any(i==selected and k in ("piercing-rounds-magazine","uranium-rounds-magazine")
                    for i,k,*_ in inv.get("ammo",{}).get("slots",()))
            and any(k in ("heavy-armor","modular-armor","power-armor","power-armor-mk2","mech-armor")
                    for _,k,*_ in inv.get("armor",{}).get("slots",()))):
        power=max(power,14)
    if sum(strength(e[0]) for e in attackers)>min(power, 2*ammo)*hp:
        return None
    return Step("shoot", dict(target=target[2:4], timeout=3, hold_position=True),
                dict(kind="enemy", pos=target[2:4], name=target[0], count=len(attackers)),
                "reflex", "抵御近身虫群")


def enemies(wm):
    if wm.me.get("remote_view"):
        return []
    visible = [r[2:4] for r in wm.view.get("enemies", []) if r[1] in ("unit", "turret", "segmented-unit")]
    return visible + [p for t, p in wm.sighted if time.monotonic()-t < 1.5]


def fire_shelter(wm,imminent=True):
    """Vacate the impact zone before an approaching wave reaches the outer wall."""
    if wm.surface!="nauvis" or wm.me.get("remote_view"):
        return
    from faiThink.skills.base import DIRECTIONS
    from faiThink.planners.flame import TURRET
    from faiThink.planners.fire_path import engaged
    units=[e[2:4] for e in wm.view.get("enemies",()) if e[1]=="unit"]
    facing={DIRECTIONS[k]:d for k,d in DELTAS.items()}
    for gun in wm.registry.local(wm.surface,TURRET):
        direction=facing.get(gun.get("dir",0))
        if not direction or math.dist(gun["pos"],wm.pos)>30:
            continue
        u,v=direction
        x,y=gun["pos"]
        ahead=(wm.pos[0]-x)*u+(wm.pos[1]-y)*v
        if ahead<3 or abs((wm.pos[0]-x)*v-(wm.pos[1]-y)*u)>1.8*ahead+2:
            continue
        if imminent:
            danger=engaged((x,y),direction,units)
            if not danger and not any(e.get("type")=="fire" and math.dist(e["pos"],wm.pos)<6
                                      for e in wm.view.get("entities",[])):
                continue
        elif ahead>11 or wm.tick-wm.local.get("wall_finished",-10000)>600:
            continue
        # Approach a clear spot by the side of the battery. Moving straight
        # through the middle is often blocked by the supply pipe.
        choices=[]
        for side in range(-16,17):
            for back in (3,4,5):
                dest=[x-u*back+side*v,y-v*back+side*u]
                if wm.tile(dest)!=".":
                    continue
                obstructions=sum(wm.tile([a+(b-a)*i/12 for a,b in zip(wm.pos,dest)])!="." for i in range(1,13))
                choices.append((obstructions*3+math.dist(dest,wm.pos),dest))
        if choices:
            if imminent:
                wm.local["hot_arc"]=dict(tick=wm.tick,pos=list(wm.pos))
            return walk(wm,min(choices)[1],"撤离喷火炮塔射界",tol=1,project="reflex")


def exposed_to_swarm(wm):
    """Withdraw a field worker before a mass of spitters enters attack range."""
    if (wm.surface!="nauvis" or not wm.mem.get("factory_bus") or not wm.complete
            or wm.me.get("remote_view") or wm.local.get("sortie") or wm.local.get("staging_raid")
            or wm.players or wm.mem.get("shared") or math.dist(wm.pos,wm.local["base"])<68):
        return
    group=[e[2:4] for e in nearby_hostiles(wm,52) if e[1]=="unit"]
    if len(group)<10:
        return
    # Large groups can close the remaining gap while a crafting or rail
    # operation is being cancelled. Start the retreat before that happens.
    mass=len(group)>=18
    if not mass:
        group=[q for q in group if math.dist(wm.pos,q)<=39]
    if len(group)<10 or min(math.dist(wm.pos,q) for q in group)>(43 if mass else 32):
        return
    from faiThink.skills.military import rounds
    cover=[e["pos"] for e in wm.registry.local(wm.surface) if
           (e["name"]=="gun-turret" and rounds(e)>=3 or e["name"]=="laser-turret"
            and e.get("electric_net") and e.get("status") in ("working","no_enemies"))
           and math.dist(wm.pos,e["pos"])<=72]
    if sum(math.dist(wm.pos,q)<18 for q in cover)>=(4 if mass else 2):
        return
    center=[sum(p[i] for p in group)/len(group) for i in range(2)]
    gap=math.dist(wm.pos,center)
    if not gap:
        return
    angle=math.atan2(wm.pos[1]-center[1],wm.pos[0]-center[0])
    choices=[]
    for turn in (0,-.35,.35,-.7,.7,-1,1):
        for r in (23,17,12):
            dest=[wm.pos[0]+r*math.cos(angle+turn),wm.pos[1]+r*math.sin(angle+turn)]
            if (wm.tile(dest)!="." or any(math.dist(dest,n["pos"])<40
                    for n in wm.local.get("nests",{}).values())):
                continue
            step=walk(wm,dest,"避开集结虫群，撤向己方掩护",tol=2,project="reflex")
            if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-1800)<600:
                continue
            guard=min((math.dist(dest,q) for q in cover),default=math.dist(dest,wm.local["base"]))
            blocked=sum(wm.tile([p+(d-p)*i/10 for p,d in zip(wm.pos,dest)])!="." for i in range(1,10))
            cost=guard*.55+blocked*2-math.dist(dest,center)
            choices.append((cost,step))
    if choices:
        wm.local["swarm_front"]=dict(tick=wm.tick,center=center,at=list(wm.pos),mass=mass)
        return min(choices,key=lambda pair:pair[0])[1]


def returns_to_swarm(wm,step):
    """A task switch must not undo a retreat while the same swarm is still there."""
    front=wm.local.get("swarm_front")
    if (not front or wm.surface!="nauvis" or not wm.mem.get("factory_bus") or not wm.complete
            or wm.me.get("remote_view") or wm.local.get("sortie") or wm.local.get("staging_raid")
            or wm.players or wm.mem.get("shared") or step.project in ("reflex","start")
            or step.name!="walk_to" or "fire_at" in step.args or not step.expect.get("pos")):
        return False
    from faiThink.planners.fire_path import clearance
    a,b=wm.pos,step.expect["pos"]
    center=front["center"]
    age=wm.tick-front["tick"]
    # Leave a sighting latched at the edge of vision. Re-evaluate the same
    # approach from live observations even long after the first retreat.
    around=[u[2:4] for u in wm.view.get("enemies",()) if u[1]=="unit" and math.dist(u[2:4],b)<=52]
    if len(around)>=10 and math.dist(b,wm.local["base"])>=68:
        mass=len(around)>=18
        pack=around if mass else [q for q in around if math.dist(b,q)<=39]
        if len(pack)>=10 and min(math.dist(b,q) for q in pack)<=(43 if mass else 32):
            middle=[sum(q[i] for q in pack)/len(pack) for i in range(2)]
            if math.dist(a,middle)>math.dist(b,middle)+.5:
                return True
    if not 0<=age<2700:
        return False
    radius=51 if front.get("mass") else 40
    if clearance(a,b,center)>=min(radius,math.dist(a,center)-.25):
        return False
    if age>300 and wm.fresh("view") and all(wm.visible([center[0]+x,center[1]+y])
            for x,y in ((-20,0),(20,0),(0,-20),(0,20))):
        return sum(e[1]=="unit" and math.dist(e[2:4],center)<30 for e in wm.view.get("enemies",()))>=6
    return True


def break_contact(wm,hp,near):
    m=wm.local.get("sortie")
    if (not m or wm.surface!="nauvis" or m["deaths"]!=len(wm.mem["deaths"])
            or wm.tick>m["deadline"]+3600 or wm.players or wm.mem.get("shared")):
        return
    from faiThink.planners.sortie import overwhelmed
    if danger:=overwhelmed(wm):
        m.update(swarm=danger,returning="前方活动虫群超过现有掩护能力")
    radius=2.4 if m.get("push") and hp>.9 else 4
    acid=any(e[0].startswith("acid-splash-fire") and math.dist(wm.pos,e[2:4])<=radius
             for e in wm.view.get("enemies",()))
    aiming=m.get("push") and m.get("deployed") and m.get("aim") and wm.tick-m.get("aiming",-600)<600
    # A GUI weapon switch takes much longer than the final sprint of a
    # biter. Move immediately while the turrets can still cover the escape.
    incoming=aiming and (any(e[1]=="unit" and math.dist(wm.pos,e[2:4])<16
                             for e in wm.view.get("enemies",())) or near and hp<.95)
    if (acid or incoming) and m.get("push") and not m.get("returning"):
        from faiThink.planners.counter_siege import dodge
        if step:=dodge(wm,m,hp):
            return step
        if incoming:
            m["returning"]="保持移动，退出近身虫群的攻击范围"
    if not m.get("returning") and (acid or hp<.72 and near):
        m["returning"]="遭受酸液或近身攻击，撤到掩护后治疗"
    if not m.get("returning") or math.dist(wm.pos,m["home"])<=12:
        return
    # An interrupted action is cancelled first. Keep the withdrawal latched
    # for the following poll, otherwise shooting/healing wins that poll.
    if (not (m.get("push") and (near or acid)) and hp<wm.cfg["reflex"]["flee_hp"]
            and wm.stock["raw-fish"] and wm.tick-wm.mem.get("last_heal",-600)>240):
        return
    if near or acid or incoming:
        distance=math.dist(wm.pos,m["home"])
        aim=[x+(y-x)*min(1,15/distance) for x,y in zip(wm.pos,m["home"])]
        return walk(wm,aim,"走出酸液与近身包围",tol=2,project="reflex")
    if m.get("swarm"):
        return walk(wm,m["home"],"接敌前撤回己方防线",tol=5,project="reflex")


def emergency(wm):
    cfg = wm.cfg["reflex"]
    if not wm.alive or wm.mode == "blind" or wm.me.get("controller") == "remote":
        return None
    if wm.view.get("trains"):
        from faiThink.skills.rail_safety import dodge
        if step:=dodge(wm):
            return step
    pos = wm.pos
    hp = wm.me.get("health", 0) / max(1, wm.me.get("max_health", 1))
    radius = cfg["enemy_radius"] * (1.5 if wm.mode == "caution" else 1)
    near = [q for q in enemies(wm) if math.dist(q, pos) < radius]
    if move:=exposed_to_swarm(wm):
        return move
    if step:=break_contact(wm,hp,near):
        return step
    if step:=fire_shelter(wm):
        return step
    healing = max(cfg["heal_hp"], .82 if near or wm.local.get("sortie") else 0)
    if hp < healing and wm.stock["raw-fish"]:
        return Step("use_capsule", dict(item="raw-fish", target=pos),
                    dict(kind="stock", item="raw-fish", before=wm.stock["raw-fish"], delta=-1),
                    "reflex", "恢复生命",effects={"last_heal":wm.tick})
    if wm.local.get("sortie"):
        from faiThink.planners.sortie import prime
        if wm.local["sortie"].get("push"):
            from faiThink.planners.counter_siege import protected_volley
            if protected_volley(wm,hp):
                return None
        if near and (step:=prime(wm)):
            return step
    if not near and (not wm.last_damage or time.monotonic() - wm.last_damage > 2):
        return None
    if near and hp>=cfg["caution_hp"] and wm.mode=="normal":
        from faiThink.skills.arsenal import swarm
        from faiThink.skills.military import arm
        if (step:=swarm(wm,nearby_hostiles(wm,radius),hp)) and wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-600)>90:
            return step
        if (step:=arm(wm,urgent=True)) and wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-600)>300:
            return step
    if step := defend(wm, hp, nearby_hostiles(wm, radius)):
        return step
    dx, dy = [sum((x - q[i]) / max(1, math.dist(pos, q)) for q in near) for i, x in enumerate(pos)]
    if not math.hypot(dx, dy):
        dx, dy = [a-b for a, b in zip(wm.local["base"], pos)]
    angle = math.atan2(dy, dx)
    shelters = [e["pos"] for e in wm.registry.local(wm.surface, "gun-turret")
                if e.get("ammo") and e.get("status") != "no_ammo"]
    sheltered = any(math.dist(pos,q) <= 17 for q in shelters)
    candidates = []
    turns = (0, 0.4, -0.4, 0.9, -0.9, 1.4, -1.4)
    if sheltered:
        turns += (1.9,-1.9,2.4,-2.4)
    for turn in turns:
        r = min(9,cfg["retreat_tiles"]) if sheltered else cfg["retreat_tiles"]
        dest = [pos[0] + r * math.cos(angle+turn), pos[1] + r * math.sin(angle+turn)]
        if wm.tile(dest) == ".":
            if any(math.dist(dest, e["pos"]) < wm.cfg["reflex"]["avoid_radius"]
                   for e in wm.local.get("nests", {}).values()):
                continue
            risky = sum(wm.tile([p+(d-p)*i/10 for p, d in zip(pos, dest)]) != "." for i in range(1, 10))
            cost = min((math.dist(dest, q) for q in shelters), default=math.dist(dest, wm.local["base"])*0.1)
            # Once under the guns, sidestep the pack without leading the
            # survivors straight back out of turret range.
            if sheltered:
                cost += 6*max(0, cost-11)
            score = cost + (4 if sheltered else 8)*abs(turn) + risky*4
            candidates.append((score, dest))
    if candidates:
        action = walk(wm, min(candidates)[1], "远离危险", project="reflex")
        units = [e[2:4] for e in nearby_hostiles(wm,17) if e[1]=="unit"]
        if units:
            target = min(units,key=lambda p: math.dist(pos,p))
            if running_fire(wm,target):
                action.args.update(fire_at=target, timeout=5)
                action.reason = "撤向防线，行进中射击追兵"
        return action
    return None


def recovery_failure(wm,step,failure):
    """Yield to other work after a failed approach, even on a reflex cancellation."""
    corpse=wm.mem.get("corpse")
    if (not corpse or step.project!="recovery" or step.name not in ("walk_to","pickup")
            or failure not in ("interrupted","blocked","unreachable","timeout","server_rejected")
            or corpse.get("surface")!=wm.surface or not wm.alive):
        return
    route=corpse.get("route",{})
    gap=math.dist(wm.pos,corpse["pos"])
    count=1 if (gap+6<route.get("gap",math.inf) or wm.tick-route.get("at",0)>3600) else route.get("count",0)+1
    corpse["route"]=dict(gap=gap,count=count,at=wm.tick,
                        retry=wm.tick+(180,600,1800)[min(count,3)-1])


def screened_pickup(wm,corpse):
    """Take a reachable pack from the rear side of surviving gun cover only."""
    from faiThink.skills.military import rounds
    pos=corpse["pos"]
    if (wm.surface!="nauvis" or wm.mode!="normal" or not wm.fresh("view","inv","self")
            or wm.me.get("health",0)<wm.me.get("max_health",1)*.95 or wm.me.get("remote_view")
            or not 900<=wm.tick-corpse["tick"] or not (row:=own_corpse(wm))
            or any(wm.tick-a["tick"]<900 and math.dist(pos,a["pos"])<22
                   for a in wm.local.get("attacks",()))):
        return
    cover=[g["pos"] for g in wm.registry.local(wm.surface,"gun-turret")
           if math.dist(g["pos"],pos)<14 and wm.tick-g.get("last",0)<180
           and rounds(g)>=6 and g.get("health",400)>=240 and g.get("status")!="no_ammo"]
    if len(cover)<2:
        return
    nests=[r["pos"] for r in wm.local.get("nests",{}).values()]
    danger=min(nests,key=lambda q:math.dist(q,pos))
    d=math.dist(danger,pos)
    if d<33 or math.dist(danger,wm.pos)<d+3:
        return
    reach=min(5.95,wm.me.get("reach",10)-2)
    x,y=map(math.floor,row["pos"])
    points=([i+.5,j+.5] for i in range(x-6,x+7) for j in range(y-6,y+7))
    stance=min((pt for pt in points if 4.2<=math.dist(pt,row["pos"])<=reach-.62
                and wm.tile(pt)=="." and all(math.dist(q,pt)>=37 for q in nests)
                and sum(math.dist(pt,g)<15 for g in cover)>=2),
               default=None,key=lambda pt:math.dist(pt,wm.pos)-math.dist(pt,danger))
    if (not stance or any(math.dist(e[2:4],pos)<22 or math.dist(e[2:4],stance)<27
                         for e in wm.view.get("enemies",())
                         if e[1] in ("unit","turret") or e[0].startswith("acid-splash-fire"))):
        return
    # Recheck the firing line after each leg. Never let pickup auto-walk
    # towards the spawner, even when the reported death position was offset.
    if math.dist(wm.pos,row["pos"])>reach:
        from faiThink.planners.fire_path import reroute
        return reroute(wm,walk(wm,stance,"从两座炮塔掩护的一侧接近遗体",tol=.6,project="recovery"))
    return True


def recovery(wm):
    corpse = wm.mem.get("corpse")
    leave=wm.mem.get("recovery_exit",{})
    if (not corpse and leave and wm.surface=="nauvis" and not wm.me.get("remote_view")
            and not wm.players and not wm.mem.get("shared") and wm.alive):
        if wm.tick-leave["at"]<600 and math.dist(wm.pos,leave["from"])<17:
            from faiThink.reflex.rescue import sheltered_leg
            from faiThink.planners.fire_path import reroute
            target=wm.local["base"]
            return (sheltered_leg(wm,target)
                    or reroute(wm,walk(wm,target,"已拿回装备，先离开虫巢警戒区",project="recovery")))
        wm.mem.pop("recovery_exit",None)
    if (not corpse or not wm.alive or wm.surface != corpse["surface"]
            or wm.players or wm.mem.get("shared")):
        return None
    if wm.tick-corpse["tick"]>wm.cfg["reflex"]["corpse_timeout_ticks"]:
        wm.mem["corpse"] = None
        return None
    from faiThink.reflex.rescue import wait_for_cover
    if wm.tick<corpse.get("route",{}).get("retry",0) or wait_for_cover(wm,corpse):
        return
    pos = corpse["pos"]
    # Don't send an unequipped character back through a known nest,
    # or immediately repeat a recovery that already led to another death.
    exposed=any(math.dist(pos,r["pos"])<max(45,wm.cfg["reflex"]["avoid_radius"])
                for r in wm.local.get("nests",{}).values())
    if any(0<corpse["tick"]-r["tick"]<=wm.cfg["reflex"]["danger_ticks"]
           and math.dist(pos,r["pos"])<30 for r in wm.local["dangers"]):
        return None
    if any(math.dist(pos, q) <= wm.cfg["reflex"]["enemy_radius"] for q in enemies(wm)):
        return None
    # Never send a fresh respawn straight back to a recent breach without cover.
    if (not wm.stock["raw-fish"] and any(wm.tick-a["tick"]<1800 and math.dist(pos,a["pos"])<26
             for a in wm.local.get("attacks",[]))):
        return None
    if exposed:
        # A roaming patrol can cross the safety boundary on every leg.
        # Do not ping-pong between a distant survey and a momentary opening.
        if wm.tick<corpse.get("screen_retry",0):
            return
        gap=math.dist(pos,wm.pos)
        previous=corpse.get("approach")
        if not previous and gap>70:
            return
        step=screened_pickup(wm,corpse)
        if step is not True:
            if previous and (not step or wm.tick-previous["start"]>=1800):
                corpse.pop("approach",None)
                corpse["screen_retry"]=wm.tick+3600
                return
            if step and not previous:
                corpse["approach"]=dict(start=wm.tick)
            return step
    if corpse.get("guarded_return"):
        from faiThink.reflex.rescue import sheltered_leg
        from faiThink.planners.fire_path import reroute
        target=corpse.get("stance") or pos
        if leg:=sheltered_leg(wm,target):
            return leg
        if corpse.get("stance") and math.dist(wm.pos,target)>.1:
            return reroute(wm,walk(wm,target,"从虫群另一侧靠近装备",tol=.55,project="recovery"))
        if corpse.get("stance"):
            pos=target
    # pickup normally walks in a straight line. Approach a visible
    # corpse in stages if the last run was driven out by friendly fire.
    if not wm.visible(pos) or (wm.local.get("hot_arc") and math.dist(wm.pos,pos)>6):
        from faiThink.planners.fire_path import reroute
        leg=walk(wm,pos,"返回复活前的位置",tol=4,project="recovery")
        route=reroute(wm,leg)
        if (route is not leg or not wm.visible(pos) or math.dist(leg.expect["pos"],pos)>1):
            return route
    if row := own_corpse(wm):
        effects={"corpse": None, "recovered_death": corpse.get("later",corpse)["tick"]}
        if exposed or corpse.get("guarded_return"):
            effects["recovery_exit"]={"at":wm.tick,"from":pos}
        step=Step("pickup", dict(entity=row.get("unit") or dict(name=row["name"], pos=row["pos"])),
                  dict(kind="absent", name=row["name"], pos=row["pos"]),
                  "recovery", "取回物资", effects=effects)
        from faiThink.skills.rail_safety import workplace,unsafe_stop
        if workplace(wm,row["pos"]):
            from faiThink.skills.base import approach
            move=approach(wm,step)
            if unsafe_stop(wm,move) or (move is step and math.dist(wm.pos,row["pos"])>6):
                corpse["route"]=dict(retry=wm.tick+300)
                return
            return move
        return step
    later=corpse.get("later")
    if (later and later["tick"]!=corpse["tick"] and wm.complete and wm.fresh("world","view")
            and wm.visible(later["pos"]) and wm.visible(pos)
            and not any(e.get("type")=="character-corpse" and math.dist(e["pos"],pos)<=wm.cfg["reflex"]["corpse_match_tiles"]
                        for e in wm.view["entities"])):
        # A first death with empty pockets can leave no body. Check the other
        # recorded location only after seeing that the original site is empty.
        if sum(e.get("type")=="character-corpse" and math.dist(e["pos"],later["pos"])<=wm.cfg["reflex"]["corpse_match_tiles"]
               for e in wm.view["entities"])==1:
            corpse.update(pos=list(later["pos"]),tick=later["tick"])
    return None
