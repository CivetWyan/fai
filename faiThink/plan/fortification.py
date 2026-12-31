"""Material flow and construction orders for closed defences on Nauvis."""
from collections import Counter
from math import dist
from faibuild import perimeter as fb
from faiThink.core.registry import contents,position,slot_key
from faiThink.planners import perimeter
from faiThink.skills.base import footprint,walk,place,direction
from faiThink.skills.district import construct
from faiThink.skills.logistics_self import fetch
from faiThink.skills.stock_taps import taps


def resident(wm):
    return (wm.mem.get("goal")=="auto" and wm.surface=="nauvis" and wm.alive
            and not wm.players and not wm.mem.get("shared") and not wm.me.get("remote_view")
            and not wm.me.get("driving") and not wm.mem.get("cargo") and not wm.mem.get("expedition")
            and not wm.local.get("sortie") and not wm.local.get("staging_raid")
            and not wm.me.get("cursor") and not wm.frames.get("inv",{}).get("cursor_bp"))


def observe(wm,bus):
    """Store a small geometric specification. Rows are reproducible, so
    only active construction sections need entries in the world registry."""
    if not resident(wm):
        return
    old=bus.get("enclosures",{})
    # Reconcile existing saves once, before any work based on a shifted preview.
    if old and not bus.get("confirmed_outlines"):
        bus.pop("fence_check",None)
        bus.pop("fence_audit",None)
    if old and "rail_previews" in bus and not any(v.get("blocked") for v in old.values()):
        if 0<=wm.tick-bus.get("fence_check",-18000)<18000:
            return old
    if 0<=wm.tick-bus.get("fence_check",-18000)<3600:
        return old
    bus["fence_check"]=wm.tick
    from faiThink.planners.rail_conversion import reserve
    plan=reserve(wm,bus,perimeter.draft_all(wm))
    for key,new in plan.items():
        previous=old.get(key)
        if previous and not previous.get("blocked") and previous["bounds"]==list(new["bounds"]) and previous.get("rails")==new.get("rails"):
            new["exclude"]=previous.get("exclude",{})
            for attr in ("tap","oil_scan","fire_retry","failed_taps","proven","sealed","gaps",
                         "required","covered","complete","obstacles","destination","passages"):
                if attr in previous:
                    new[attr]=previous[attr]
            new["failed_taps"]={k:v for k,v in new.get("failed_taps",{}).items() if v>wm.tick}
    bus["enclosures"]=plan
    bus["confirmed_outlines"]=True
    return plan


def cells(wm,project,item):
    p=wm.registry.projects.get(project,{})
    if p.get("surface")!=wm.surface or p.get("owner")!="self" or not p.get("installed"):
        return set()
    return {q for r in p["parts"] if r.get("recipe")==item for q in footprint(r)}


def bin_id(item):
    return "fence-stock-"+item


def commissioned(wm,item):
    p=wm.registry.projects.get(bin_id(item),{})
    return p.get("owner")=="self" and p.get("status") in ("running","installed")


def pickup(wm,item,source):
    pid=bin_id(item)
    p=wm.registry.projects.get(pid)
    if not p:
        points=cells(wm,source,item)
        if not points:
            return
        if not all(wm.visible(q) for q in points):
            return walk(wm,min(points,key=lambda q:dist(q,wm.pos)),"核对防线材料成品出口",tol=4,project=pid)
        limit=4
        rows,bins=taps(wm,{item:points},limits={item:limit},long_arm=True)
        if wm.stock["wood"]<3 and not any(dist(wm.pos,t)<32 for t in wm.view.get("trees",())):
            from faiThink.plan.economy import hand_bill
            upgraded={"wooden-chest":"iron-chest","small-electric-pole":"medium-electric-pole"}
            need=Counter(upgraded.get(r["item"],r["item"]) for r in rows)
            bill=hand_bill(need,wm.stock,wm.done)
            if not bill.locked and not bill.missing:
                for row in rows:
                    row["item"]=upgraded.get(row["item"],row["item"])
        p=wm.registry.register(pid,wm.surface,wm.tick,"pickup",rows,bins=bins,
                               transport="belt",label="防线材料限量取用",anchor=position(rows[0]),producer=source)
    if not commissioned(wm,item):
        # Retain the same chest and unit across a controller upgrade.
        # This stock point uses the ordinary four-slot construction cap.
        slot=p["bins"][item]
        if slot.get("limit",0)>4:
            p["parts"][slot["index"]]["limit"]=slot["limit"]=4
        return construct(wm,p)


