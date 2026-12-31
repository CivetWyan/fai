"""Recover a threatened production sector by advancing under overlapping AP fire."""
from math import dist, floor
from faiThink.core.registry import slot_key,contents,position
from faiThink.planners import ordnance,sortie
from faiThink.plan.assault_gear import reserve as protected
from faiThink.skills.base import part,place,walk,craft
from faiThink.skills import military as army,arsenal
from faiThink.skills.logistics_self import fetch

TOWER=army.TOWER
AP=army.AP
FID="sortie-kit"
FISH="raw-fish"
WORKS={"assembling-machine-2","assembling-machine-3","steel-furnace","oil-refinery",
       "chemical-plant","roboport","rocket-silo","lab","train-stop","boiler","steam-engine"}


def screened(wm,target,home):
    """Remove the front rank before attempting to pass it on the way
    to another spawner. Never use an unrelated nest's exclusion zone."""
    from faiThink.planners.fire_path import clearance
    length=dist(home,target)
    if length<=36:
        return True
    shot=[a+(b-a)*34/length for a,b in zip(target,home)]
    for r in wm.local.get("nests",{}).values():
        n=r["pos"]
        if dist(n,target)<.5:
            continue
        if r["name"].endswith("spawner"):
            limit=30
        else:
            limit={"small":26,"medium":32,"big":39}.get(r["name"].split("-")[0],49)
        if clearance(home,shot,n)<limit:
            return True
    return False


def underarmored(wm,q):
    """Fish heal after a hit. Once a failed push established lethal burst
    damage on this front, check the actual shield buffer before re-entry."""
    from faiThink.plan.assault_gear import charged
    losses=[v for v in wm.local.get("raids",()) if v.get("push") and v.get("lost")
            and 0<=wm.tick-v["end"]<216000]
    if not losses or charged(wm,start=True):
        return False
    if any(dist(q,v["target"])<=48 for v in losses):
        return True
    # Retain the option of lighter patrols elsewhere. Bringing an
    # unfinished shield suit to another large cluster risks losing it.
    from faiThink.plan.assault_gear import fitting
    return bool(fitting(wm) and sum(n["name"].endswith("-spawner") and dist(q,n["pos"])<45
                                   for n in wm.local.get("nests",{}).values())>=4)


def damage(wm,q):
    """Only report measured damage from the same live spawner. If it
    disappears, the separate destruction/return receipt owns the outcome."""
    for r in reversed(wm.local.get("raids",())):
        if r.get("target")!=q or not r.get("push"):
            continue
        seen=r.get("wound") or {}
        if (r.get("lost") or r.get("cleared") or not r.get("returned")
                or not 0<=wm.tick-seen.get("at",-7200)<7200):
            return
        hp=seen.get("hp")
        latest=next((e for e in wm.view.get("enemies",()) if e[1]=="unit-spawner" and e[2:4]==q),None)
        if latest and len(latest)>4 and latest[4] is not None:
            hp=round(latest[4])
        if hp and hp+100<seen.get("before",0):
            return (seen["before"],hp)
        return


