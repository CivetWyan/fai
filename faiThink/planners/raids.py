"""Small, time-bounded counterattacks from an armed perimeter during construction."""
from math import dist

from faiThink.planners import sortie
from faiThink.planners.threats import chunk, cloud
from faiThink.skills.base import walk
from faiThink.skills.military import AP, PACK, TOWER, fish, prepare, reserve, rounds, unload
from faiThink.skills.logistics_self import fetch


def regroup(wm,pos):
    """Rest a heavily outnumbered patrol until firepower or local numbers change."""
    from faiThink.planners.ordnance import firing_speed
    speed=firing_speed(wm)
    recent=[a for a in wm.local.get("raids",()) if a.get("swarm") and not a.get("cleared")
            and not a.get("worm") and dist(a["target"],pos)<=48 and 0<=wm.tick-a["end"]<216000
            and speed<=a.get("speed",0)]
    # An observed army already above the no-entry threshold need
    # not cost a second cross-base reconnaissance trip.
    if len(recent)<2 and not any(a["swarm"]>=70 for a in recent):
        return False
    # From a surveyed flank we may already see the entire garrison
    # disperse. A view clipped at a chunk edge is not evidence of that.
    x,y=pos
    return not (wm.complete and wm.fresh("view") and all(
        wm.visible((x+u,y+v)) for u in (-48,48) for v in (-48,48))
        and sortie.garrison(wm,pos)<28)


def objective(wm):
    """Select a single polluted nest close to a repeatedly breached, defended line."""
    from faiThink.planners.ordnance import loaded_rounds,standoff,speed_upgrade
    loaded=loaded_rounds(wm)
    incidents=[r for r in wm.local.get("breaches",()) if (r["waves"]>=2 or r["lost"]>=15) and r["lost"]>=3
               and 0<=wm.tick-r["tick"]<=54000]
    # A surviving screen is a limited opportunity to finish the job even
    # if the original industrial alarm just aged out of the short history.
    for row in wm.local.get("raids",())[-2:]:
        if (not row.get("worm") and row["returned"] and not row["cleared"] and 0<=wm.tick-row["end"]<21600
                and sortie.screen(wm,row["target"],row["home"],1)):
            incidents.append(dict(pos=row["home"],lost=3,target=row["target"]))
    pollution=cloud(wm)
    if not pollution:
        return
    armed=[e for e in wm.registry.local(wm.surface,TOWER)
           if not e["project"].startswith(sortie.FIELD) and rounds(e)>=10
           and e.get("health",400)>=.5*(e.get("max_health") or 400)]
    guards=[e for e in armed if rounds(e)>=wm.cfg["reflex"]["ammo_min"]
            and e.get("health",400)>=.65*(e.get("max_health") or 400)]
    # A second loaded post gives a withdrawal point even if the first falls.
    # Only use this option once the base can replace guns and AP ammunition.
    preventive=[]
    if wm.mem.get("factory_bus",{}).get("oil_connected"):
        for e in armed:
            if e.get("health",400)<.65*(e.get("max_health") or 400):
                continue
            if any(other is not e and rounds(e)+rounds(other)>=30
                   and dist(e["pos"],other["pos"])<17 for other in armed):
                preventive.append(e)
    # After repeated overwhelming contacts at different fronts, keep
    # building. A visible small nest or a near-by patrol can still qualify.
    scouting_limit=bool(wm.mem.get("factory_bus",{}).get("workshop_clock") and
                        sum(1 for r in wm.local.get("raids",()) if r.get("swarm",0)>=70
                            and not r.get("cleared") and 0<=wm.tick-r["end"]<72000)>=2)
    choices=[]
    for row in wm.local.get("nests",{}).values():
        pos=row["pos"]
        if not row["name"].endswith("-spawner"):
            continue
        if scouting_limit and not wm.visible(pos) and dist(wm.pos,pos)>105:
            continue
        # Do not immediately send another party into the same mobile
        # garrison after a death or an observed overwhelming wave.
        if any(not a.get("cleared") and (not a.get("returned") or a.get("swarm"))
               and 0<=wm.tick-a["end"]<54000 and dist(a["target"],pos)<38
               for a in wm.local.get("raids",())):
            continue
        if sortie.garrison(wm,pos)>=70 or regroup(wm,pos):
            continue
        from faiThink.planners.ordnance import firing_speed
        if any(a.get("lost",not a.get("returned") and a.get("reinforced"))
               and not a.get("cleared") and dist(a["target"],pos)<38
               and firing_speed(wm)<=a.get("speed",0) and 0<=wm.tick-a["end"]<432000
               for a in wm.local.get("raids",())):
            continue
        risk=sortie.risk(wm,pos)
        if risk>sortie.capability(wm) and loaded<8:
            continue
        x,y=chunk(pos)
        inside=pollution.get((x,y),0)
        fringe=[pollution.get(c,0) for c in ((x-1,y),(x+1,y),(x,y-1),(x,y+1))]
        if not inside and not any(fringe):
            continue
        attempts=sum(r["target"]==pos and not r["cleared"] and wm.tick-r["end"]<72000
                     for r in wm.local.get("raids",()))
        if attempts>=(5 if loaded>=8 else 3) or speed_upgrade(wm,pos):
            continue
        # A nest that absorbs pollution can read zero while its neighbouring
        # chunks remain heavily polluted. Do not chase an isolated fringe cell.
        if (inside or sum(v>=5 for v in fringe)>=3) and attempts<2:
            for e in preventive:
                home=e["pos"]
                d=dist(home,pos)
                if not 44<=d<=105:
                    continue
                fire=standoff(wm,pos,home) if loaded>=8 else None
                if not fire and (risk>sortie.capability(wm) or d>90):
                    continue
                choices.append((d+.3*dist(wm.pos,home)+min(24,risk)+16,pos,home))
        for r in incidents:
            if r.get("target",pos)!=pos or dist(r["pos"],pos)>(165 if loaded>=8 else 105):
                continue
            for e in guards:
                home=e["pos"]
                d=dist(home,pos)
                if d<42 or d>170 or dist(home,r["pos"])>=28:
                    continue
                fire=standoff(wm,pos,home) if loaded>=8 else None
                if not fire and (d>110 or risk>sortie.capability(wm) or attempts>=3):
                    continue
                score=d+.3*dist(wm.pos,home)-min(30,r["lost"])+min(24,risk)
                choices.append((score,pos,home))
    if choices:
        _,target,home=min(choices)
        return dict(target=list(target),home=list(home),start=wm.tick,ranged=bool(standoff(wm,target,home)))