def recipe(wm,bus):
    """Use an existing wall machine first. An unavailable pickup site
    may instead be supplied by a dedicated belt-fed faiBuild workshop."""
    for item in (fb.WALL,fb.TOWER):
        if item==fb.TOWER and "flamethrower" not in wm.done:
            continue
        if commissioned(wm,item) or wm.tick<bus.get("shop_retry",{}).get(item,0):
            continue
        if (item==fb.WALL and not bus.get("no_wall_tap") and
                cells(wm,"bus-military-science-pack",item)):
            return item,"bus-military-science-pack"
        return item,"bus-"+item


async def shop(wm,bus,store):
    from faiThink.plan import extensions
    if not resident(wm) or not wm.complete or wm.mode!="normal" or not (choice:=recipe(wm,bus)):
        return
    item,source=choice
    if source!="bus-military-science-pack":
        stage=bus.get("stages",{}).get(item)
        if not stage:
            if not store or wm.queued:
                return
            before=bus.get("survey",{}).get(item,0)
            step=await extensions.survey(wm,store,item)
            after=bus.get("survey",{}).get(item,0)
            if after>before:
                bus.setdefault("shop_retry",{})[item]=wm.tick+(4200 if after%3==0 else 360)
            return step
        for key in stage:
            site=wm.registry.projects.get(key,{})
            if site.get("owner")!="self" or site.get("surface")!=wm.surface:
                return
            if not site.get("installed") or site["status"]=="degraded":
                bus["current"]=key
                return construct(wm,site)
    try:
        return pickup(wm,item,source)
    except ValueError:
        if source!="bus-military-science-pack" or bin_id(item) in wm.registry.projects:
            raise
        bus["no_wall_tap"]=True


def supply(wm,item):
    return sum(contents(e)[item] for e in wm.registry.sources(wm.surface,item,wm.pos))


def inventory(wm):
    return wm.stock[fb.WALL]+supply(wm,fb.WALL)+(wm.stock["stone-brick"]+supply(wm,"stone-brick"))//5


def stocked(wm,zone):
    """Carry a useful load on a long round trip. A local hole, a small
    final gap or an immediate attack still warrants taking the last wall."""
    if not zone or zone.get("blocked") or zone.get("complete"):
        return False
    total=inventory(wm)+wm.queued[fb.WALL]
    x,y=wm.pos
    l,t,r,b=zone["bounds"]
    distance=min(dist((x,y),q) for q in ((l,max(t,min(b,y))),(r,max(t,min(b,y))),
                                           (max(l,min(r,x)),t),(max(l,min(r,x)),b)))
    if distance<=50:
        return bool(wm.stock[fb.WALL] or wm.queued[fb.WALL] or wm.stock[fb.GATE] or total>=50)
    if zone.get("sealed"):
        left=zone.get("required",{}).get("teeth",1)-zone.get("proven",{}).get("teeth",0)
    else:
        left=sum(zone.get("gaps",{}).values()) or 1
    if left<=0:
        return False
    urgent=any(a.get("pos") and fb.contains(zone["bounds"],a["pos"])
               and 0<=wm.tick-a["tick"]<3600 for a in wm.local.get("attacks",()))
    first=not zone.get("proven",{}).get("wall") and wm.stock[fb.WALL]>=50
    return first or total>=min(left,24 if urgent else 75 if distance<200 else 150)


def installed(wm,row):
    e=wm.registry.owned.get(slot_key(wm.surface,position(row)))
    if not e or e["name"]!=row["item"] or e.get("deconstruct"):
        return False
    if row["item"] in (fb.GATE,fb.TOWER,fb.TUNNEL):
        return direction(e.get("dir"))==direction(row["direction"])
    return True