def fronts(wm):
    """One feasible approach per cluster. Recompute from the chart and owned
    facilities, with the closest spawner in front of a defended retreat."""
    from faiThink.planners.threats import cloud
    from faiThink.planners.perimeter import CORE,MINE
    origin=wm.local["base"]
    targets=[n["pos"] for n in wm.local.get("nests",{}).values() if n["name"].endswith("-spawner")]
    if not targets:
        return
    works=WORKS|CORE|MINE
    sites=[position(r) for p in wm.registry.projects.values()
           if p.get("installed") and p.get("owner")=="self" and p.get("surface")==wm.surface
           and p.get("status") not in ("abandoned","retired")
           for r in p["parts"] if r["item"] in works]
    if not sites:
        return
    zones=[z["bounds"] for z in wm.mem.get("factory_bus",{}).get("enclosures",{}).values()
           if not z.get("blocked")]
    pollution=cloud(wm)
    def wall_gap(q,rect):
        x,y=q
        l,t,r,b=rect
        if l<=x<=r and t<=y<=b:
            return 0
        return dist(q,[min(r,max(l,x)),min(b,max(t,y))])
    anchors=[]
    for item in (TOWER,"roboport"):
        for e in wm.registry.local(wm.surface,item):
            if (wm.registry.projects.get(e["project"],{}).get("owner")!="self"
                    or e.get("deconstruct") or not 0<=wm.tick-e["last"]<72000
                    or e.get("project","").startswith(sortie.FIELD)):
                continue
            if item==TOWER:
                if army.rounds(e)<8:
                    continue
            elif not e.get("logistic_net") or e.get("electric_net")!=wm.mem.get("power",{}).get("network"):
                continue
            if all(dist(e["pos"],n["pos"])>=55 for n in wm.local["nests"].values()):
                anchors.append(e)
    choices=[]
    for q in targets:
        if underarmored(wm,q):
            continue
        d=min(dist(q,v) for v in sites)
        wall=min((wall_gap(q,z) for z in zones),default=999)
        x,y=(floor(c/32) for c in q)
        inside=pollution.get((x,y),0)>0
        fringe=sum(pollution.get((x+i,y+j),0)>=5 for i,j in ((1,0),(-1,0),(0,1),(0,-1)))>=3
        if d>86 and wall>58 and not ((inside or fringe) and d<=148):
            continue
        failed=[v for v in wm.local.get("raids",()) if v.get("push") and not v.get("cleared")
                and dist(q,v["target"])<28 and 0<=wm.tick-v["end"]<36000]
        hurt=damage(wm,q)
        if failed and (len(failed)>=4 or not hurt and
                       wm.tick-failed[-1]["end"]<(16200 if failed[-1].get("lost") else 2400)):
            continue
        number=sum(dist(pos,q)<45 for pos in targets)
        # The home marker can be inside a satellite mine. Measure retreat
        # towards the nearest defended installation, not always spawn.
        bases=[origin,*[[(l+r)/2,(t+b)/2] for l,t,r,b in zones]]
        ref=min(bases,key=lambda a:dist(a,q))
        for e in anchors:
            home=e["pos"]
            length=dist(q,home)
            if not 60<length<(174 if wall<=58 else 118):
                continue
            if (dist(ref,q)-dist(ref,home)<22 and dist(origin,q)-dist(origin,home)<22) or screened(wm,q,home):
                continue
            score=d+.3*length+.1*dist(origin,q)+10*(e["name"]==TOWER)+number*2-22*inside-10*fringe
            choices.append((score-20*bool(hurt),q,home,e["unit"],len(failed),number,inside,fringe,d,wall))
    seen=[]
    for _,target,home,unit,n,number,inside,fringe,d,wall in sorted(choices):
        if any(dist(q,target)<52 for q in seen):
            continue
        seen.append(target)
        yield dict(start=wm.tick,progress=wm.tick,target=target,home=home,unit=unit,attempt=n,
                   group=number,polluted=inside,fringe=fringe,works=round(d),boundary=wall<=58)


def objective(wm):
    target=getattr(wm,"siege_target",None)
    if hasattr(wm,"siege_target") and not target:
        return
    return next((m for m in fronts(wm) if not target or target==m["target"]),None)


def equipped(wm):
    return (sortie.armed(wm) and any(r[1]!="light-armor" for r in army.slots(wm,"armor"))
            and {"rocketry","physical-projectile-damage-4","weapon-shooting-speed-4",
                 "stronger-explosives-2"}<=wm.done)


def still_there(wm,q):
    return any(n["pos"]==q and n["name"].endswith("-spawner") for n in wm.local.get("nests",{}).values())


def healing(wm):
    return army.fish(wm,raid=True)


POSTS=((52,-3),(52,3),(46,-2),(46,3),(41,-2),(41,3),(44,-6),(41,7))


def support(wm,kit):
    return [e["pos"] for e in wm.registry.local(wm.surface,TOWER)
            if e["project"].startswith(sortie.FIELD) and 0<=wm.tick-e["last"]<18000
            and dist(e["pos"],line(kit,46))<=19 and contents(e,"ammo")[AP]>=6
            and e.get("health",400)>=200 and not e.get("deconstruct")]


def salvage(wm,kit):
    """A dry mobile gun may save a new gun, never a fresh observation or an AP load."""
    if wm.players or wm.mem.get("shared") or wm.surface!="nauvis" or not wm.complete:
        return []
    center=line(kit,46)
    active=support(wm,kit)
    reserve=[]
    for e in wm.registry.local(wm.surface,TOWER):
        pid=e.get("project","")
        p=wm.registry.projects.get(pid,{})
        if (not pid.startswith(sortie.FIELD) or p.get("owner")!="self" or p.get("kind")!="field-guns"
                or p.get("surface")!=wm.surface or not p.get("push") or p.get("status")=="abandoned"
                or not e.get("unit") or e.get("deconstruct") or e.get("health",400)<220
                or dist(e["pos"],center)>19 or not 0<=wm.tick-e["last"]<=72000
                or set(contents(e,"ammo"))-{AP} or contents(e,"ammo")[AP]>=6):
            continue
        reserve.append(e)
    reserve.sort(key=lambda e:dist(kit["target"],e["pos"]))
    reuse=reserve[:kit["guns"]]
    potential=active+[e["pos"] for e in reuse]
    if len(potential)<5 or not any(dist(q,kit["target"])<=46 for q in potential):
        return []
    if not any(sum(dist(line(kit,34,side),q)<=16.6 for q in potential)>=3 for side in (0,-4,4)):
        return []
    return [dict(unit=e["unit"],pos=e["pos"],project=e["project"]) for e in reuse]


