"""Bounded Nauvis sorties. No off-screen targeting, no remote inventory actions."""
import math

from faiThink.core.registry import slot_key
from faiThink.planners.site_select import Site
from faiThink.planners.threats import cloud, chunk
from faiThink.skills.base import part, place, walk, Step
from faiThink.skills.arsenal import bombard
from faiThink.skills.military import (AP, MAGAZINES, magazine_count, arm, GUN, TOWER, PACK, ammunition, fish, prepare,
                                     reload_tower, reserve, rounds, slots, unload)

FIELD = "counterattack-"


def active_screen(wm,mission):
    """Read the live firing line after a sortie has drawn a wave into it."""
    home,target=mission["home"],mission["target"]
    length=max(1,math.dist(home,target))
    center=[t+(h-t)*43/length for t,h in zip(target,home)]
    def ready(g):
        return (g["project"].startswith(FIELD) and math.dist(g["pos"],center)<10
                and 0<=wm.tick-g.get("last",-600)<180 and wm.visible(g["pos"])
                and rounds(g)>=8 and not g.get("summary") and g.get("health",400)>=.7*(g.get("max_health") or 400)
                and wm.registry.projects.get(g["project"],{}).get("owner")=="self")
    return [g for g in wm.registry.local(wm.surface,TOWER) if ready(g)]


def counterpush(wm,m):
    """One more pass only if three paid guns held and the approach has cleared."""
    if (not m.get("swarm") or not m.get("reinforced") or not m.get("ranged") or m.get("second_pass")
            or m.get("cleared") or m["deaths"]!=len(wm.mem["deaths"])
            or not 1800<=m["deadline"]-wm.tick<=4800 or math.dist(wm.pos,m["home"])>12
            or wm.mode!="normal" or wm.surface!="nauvis" or wm.me.get("remote_view")
            or wm.players or wm.mem.get("shared") or not wm.complete or not wm.fresh("self","view","inv")
            or wm.me["health"]<wm.me["max_health"]*.85 or not armed(wm) or wm.stock["raw-fish"]<5
            or not wm.stock[PACK] or recalled(wm,m)):
        return False
    from faiThink.planners.ordnance import standoff
    point=standoff(wm,m["target"],m["home"])
    if not point or not wm.visible(point) or garrison(wm,m["target"])>=70:
        return False
    guns=active_screen(wm,m)
    if len(guns)<3 or any(e[1]=="unit" and (math.dist(e[2:4],wm.pos)<32 or
            any(math.dist(e[2:4],g["pos"])<24 for g in guns)) for e in wm.view.get("enemies",())):
        return False
    if not any(g["pos"]==m["home"] and rounds(g)>=8 for g in wm.registry.local(wm.surface,TOWER)):
        return False
    m["second_pass"]=wm.tick
    m.pop("returning",None)
    return True


def retreat(wm, reason):
    local=wm.local
    mission=local.get("sortie")
    if not mission:
        return
    mission["returning"]=reason
    local["sortie_result"]=reason
    local["sortie_after"]=wm.tick+wm.cfg["reflex"]["patrol_ticks"]
    if (math.dist(wm.pos,mission["home"])>12 and wm.tick<mission["deadline"]+3600
            and not (mission.get("push") and mission["deaths"]!=len(wm.mem["deaths"]))):
        return walk(wm,mission["home"],reason+"，返回防线",tol=5,project="withdraw")
    if not mission["scout"]:
        from faiThink.planners.ordnance import firing_speed
        history=local.setdefault("raids",[])
        history.append(dict(target=mission["target"],start=mission["start"],end=wm.tick,
                            result=reason,cleared=mission.get("cleared",0) if mission["deaths"]==len(wm.mem["deaths"]) else 0,
                            speed=firing_speed(wm),
                            worm=mission.get("worm",False),lost=mission["deaths"]!=len(wm.mem["deaths"]),
                            swarm=mission.get("swarm",0),second_pass=mission.get("second_pass",0),
                            push=bool(mission.get("push")),worm_down=mission.get("worm_down",0),wound=mission.get("wound"),
                            ranged=mission.get("ranged",False),reinforced=mission.get("reinforced",False),
                            home=mission["home"],returned=math.dist(wm.pos,mission["home"])<=12
                              and mission["deaths"]==len(wm.mem["deaths"])))
        del history[:-24]
    local.pop("sortie",None)