def survey(wm,bus,*,force=False):
    """Account for continuous wall tiles separately from teeth or turrets."""
    zones=bus.get("enclosures",{})
    if not force and 0<=wm.tick-bus.get("fence_audit",-900)<900:
        return
    bus["fence_audit"]=wm.tick
    planned=built=0
    for key,zone in zones.items():
        if zone.get("blocked"):
            zone["sealed"]=False
            continue
        from faiThink.planners.ring_oil import in_service
        outline=perimeter.layout(zone,2)
        from faiThink.plan.underwall import scan
        zone["crossings"]=scan(wm,key,outline)
        zone["posts"]=[position(r) for r in outline["parts"] if r["layer"]=="wall"
                       and wm.registry.owned.get(slot_key(wm.surface,position(r)),{}).get("name")=="small-electric-pole"]
        counts=Counter()
        total=Counter()
        gaps=Counter()
        for r in outline["parts"]:
            total[r["layer"]]+=1
            if installed(wm,r):
                counts[r["layer"]]+=1
                if r["item"]==fb.TOWER and in_service(wm,r):
                    counts["fuel"]+=1
            elif r["layer"]=="wall":
                gaps[r["face"]]+=1
        n,m=counts["wall"],total["wall"]
        sealed=n==m and m>0
        covered=sealed and counts["fuel"]==total["gun"] and counts["oil"]==total["oil"]
        zone.update(proven=dict(counts),required=dict(total),gaps=dict(gaps),sealed=sealed,
                    covered=covered,complete=covered and counts["teeth"]==total["teeth"])
        planned+=m
        built+=n
    bus["wall_ratio"]=min(99,int(built*100/planned)) if planned and (
          built<planned or any(z.get("blocked") for z in zones.values())) else (100 if planned else 0)


def can_work(wm,q):
    return (all(dist(n["pos"],q)>58 for n in wm.local.get("nests",{}).values())
            and all(dist(d["pos"],q)>30 or wm.tick-d["tick"]>=1800 for d in wm.local.get("dangers",()))
            and all(e[1]!="unit" or dist(e[2:4],q)>36 for e in wm.view.get("enemies",())))


def section(wm,key,zone):
    """Continue adjacent tiles first. Obstacles remain explicit holes in
    the shared four-sided plan, including when a rail gate is not unlocked."""
    from faiThink.skills.placement import clear_mark
    from faiThink.skills.gather import clear
    blocked=zone.setdefault("obstacles",{})
    parts=perimeter.layout(zone,4)["parts"]
    layer="teeth" if zone.get("sealed") else "wall"
    if layer=="teeth" and zone.get("proven",{}).get("teeth",0)>=zone.get("required",{}).get("teeth",1):
        return
    belt=[r for r in parts if r["layer"]==layer]
    built={i for i,r in enumerate(belt) if installed(wm,r)}
    prior=zone.get("destination") or {}
    target=(prior.get("mark") if prior.get("layer")==layer
            and 0<=wm.tick-prior.get("at",0)<4500 else None)
    candidates=[]
    hot=[a["pos"] for a in wm.local.get("attacks",()) if a.get("pos") and 0<=wm.tick-a["tick"]<10800]
    for i,r in enumerate(belt):
        if i in built or r["item"]==fb.GATE and "gate" not in wm.done:
            continue
        if not wm.stock[r["item"]]:
            continue
        q=position(r)
        if wm.tick<blocked.get(str(i),0):
            continue
        edge=any((i+dj)%len(belt) in built for dj in (-1,1))
        distance=dist(wm.pos,q)
        if hot and not built:
            distance+=.75*min(dist(a,q) for a in hot)
        # Prefer an adjoining section, but an expired lockout across
        # the whole base must not keep reversing an in-progress walk.
        candidates.append((i!=target,distance-(65 if edge else 0),i))
    for _,_,i in sorted(candidates):
        row=belt[i]
        q=position(row)
        if not can_work(wm,q):
            continue
        if wm.visible(q) and (wm.tile(q)!="." or not clear_mark(wm,None,row)):
            from faiThink.skills.paving import water
            earth=water(wm,q) and "landfill" in wm.done
            if not earth and not clear(wm,footprint(row),"fence-materials"):
                blocked[str(i)]=wm.tick+3600
                continue
        face=row["face"]
        pid="wall-fence-"+key+"-"+layer+"-"+face
        p=wm.registry.projects.get(pid)
        rows=[r for r in belt if r["face"]==face]
        if not p:
            p=wm.registry.register(pid,wm.surface,wm.tick,"wall",[dict(r) for r in rows],
                                   perimeter=key,layer=layer,facing=face,outline=list(zone["bounds"]))
        if (p.get("outline")!=list(zone["bounds"]) or
                not any(r["item"]==row["item"] and position(r)==q for r in p["parts"])):
            zone["blocked"]="外扩工程需要迁移原防线"
            return
        if i!=target or prior.get("distance",1e6)-dist(wm.pos,q)>8:
            zone["destination"]=dict(layer=layer,mark=i,distance=dist(wm.pos,q),at=wm.tick)
        return p,rows,row,i