def prime_existing(wm,m):
    """Work from rear to front. Never walk up to a stale mark or a hostile pack."""
    from faiThink.skills.base import transfer
    remaining=[]
    for saved in m.get("reload",()):
        q=saved["pos"]
        e=wm.at(q,TOWER)
        if (not e or e.get("unit")!=saved["unit"] or e.get("deconstruct") or e.get("summary")
                or not wm.registry.owns(wm.surface,e) or e.get("health",400)<200
                or wm.registry.owned[slot_key(wm.surface,q)].get("project")!=saved["project"]
                or set(contents(e,"ammo"))-{AP} or contents(e,"ammo")[AP]>=6):
            continue
        if any(u[1]=="unit" and dist(u[2:4],q)<=17 for u in wm.view.get("enemies",())):
            continue
        remaining.append((dist(wm.pos,q)+.22*dist(q,m["home"]),saved,e))
    for _,saved,e in sorted(remaining,key=lambda v:v[0]):
        q=e["pos"]
        amount=min(wm.stock[AP],14-contents(e,"ammo")[AP])
        if amount<6:
            break
        if dist(q,wm.pos)>7.4:
            h=m["home"]
            pt=[a+(b-a)*5/max(1,dist(q,h)) for a,b in zip(q,h)]
            if (any(u[1]=="unit" and dist(u[2:4],pt)<20 for u in wm.view.get("enemies",()))
                    or any(dist(pt,n["pos"])<35 for n in wm.local.get("nests",{}).values())):
                continue
            return walk(wm,pt,"在旧清巢阵地后方接近待补弹机枪塔",tol=1,project=m["pid"])
        step=transfer(wm,"insert",e,AP,amount,saved["project"],"给原清巢阵地补充穿甲弹")
        if wm.tick-wm.mem.get("failures",{}).get(step.key,{}).get("tick",-1200)>600:
            return step


def carry(wm,kit):
    """Count occupied firing lanes, not raw gun totals. A stale report may
    save a shopping trip but never authorises the actual firing position."""
    posts=support(wm,kit)
    if (len(posts)>=5 and any(dist(q,kit["target"])<=46 for q in posts)
            and any(sum(dist(line(kit,34,side),q)<=16.6 for q in posts)>=3 for side in (0,-4,4))):
        # This is the same overlap required for a previously reloaded screen.
        # A live sighting at the firing point is still mandatory in shoot().
        return 0
    if len(posts)>=6:
        for side in (0,-4,4):
            focus=line(kit,33,side)
            if sum(dist(focus,q)<16.5 for q in posts)>=5:
                return 0
    missing=0
    for radius,offset in POSTS[:kit["guns"]]:
        q=line(kit,radius,offset)
        near=min(posts,key=lambda p:dist(p,q),default=None)
        if near and dist(q,near)<3:
            posts.remove(near)
        else:
            missing+=1
    return max(2,missing)