def armed(wm):
    index=next((i for i,g,*_ in slots(wm,"guns") if g==GUN),None)
    return (any(i==index and name==GUN for i,name,*_ in slots(wm,"guns"))
            and any(i==index and key in MAGAZINES and n>=15 for i,key,n,*_ in slots(wm,"ammo"))
            and bool(slots(wm,"armor")))


def risk(wm, pos):
    result=0
    for r in wm.local.get("nests",{}).values():
        if math.dist(pos,r["pos"])>38:
            continue
        name=r["name"]
        result+=2 if name.endswith("-spawner") else 3 if name.startswith("small-") else 12
    return result


def capability(wm):
    armor=next((r[1] for r in slots(wm,"armor")),None)
    if not armor or not armed(wm):
        return 0
    return 2 + (2 if armor!="light-armor" else 0) + int("physical-projectile-damage-1" in wm.done)


def frontier(wm, attack):
    home=wm.local["base"]
    origin=attack["pos"]
    def score(p):
        return math.dist(p,origin)-.65*math.dist(p,home)
    chart=wm.frames.get("charted",{})
    mapped=set(map(tuple,chart.get("chunks",[])))
    visited=wm.local.get("scouted",{})
    points=[]
    for x,y in cloud(wm):
        point=[x*32+16,y*32+16]
        if (not 48<=math.dist(home,point)<=235 or math.dist(origin,point)>170 or
                wm.tick-visited.get(f"{x},{y}",-100000)<54000):
            continue
        if all((x+i,y+j) in mapped for i,j in ((1,0),(-1,0),(0,1),(0,-1))) and wm.visible(point):
            continue
        if any(math.dist(point,r["pos"])<42 for r in wm.local.get("nests",{}).values()):
            continue
        points.append(point)
    return min(points,key=score,default=None)


def depart(wm, report):
    cfg,local=wm.cfg["reflex"],wm.local
    if (wm.players or wm.mem.get("shared") or wm.mode!="normal" or wm.me.get("remote_view")
            or wm.tick<local.get("sortie_after",0) or wm.me["health"]<.93*wm.me["max_health"]
            or not armed(wm) or "gun-turret" not in wm.done or "repair-pack" not in wm.done):
        return
    if any(wm.tick-t<10800 for t in wm.mem["deaths"]):
        return
    threat,attack=report["source"],report["attack"]
    if attack and wm.tick-attack["tick"]<900:
        return
    if not threat and not attack:
        return
    if threat and report["risk"]>capability(wm):
        local["sortie_result"]="虫巢和沙虫火力超出当前装备，优先加固"
        return
    if not threat and not (attack["lost"] or attack["hits"]>=3):
        return
    target=threat["pos"] if threat else frontier(wm,attack)
    if not target:
        return
    if attack and not any(rounds(e)>=cfg["ammo_min"] and math.dist(attack["pos"],e["pos"])<=20
                          for e in wm.registry.local(wm.surface,TOWER)
                          if not e["project"].startswith(FIELD)):
        return
    if not any(rounds(e)>=cfg["ammo_min"] and not e["project"].startswith(FIELD)
               for e in wm.registry.local(wm.surface,TOWER)):
        return
    # Don't travel into the cloud with empty guns, or trust ammo sitting in a sidearm.
    for item,n in ((PACK,cfg["raid_repairs"]),(TOWER,cfg["raid_turrets"])):
        if wm.stock[item]<n:
            return prepare(wm,item,n,"sortie-kit","准备清巢物资 "+item)
    required=cfg["raid_ammo"]
    if magazine_count(wm)<required:
        return ammunition(wm,required,"sortie-kit")
    wanted=min(required-cfg["personal_ammo"],cfg["defense_ammo"]*cfg["raid_turrets"])
    spare=sum(wm.stock[k] for k in MAGAZINES)
    if spare<wanted:
        return unload(wm,"sortie-kit",wanted-spare)
    if wm.stock["raw-fish"]<cfg["raid_fish"]:
        return fish(wm)
    home=min((r["pos"] for r in wm.registry.local(wm.surface,TOWER)
              if not r["project"].startswith(FIELD) and rounds(r)>=cfg["ammo_min"]),
             key=lambda p:math.dist(p,target))
    local["sortie"]=dict(start=wm.tick,deadline=wm.tick+10800,home=home,target=target,
                         scout=not threat,deaths=len(wm.mem["deaths"]),pid=FIELD+str(wm.tick))
    return advance(wm)