def allowed(wm):
    return (wm.surface=="nauvis" and wm.mem.get("factory_bus") and wm.mem.get("goal")=="auto"
            and not wm.me.get("remote_view") and not wm.players and not wm.mem.get("shared")
            and not wm.mem.get("expedition") and not wm.mem.get("cargo") and wm.mode=="normal"
            and wm.complete and wm.fresh("inv","view","world") and not wm.local.get("sortie")
            and wm.tick>=wm.local.get("sortie_after",0) and not any(wm.tick-t<10800 for t in wm.mem["deaths"])
            and {"physical-projectile-damage-3","military-2","gun-turret","repair-pack"}<=wm.done
            and wm.me["health"]>=.93*wm.me["max_health"] and sortie.capability(wm)>=5
            and not any(e[1]=="unit" and dist(e[2:4],wm.pos)<36 for e in wm.view.get("enemies",())))


def stage(wm):
    from faiThink.plan.district import mass_damage,power_damage
    local=wm.local
    kit=local.get("staging_raid")
    def cancel(reason):
        local.pop("staging_raid",None)
        local["sortie_result"]=reason
        local["sortie_after"]=wm.tick+wm.cfg["reflex"]["patrol_ticks"]
    from faiThink.plan.silo_stock import carrying
    from faiThink.plan.launch_window import paid_handover
    if not kit and paid_handover(wm):
        return
    if carrying(wm):
        if kit:
            cancel("先把发射井大宗建材送到工地")
        return
    if kit:
        # A fully stocked crew may already be on the final approach when
        # shopping time expires. Each extension needs new ground and still
        # ends at the hard cap, even if a walk reports success in place.
        limit=kit["start"]+7200
        rally=kit.get("rally")
        if rally and wm.tick<limit+1800 and wm.tick-rally["at"]<=900:
            d=dist(wm.pos,kit["home"])
            if d<=10 or d<=rally["distance"]-6:
                limit+=1800
        if wm.tick>=limit:
            return cancel("出击整备超时，恢复生产")
    if not allowed(wm) or power_damage(wm):
        return
    if mass_damage(wm):
        # Restore multiple real cuts before spending repair stock on a new
        # sortie. A party that already left still uses sortie.advance.
        if kit:
            return cancel("先处理成片战损，保留现成掩护物资")
        return
    if not kit:
        # Do not intercept a builder carrying materials back to a launch
        # workshop during its protected turn. Committed sorties may finish.
        from faiThink.plan.progress import expansion_shift, workshop_shift
        bus=wm.mem["factory_bus"]
        if workshop_shift(wm,bus) or expansion_shift(wm,bus):
            return
        if (wm.queued or dist(wm.pos,local["base"])>105 or reserve(wm,AP)<15 or
                wm.tick-wm.mem.get("under_attack",-10000)<600):
            return
        from faiThink.core.registry import contents
        if reserve(wm,AP)<50 and not any(
                e["project"]=="bus-pickup-"+AP and contents(e)[AP]+reserve(wm,AP)>=75
                for e in wm.registry.sources(wm.surface,AP,wm.pos)):
            return
        from faiThink.planners import quarry_guard
        kit=objective(wm) or quarry_guard.objective(wm)
        if not kit:
            return
        local["staging_raid"]=kit
    if kit.get("worm"):
        from faiThink.planners import quarry_guard
        return quarry_guard.prepare(wm,kit,cancel)
    target,home=kit["target"],kit["home"]
    if regroup(wm,target):
        return cancel("同一片虫群已多次逼退小队，等待守军疏散或提升火力")
    from faiThink.planners.ordnance import standoff
    ranged=kit.get("ranged",False)
    if (not any(r["pos"]==target and r["name"].endswith("-spawner") for r in local["nests"].values())
            or (not standoff(wm,target,home) if ranged else sortie.risk(wm,target)>sortie.capability(wm))
            or not any(
                e["pos"]==home and rounds(e)>=10 for e in wm.registry.local(wm.surface,TOWER))):
        return cancel("巢群或后撤点已变化，取消出击")
    cfg=wm.cfg["reflex"]
    from faiThink.planners.ordnance import lost_screen
    reinforced=bool(ranged and (sortie.risk(wm,target)>=10 or lost_screen(wm,target)))
    load=16 if reinforced else max(cfg["ammo_min"]+4,24)
    guns=min(2 if ranged and not reinforced else 3,cfg["raid_turrets"])
    if guns<(3 if reinforced else 2):
        return cancel("缺少掩护炮塔")
    pid="sortie-kit"
    guns-=sum(bool(sortie.screen(wm,target,home,i)) for i in range(2))
    needed=load*guns
    if wm.queued:
        # Fishing and the trip to a known, safe bank can overlap a long
        # handcraft. Do not commit to the attack on the basis of a queue.
        if (set(wm.queued)=={TOWER} and wm.stock["raw-fish"]<(10 if ranged else 5)
                and wm.tick-wm.mem.get("under_attack",-10000)>=600):
            if step:=fish(wm):
                bank=step.expect.get("destination",step.expect.get("pos",wm.pos))
                if (dist(bank,wm.local["base"])<=110
                        and all(dist(bank,r["pos"])>45 for r in wm.local.get("nests",{}).values())
                        and all(e[1]!="unit" or dist(bank,e[2:4])>36 for e in wm.view.get("enemies",()))):
                    return step
        # Travel only to an armed friendly rally point. The sortie, ammo
        # split and field construction still require a fresh physical count.
        if (set(wm.queued)=={TOWER} and wm.queued[TOWER]+wm.stock[TOWER]>=guns
                and wm.stock[PACK]>=3 and wm.stock["raw-fish"]>=(10 if ranged else 5)
                and reserve(wm,AP)>=needed+cfg["personal_ammo"] and dist(wm.pos,home)>18
                and wm.tick-wm.mem.get("under_attack",-10000)>=600):
            return walk(wm,home,"制作掩护炮塔途中到己方防线集合",tol=7,project=pid)
        return
    if reserve(wm,AP)<needed+cfg["personal_ammo"]:
        if step:=fetch(wm,AP,pid,count=100,minimum=needed+cfg["personal_ammo"]-reserve(wm,AP)):
            return step
        return cancel("穿甲弹库存不足")
    for item,count in ((PACK,3),(TOWER,guns)):
        if wm.stock[item]<count:
            if step:=prepare(wm,item,count,pid,"准备短途清巢物资 "+item):
                return step
            return cancel("清巢补给不足")
    if wm.stock["raw-fish"]<(10 if ranged else 5):
        if step:=fish(wm):
            return step
        return cancel("无可达渔场，保留物资")
    if wm.stock[AP]<needed:
        if step:=unload(wm,pid,needed-wm.stock[AP],item=AP,split_only=True):
            return step
        return cancel("无法分装穿甲弹")
    if dist(wm.pos,home)>10:
        d=dist(wm.pos,home)
        if d<=kit.get("rally",{}).get("distance",float("inf"))-6:
            kit["rally"]=dict(at=wm.tick,distance=d)
        return walk(wm,home,"清巢前到防线集合，确认退路",tol=6,project=pid)
    local.pop("staging_raid",None)
    local["sortie"]=dict(start=wm.tick,deadline=wm.tick+4800,home=home,target=target,
                          scout=False,deaths=len(wm.mem["deaths"]),pid=sortie.FIELD+str(wm.tick),
                          load=load,ranged=ranged,reinforced=reinforced)
    return sortie.advance(wm)