def restock(wm,shortfall):
    """Convert spare standard clips when the AP workshop cannot cover a sortie."""
    if step:=fetch(wm,AP,FID,count=100,minimum=min(shortfall,10)):
        return step
    from faiThink.plan.economy import hand_bill
    item=army.AMMO
    qty=2*((shortfall+1)//2)
    if wm.stock[item]<qty:
        if step:=fetch(wm,item,FID,count=qty-wm.stock[item],minimum=min(10,qty-wm.stock[item])):
            return step
    qty=min(qty,wm.stock[item]//2*2,20)
    if qty<=0:
        return
    bill=hand_bill({AP:wm.stock[AP]+qty},wm.stock,wm.done)
    if bill.locked:
        return
    if not bill.missing:
        return craft(wm,AP,bill.crafts[AP],FID,"用备用弹匣批量升级穿甲弹")
    for key,n in bill.missing.items():
        if step:=fetch(wm,key,FID,count=max(n,100),minimum=min(10,n)):
            return step


def stock(wm,kit):
    """Each shopping trip has one purpose. A partial load never authorises an advance."""
    from faiThink.plan.economy import hand_bill
    guns=carry(wm,kit)
    reuse=salvage(wm,kit) if guns>wm.stock[TOWER] else []
    kit["reload"]=reuse
    guns=kit["carry"]=0 if reuse else guns
    load=(guns+len(reuse))*14
    count=army.reserve(wm,AP)
    if wm.queued:
        if set(wm.queued)<={TOWER,arsenal.ROCKET,AP} and not protected(wm,start=True):
            return healing(wm)
        return
    if count<load+wm.cfg["reflex"]["personal_ammo"]:
        return restock(wm,load+wm.cfg["reflex"]["personal_ammo"]-count)
    if army.reserve(wm,"rocket")<20:
        return fetch(wm,"rocket",FID,count=60,minimum=20-army.reserve(wm,"rocket"))
    if ordnance.loaded_rounds(wm)<20:
        return ordnance.launcher(wm)
    if wm.stock[army.PACK]<2:
        return army.prepare(wm,army.PACK,2,FID,"备齐前线维修包")
    if wm.stock[TOWER]<guns:
        bill=hand_bill({TOWER:guns},wm.stock,wm.done)
        if bill.locked:
            return
        if bill.missing:
            item,n=next(iter(bill.missing.items()))
            return fetch(wm,item,FID,count=max(200,n),minimum=min(50,n))
        return craft(wm,TOWER,min(2,guns-wm.stock[TOWER]),FID,"分批制造推进掩护炮塔")
    if not protected(wm,start=True):
        return healing(wm)
    if wm.stock[AP]<load:
        return army.unload(wm,FID,load-wm.stock[AP],item=AP,split_only=True)
    return True


def stage(wm):
    from faiThink.plan.director import live_grid
    from faiThink.plan.district import power_damage
    local=wm.local
    kit=local.get("siege_kit")
    def stop(reason,pause=3600):
        local.pop("siege_kit",None)
        local.update(push_after=wm.tick+pause,push_result=reason)
    if kit and hasattr(wm,"siege_target") and kit["target"]!=wm.siege_target:
        return
    if kit and (not 0<=wm.tick-kit["start"]<16200 or not 0<=wm.tick-kit["progress"]<4500
                or len(wm.mem["deaths"])!=kit["deaths"] or not still_there(wm,kit["target"])):
        return stop("整备目标变化或没有新增物资，重新评估")
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.mem.get("shared") or wm.players
            or wm.tick<local.get("push_after",0) or not wm.alive or not wm.complete or wm.mode!="normal"
            or not wm.fresh("world","view","inv","self") or wm.me.get("remote_view") or wm.me.get("cursor")
            or wm.frames["inv"].get("cursor_bp") or wm.me.get("driving") or wm.mem.get("expedition")
            or wm.mem.get("cargo") or local.get("sortie") or local.get("staging_raid")
            or wm.me.get("health",0)<.92*wm.me.get("max_health",250) or not equipped(wm)
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<30 for e in wm.view.get("enemies",()))
            or (power_damage(wm) and not live_grid(wm,"clear"))):
        return
    if not kit:
        if (wm.queued or dist(wm.pos,local["base"])>140 or
                wm.tick-local.get("push_review",-900)<900 or not ordnance.loaded_rounds(wm)
                and not any(contents(e)["rocket"]>=20 for e in wm.registry.sources(wm.surface,"rocket",wm.pos))):
            return
        local["push_review"]=wm.tick
        kit=objective(wm)
        if not kit:
            return
        kit.update(guns=6+min(2,kit["attempt"]),deaths=len(wm.mem["deaths"]),
                   ordered=getattr(wm,"siege_target",None))
        local["siege_kit"]=kit
    if underarmored(wm,kit["target"]):
        return stop("沿线曾遭致命齐射，需要充好护盾",900)
    if screened(wm,kit["target"],kit["home"]):
        chosen=objective(wm)
        if not chosen:
            return stop("先处理遮挡射界的近巢",900)
        kit.update(target=chosen["target"],home=chosen["home"],unit=chosen["unit"],attempt=chosen["attempt"])
    values=[army.reserve(wm,AP),army.reserve(wm,"rocket"),ordnance.loaded_rounds(wm),
            wm.stock[FISH],wm.stock[TOWER],wm.stock["iron-plate"],wm.stock["copper-plate"],
            wm.stock[army.AMMO],wm.stock["steel-plate"]]
    peak=(kit.get("best",[])+[0]*len(values))[:len(values)]
    if any(a>b for a,b in zip(values,peak)):
        kit.update(progress=wm.tick,best=list(map(max,values,peak)))
    ready=stock(wm,kit)
    if ready is not True:
        if not ready and not wm.queued:
            return stop("补给暂时不足，继续生产",2400)
        return ready
    home=kit["home"]
    if dist(home,wm.pos)>12:
        # The walk helper redirects a click on a roboport to its nearest
        # edge. Target a real aisle so its receipt uses the same endpoint.
        stand=home
        if wm.visible(home):
            choices=([floor(home[0])+i+.5,floor(home[1])+j+.5]
                     for i in range(-6,7) for j in range(-6,7))
            stand=min((c for c in choices if 3<dist(c,home)<7 and wm.tile(c)=="."
                       and not wm.at(c,ghosts=True)),key=lambda c:dist(wm.pos,c),default=home)
        return walk(wm,stand,"携带火箭和穿甲弹到受损工区内侧集结",tol=2,project=FID)
    row=wm.at(home)
    if (not wm.registry.owns(wm.surface,row) or row["unit"]!=kit["unit"] or
            row["name"]==TOWER and army.rounds(row)<5 or row["name"]=="roboport" and not row.get("logistic_net")):
        return stop("回撤点失效")
    local.pop("siege_kit")
    local["push_after"]=wm.tick+1800
    local["sortie"]=dict(start=wm.tick,deadline=wm.tick+9000,home=home,target=kit["target"],push=True,
                         scout=False,deaths=kit["deaths"],pid=sortie.FIELD+str(wm.tick),
                         load=14,ranged=True,reinforced=True,guns=kit["guns"],attempt=kit["attempt"],
                         reload=kit.get("reload",[]))
    return advance(wm,local["sortie"])