def stances(wm,p,rows,row):
    """Stand part way along a clear run to use the full stack after a walk."""
    from faiThink.skills.placement import click_reach,stack,clear_mark
    offsets=(0,2,-2,4,-4,6,-6)
    cap=stack(wm,row["item"])
    if row["item"]!=fb.WALL or cap<3 or row.get("layer")!="wall" or wm.tick<p.get("single_until",0):
        return offsets[:5]
    x,y=position(row)
    u,v=fb.NORMAL[row["face"]]
    reach=click_reach(wm)-.8
    fresh=[]
    for other in rows:
        q=position(other)
        if (other["item"]==fb.WALL and dist(q,[x,y])<=15 and not installed(wm,other)
                and wm.visible(q) and wm.tile(q)=="." and clear_mark(wm,p,other) and can_work(wm,q)):
            fresh.append(q)
    def score(offset):
        pos=[x-u*2.5+offset*v,y-v*2.5-offset*u]
        if dist(pos,[x,y])>reach:
            return (1,0)
        n=sum(dist(pos,q)<=reach for q in fresh)
        return (-min(n,cap),dist(wm.pos,pos))
    return sorted(offsets,key=score)


def place_section(wm,key,zone):
    from faiThink.skills.placement import available,series
    choice=section(wm,key,zone)
    if not choice:
        return
    p,rows,row,index=choice
    pid=p["id"]
    x,y=position(row)
    u,v=fb.NORMAL[row["face"]]
    inner=(wm.pos[0]-x)*u+(wm.pos[1]-y)*v
    if wm.visible([x,y]) and wm.tile([x,y])!=".":
        from faiThink.skills.gather import clear
        from faiThink.skills.paving import fill_water,water
        if water(wm,[x,y]):
            if step:=fill_water(wm,p,row):
                return step
            zone["obstacles"][str(index)]=wm.tick+1800
            return
        if step:=clear(wm,footprint(row),pid):
            return step
    if inner<-.65 and available(wm,row,p):
        ordered=sorted((r for r in rows if r["item"]==row["item"] and dist(position(r),wm.pos)<=10
                        and not installed(wm,r) and can_work(wm,position(r))),key=lambda r:dist(position(r),[x,y]))
        step=series(wm,p,ordered,row) or place(row,pid,"沿完整防区轮廓安装外墙与通行闸门")
        if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-1800)>900:
            return step
        zone["obstacles"][str(index)]=wm.tick+1800
        return
    for offset in stances(wm,p,rows,row):
        depth=2.5+row.get("depth",0)
        q=[x-u*depth+offset*v,y-v*depth-offset*u]
        if not can_work(wm,q) or dist(q,wm.pos)<1.1:
            continue
        if wm.visible(q) and (wm.tile(q)!="." or wm.at(q,ghosts=True)):
            continue
        return walk(wm,q,"沿防区内侧通道接续闭合外墙",tol=.8,project=pid)
    zone["obstacles"][str(index)]=wm.tick+900


