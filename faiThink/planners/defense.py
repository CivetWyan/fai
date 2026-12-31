"""Threat ranking and defensive upkeep for the player's own Factorio buildings."""
import math

from faiThink.core.registry import contents, position, slot_key
from faiThink.planners.site_select import Site
from faiThink.skills.base import part, place, walk, footprint
from faiThink.skills.military import MAGAZINES, TOWER, prepare, reload_tower, rounds, unload
from faiThink.social.ownership import own_rebuild


def center(project):
    a, b = project["bbox"]
    return [(a[0]+b[0])/2, (a[1]+b[1])/2]


def protected(wm, pos):
    return any(rounds(e)>=wm.cfg["reflex"]["ammo_min"] and math.dist(pos, e["pos"]) <= wm.cfg["reflex"]["defense_radius"]
               for e in wm.registry.local(wm.surface, TOWER))


def vulnerable(wm):
    nest = [e["pos"] for e in wm.local.get("nests", {}).values()]
    alerts = [e["pos"] for e in wm.local.get("attacks", []) if wm.tick - e["tick"] < 18000]
    out = []
    for p in wm.registry.projects.values():
        if (p["surface"] != wm.surface or (p["status"] not in ("running", "commissioning", "degraded", "installed")
                and not p.get("pasted"))
                or p["kind"] not in ("steam", "burner", "electric", "line", "lab", "power", "mall",
                                     "well", "refinery", "batch", "smelt", "roboport", "rail", "silo",
                                     "belt-mine", "belt-smelt", "belt-power", "belt-science", "belt-lab", "district")):
            continue
        coord = p.get("drill") or p.get("pole") or p.get("outlet") or center(p)
        if p["kind"] == "burner" and p["status"] == "degraded":
            continue
        if protected(wm, coord):
            continue
        hits = sum(math.dist(a, coord) < 28 for a in alerts)
        distance = min((math.dist(coord, b) for b in nest), default=500)
        risk = 100*hits + max(0, 200-distance) + (15 if p["kind"] in ("steam", "lab") else 0)
        out.append((risk, p))
    return sorted(out, key=lambda e: -e[0])


def site_for(wm, project, count):
    anchor = project.get("drill") or project.get("pole") or project.get("outlet") or center(project)
    threats = [e["pos"] for e in wm.local.get("nests", {}).values()]
    threats += [e["pos"] for e in wm.local.get("attacks", []) if wm.tick - e["tick"] < 18000]
    closest = min(threats, key=lambda p: math.dist(p, anchor), default=None)
    dx, dy = [(a-b) for a, b in zip(closest or anchor, anchor if closest else wm.local["base"])]
    if abs(dx) >= abs(dy):
        ux, uy = (1 if dx >= 0 else -1), 0
    else:
        ux, uy = 0, (1 if dy >= 0 else -1)
    near = [anchor[0]+ux*7, anchor[1]+uy*7]
    template = [part(TOWER, 4*uy*i, 4*ux*i) for i in range(count)]
    return Site(wm).locate(template, near, radius=14, land_only=False)


def ready_magazines(wm, pid):
    """Stage one minimum load without consuming the player's reserve."""
    return unload(wm,pid,wm.cfg["reflex"]["ammo_min"])


def along_magazines(wm,pid,pos):
    """Pass an observed ammunition bin on the way to a new empty post."""
    from faiThink.core.registry import contents
    from faiThink.skills.base import transfer
    from faiThink.skills.military import reserve
    if (not pid.startswith("guard-") or wm.surface!="nauvis" or not wm.mem.get("factory_bus")
            or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or not wm.complete or not wm.fresh("view","world","inv","self")
            or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]
            or math.dist(wm.pos,pos)<16 or any(wm.queued[k] for k in MAGAZINES)
            or any(e[1]=="unit" and math.dist(wm.pos,e[2:4])<35 for e in wm.view.get("enemies",()))):
        return
    load=wm.cfg["reflex"]["ammo_min"]
    if any(wm.stock[k]>=load or reserve(wm,k)>=load+10 for k in MAGAZINES):
        return
    for item in MAGAZINES:
        source=wm.registry.projects.get("bus-pickup-"+item,{})
        if source.get("status") not in ("running","installed"):
            continue
        q=source.get("bins",{}).get(item,{}).get("pos")
        if (not q or not wm.visible(q) or math.dist(q,wm.pos)>40 or
                math.dist(wm.pos,q)+math.dist(q,pos)>math.dist(wm.pos,pos)+18):
            continue
        row=wm.at(q)
        if wm.registry.owns(wm.surface,row) and (n:=contents(row)[item])>=load:
            return transfer(wm,"take",row,item,min(n,100),pid,"带上现成弹匣再去布防")