def line(m,r,offset=0):
    q,h=m["target"],m["home"]
    u,v=((b-a)/dist(h,q) for a,b in zip(q,h))
    return [q[0]+r*u-offset*v,q[1]+r*v+offset*u]


def covered(wm,m):
    """Count only re-observed, surviving, AP-loaded guns on this approach."""
    center=line(m,46)
    result=[]
    for row in wm.registry.local(wm.surface,TOWER):
        if not row["project"].startswith(sortie.FIELD) or dist(row["pos"],center)>19:
            continue
        e=wm.at(row["pos"],TOWER)
        if (wm.registry.owns(wm.surface,e) and not e.get("deconstruct") and contents(e,"ammo")[AP]>=4
                and not e.get("summary") and e.get("health",400)>=.45*(e.get("max_health") or 400)):
            result.append(e)
    return result


def contact(wm,m):
    """Weight units that can intercept this step. A rear reserve behind
    several spawners does not attack a gun screening a different approach."""
    from faiThink.reflex.reflex import strength
    cover=covered(wm,m)
    nearby=sum(dist(wm.pos,e["pos"])<17 for e in cover)
    units=[e for e in wm.view.get("enemies",()) if e[1]=="unit" and dist(wm.pos,e[2:4])<=25]
    pressure=sum(strength(e[0]) for e in units)
    if (pressure>=10+nearby*16 or any(dist(e[2:4],wm.pos)<(9 if nearby>=3 else 14) for e in units)):
        return max(1,round(pressure))


def next_post(wm,m):
    from faiThink.planners.site_select import Site
    pid=m["pid"]
    p=wm.registry.projects.get(pid)
    if p and p.get("status")=="degraded":
        return sortie.retreat(wm,"前沿炮塔损失，退回补给")
    if p:
        for r in p["parts"]:
            q=position(r)
            entry=wm.registry.owned.get(slot_key(wm.surface,q))
            if entry:
                if entry.get("project")!=pid:
                    return sortie.retreat(wm,"推进阵地发生变化")
                if army.rounds(entry)>=5:
                    continue
                if wm.stock[AP]<10:
                    if step:=army.unload(wm,pid,14-wm.stock[AP],item=AP,split_only=True):
                        return step
                    return sortie.retreat(wm,"掩护弹匣不足")
                if dist(wm.pos,q)>8:
                    return sortie.retreat(wm,"装弹位置已超出触及范围")
                if step:=army.reload_tower(wm,entry,target=14,field=True):
                    if step.name=="insert" and step.args["item"]==AP:
                        return step
                return sortie.retreat(wm,"无法确认前线穿甲弹装填")
            if not wm.stock[TOWER] or wm.at(q,ghosts=True):
                return sortie.retreat(wm,"待建阵位变化")
            if dist(wm.pos,q)>7.8:
                h=m["home"]
                stand=[a+(b-a)*5/dist(q,h) for a,b in zip(q,h)]
                if any(e[1]=="unit" and dist(stand,e[2:4])<19 for e in wm.view.get("enemies",())):
                    return sortie.retreat(wm,"掩护阵位已被包围")
                pools=[e[2:4] for e in wm.view.get("enemies",()) if e[0].startswith("acid-splash-fire")]
                if any(dist(stand,c)<4 for c in pools):
                    guns=covered(wm,m)
                    options=([floor(q[0])+i+.5,floor(q[1])+j+.5] for i in range(-7,8) for j in range(-7,8))
                    stand=min((v for v in options if 3<dist(v,q)<6.9 and dist(v,h)<dist(q,h)
                               and wm.tile(v)=="." and not wm.at(v,ghosts=True) and all(dist(v,c)>=4 for c in pools)
                               and all(e[1]!="unit" or dist(v,e[2:4])>=19 for e in wm.view["enemies"])
                               and sum(dist(e["pos"],v)<15 for e in guns)>=3),
                              key=lambda v:dist(v,wm.pos),default=None)
                    if not stand:
                        return sortie.retreat(wm,"酸液覆盖阵位，回到掩护线")
                return walk(wm,stand,"沿已装填的掩护线推进",tol=1,project=pid)
            step=place(r,pid,"分排架设清巢掩护机枪")
            step.args["from_here"]=True
            return step
    if m.get("reload") and (step:=prime_existing(wm,m)):
        return step
    protected=covered(wm,m)
    site=None
    for radius,offset in POSTS[:m["guns"]]:
        aim=line(m,radius,offset)
        if any(dist(e["pos"],aim)<3 for e in protected):
            continue
        if (p and len(p["parts"])>=m["guns"]) or not wm.stock[TOWER]:
            break
        if site is None:
            site=Site(wm)
            site.risks=[v for v in site.risks if dist(v,m["target"])>48]
        points=(line(m,radius+dr,offset+side) for dr in (0,1,-1,2,-2)
                for side in (0,-1,1,-2,2,-3,3))
        r=next((r for q in points if all(e[1]!="unit" or dist(e[2:4],q)>16 for e in wm.view["enemies"])
                and site.fits([r:=part(TOWER,round(q[0]),round(q[1]))])),None)
        if not r:
            continue
        if p:
            p["parts"].append(r)
        else:
            wm.registry.register(pid,wm.surface,wm.tick,"field-guns",[r],push=True)
        return next_post(wm,m)
    if p:
        p["status"]="running"
    if len(protected)<4 or not any(dist(e["pos"],m["target"])<=46 for e in protected):
        return sortie.retreat(wm,"掩护面不足，保留现有阵地")
    return True