def build(wm,bus,key):
    from faiThink.plan.firewall import supply as bricks
    from faiThink.plan.economy import hand_bill
    from faiThink.skills.base import craft
    from faiThink.plan.director import observed_shift
    if (not resident(wm) or not wm.complete or not observed_shift(wm) or not wm.fresh("world","view","inv","self")
            or not (zone:=bus.get("enclosures",{}).get(key)) or zone.get("blocked")):
        return
    from faiThink.plan.underwall import propose
    if step:=propose(wm,bus,key):
        return step
    if zone.get("posts"):
        from faiThink.plan import wall_relay
        if step:=wall_relay.propose(wm,bus,key):
            return step
    pid="fence-materials"
    gate_count=zone["counts"].get(fb.GATE,0)
    if not wm.queued and not zone.get("sealed") and "gate" in wm.done and gate_count and not wm.stock[fb.GATE]:
        amount=min(gate_count,2)
        bill=hand_bill({fb.GATE:amount},wm.stock,wm.done)
        if not bill.missing and not bill.locked:
            return craft(wm,fb.GATE,amount,pid,"为检修通道与双线铁路预制闸门")
    # Fill the stack while still in town, including brick stock when
    # the stone-wall assembler cannot supply a trip by itself.
    close=dist(wm.pos,wm.local["base"])<=112
    restock=wm.stock[fb.WALL]<75 and close or wm.stock[fb.WALL]<10 and not zone.get("proven")
    if (restock or not wm.stock[fb.WALL]) and not wm.queued[fb.WALL]:
        if supply(wm,fb.WALL)>=10:
            if step:=fetch(wm,fb.WALL,pid,count=min(300,supply(wm,fb.WALL)),minimum=10):
                return step
        if not wm.queued and (step:=bricks(wm,pid,100)):
            return step
    if wm.stock[fb.WALL] or wm.stock[fb.GATE]:
        return place_section(wm,key,zone)


def fields(wm,bus):
    zones=bus.get("enclosures",{})
    prior=bus.get("field_order")
    choices=[]
    for key,zone in zones.items():
        if key=="main" or zone.get("blocked") or zone.get("complete"):
            continue
        x,y,u,v=zone["bounds"]
        q=[(x+u)/2,(y+v)/2]
        damage=sum(len(wm.registry.projects.get(k,{}).get("missing_units",{})) for k in zone.get("sources",()))
        hit=sum(1 for a in wm.local.get("attacks",()) if a.get("pos") and 0<=wm.tick-a["tick"]<10800
                and fb.contains(zone["bounds"],a["pos"]))
        score=dist(wm.pos,q)-min(25,damage)*12-min(5,hit)*40
        choices.append((bool(zone.get("sealed")),key!=prior,score,key))
    return [v[-1] for v in sorted(choices)]


def field(wm,bus):
    choices=fields(wm,bus)
    scope=getattr(wm,"field_targets",())
    if scope:
        # Re-check eligibility after the vote, including if the survey
        # split a mining district, or its enclosure has just been sealed.
        return next((k for k in scope if k in choices),None)
    return next((key for key in choices if stocked(wm,bus["enclosures"][key])),
                choices[0] if choices else None)


def assign(wm,bus,jobs,store):
    from faiThink.plan.scheduler import Job
    if not resident(wm):
        return
    if (work:=bus.get("wall_crossing")) and work.get("changing"):
        from faiThink.plan.underwall import propose
        jobs.append(Job("wall-handover",731,lambda:propose(wm,bus,work["span"]["district"]),exclusive=True))
        return
    zones=observe(wm,bus)
    if not zones:
        return
    survey(wm,bus)
    from faiThink.plan import ring_fire
    if key:=ring_fire.select(wm,bus):
        jobs.append(Job("ring-fire",721,lambda key=key:ring_fire.build(wm,bus,key)))
    if (bus.get("oil_connected") or cells(wm,"bus-military-science-pack",fb.WALL)) and recipe(wm,bus):
        jobs.append(Job("wall-workshop",720,lambda:shop(wm,bus,store)))
    if inventory(wm)<10 and not (wm.stock[fb.WALL] or wm.queued[fb.WALL] or wm.stock[fb.GATE]):
        return
    if stocked(wm,zones["main"]):
        jobs.append(Job("build-ring",724,lambda:build(wm,bus,"main")))
    if (key:=field(wm,bus)) and stocked(wm,zones[key]):
        def outpost():
            bus["field_order"]=key
            return build(wm,bus,key)
        jobs.append(Job("field-ring",723,outpost))