def screen(wm,target,home,index):
    """A surviving paid rear post can cover another advance along the same route."""
    d=math.dist(home,target)
    if not d or index>1:
        return
    radius=(44,30)[index]
    pos=[a+(b-a)*radius/d for a,b in zip(target,home)]
    return next((g for g in wm.registry.local(wm.surface,TOWER)
                 if g["project"].startswith(FIELD) and rounds(g)>=10 and math.dist(g["pos"],pos)<5
                 and wm.registry.projects.get(g["project"],{}).get("owner")=="self"
                 and 0<=wm.tick-g.get("last",-24000)<24000),None)


def prime(wm):
    """Load a just-built forward gun under cover, before an avoidable retreat."""
    m=wm.local.get("sortie")
    if (not m or not m.get("load") or m.get("returning") or wm.mode!="normal" or wm.players
            or wm.mem.get("shared") or wm.me.get("remote_view") or wm.mem.get("paused")
            or wm.surface!="nauvis" or wm.tick>m["deadline"] or not wm.complete
            or not wm.fresh("self","view","inv") or wm.me["health"]<.92*wm.me["max_health"]
            or not wm.stock["raw-fish"] or any(e[1]=="unit" and math.dist(wm.pos,e[2:4])<7
                                               for e in wm.view.get("enemies",()))):
        return
    guns=wm.registry.local(wm.surface,TOWER)
    if not any(rounds(e)>=5 and math.dist(wm.pos,e["pos"])<=15 for e in guns):
        return
    for post in guns:
        if (post["project"]!=m["pid"] or rounds(post) or not 0<=wm.tick-post["first"]<180
                or math.dist(wm.pos,post["pos"])>8 or math.dist(m["target"],post["pos"])>18):
            continue
        step=reload_tower(wm,post,target=m["load"],field=True)
        if step and step.name=="insert" and step.args["count"]>=10:
            step.project="reflex"
            step.reason="在后方火力掩护下抢装前沿炮塔弹匣"
            if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-600)>180:
                return step


def recalled(wm,mission):
    if wm.mem.get("under_attack",0)<=mission["start"]:
        return False
    if mission.get("load"):
        # One remote belt hit should not turn every short raid around. A cut
        # power supply or a new breach behind the firing line still takes priority.
        from faiThink.plan.district import power_damage
        return bool(power_damage(wm) or any(a["tick"]>mission["start"] and a.get("lost")
            and math.dist(a["pos"],mission["home"])<28 for a in wm.local.get("attacks",[])))
    return any(a["tick"]>mission["start"] and math.dist(a["pos"],mission["target"])>45
               for a in wm.local.get("attacks",[]))


def garrison(wm,target):
    """Units behind a spawner can join the wave as soon as the player enters range."""
    from faiThink.reflex.reflex import strength
    return sum(strength(e[0]) for e in wm.view.get("enemies",()) if e[1]=="unit"
               and math.dist(e[2:4],target)<=48)