def dodge(wm,m,hp):
    """While still healthy, draw the pursuing spitters back over the gun
    line, then re-evaluate. Every dive must have a fresh open landing."""
    from faiThink.plan.assault_gear import charged
    staging=not m.get("deployed")
    if (not m.get("push") or staging and not charged(wm,start=False) or m.get("returning") or hp<.86
            or wm.mode!="normal" or not wm.complete or not wm.fresh("view","self","inv")
            or not protected(wm,start=False) or wm.tick+420>=m["deadline"] or wm.me.get("remote_view")):
        return
    recent=m.get("dodge")
    if recent and 0<=wm.tick-recent["at"]<150:
        if dist(wm.pos,recent["point"])>1.7:
            return walk(wm,recent["point"],"避开酸液，回到交叉火力下",tol=1,project="reflex")
        return
    if m.get("dives",0)>=2:
        return
    guns=covered(wm,m)
    spots=[]
    for radius in ((49,51,53,55,57) if staging else (39,41,43,45,47)):
        for side in (0,-4,4,-7,7,-10,10):
            point=[floor(x)+.5 for x in line(m,radius,side)]
            if staging and dist(point,m["target"])<dist(wm.pos,m["target"])+3:
                continue
            if not 6<=dist(wm.pos,point)<=14 or wm.tile(point)!="." or wm.at(point,ghosts=True):
                continue
            if any((e[1]=="unit" and dist(point,e[2:4])<16)
                   or (e[0].startswith("acid-splash-fire") and dist(point,e[2:4])<6)
                   for e in wm.view["enemies"]):
                continue
            if sum(dist(point,e["pos"])<=14 for e in guns)<4:
                continue
            spots.append((dist(wm.pos,point)+.4*radius,point))
    if spots:
        point=min(spots)[1]
        m.update(dodge=dict(at=wm.tick,point=point),dives=m.get("dives",0)+1)
        return walk(wm,point,"避开酸液，回到交叉火力下",tol=1,project="reflex")


def protected_volley(wm,hp):
    """Keep the launcher selected for a short aimed burst. The withdrawal,
    acid, close-contact and health checks always run before this condition."""
    m=wm.local.get("sortie") or {}
    if (not m.get("push") or not m.get("deployed") or m.get("returning") or hp<.9 or not wm.complete
            or wm.mode!="normal" or wm.surface!="nauvis" or wm.players or wm.mem.get("shared")
            or not wm.fresh("self","view","inv") or not protected(wm,start=False)
            or not 0<=wm.tick-m.get("aiming",-600)<330
            or not 28<dist(wm.pos,m.get("aim",m["target"]))<=35.1
            or arsenal.loaded(wm,arsenal.ROCKET)!=wm.me.get("gun_index") or not ordnance.loaded_rounds(wm)):
        return False
    near=[e for e in wm.view.get("enemies",()) if e[1]=="unit" and dist(wm.pos,e[2:4])<19]
    return (len(near)<=3 and all(dist(e[2:4],wm.pos)>12 for e in near)
            and sum(dist(e["pos"],wm.pos)<17 for e in covered(wm,m))>=4)