def service(wm, p):
    """Always load the first gun before spending time or plates on a second."""
    pid=p["id"]
    for device in p["parts"]:
        pos=position(device)
        old=wm.registry.owned.get(slot_key(wm.surface,pos))
        if old:
            if old["project"]!=pid or old["name"]!=TOWER:
                return
            if rounds(old)<wm.cfg["reflex"]["ammo_min"]:
                early = pid in ("guard-power","guard-well") or (wm.mem.get("factory_bus") and pid.startswith("guard-"))
                if (early and wm.mem.get("factory_bus") and
                        can_wait_for_patrol(wm,old,(wm.local.get("defense_report") or {}).get("attack"))):
                    continue
                reload = reload_tower(wm,old,target=wm.cfg["reflex"]["ammo_min"] if early else None)
                if reload or not rounds(old):
                    return reload
                # An unavailable AP refill on a live gun must not prevent
                # placing a second one with ordinary magazines.
            continue
        if wm.stock[TOWER] or wm.queued[TOWER]:
            if step:=along_magazines(wm,pid,pos):
                return step
        if not wm.stock[TOWER]:
            if wm.queued[TOWER] and pid.startswith("guard-"):
                if not wm.visible(pos) and math.dist(wm.pos,pos)>10:
                    return walk(wm,pos,"携带在制炮塔前往缺口",tol=5,project=pid)
                from faiThink.skills.base import approach
                step=approach(wm,place(device,pid,""))
                if step.name=="walk_to":
                    return step
                return
            if (not wm.players and not wm.mem.get("shared")
                    and "blue" in wm.mem.get("factory_bus",{}).get("stages",{})
                    and wm.stock["iron-plate"]>=160 and wm.stock["iron-gear-wheel"]>=20
                    and wm.stock["copper-plate"]>=20):
                if pid=="guard-power" and sum(
                        slot_key(wm.surface,position(r)) not in wm.registry.owned for r in p["parts"])>=2:
                    return prepare(wm,TOWER,2,pid,"为电站缺口备齐两座炮塔")
                if pid.startswith("guard-sector-") and p.get("crossfire",0)>=2:
                    return prepare(wm,TOWER,2,pid,"为反复受袭的工区预制两座炮塔")
            return prepare(wm,TOWER,1,pid,"制作一座机枪炮塔")
        if not all(wm.visible(tile) for tile in footprint(device)):
            return walk(wm,pos,"前往受袭侧布防",tol=5,project=pid)
        row=wm.at(pos,ghosts=True)
        if row and not own_rebuild(wm,pid,row,TOWER):
            return
        if not row and any(wm.tile(t)!="." for t in footprint(device)):
            from faiThink.skills.gather import clear
            return clear(wm,footprint(device),pid)
        return place(device,pid,"加固防线 · 部署机枪炮塔")
    if p["status"]!="running":
        p.update(status="running",started=wm.tick)


def fortify(wm, target):
    pid = "defense-" + target["id"]
    p = wm.registry.projects.get(pid)
    if not p:
        pos = target.get("drill") or target.get("pole") or target.get("outlet") or center(target)
        if not wm.visible(pos):
            return walk(wm, pos, "复核基地周边", project=pid)
        parts = site_for(wm, target, wm.cfg["reflex"]["group_size"])
        if not parts:
            raise ValueError("防护工程暂无合适空地")
        p = wm.registry.register(pid, wm.surface, wm.tick, "defense", parts, protects=target["id"])
    return service(wm,p)