def overwhelmed(wm):
    """Reserve enough distance to turn back before a mass of units reaches an unloaded gun."""
    m=wm.local.get("sortie")
    if (not m or not m.get("load") or m.get("returning") or wm.surface!="nauvis"
            or m["deaths"]!=len(wm.mem["deaths"]) or not wm.complete
            or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")):
        return
    if m.get("push"):
        from faiThink.planners.counter_siege import contact
        return contact(wm,m)
    target,home=m["target"],m["home"]
    d=max(1,math.dist(home,target))
    fallback=[a+(b-a)*45/d for a,b in zip(target,home)]
    if math.dist(wm.pos,fallback)>52:
        return
    from faiThink.reflex.reflex import strength
    danger=sum(strength(e[0]) for e in wm.view.get("enemies",()) if e[1]=="unit" and
               (math.dist(e[2:4],wm.pos)<42 or math.dist(e[2:4],fallback)<35
                or math.dist(e[2:4],target)<=48))
    if danger<28:
        return
    cover=sum(1 for post in wm.registry.local(wm.surface,TOWER)
              if math.dist(post["pos"],fallback)<16 and wm.tick-post.get("last",0)<240
              and rounds(post)>=8)
    if danger>=28+min(3,cover)*14:
        return round(danger)


def advance(wm):
    local=wm.local
    mission=local["sortie"]
    if mission.get("push"):
        from faiThink.planners.counter_siege import advance as push
        return push(wm,mission)
    target,pid,home=mission["target"],mission["pid"],mission["home"]
    if mission.get("returning") and (mission.get("worm") or not counterpush(wm,mission)):
        return retreat(wm,mission["returning"])
    if danger:=overwhelmed(wm):
        mission["swarm"]=danger
        return retreat(wm,"前方活动虫群超过现有掩护能力")
    if (wm.players or wm.mem.get("shared") or wm.me.get("remote_view") or wm.tick>mission["deadline"]
            or recalled(wm,mission)
            or mission["deaths"]!=len(wm.mem["deaths"]) or wm.mode!="normal"
            or wm.me["health"]<wm.me["max_health"]*.72 or not armed(wm) or not wm.stock[PACK]
            or not wm.stock["raw-fish"]):
        return retreat(wm,"补给不足、基地告警或不宜继续推进")
    if any(f.get("project")==pid and f["count"]>=2 and f["tick"]>=mission["start"]
           for f in wm.mem["failures"].values()):
        return retreat(wm,"前线受阻")
    if mission["scout"]:
        if math.dist(wm.pos,target)<=20 or any(math.dist(wm.pos,r["pos"])<64 for r in local.get("nests",{}).values()):
            x,y=chunk(target)
            local.setdefault("scouted",{})[f"{x},{y}"]=wm.tick
            return retreat(wm,"已侦察污染边界")
        return walk(wm,target,"沿受袭方向侦察污染边界",tol=12,project=pid)
    if mission.get("worm"):
        from faiThink.planners import quarry_guard
        return quarry_guard.engage(wm,mission)
    distance=max(1,math.dist(home,target))
    ux,uy=[(a-b)/distance for a,b in zip(home,target)]
    def line(r,offset=0):
        return [target[0]+ux*r-uy*offset,target[1]+uy*r+ux*offset]
    ranged=mission.get("ranged",False)
    if ranged:
        from faiThink.planners.ordnance import standoff
        if wm.complete and wm.visible(target) and mission.get("contact"):
            hit=next((e for e in wm.view.get("enemies",[]) if e[1]=="unit-spawner"
                      and math.dist(e[2:4],target)<1),None)
            # Read back the last salvo before deciding whether to withdraw.
            if not hit:
                mission["cleared"]=wm.tick
                return retreat(wm,"已在视野内确认目标虫巢消失")
            if len(hit)>4 and hit[4] is not None and hit[4]<mission.get("first_health",0):
                mission["engaged"]=True
        if not standoff(wm,target,home,engaged=mission.get("engaged",False)):
            return retreat(wm,"火箭不足或沙虫射程覆盖退路")
    elif risk(wm,target)>capability(wm):
        return retreat(wm,"发现额外虫巢或大型沙虫")
    p=wm.registry.projects.get(pid)
    if p and p["status"]=="degraded":
        return retreat(wm,"前沿炮塔损失")
    # Put a loaded fallback outside aggro range before inviting the garrison
    # to chase us. Never walk back into a lost gun to verify its disappearance.
    short=mission.get("load")
    approach=49 if short else 31
    if math.dist(wm.pos,target)>approach+5:
        return walk(wm,line(approach),"接近污染区，先在巢外建立退路",tol=2,project=pid)
    if not wm.visible(target):
        if math.dist(wm.pos,target)<=34:
            return retreat(wm,"无法观察目标虫巢，放弃推进")
        return walk(wm,line(32),"沿已确认的退路观察虫巢",tol=1,project=pid)
    if not wm.complete:
        return
    live=[e for e in wm.view.get("enemies",[]) if e[1]=="unit-spawner" and math.dist(e[2:4],target)<1]
    if not live:
        if not mission.get("contact"):
            return retreat(wm,"目标已不在原位，取消推进")
        mission["cleared"]=wm.tick
        return retreat(wm,"已在视野内确认目标虫巢消失")
    mission.setdefault("contact",wm.tick)
    if ranged and len(live[0])>4 and live[0][4] is not None:
        mission.setdefault("first_health",live[0][4])
    cfg=wm.cfg["reflex"]
    posts=((44,0),(30,0),(16.5,0)) if short else ((28,0),(16,-2),(16,2))
    if ranged:
        posts=((44,0),(42,-4),(41,4)) if mission.get("reinforced") else ((44,0),(35,2))
    if mission.get("second_pass"):
        if len(active_screen(wm,mission))<3:
            return retreat(wm,"掩护火力下降，结束本次清巢")
        posts=()
    current=0
    for index,(radius,offset) in enumerate(posts[:cfg["raid_turrets"]]):
        if short and index<2 and (cover:=screen(wm,target,home,index)) and cover["project"]!=pid:
            continue
        if index==1 and (step:=bombard(wm,live[0],pid)):
            return step
        if not p or len(p["parts"])<=current:
            # Firing the SMG can consolidate the staged turret stack back
            # into an ammo slot. Split once per position, never handcraft
            # in the field or loop if the same stack is pulled back again.
            if (short and wm.stock[TOWER] and wm.stock[AP]<short
                    and mission.get("split_at")!=index
                    and reserve(wm,AP)>=short+cfg["personal_ammo"]):
                if step:=unload(wm,pid,short-wm.stock[AP],item=AP,split_only=True):
                    mission["split_at"]=index
                    return step
            if not wm.stock[TOWER] or max(wm.stock[k] for k in MAGAZINES)<12:
                return retreat(wm,"没有备用炮塔或弹药")
            site=Site(wm)
            # Only the selected swarm is allowed inside this temporary firebase.
            site.risks=[q for q in site.risks if math.dist(q,target)>38]
            points=(line(radius+dr,offset+side) for dr in (0,1,-1)
                    for side in (0,-1,1,-2,2,-3,3,-4,4))
            row=next((r for pos in points if (radius>18 or math.dist(target,[round(v) for v in pos])<=17.8)
                      and site.fits([r:=part(TOWER,round(pos[0]),round(pos[1]))])),None)
            if not row:
                return retreat(wm,"推进位置受阻")
            if not p:
                p=wm.registry.register(pid,wm.surface,wm.tick,"field-guns",[row])
            else:
                p["parts"].append(row)
        row=p["parts"][current]
        current+=1
        pos=[row["x"],row["y"]]
        known=wm.registry.owned.get(slot_key(wm.surface,pos))
        if not known:
            if wm.at(pos,ghosts=True):
                return retreat(wm,"前沿工位已被占用")
            if math.dist(wm.pos,pos)>8:
                stand=[a+b*5.5 for a,b in zip(pos,(ux,uy))]
                if math.dist(wm.pos,stand)<=2:
                    return retreat(wm,"掩护位置不可达")
                return walk(wm,stand,"依托后方炮塔向前推进",tol=1,project=pid)
            step=place(row,pid,"部署后方掩护炮塔" if radius>18 else "在虫巢射程内架设前沿炮塔")
            step.args["from_here"]=True
            return step
        if known["project"]!=pid:
            return retreat(wm,"前线工位归属已变化")
        if rounds(known)<(5 if mission.get("load") else cfg["ammo_min"]):
            if step:=reload_tower(wm,known,target=mission.get("load",cfg["defense_ammo"]),field=True):
                return step
            return retreat(wm,"前线弹药不足或型号不匹配")
    if p:
        p["status"]="running"
    if step:=bombard(wm,live[0],pid):
        return step
    if ranged:
        if math.dist(wm.pos,target)>35:
            return walk(wm,line(34),"在炮塔射界内接近火箭发射点",tol=.6,project=pid)
        return retreat(wm,"目标进入近战或无法安全发射火箭")
    if math.dist(wm.pos,target)<=14:
        if step:=arm(wm,urgent=True):
            return step
        return Step("shoot",dict(target=target,timeout=2,hold_position=True,spawner_only=True),dict(kind="enemy",name=live[0][0],pos=target,count=1),
                    pid,"配合前沿炮塔清除虫巢")
    # An empty line of fire, a cliff or an out-of-range nest must never
    # monopolise the scheduler for the entire mission timeout.
    hp=live[0][4] if len(live[0])>4 else None
    if "fired" not in mission or hp is not None and hp<mission.get("hp",float("inf")):
        mission.update(fired=wm.tick,hp=hp if hp is not None else 1e9)
    if wm.tick-mission["fired"]>300:
        return retreat(wm,"前沿炮塔未能持续伤巢，停止强攻")
    wm.mem["waiting"]="在炮塔掩护下确认虫巢是否清除"