def backstep(wm,q,cover):
    """Select an unobstructed diagonal away from the aim, within AP cover.
    Check both sides of the character for collision at half-tile intervals."""
    from math import hypot
    x,y=wm.pos
    length=dist(wm.pos,q)
    options=[]
    if not 29<length<=35:
        return
    for dx,dy in ((1,0),(1,1),(0,1),(-1,1),(-1,0),(-1,-1),(0,-1),(1,-1)):
        u,v=dx/hypot(dx,dy),dy/hypot(dx,dy)
        retreat=(u*(x-q[0])+v*(y-q[1]))/length
        if retreat<.25:
            continue
        path=[[x+u*t/2,y+v*t/2] for t in range(1,19)]
        if any(wm.tile([a+i,b+j])!="." or wm.at([a+i,b+j],ghosts=True)
               for a,b in path for i in (-.24,.24) for j in (-.24,.24)):
            continue
        if any(dist(point,e[2:4])<radius for e in wm.view.get("enemies",())
               if (radius:=10 if e[1]=="unit" else 5 if e[0].startswith("acid-splash-fire") else 0)
               for point in path):
            continue
        overlap=sum(dist(path[-1],e["pos"])<16 for e in cover)
        if overlap>=3:
            options.append((abs(retreat-.7),-overlap,[dx,dy]))
    if options:
        return min(options)[2]


def permits_strafe(wm,step):
    m=wm.local.get("sortie") or {}
    q=step.args["target"]
    return bool(m.get("push") and m.get("deployed") and not m.get("returning")
                and wm.alive and wm.complete and wm.mode=="normal" and not wm.players and not wm.mem.get("shared")
                and wm.fresh("self","inv","view") and not wm.me.get("remote_view") and wm.surface=="nauvis"
                and step.project==m["pid"] and m.get("shot")==q==m["aim"] and 0<=wm.tick-m["aiming"]<120
                and arsenal.loaded(wm,arsenal.ROCKET)==wm.me.get("gun_index") and ordnance.loaded_rounds(wm)
                and step.args.get("timeout")==.9 and step.args.get("hold_position")
                and bool(step.args.get("spawner_only"))!=bool(step.args.get("worm_only"))
                and step.args.get("strafe")==backstep(wm,q,covered(wm,m)))


def shoot(wm,m,cover):
    target=m["target"]
    enemies=wm.view.get("enemies",())
    spawner=next((e for e in enemies if e[1]=="unit-spawner" and dist(e[2:4],target)<1),None)
    if not spawner:
        if m.get("contact") and wm.visible(target) and wm.complete and wm.fresh("view"):
            m["cleared"]=wm.tick
        return sortie.retreat(wm,"现场核对目标虫巢已消失" if m.get("cleared") else "目标位置有变")
    m.setdefault("contact",wm.tick)
    worms=[e for e in enemies if e[0]=="small-worm-turret" and e[1]=="turret" and dist(e[2:4],target)<15]
    live=min([spawner,*worms],key=lambda e:dist(wm.pos,e[2:4]))
    q=live[2:4]
    if (m.get("shot") and m["shot"]!=q and m["shot"]!=target
            and wm.visible(m["shot"]) and not any(dist(e[2:4],m["shot"])<1 and e[1]=="turret" for e in enemies)):
        m["worm_down"]=wm.tick
    if len(cover)<4 or ordnance.loaded_rounds(wm)<2:
        return sortie.retreat(wm,"掩护或火箭弹耗尽")
    def safe(point):
        radius=12 if point==wm.pos and protected_volley(wm,wm.me["health"]/wm.me["max_health"]) else 17
        return (sum(dist(point,e["pos"])<=17 for e in cover)>=3
                and all(e[1]!="unit" or dist(point,e[2:4])>radius for e in enemies)
                and all(not e[0].startswith("acid-splash-fire") or dist(point,e[2:4])>4 for e in enemies)
                and all(n["name"].endswith("-spawner") or dist(n["pos"],point)>
                        {"small":26,"medium":32,"big":39}.get(n["name"].split("-")[0],49)
                        for n in wm.local["nests"].values()))
    if 29<dist(wm.pos,q)<=35 and safe(wm.pos):
        if direction:=backstep(wm,q,cover):
            step=arsenal.burst(wm,live,arsenal.ROCKET,"依托穿甲火力向后斜移打击近巢和沙虫",m["pid"],1,.9)
            if step and step.name=="shoot":
                if live[1]=="unit-spawner" and len(live)>4 and live[4]:
                    m.setdefault("start_hp",round(live[4]))
                m.update(shot=q,aim=q,aiming=wm.tick)
                step.args["strafe"]=direction
            return step
    # Pick a covered firing point with a viable back step. Offset away
    # from standing units so a dense cluster cannot pin the character.
    choices=[]
    for r in range(32,42):
        for side in (0,-3,3,-6,6,-9,9,-12,12):
            point=[floor(c)+.5 for c in line(m,r,side)]
            if not 32<=dist(point,q)<=34.6 or wm.tile(point)!="." or not safe(point):
                continue
            if dist(wm.pos,point)<1.2:
                continue
            nearest=min((dist(point,e[2:4]) for e in enemies if e[1]=="unit"),default=30)
            choices.append((dist(wm.pos,point)-min(24,nearest),point))
    if not choices:
        # Let the just-placed guns engage for a few fresh samples instead
        # of abandoning an otherwise viable firing lane within one frame.
        guarded=sum(dist(wm.pos,e["pos"])<=14 for e in cover)
        if (guarded>=4 and protected(wm,start=False) and wm.me.get("health",0)>=.94*wm.me.get("max_health",250)
                and not any((e[1]=="unit" and dist(wm.pos,e[2:4])<18) or
                            (e[0].startswith("acid-splash-fire") and dist(wm.pos,e[2:4])<5) for e in enemies)
                and wm.tick-m.setdefault("cover_since",wm.tick)<240):
            return
        return sortie.retreat(wm,"射击位置无掩护，回撤等炮塔消灭追兵")
    m.pop("cover_since",None)
    slot=arsenal.loaded(wm,arsenal.ROCKET)
    if slot is None:
        return sortie.retreat(wm,"发射器弹药需要重新核对")
    if slot!=wm.me.get("gun_index"):
        return army.select(slot,m["pid"],"到达射界前先切换火箭发射器")
    m.update(aim=q,aiming=wm.tick)
    return walk(wm,min(choices)[1],"在重叠火力范围内接近火箭发射点",tol=.55,project=m["pid"])