def watch(wm, expand=False):
    if "gun-turret" not in wm.done:
        return
    for p in list(wm.registry.projects.values()):
        if p["surface"] == wm.surface and p["kind"] == "defense":
            if action:=service(wm,p):
                return action
    for risk,target in vulnerable(wm):
        if not expand and risk<60:
            return
        # Do not register an entire base of new posts while the first
        # emplacement is still waiting for its materials.
        return fortify(wm,target)


def available_target(wm,tower):
    """Give a gun a working load, then use compatible spare ammo already on hand."""
    cfg=wm.cfg["reflex"]
    compatible=tuple(contents(tower,"ammo")) or MAGAZINES
    spare=max((wm.stock[k] for k in compatible),default=0)
    return min(cfg["defense_ammo"],max(cfg["ammo_min"],rounds(tower)+spare))


def can_wait_for_patrol(wm, tower, breach):
    """Do not leave a fresh breach to top up a distant, still serviceable gun."""
    left=rounds(tower)
    floor=wm.cfg["reflex"]["ammo_min"]
    if (not max(1,floor//2) <= left < floor
            or slot_key(wm.surface,tower["pos"]) in wm.local.get("empty_guns",{})):
        return False
    if (left<floor*.75 and breach and 0<=wm.tick-breach["tick"]<7200
            and math.dist(tower["pos"],breach["pos"])<=20):
        return False
    # Existing guns with a usable half load can wait for a material run.
    # Starting a trip to make one magazine can consume all new iron.
    return math.dist(tower["pos"],wm.pos)>9 or not any(
        wm.stock[k]>=floor-left for k in contents(tower,"ammo"))


def resupply(wm, urgent=False, *, minimum_only=False, protect_order=False):
    cfg=wm.cfg["reflex"]
    local=wm.local
    flags=local.setdefault("empty_guns",{})
    targets=[]
    focus=local.get("refill_goal",{})
    if wm.tick-focus.get("since",0)>10800:
        focus={}
    breach=(local.get("defense_report") or {}).get("attack")
    for e in wm.registry.local(wm.surface,TOWER):
        if e["project"].startswith("counterattack-"):
            continue
        key=slot_key(wm.surface,e["pos"])
        if e["last"]>=flags.get(key,0):
            flags.pop(key,None)
        n=rounds(e)
        if protect_order and focus.get("key")!=key and key not in flags:
            # A confirmed quarter-load elsewhere can wait for the end of
            # construction. Never defer an empty or attacked gun this way.
            nearby_hit=breach and 0<=wm.tick-breach["tick"]<7200 and math.dist(e["pos"],breach["pos"])<=20
            if (can_wait_for_patrol(wm,e,breach)
                    or (not nearby_hit and n>=max(1,cfg["ammo_min"]//4)
                        and math.dist(e["pos"],wm.pos)>25 and wm.tick-e["last"]<cfg["patrol_ticks"])):
                continue
        if minimum_only and n and key not in flags:
            # A non-empty gun can wait for patrol. In particular a saved
            # refilling flag must not turn a safe gun into an emergency.
            continue
        age=wm.tick-e["last"]
        if n<cfg["ammo_min"] or key in flags:
            e["refilling"]=True
        if n>=cfg["defense_ammo"] and key not in flags:
            e.pop("refilling",None)
        if not e.get("refilling") and (urgent or age<cfg["patrol_ticks"]):
            continue
        pinned=focus.get("key")==key and e.get("refilling")
        if urgent and n>=cfg["ammo_min"] and key not in flags and not pinned:
            continue
        attacked=bool(breach and math.dist(e["pos"],breach["pos"])<=20)
        priority=(0 if key in flags or n==0 else 1 if pinned else 2 if n<cfg["ammo_min"] else 3,
                  not attacked,math.dist(e["pos"],wm.pos))
        targets.append((priority,e,key))
    for _,e,key in sorted(targets,key=lambda pair:pair[0]):
        # Reserve construction material while bringing an empty gun online.
        # A full reload from ready stock costs no construction materials.
        target = cfg["ammo_min"] if minimum_only else available_target(wm,e) if protect_order else cfg["defense_ammo"]
        if target<cfg["defense_ammo"] and rounds(e)>=cfg["ammo_min"] and key not in flags:
            continue
        if step:=reload_tower(wm,e,target=target):
            if e.get("refilling") and focus.get("key")!=key:
                local["refill_goal"]=dict(key=key,since=wm.tick)
            return step
        if any(wm.queued[k] for k in MAGAZINES) and focus.get("key")==key:
            from faiThink.config import prototypes
            from faiThink.plan.economy import yield_per
            from faiThink.skills.military import reserve
            compatible=tuple(contents(e,"ammo")) or MAGAZINES
            incoming=max((reserve(wm,k)+wm.queued[k]*yield_per(prototypes()["recipes"][k],k)
                          for k in compatible if wm.queued[k]),default=0)
            if (incoming>=cfg["personal_ammo"]+target-rounds(e) and
                    math.dist(wm.pos,e["pos"])>8 and not wm.view.get("enemies")):
                return walk(wm,e["pos"],"制作弹匣途中前往待补炮塔",tol=5,project=e["project"])
            break


def flank(wm, report):
    """An attack on a single belt is enough to identify an exposed sector."""
    breach,source=report["attack"],report["source"]
    if not breach and not source:
        return
    home=wm.local["base"]
    if breach:
        q=breach["pos"]
    else:
        q=min((e["pos"] for e in wm.registry.local(wm.surface)
               if e["name"]!=TOWER and not e["project"].startswith("wall-")),
              key=lambda pt:math.dist(pt,source["pos"]),default=home)
    toward=source["pos"] if source else [2*x-y for x,y in zip(q,home)]
    dx,dy=[a-b for a,b in zip(toward,q)]
    u,v=((1 if dx>=0 else -1),0) if abs(dx)>=abs(dy) else (0,(1 if dy>=0 else -1))
    count=2 if breach and (breach["lost"] or breach["hits"]>=3) else 1
    if report["risk"]>=6 or (breach and breach["waves"]>1):
        count=3
    return list(q),u,v,count


def cover(wm, pid, q, u, v, count, *, radius=15):
    p=wm.registry.projects.get(pid)
    guards=[e for e in wm.registry.local(wm.surface,TOWER)
            if math.dist(q,e["pos"])<=radius and not e["project"].startswith("counterattack-")]
    if p and p["status"]!="running":
        if pid.startswith("guard-sector-"):
            p["crossfire"]=min(2,count)-len(guards)
        step=service(wm,p)
        if step or p["status"]!="running" or not wm.stock[TOWER] or not pid.startswith("guard-sector-"):
            return step
        # The first gun was just loaded. If a second paid gun is
        # on hand, propose its own position before a long return trip.
    if len(guards)>=count or (p and len(p["parts"])>=count):
        # A finished post cannot grow past its requested number of guns.
        # An off-screen walk here just reverses the current supply trip.
        return
    if pid.startswith("guard-sector-") and 0<wm.local.get("post_retry",{}).get(pid,0)-wm.tick<=14400:
        return
    if not wm.visible(q):
        return walk(wm,q,"检查防线缺口",tol=5,project=pid)
    site=Site(wm)
    # A death at home should make a safe approach a priority, not permanently ban the site.
    site.risks=[r["pos"] for r in wm.local.get("nests",{}).values()]
    offsets = (0,-4,4,-8,8)
    if (pid=="guard-power" or (pid.startswith("guard-sector-") and count>=3)) and guards:
        offsets=sorted(offsets,key=lambda i:-min(math.dist(e["pos"],[q[0]+u*5+v*i,q[1]+v*5+u*i])
                                                for e in guards))
    spots=[([q[0]+u*5+v*i,q[1]+v*5+u*i],4) for i in offsets]
    # A dense mine can occupy the whole forward strip. Keep the same
    # defended point but also test the flanks and rear before giving up.
    if pid.startswith("guard-sector-"):
        spots.append((q,min(9,radius//2)))
    for near,reach in spots:
        parts=site.locate([part(TOWER,0,0)],near,radius=reach,land_only=False)
        if not parts or math.dist(q,position(parts[0]))>radius:
            continue
        if p:
            if len(p["parts"])>=count:
                return
            p["parts"].extend(parts)
            p["status"]="building"
        else:
            p=wm.registry.register(pid,wm.surface,wm.tick,"defense",parts,protects=pid,anchor=q)
        if pid.startswith("guard-sector-"):
            p["crossfire"]=min(2,count)-len(guards)
        return service(wm,p)
    if pid.startswith("guard-sector-") and wm.complete:
        # A crowded site should not recall the builder immediately
        # after a trip for another post leaves the site out of view.
        retry=wm.local.setdefault("post_retry",{})
        wm.local["post_retry"]={k:v for k,v in retry.items() if v>wm.tick}
        covered=any(rounds(e)>=8 for e in guards)
        wm.local["post_retry"][pid]=wm.tick+(14400 if covered else 3600)


def barricade(wm,pid,points,*,committed=False):
    """Leave passage breaks. Never replace a bus, rail, pipe or a planned building."""
    # An optional wall must not repeatedly pull the builder away from a
    # stalled workshop. Turrets, ammunition and repairs remain independent.
    if (not committed and wm.mem.get("industrial",{}).get("alert") and
            wm.tick-wm.mem.get("under_attack",-10000)>900):
        return
    p=wm.registry.projects.get(pid)
    if not p:
        if wm.local.get("no_wall_site",{}).get(pid,0)>wm.tick:
            return
        if not wm.visible(points[len(points)//2]):
            from faiThink.plan.progress import pending_construction
            bus = wm.mem.get("factory_bus")
            if (not committed and bus and wm.tick-wm.mem.get("under_attack",-10000)>900
                    and pending_construction(wm,bus)):
                return
            return walk(wm,points[len(points)//2],"巡查围墙施工面",tol=6,project=pid)
        site=Site(wm)
        site.risks=[r["pos"] for r in wm.local.get("nests",{}).values()]
        rows=[part("stone-wall",math.floor(x)+.5,math.floor(y)+.5) for x,y in points]
        rows=[r for r in rows if site.fits([r])]
        if not rows:
            wm.local.setdefault("no_wall_site",{})[pid]=wm.tick+18000
            return
        p=wm.registry.register(pid,wm.surface,wm.tick,"wall",rows)
    if p["status"]=="running":
        return
    missing=[d for d in p["parts"] if slot_key(wm.surface,position(d)) not in wm.registry.owned]
    if not missing:
        p.update(status="running",started=wm.tick)
        return
    # Check the placement itself before ordering bricks or leaving a
    # different chunk. A walk has its own key and cannot clear this failure.
    def eligible(d):
        failed=wm.mem.get("failures",{}).get(place(d,pid,"").key)
        if not failed:
            return True
        delay=7200 if failed["count"]==1 else 54000
        return not 0<=wm.tick-failed["tick"]<delay
    missing=[d for d in missing if eligible(d)]
    if not missing:
        return
    if not wm.stock["stone-wall"]:
        if wm.queued["stone-wall"] and committed:
            pos=min(map(position,missing),key=lambda q:math.dist(wm.pos,q))
            if math.dist(wm.pos,pos)>9:
                return walk(wm,pos,"携带在制石墙前往防线",tol=5,project=pid)
            return
        n=min(len(missing),max(1,min(12,wm.stock["stone-brick"]//5 or 6)))
        return prepare(wm,"stone-wall",n,pid,"制作防线石墙")
    for d in sorted(missing,key=lambda r:math.dist(position(r),wm.pos)):
        pos=position(d)
        if not wm.visible(pos):
            return walk(wm,pos,"返回外围围墙",tol=5,project=pid)
        row=wm.at(pos,ghosts=True)
        if (own_rebuild(wm,pid,row,"stone-wall") if row else wm.tile(pos)=="."):
            from faiThink.skills.placement import series
            if step:=series(wm,p,missing,d):
                return step
            return place(d,pid,"在炮塔外侧修筑围墙")


def layers(wm,tag,points,u,v):
    for i in range(wm.cfg["reflex"]["wall_layers"]):
        pid="wall-"+tag+(f"-layer-{i+1}" if i else "")
        if wm.registry.projects.get(pid,{}).get("status")=="running":
            continue
        if step:=barricade(wm,pid,[[x+u*i,y+v*i] for x,y in points]):
            return step
        if (i==wm.cfg["reflex"]["wall_layers"]-1
                and wm.registry.projects.get(pid,{}).get("status")=="running"):
            wm.local["wall_finished"]=wm.tick
            from faiThink.reflex.reflex import fire_shelter
            if step:=fire_shelter(wm,imminent=False):
                return step


def reinforce(wm, report):
    direction=flank(wm,report)
    if not direction:
        return
    pos,u,v,count=direction
    tag=f"{round(pos[0]/12)}-{round(pos[1]/12)}-{u}-{v}"
    if step:=cover(wm,"guard-"+tag,pos,u,v,count):
        return step
    if "stone-wall" in wm.done and protected(wm,pos):
        guns=[e for e in wm.registry.local(wm.surface,TOWER) if math.dist(e["pos"],pos)<=15]
        x,y=max((e["pos"] for e in guns),key=lambda a:u*a[0]+v*a[1],default=pos)
        points=[[x+u*4+v*i,y+v*4+u*i] for i in range(-6,7)]
        return layers(wm,tag,points,u,v)


def sectors_for(wm,report):
    """Construct one outer sector at a time. Keep a two-tile opening between sectors."""
    if not wm.mem.get("factory_bus") or "stone-wall" not in wm.done:
        return
    home=wm.local["base"]
    bounds=wm.local.get("wall_bounds")
    if not bounds:
        cells=[e["pos"] for e in wm.registry.local(wm.surface) if e["project"].startswith("bus-")
               and math.dist(e["pos"],home)<135]
        if len(cells)<30:
            return
        left,top=[math.floor(min(a))-10 for a in zip(*cells)]
        right,bottom=[math.ceil(max(a))+10 for a in zip(*cells)]
        bounds=wm.local["wall_bounds"]=[left,top,right,bottom]
    x,y,r,b=bounds
    sectors=[]
    for u,v,start,end,col in ((-1,0,y,b,x),(1,0,y,b,r),(0,-1,x,r,y),(0,1,x,r,b)):
        n=math.ceil((end-start)/24)
        for k in range(n):
            lo=start+round((end-start)*k/n)
            hi=start+round((end-start)*(k+1)/n)
            points=[[col,a] if u else [a,col] for a in range(lo+1,hi-1)]
            if not points:
                continue
            pos=points[len(points)//2]
            tag=f"ring-{u}-{v}-{k}"
            sectors.append((pos,tag,points,u,v))
    focus=(report.get("attack") or report.get("source") or {}).get("pos",wm.pos)
    return sorted(sectors,key=lambda r:math.dist(r[0],focus))


def primary_fronts(wm):
    """Use the approach to a damaged plant before proposing an entire outer ring."""
    bus=wm.mem.get("factory_bus",{})
    plant=bus.get("station_guard",{})
    history=[*wm.local.get("breaches",()),*bus.get("siege_sites",())]
    hits=sorted((r for r in history if r.get("lost",0)>=12
                  or (r.get("lost",0)>=3 and r.get("waves",0)>=2)),
                key=lambda r:(-r["lost"],-r["waves"],-r["tick"]))
    guns=[e["pos"] for e in wm.registry.local(wm.surface,TOWER) if rounds(e)>0]
    fronts=[]
    # The eastern approach to a repeatedly destroyed station may have
    # fallen out of the short-lived attack log by the time black science
    # reaches the labs. Use the defended station itself as the reference.
    if (bus.get("siege_sites") and plant and plant.get("count",0)>=5 and
            any(math.dist(plant["pos"],g)<=15 for g in guns)):
        x,y=plant["pos"]
        u,v=plant["u"],plant["v"]
        fronts.append(([x+15*u,y+15*v],"front-power",[],u,v))
    exposed=[]
    for r in hits:
        q=r["pos"]
        if not any(math.dist(q,g)<=18 for g in guns):
            continue
        if plant and math.dist(q,plant["pos"])<=20:
            if any(f[1]=="front-power" for f in fronts):
                continue
            u,v=plant["u"],plant["v"]
            tag="power"
        else:
            dx,dy=[x-y for x,y in zip(q,wm.local["base"])]
            u,v=((1 if dx>0 else -1),0) if abs(dx)>abs(dy) else (0,(1 if dy>0 else -1))
            tag=f"{round(q[0]/16)}-{round(q[1]/16)}-{u}-{v}"
        severe=(r.get("waves",0)>=3 and r["lost"]>=60 and 0<=wm.tick-r["tick"]<36000
                and sum(math.dist(q,g)<=20 for g in guns)<=2)
        offset=12 if severe else 11
        anchor=[q[0]+u*offset,q[1]+v*offset]
        if not any(math.dist(anchor,a[0])<22 for a in fronts+exposed):
            (exposed if severe else fronts).append((anchor,"front-"+tag,[],u,v))
    from faiThink.plan.siege import overrun
    if outer:=overrun(wm):
        return [outer]+[s for s in exposed+fronts if math.dist(s[0],outer[0])>=22]
    return exposed+fronts


def frontline(wm):
    from faiThink.planners.flame import fortify
    from faiThink.plan.siege import depot,restore_oil_defence
    from faiThink.skills.district import construct
    # Account for a paid pair before a low engine stock diverts the
    # builder into a long science-line rebuild at the same breach.
    from faiThink.core.registry import slot_key, position
    from faiThink.planners.flame import service as service_battery
    for p in wm.registry.projects.values():
        if (p["kind"]=="flame" and p.get("front") and not p.get("oil_span")
                and p["surface"]==wm.surface and p.get("owner")=="self"
                and p["status"] in ("building","installed","degraded") and wm.tick>=p.get("check_after",0)
                and all(slot_key(wm.surface,position(r)) in wm.registry.owned for r in p["parts"])):
            if step:=service_battery(wm,p):
                return step
    fronts=primary_fronts(wm)
    if (fronts and not wm.stock["flamethrower-turret"]
            and (pickup:=depot(wm)) and (
                wm.stock["engine-unit"]<5 and pickup["id"]=="defense-engines"
                or wm.stock["steel-plate"]<30 and pickup["id"]=="bus-metals")):
        if step:=construct(wm,pickup):
            return step
    if fronts:
        if step:=restore_oil_defence(wm):
            return step
    return fortify(wm,fronts,critical=True)


def firewall(wm,report):
    from faiThink.planners.flame import fortify
    sectors=sectors_for(wm,report) or []
    if not sectors and (side:=flank(wm,report)):
        pos,u,v,_=side
        q=[pos[0]+u*11,pos[1]+v*11]
        sectors=[(q,f"breach-{round(q[0]/16)}-{round(q[1]/16)}-{u}-{v}",[],u,v)]
    return fortify(wm,sectors)


def perimeter(wm,report):
    for pos,tag,points,u,v in sectors_for(wm,report) or []:
        if step:=cover(wm,tag,pos,-u,-v,1):
            return step
        if protected(wm,pos):
            if step:=layers(wm,tag,points,u,v):
                return step