def confirm_hits(wm,m):
    if (not wm.alive or m.get("deaths")!=len(wm.mem["deaths"]) or not m.get("shot")
            or not wm.complete or not wm.fresh("self","view")
            or wm.surface!="nauvis" or wm.me.get("remote_view")):
        return
    enemies=wm.view.get("enemies",())
    if m.get("start_hp") and wm.visible(m["target"]):
        row=next((e for e in enemies if e[1]=="unit-spawner" and e[2:4]==m["target"]),None)
        if row and len(row)>4 and row[4] and wm.view["t"]>m.get("aiming",0):
            m["wound"]=dict(before=m["start_hp"],hp=round(row[4]),at=wm.view["t"])
    for q,kind,key in ((m["target"],"unit-spawner","cleared"),(m["shot"],"turret","worm_down")):
        if key=="worm_down" and dist(q,m["target"])<1:
            continue
        if wm.visible(q) and not any(e[1]==kind and dist(e[2:4],q)<1 for e in enemies):
            m.setdefault(key,wm.tick)


def advance(wm,m):
    confirm_hits(wm,m)
    if m.get("returning"):
        return sortie.retreat(wm,m["returning"])
    if screened(wm,m["target"],m["home"]):
        return sortie.retreat(wm,"先清理遮挡出击路线的前排巢群")
    if (wm.mode=="caution" or not wm.complete or not wm.fresh("view","inv","self")) and (
            m["deaths"]==len(wm.mem["deaths"]) and wm.mode!="blind" and wm.tick<m["deadline"]
            and wm.me.get("health",0)>=.9*wm.me.get("max_health",250) and not wm.players
            and not wm.mem.get("shared") and not wm.me.get("remote_view")
            and not any(e[1]=="unit" and dist(e[2:4],wm.pos)<21 for e in wm.view.get("enemies",()))):
        if 0<=wm.tick-m.setdefault("recheck",wm.tick)<180:
            return
    else:
        m.pop("recheck",None)
    if (wm.tick>=m["deadline"] or m["deaths"]!=len(wm.mem["deaths"]) or wm.mode!="normal"
            or wm.me.get("health",0)<.75*wm.me.get("max_health",250) or wm.surface!="nauvis"
            or wm.players or wm.mem.get("shared") or wm.me.get("remote_view") or not equipped(wm)
            or not protected(wm,start=False) or not wm.complete or not wm.fresh("view","inv","self")
            or any(e.get("project")==m["pid"] and e.get("count",0)>=2 and e["tick"]>=m["start"]
                   for e in wm.mem["failures"].values())):
        return sortie.retreat(wm,"结束本轮推进，重整补给和掩护")
    if (recent:=m.get("dodge")) and 0<=wm.tick-recent["at"]<150 and dist(wm.pos,recent["point"])>1.7:
        if step:=dodge(wm,m,wm.me["health"]/wm.me["max_health"]):
            return step
    if danger:=contact(wm,m):
        m["swarm"]=danger
        return sortie.retreat(wm,"贴近的敌军已超过当前火力")
    if dist(wm.pos,m["target"])>61:
        return walk(wm,line(m,58),"携带掩护装备接近受袭生产区",tol=1,project=m["pid"])
    if not wm.visible(m["target"]):
        return sortie.retreat(wm,"视野不足，保留装备")
    if not m.get("deployed"):
        step=next_post(wm,m)
        if step is not True:
            return step
        m["deployed"]=wm.tick
    return shoot(wm,m,covered(wm,m))
