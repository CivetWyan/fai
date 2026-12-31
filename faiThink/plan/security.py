"""Home defence runs independently of the current science or construction milestone."""
from math import dist

from faiThink.plan.progress import pending_construction
from faiThink.plan.research_planner import next_research
from faiThink.plan.scheduler import Job
from faiThink.planners import defense, sortie
from faiThink.planners.threats import assess
from faiThink.skills.arsenal import BLACK, restock
from faiThink.core.registry import contents, position, slot_key
from faiThink.skills.base import footprint
from faiThink.skills.district import construct
from faiThink.skills.stock_taps import taps
from faiThink.skills.military import (MAGAZINES, GUN, PACK, TOWER, ammunition, arm, field_reload, fish, loadout,
                                     issued_plate, prepare, recovered_armor, replacement, repair, reserve, rounds, slots)

RED = "automation-science-pack"
GREEN = "logistic-science-pack"


def technology(wm, conflict, *, defenses_only=False):
    if RED not in wm.done or not ("automation" in wm.done or conflict):
        return
    packs=[RED]
    if any(wm.registry.projects.get(k,{}).get("produced_tick") or
           wm.registry.projects.get(k,{}).get("status")=="running" for k in ("bus-"+GREEN,"green")):
        packs.append(GREEN)
    goals=["gun-turret","military","repair-pack","stone-wall"]
    if conflict or GREEN in packs:
        goals+=["physical-projectile-damage-1","weapon-shooting-speed-1","heavy-armor",
                "military-2","physical-projectile-damage-2","weapon-shooting-speed-2",BLACK]
    if BLACK in wm.done:
        goals+=["flammables","flamethrower"]
        if (wm.mem.get("power",{}).get("capacity_kw",0)>=25000 and
                any(r["lost"]>=3 and r["waves"]>=2 for r in wm.local.get("breaches",()))):
            goals+=["laser","laser-turret"]
        if not defenses_only:
            goals+=["rocketry","military-3","stronger-explosives-1",
                    "weapon-shooting-speed-3","physical-projectile-damage-3","military-4"]
            if "uranium-processing" in wm.done:
                goals.append("uranium-ammo")
            if "electromagnetic-science-pack" in wm.done:
                goals.append("tesla-weapons")
        for name in (BLACK,"chemical-science-pack","production-science-pack","utility-science-pack",
                     "space-science-pack","electromagnetic-science-pack"):
            if wm.registry.projects.get("bus-"+name,{}).get("produced_tick"):
                packs.append(name)
    step=next_research(wm,goals,packs)
    if step:
        step.reason="加强基地防御 · 研究 "+step.args["tech"]
    return step


def supplies(wm):
    cfg=wm.cfg["reflex"]
    if "repair-pack" in wm.done and wm.stock[PACK]<cfg["raid_repairs"]:
        if step:=prepare(wm,PACK,min(cfg["raid_repairs"],wm.stock[PACK]+3),"repair","补足出征修理包"):
            return step
    if "gun-turret" in wm.done and wm.stock[TOWER]<cfg["raid_turrets"]:
        if step:=prepare(wm,TOWER,wm.stock[TOWER]+1,"reserve","储备应急炮塔"):
            return step
    report=wm.local.get("defense_report",{})
    expedition=report.get("attack") or report.get("source")
    target=cfg["raid_ammo"] if expedition and GREEN in wm.done else cfg["defense_ammo"]
    return ammunition(wm,target,"reserve",upgrade=True)


def engine_pickup(wm, *, early=False):
    """Builder stock only. Tap finished engines without changing the blue pack inputs."""
    pid="defense-engines"
    p=wm.registry.projects.get(pid)
    if not p:
        line=wm.registry.projects.get("bus-chemical-science-pack",{})
        if not line.get("produced_tick") and not (early and
                line.get("status") in ("running","installed","commissioning","awaiting-research")):
            return
        cells=set().union(*(footprint(r) for r in line["parts"] if r.get("recipe")=="engine-unit"))
        if not cells:
            return
        if not any(wm.visible(c) for c in cells):
            if early:
                from faiThink.skills.base import walk
                return walk(wm,min(cells),"安装泵站发动机取料点",project=pid)
            return
        pipes=set().union(*(footprint(r) for r in line["parts"] if r.get("recipe")=="pipe"))
        try:
            targets={"engine-unit":cells}
            if early and pipes and all(wm.visible(t) for t in pipes):
                targets["pipe"]=pipes
            rows,bins=taps(wm,targets,limits={"engine-unit":1,"pipe":2},long_arm=True)
        except ValueError:
            # Only engines are mandatory. Pipes are also handcraftable.
            rows,bins=taps(wm,{"engine-unit":cells},limits={"engine-unit":1},long_arm=True)
        p=wm.registry.register(pid,wm.surface,wm.tick,"pickup",rows,bins=bins,
                               transport="belt",label="防御工事发动机取料",anchor=position(rows[0]))
    if p["status"] not in ("installed","running"):
        return construct(wm,p)


def restored(wm, report):
    if "gun-turret" not in wm.done:
        return
    if report["attack"] or report["source"]:
        if step:=defense.reinforce(wm,report):
            return step
    # Repair old defensive positions, but don't chase every obsolete starter mine.
    posts=[p for p in wm.registry.projects.values() if p["surface"]==wm.surface and
           p["kind"]=="defense" and p["status"]!="running"]
    for p in sorted(posts,key=lambda p:dist(wm.pos,defense.center(p))):
        target=wm.registry.projects.get(p["protects"],{})
        if target.get("kind")=="burner" and target.get("status")!="running":
            continue
        if step:=defense.service(wm,p):
            return step


def perimeter(wm,report):
    if not (wm.stock["stone-wall"] or wm.stock["stone-brick"]>=5 or
            wm.registry.sources(wm.surface,"stone-brick",wm.pos)):
        return
    return defense.perimeter(wm,report)


def repeated_losses(wm):
    """Keep the position of a repeatedly destroyed belt, even across attack sectors."""
    horizon=wm.cfg["reflex"]["incident_ticks"]
    losses=[a for a in wm.local.get("attacks",()) if a.get("lost") and
            a.get("name") in ("electric-mining-drill","transport-belt","underground-belt","small-electric-pole")
            and 0<=wm.tick-a["tick"]<horizon]
    seen=[]
    for row in reversed(losses):
        pos=row["pos"]
        if any(dist(pos,patch)<=10 for patch in seen):
            continue
        hits=[a["tick"] for a in losses if dist(pos,a["pos"])<=6]
        if not hits or max(hits)-min(hits)<=1200:
            continue
        seen.append(pos)
        yield dict(pos=pos,lost=len(hits),tick=max(hits),hits=len(hits),
                   waves=1+sum(b-a>1200 for a,b in zip(hits,hits[1:])),repeated=True)


def open_front(wm):
    """Protect the first exposed gap on a new industrial wing while the alert is fresh."""
    if "blue" not in wm.mem.get("factory_bus",{}).get("stages",{}):
        return
    recent=[a for a in wm.local.get("attacks",()) if a.get("lost") and
            a.get("name") in ("transport-belt","underground-belt","small-electric-pole",
                              "assembling-machine-2","chemical-plant","oil-refinery","lab")
            and 0<=wm.tick-a["tick"]<10800]
    for hit in reversed(recent):
        pos=hit["pos"]
        if dist(pos,wm.local["base"])>155 or any(dist(pos,e["pos"])<17 and
                not e["project"].startswith(sortie.FIELD) for e in wm.registry.local(wm.surface,TOWER)):
            continue
        close={tuple(h["pos"]) for h in recent if dist(pos,h["pos"])<=8}
        if len(close)>=2 or hit["name"] in ("assembling-machine-2","chemical-plant","oil-refinery","lab"):
            yield dict(pos=pos,lost=len(close),tick=hit["tick"],waves=1,repeated=True,hits=len(close))
            return


def plant_losses(wm):
    """A battery of engines destroyed in one raid deserves crossfire after repairs."""
    horizon=wm.cfg["reflex"]["incident_ticks"]
    hits=[a for a in wm.local.get("attacks",()) if a.get("lost") and
          a.get("name") in ("steam-engine","boiler","steam-turbine") and
          0<=wm.tick-a["tick"]<horizon]
    used=[]
    for hit in reversed(hits):
        pos=hit["pos"]
        if any(dist(pos,seen)<=12 for seen in used):
            continue
        close=[a for a in hits if dist(a["pos"],pos)<=12]
        if len({(a["tick"],tuple(a["pos"])) for a in close})<2:
            continue
        used.append(pos)
        # A selected sector may be centred on a distant belt. Keep the plant's
        # coordinates and the approach from the nearest known spawner instead.
        q=[sum(a["pos"][i] for a in close)/len(close) for i in range(2)]
        source=min((s for s in wm.local.get("nests",{}).values()
                    if s.get("name","").endswith("-spawner") and dist(q,s["pos"])<=225),
                   key=lambda s:dist(q,s["pos"]),default=None)
        yield dict(pos=q,tick=hit["tick"],plant=True,source=source,lost=len(close),
                   waves=1+sum(b["tick"]-a["tick"]>1200 for a,b in zip(close,close[1:])),hits=len(close))


def station_screen(wm,strikes,guns):
    """Extend the existing wall past both outer posts on a repeatedly hit approach."""
    station=wm.mem["factory_bus"].get("station_guard",{})
    origin=station.get("pos")
    u,v=station.get("u"),station.get("v")
    if not origin or (u,v) not in ((1,0),(-1,0),(0,1),(0,-1)) or dist(origin,wm.pos)>35:
        return
    raids=[r for r in strikes if dist(r["pos"],origin)<=20 and r.get("lost",0)>=4]
    posts=[e["pos"] for e in guns if e["project"]=="guard-power" and dist(e["pos"],origin)<=15]
    if not raids or len(posts)<2:
        return
    from collections import Counter
    def forward(pt):
        return pt[0]*u+pt[1]*v
    def across(pt):
        return pt[0]*v+pt[1]*u
    limit=max(map(forward,posts))
    walls=Counter(forward(e["pos"]) for e in wm.registry.local(wm.surface,"stone-wall")
                  if limit+3<=forward(e["pos"])<=limit+11 and abs(across(e["pos"])-across(origin))<16)
    if not walls:
        return
    col,n=walls.most_common(1)[0]
    if n<5:
        return
    mid=round(across(origin))
    width=min(16,max(10,max(abs(round(across(q))-mid) for q in posts)+6))
    low,high=mid-width,mid+width
    near=across(max(raids,key=lambda r:r["tick"])["pos"])
    for side in sorted((-1,1), key=lambda s:-s*(near-mid)):
        pid=f"wall-power-wing-{side}"
        cells=range(mid,high) if side==1 else range(mid-1,low-1,-1)
        marks=[[col*u+(i+.5)*v,col*v+(i+.5)*u] for i in cells]
        if marks and (step:=defense.barricade(wm,pid,marks,committed=True)):
            return step


def protect_posts(wm):
    """Complete a short screen in front of armed posts at repeated breaches."""
    if wm.surface!="nauvis" or "stone-wall" not in wm.done or not wm.complete:
        return
    bus=wm.mem.get("factory_bus",{})
    if not bus or not (wm.stock["stone-wall"] or wm.stock["stone-brick"]>=5 or
                       wm.registry.sources(wm.surface,"stone-brick",wm.pos)):
        return
    horizon=wm.cfg["reflex"]["incident_ticks"]
    strikes=[a for a in wm.local.get("breaches",())
             if (a["lost"]>=10 or (a["lost"]>=4 and a.get("waves",1)>=3))
             and 0<=wm.tick-a["tick"]<horizon and (a.get("waves",1)>=2 or a["lost"]>=12)]
    strikes=list(plant_losses(wm))+strikes+list(repeated_losses(wm))
    if not strikes:
        return
    guns=[e for e in wm.registry.local(wm.surface,TOWER)
          if rounds(e)>=5 and not e["project"].startswith(sortie.FIELD)]
    station=bus.get("station_guard",{}).get("pos")
    if step:=station_screen(wm,strikes,guns):
        return step
    # Hold back the next two pairs of furnaces before using their
    # bricks for an optional second layer. Existing wall stock is usable.
    if not wm.stock["stone-wall"] and not wm.queued["stone-wall"]:
        from faiThink.planners.furnace_start import pending
        if pending(wm) and wm.stock["stone-brick"]<60:
            return
    # Away from the furnaces, use carried walls and bricks first. A half
    # screen already protects the guns. Avoid a long trip for its last tile
    # while a factory order needs material from the same workshops.
    building=construction_pending(wm)
    carried=wm.stock["stone-wall"]+wm.queued["stone-wall"]+wm.stock["stone-brick"]//5
    def defer(mid,missing,total):
        return (building and dist(mid,wm.local["base"])>120 and
                (dist(wm.pos,mid)>70 or (not carried and missing*2<=total)))
    # Prefer the plant, then active mines. Reuse the surveyed marks, including
    # an earlier empty order. Finish the first row before considering another.
    candidates=[]
    for p in wm.registry.projects.values():
        if (p["surface"]!=wm.surface or p["kind"]!="wall" or p["status"] in ("running","abandoned")
                or p.get("perimeter") or p.get("flame_wall") or not p["id"].startswith("wall-") or "-layer-" in p["id"]):
            continue
        mid=defense.center(p)
        if (not any(dist(e["pos"],mid)<15 for e in guns)
                or not any(dist(a["pos"],mid)<21 for a in strikes)):
            continue
        remaining=sum(slot_key(wm.surface,position(r)) not in wm.registry.owned for r in p["parts"])
        if remaining and defer(mid,remaining,len(p["parts"])):
            continue
        candidates.append((not bool(station and dist(station,mid)<20),remaining,
                           dist(wm.pos,mid),p["id"]))
    for *_,pid in sorted(candidates):
        if step:=defense.barricade(wm,pid,[],committed=True):
            return step
    # An emergency post can predate the patrol that normally lays a wall.
    # Protect it while the builder is still there and carrying the bricks.
    for area in strikes:
        pos=area["pos"]
        if dist(wm.pos,pos)>28 or not wm.visible(pos) or (area["waves"]<3 and area["lost"]<12
               and not (area.get("repeated") or area.get("plant"))):
            continue
        posts=[e for e in guns if e["project"].startswith("guard-sector-") and dist(e["pos"],pos)<=12]
        if not posts or ((area.get("plant") or area["lost"]>=12) and len(posts)<2):
            continue
        _,u,v,_=defense.flank(wm,dict(attack=area,source=area.get("source"),risk=0))
        gun=max(posts,key=lambda e:u*e["pos"][0]+v*e["pos"][1])
        x,y=gun["pos"]
        if area.get("plant"):
            # Keep the wall clear of the wide turbine or engine footprint.
            if u:
                x=u*max(u*x,u*pos[0]+4)
            else:
                y=v*max(v*y,v*pos[1]+4)
        reach=7 if area["lost"]>=12 else 4
        points=[[x+u*4+v*i,y+v*4+u*i] for i in range(-reach,reach+1)]
        pid="wall-"+gun["project"].removeprefix("guard-")
        if pid in wm.registry.projects:
            continue
        if not carried and building and dist(pos,wm.local["base"])>120:
            continue
        if step:=defense.barricade(wm,pid,points,committed=True):
            return step


def plant_overrun(wm,q):
    # A single wide wave may be reported as separate incidents at
    # the wall, the steam engines and the incoming coal belt.
    hits=[r for r in wm.local.get("breaches",()) if
          0<=wm.tick-r["tick"]<54000 and dist(r["pos"],q)<=21]
    return (any(a["lost"]>=12 and a.get("waves",1)>=2 for a in hits)
            or sum(a["lost"] for a in hits)>=24)


def rebuild_screen(wm):
    """Restore the existing centre of a breached wall before extending its ends."""
    bus=wm.mem.get("factory_bus",{})
    anchor=bus.get("station_guard",{})
    q=anchor.get("pos")
    u,v=anchor.get("u"),anchor.get("v")
    if (not q or (u,v) not in ((0,1),(0,-1),(1,0),(-1,0)) or wm.surface!="nauvis"
            or "blue" not in bus.get("stages",{}) or "stone-wall" not in wm.done
            or wm.players or wm.mem.get("shared") or wm.me.get("remote_view") or wm.mem.get("cargo")
            or wm.mem.get("expedition") or not wm.complete or not plant_overrun(wm,q)
            or not wm.fresh("self","inv","view","world") or wm.stock[TOWER] or wm.queued[TOWER]
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<36 for e in wm.view.get("enemies",()))):
        return
    posts=[g for g in wm.registry.local(wm.surface,TOWER) if
           g["project"]=="guard-power" and rounds(g)>=5 and dist(g["pos"],q)<=15]
    if len(posts)<3:
        return
    def offsets(pos):
        x,y=pos[0]-q[0],pos[1]-q[1]
        return x*u+y*v,abs(x*v+y*u)
    walls=[]
    for pid,p in wm.registry.projects.items():
        if (p.get("kind")!="wall" or p.get("owner")!="self" or p.get("surface")!=wm.surface
                or p.get("perimeter") or p.get("flame_wall") or p["status"] in ("running","abandoned") or not p.get("parts")):
            continue
        front,side=offsets(defense.center(p))
        if 5<=front<=16 and side<=6 and all(r["item"]=="stone-wall" for r in p["parts"]):
            walls.append((front,pid))
    if not walls:
        return
    # A batch of bricks can pay for the next layer too. Start a trip only
    # if ready stock exists and the main plant is actually in service.
    carried=wm.stock["stone-wall"] or wm.queued["stone-wall"] or wm.stock["stone-brick"]>=5
    if not carried and (len(posts)<4 or not any(
            contents(e)["stone-brick"]+contents(e,"output")["stone-brick"]>=40
            for e in wm.registry.sources(wm.surface,"stone-brick",wm.pos))):
        return
    for _,pid in sorted(walls):
        if step:=defense.barricade(wm,pid,[],committed=True):
            return step


def broken_battery(wm):
    """Protect a repeatedly overrun power plant before refitting distant sites."""
    bus=wm.mem.get("factory_bus",{})
    post=wm.registry.projects.get("guard-power",{})
    q=bus.get("station_guard",{}).get("pos")
    if (not q or "blue" not in bus.get("stages",{}) or not post.get("confirmed")
            or wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or not wm.complete
            or wm.me.get("remote_view") or wm.mem.get("expedition")
            or not plant_overrun(wm,q)):
        return False
    guns=[e for e in wm.registry.local(wm.surface,TOWER) if dist(e["pos"],q)<=15]
    if sum(rounds(e)>=5 for e in guns)>=min(4,len(post["parts"])):
        return False
    from faiThink.plan.district import power_damage
    if power_damage(wm) and any(rounds(e)>=5 for e in guns):
        return False
    return bool(wm.stock[TOWER] or wm.queued[TOWER] or wm.queued["firearm-magazine"]
                or wm.stock["iron-plate"]>=120 or any(
                    contents(e)["iron-plate"]+contents(e,"output")["iron-plate"]>=60
                    for e in wm.registry.sources(wm.surface,"iron-plate",wm.pos)))


def guard_station(wm, report):
    """An industrial blackout needs lasting cover even if the next raid is elsewhere."""
    plant = wm.registry.projects.get("bus-power")
    if not plant or plant.get("installed") is None or plant["surface"] != wm.surface:
        return
    bus = wm.mem["factory_bus"]
    saved = bus.get("station_guard")
    if not saved:
        a, b = plant["bbox"]
        incidents = list(wm.local.get("breaches", []))
        if report.get("attack"):
            incidents.append(report["attack"])
        near = [r for r in incidents if r["lost"] >= 2 and 0 <= wm.tick-r["tick"] < wm.cfg["reflex"]["incident_ticks"]
                and all(lo-6 <= v <= hi+6 for lo,v,hi in zip(a, r["pos"], b))]
        if not near:
            return
        raid = max(near, key=lambda r:r["lost"])
        incident = dict(report, attack=raid)
        if report.get("attack") != raid:
            incident["source"] = None
        q,u,v,count = defense.flank(wm, incident)
        saved = bus["station_guard"] = dict(pos=q, u=u, v=v, count=count, tick=raid["tick"])
    q,u,v = saved["pos"],saved["u"],saved["v"]
    if plant["status"] not in ("installed", "running"):
        # An erased battery leaves the reconstruction crew exposed. Only use
        # the former confirmed post and hardware or plates already available.
        post=wm.registry.projects.get("guard-power",{})
        if (not post.get("confirmed") or dist(wm.pos,q)>68
                or any(rounds(e)>=5 and dist(e["pos"],q)<=15
                       for e in wm.registry.local(wm.surface,TOWER))
                or (not wm.stock[TOWER] and wm.stock["iron-plate"]<160)):
            return
        return defense.cover(wm, "guard-power",q,u,v,1)
    # A second loss at the same station calls for overlapping fire, even
    # when another alert has since become the most urgent incident.
    if any(a["tick"]>saved["tick"]+1200 and a["lost"]>=3 and dist(a["pos"],q)<=20
           for a in wm.local.get("breaches",())):
        saved["count"]=max(saved["count"],5)
    if any(e.get("health",400)<.6*e.get("max_health",400) and dist(e["pos"],q)<=15
           for e in wm.registry.local(wm.surface,TOWER)):
        if step:=repair(wm,sector=q):
            return step
    if step := defense.cover(wm, "guard-power", q,u,v, saved["count"]):
        return step
    guns = [e for e in wm.registry.local(wm.surface,TOWER)
            if dist(e["pos"],q)<=15 and not e["project"].startswith(sortie.FIELD)]
    if len(guns)<saved["count"]:
        return
    for e in sorted(guns, key=rounds):
        if defense.can_wait_for_patrol(wm,e,report.get("attack")) and construction_pending(wm):
            continue
        if rounds(e)<wm.cfg["reflex"]["ammo_min"]:
            from faiThink.skills.military import reload_tower
            return reload_tower(wm,e,target=defense.available_target(wm,e) if construction_pending(wm) else None)
    if "stone-wall" in wm.done and (wm.stock["stone-wall"] or wm.stock["stone-brick"]>=5 or
                                    wm.registry.sources(wm.surface,"stone-brick",wm.pos)):
        x,y=max((e["pos"] for e in guns), key=lambda a:u*a[0]+v*a[1])
        points=[[x+u*4+v*i,y+v*4+u*i] for i in range(-5,6)]
        return defense.layers(wm,"power",points,u,v)


def overrun_mines(wm):
    """Protect a remote repair site even when its original alert has expired."""
    from faiThink.plan.district import rebuilding
    if dist(wm.pos,wm.local["base"])<120 or not wm.complete or wm.players or wm.mem.get("shared"):
        return
    for p in wm.registry.projects.values():
        if (p.get("kind")!="belt-mine" or p.get("transport")!="belt" or p.get("owner")!="self"
                or p["surface"]!=wm.surface or not p.get("installed") or not rebuilding(p)
                or not p["id"].startswith(("bus-reserve-","bus-mine-regional-"))):
            continue
        destroyed=[]
        for r in p["parts"]:
            q=position(r)
            if dist(q,wm.pos)>56 or not wm.visible(q):
                continue
            key=slot_key(wm.surface,q)
            if (key not in wm.registry.owned and p.get("confirmed",{}).get(key)==r["item"]
                    and key not in p.get("dry_slots",{})):
                destroyed.append(r)
        if len(destroyed)<6 or not any(r["item"]=="electric-mining-drill" for r in destroyed):
            continue
        pos=[sum(r[k] for r in destroyed)/len(destroyed) for k in ("x","y")]
        if dist(wm.pos,pos)<=44:
            yield dict(pos=pos,lost=len(destroyed),waves=1,hits=len(destroyed),tick=wm.tick,
                       outpost=True,project=p["id"])


def commissioning_site(wm):
    """Anchor the first gun at the planned drill cluster as soon as a drill is real."""
    drill="electric-mining-drill"
    for e in wm.registry.local(wm.surface,drill):
        if (dist(wm.pos,e["pos"])>24 or not 0<=wm.tick-e.get("first",-24000)<24000
                or not 0<=wm.tick-e.get("last",-180)<180 or not wm.visible(e["pos"])
                or not e["project"].startswith(("bus-reserve-","bus-mine-regional-"))):
            continue
        p=wm.registry.projects.get(e["project"],{})
        if (p.get("kind")!="belt-mine" or p.get("transport")!="belt" or p.get("owner")!="self"
                or p["surface"]!=wm.surface or p.get("status")=="abandoned"):
            continue
        cluster=[position(r) for r in p["parts"] if r["item"]==drill and dist(position(r),e["pos"])<=20]
        if len(cluster)<3:
            continue
        pos=[sum(q[i] for q in cluster)/len(cluster) for i in (0,1)]
        if (dist(pos,wm.pos)>30 or dist(pos,wm.local["base"])<120
                or any(dist(pos,n["pos"])<55 for n in wm.local.get("nests",{}).values())
                or any(dist(pos,g["pos"])<=16 for k in (TOWER,"laser-turret","flamethrower-turret")
                       for g in wm.registry.local(wm.surface,k))):
            continue
        return dict(pos=pos,lost=0,waves=0,hits=0,tick=wm.tick,outpost=True,
                    commissioning=True,project=p["id"])


def watch_mine(wm):
    """Commission a new drill cluster and keep real repair visits ahead of it."""
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.me.get("remote_view") or not wm.complete or not wm.fresh("view","self")):
        return
    old=wm.local.get("mine_watch")
    if old and (not 0<=wm.tick-old["tick"]<10800 or dist(old["pos"],wm.pos)>85):
        wm.local.pop("mine_watch")
        old=None
    if dist(wm.pos,wm.local["base"])<120:
        return
    hit=max(overrun_mines(wm),key=lambda a:a["lost"],default=None)
    if hit and (not old or old["project"]!=hit["project"] or hit["lost"]>old["lost"]):
        wm.local["mine_watch"]=hit
    elif not hit and not old and wm.stock[TOWER] and (site:=commissioning_site(wm)):
        wm.local["mine_watch"]=site


def covered_bill(wm,hit):
    """Only spend the mine's spare parts when it can still restore every paid slot."""
    from collections import Counter
    from faiThink.plan.economy import hand_bill
    p=wm.registry.projects.get(hit.get("project"),{})
    if (p.get("surface")!=wm.surface or p.get("owner")!="self"
            or p.get("status")=="abandoned" or not 0<=wm.tick-hit["tick"]<10800):
        return False
    if hit.get("commissioning"):
        # No diversion of plates or gears budgeted for unfinished belts and drills.
        return bool(wm.stock[TOWER] and not wm.local.get("sortie") and not wm.local.get("staging_raid")
                    and not any(dist(hit["pos"],n["pos"])<55 for n in wm.local.get("nests",{}).values()))
    if not p.get("installed"):
        return False
    needed=Counter(item for key,item in p.get("confirmed",{}).items()
                   if key not in wm.registry.owned and key not in p.get("dry_slots",{}))
    needed[TOWER]+=1
    bill=hand_bill(needed,wm.stock,wm.done)
    return not bill.locked and not bill.missing


def pending_outpost(wm):
    """Recover a preempted first turret on a newly rebuilt, still unguarded mine."""
    if wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared") or wm.surface!="nauvis":
        return
    for p in wm.registry.projects.values():
        if (p.get("kind")!="defense" or not p["id"].startswith("guard-sector-")
                or p["surface"]!=wm.surface or p.get("owner")!="self" or p.get("status")!="building"
                or p.get("confirmed") or len(p["parts"])!=1 or p["parts"][0]["item"]!=TOWER
                or not 0<=wm.tick-p["created_tick"]<18000 or p.get("dispatched")):
            continue
        q=position(p["parts"][0])
        if (dist(q,wm.local["base"])<150 or dist(q,wm.pos)>300
                or any(dist(q,g["pos"])<=19 for g in wm.registry.local(wm.surface,TOWER))
                or any(dist(q,e["pos"])<55 for e in wm.local.get("nests",{}).values())):
            continue
        fresh=[e for e in wm.registry.local(wm.surface,"electric-mining-drill")
               if e["project"].startswith(("bus-reserve-","bus-mine-regional-")) and dist(q,e["pos"])<24
               and 0<=wm.tick-e.get("first",-24000)<24000 and e.get("status") in
               ("working","waiting_for_space_in_destination")]
        if len(fresh)>=3:
            return p


def field_post(wm):
    """Cover new drill sites or recent losses during an on-site visit."""
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or not (bus.get("siege_sites") or wm.local.get("mine_watch"))
            or wm.mem.get("expedition") or wm.mem.get("cargo")
            or wm.mode!="normal" or not wm.complete or not wm.fresh("inv","view","self","world")
            or "gun-turret" not in wm.done or sum(reserve(wm,k) for k in MAGAZINES)<28
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<=36 for e in wm.view.get("enemies",()))):
        return
    paid=wm.stock[TOWER] or wm.queued[TOWER]
    order=wm.local.get("sector_order",{})
    if order and (slot_key(wm.surface,order["pos"]) in wm.registry.owned
                  or not 0<=wm.tick-order["tick"]<(7200 if order.get("outpost") else 3600)):
        wm.local.pop("sector_order",None)
        order={}
    if (paid and order and (order.get("outpost") or dist(wm.pos,order["pos"])<35)
            and 0<=wm.tick-order["tick"]<(7200 if order.get("outpost") else 3600)):
        p=wm.registry.projects.get(order["id"])
        if p and p.get("owner")=="self" and p["surface"]==wm.surface and p["id"].startswith("guard-sector-"):
            if slot_key(wm.surface,order["pos"]) not in wm.registry.owned:
                return defense.service(wm,p)
    if wm.queued or (paid and order):
        return
    if (not paid and not order and wm.stock["iron-plate"]>=80 and wm.stock["iron-gear-wheel"]>=10
            and wm.stock["copper-plate"]>=10 and (post:=pending_outpost(wm))):
        step=defense.service(wm,post)
        if step and step.name=="craft" and step.args.get("recipe")==TOWER:
            post["dispatched"]=wm.tick
            wm.local["sector_order"]=dict(id=post["id"],pos=position(post["parts"][0]),
                                          tick=wm.tick,outpost=True)
            return step
    watch=wm.local.get("mine_watch")
    areas=[watch] if watch and dist(wm.pos,watch["pos"])<33 and covered_bill(wm,watch) else []
    if not paid and wm.stock["iron-plate"]>=140 and wm.stock["iron-gear-wheel"]>=10 and wm.stock["copper-plate"]>=10:
        areas.extend(wm.local.get("breaches",()))
    for a in sorted(areas,key=lambda r:(not r.get("outpost"),-r["lost"])):
        pos=a["pos"]
        threshold=0 if a.get("commissioning") else 6 if a.get("outpost") else 12 if a.get("waves",0)>=2 else 30
        if (a["lost"]<threshold or not 0<=wm.tick-a["tick"]<36000
                or dist(wm.pos,pos)>(32 if a.get("outpost") else 26) or not wm.visible(pos)
                or not a.get("outpost") and not any(e["project"].startswith("bus-") and dist(e["pos"],pos)<17
                                                    for e in wm.registry.local(wm.surface))):
            continue
        nearby=[g for g in wm.registry.local(wm.surface,TOWER) if dist(g["pos"],pos)<=16]
        goal=2 if a.get("outpost") and a["lost"]>=12 and sum(reserve(wm,k) for k in MAGAZINES)>=32 else 1
        if len(nearby)>=goal or any(rounds(g)<5 for g in nearby):
            continue
        q,u,v,_=defense.flank(wm,dict(attack=a,source=None,risk=0))
        pid=f"guard-sector-{round(q[0])}-{round(q[1])}"
        # One paid gun at a time. Re-evaluate the remaining drill bill
        # before adding crossfire, even if both would fit in inventory.
        step=defense.cover(wm,pid,pos,u,v,len(nearby)+1,radius=16)
        if (paid and step and step.name=="place" and step.project==pid and step.args.get("item")==TOWER
                and dist(step.expect["pos"],pos)<=16 and dist(step.expect["pos"],wm.pos)<35):
            return step
        if step and step.name=="craft" and step.args.get("recipe")==TOWER:
            post=wm.registry.projects.get(pid)
            site=next((position(r) for r in (post or {}).get("parts",()) if r["item"]==TOWER and
                       slot_key(wm.surface,position(r)) not in wm.registry.owned),None)
            if site and dist(site,wm.pos)<35:
                wm.local["sector_order"]=dict(id=pid,pos=site,tick=wm.tick,outpost=bool(a.get("outpost")))
                return step


def hold_sector(wm, *, emergency=False):
    """Return after immediate repairs to re-establish overlapping fire at repeated losses."""
    bus=wm.mem.get("factory_bus")
    if not bus or wm.surface!="nauvis" or "gun-turret" not in wm.done:
        return
    if emergency and not wm.registry.projects.get("bus-power",{}).get("produced_tick"):
        return
    # Two nearby posts can take turns proposing a walk whenever the
    # first one is in reach but the turret is still in the crafting queue.
    # A paid order keeps one destination until the first placement.
    order=wm.local.get("sector_order",{})
    if order:
        post=wm.registry.projects.get(order["id"])
        if (post and post.get("surface")==wm.surface and post.get("owner")=="self"
                and post.get("kind")=="defense" and post["id"].startswith("guard-")
                and slot_key(wm.surface,order["pos"]) not in wm.registry.owned
                and 0<=wm.tick-order["tick"]<(7200 if order.get("outpost") else 3600)
                and (wm.queued[TOWER] or wm.stock[TOWER])):
            step=defense.service(wm,post)
            if step or wm.queued[TOWER]:
                return step
        wm.local.pop("sector_order",None)
    if trip:=wm.local.get("sector_supply"):
        post=wm.registry.projects.get(trip["id"])
        if (post and post.get("surface")==wm.surface and post.get("owner")=="self"
                and post.get("kind")=="defense" and post["id"].startswith("guard-")
                and post["status"] in ("building","degraded") and not wm.stock[TOWER]
                and 0<=wm.tick-trip["tick"]<2700 and reserve(wm,trip["item"])<=trip["before"]):
            step=defense.service(wm,post)
            if step and step.name=="take" and step.args.get("item")==trip["item"]:
                return step
        wm.local.pop("sector_supply",None)
    areas=wm.local.get("breaches",())
    horizon=wm.cfg["reflex"]["incident_ticks"]
    critical=[a for a in areas if a["lost"]>=4 and (a["waves"]>=2 or a["lost"]>=8)
              and 0<=wm.tick-a["tick"]<horizon]
    critical.extend(repeated_losses(wm))
    critical.extend(open_front(wm))
    critical.extend(overrun_mines(wm))
    critical.extend(plant_losses(wm))
    guards=[p for p in wm.registry.projects.values() if p["surface"]==wm.surface and p.get("anchor")
            and p["id"].startswith("guard-") and p["id"] not in ("guard-well","guard-power")]
    # A completely destroyed post is durable evidence even after the last
    # alert ages out. Retain its original footprint instead of adding a new one.
    for post in guards:
        if (post["status"] in ("degraded","building") and len(post.get("confirmed",{}))>=2
                and not any(dist(post["anchor"],a["pos"])<=10 for a in critical)):
            critical.append(dict(pos=post["anchor"],lost=4,waves=2,hits=4))
    station=bus.get("station_guard",{}).get("pos")
    towers=wm.registry.local(wm.surface,TOWER)
    def priority(area):
        covered = any(rounds(e)>0 and dist(e["pos"],area["pos"])<=15 and
                      not e["project"].startswith(sortie.FIELD) for e in towers)
        # Two uncovered sites can take turns winning the historical
        # loss count. Finish a nearby broken battery first, unless the
        # other site still has enemies close enough to hit the works.
        engaged=any(e[1]=="unit" and dist(e[2:4],area["pos"])<24
                    for e in wm.view.get("enemies",()))
        local=area["lost"]>=12 and dist(wm.pos,area["pos"])<48
        return covered,not area.get("plant"),not engaged,not local,-area["lost"]
    for area in sorted(critical,key=priority):
        pos=area["pos"]
        if station and dist(station,pos)<=20:
            continue
        # A raid may have erased a whole belt segment. A previous confirmed
        # installation on a live repair order still identifies our site.
        if (not any(e["project"].startswith("bus-") and dist(e["pos"],pos)<=20
                    for e in wm.registry.local(wm.surface)) and not any(
                dist(position(row),pos)<=20 and slot_key(wm.surface,position(row)) in p.get("confirmed",{})
                for pid in bus.get("jobs",()) if (p:=wm.registry.projects.get(pid))
                and p.get("surface")==wm.surface and p["status"] in ("building","degraded")
                for row in p["parts"])):
            continue
        radius=11 if area.get("repeated") else 15
        nearby=[e for e in towers if dist(e["pos"],pos)<=radius and not e["project"].startswith(sortie.FIELD)]
        heavy = area["lost"]>=12 and area["waves"]>=3
        # A large industrial breach can take several minutes to repair.
        # A third overlapping gun is useful even after the first alert ends.
        battered=(heavy and area["lost"]>=30 and "blue" in bus.get("stages",{})
                  and dist(pos,wm.local["base"])<150 and not area.get("repeated"))
        target = 4 if heavy and area.get("tick",0)>=wm.tick-7200 else 3 if battered else 1 if area.get("repeated") else 2
        if area.get("plant"):
            target=3 if area["waves"]==1 else 4
        if len(nearby)>=target:
            continue
        if nearby and any(rounds(e)>=5 for e in nearby) and dist(wm.pos,pos)<52:
            # The first loaded gun covers a local repair. Do not start a
            # round trip for another turret while the ore belt is severed.
            from faiThink.plan.district import local_outages
            if next(local_outages(wm),None):
                continue
        if emergency:
            # A loaded post can hold its sector while the shared grid is
            # being reconnected. Do not leave it for a second tower unless
            # the next wave is already here.
            from faiThink.plan.district import power_damage
            if nearby and power_damage(wm) and not any(
                    e[1]=="unit" and dist(pos,e[2:4])<42 for e in wm.view.get("enemies",())):
                continue
            # A destroyed mine was repeatedly rebuilt without a gun because
            # the grid and iron repairs both outranked the missing post.
            # Cover the first repair crew, then yield to the supply chain.
            # Losing a whole row in one wave warrants two positions before
            # repairs, even when the same approach had no earlier attack.
            wiped = (area["lost"]>=12 and len(nearby)<2 and
                     0<=wm.tick-area.get("tick",0)<7200 and not area.get("repeated"))
            # A single missing belt can shut down a reserve mine. Two
            # existing guns just outside this sector did not prevent repeat losses.
            exposed=(not nearby and (area["waves"]>=3 or area.get("repeated")) and 0<=wm.tick-area.get("tick",0)<18000
                     and dist(wm.pos,pos)<165)
            urgent_plant=area.get("plant") and (dist(wm.pos,pos)<165 or not nearby)
            # Finish the local crossfire with spare parts before leaving the
            # site. Never send a builder back for a third gun on emergency time.
            extra=(battered and dist(wm.pos,pos)<45 and
                   (wm.stock[TOWER] or wm.queued[TOWER] or
                    (wm.stock["iron-plate"]>=160 and wm.stock["iron-gear-wheel"]>=10
                     and wm.stock["copper-plate"]>=10))
                   and sum(reserve(wm,k) for k in MAGAZINES)>=30)
            if (not (heavy or wiped or exposed or urgent_plant) or
                    len(nearby)>=(3 if extra else 2) or any(not rounds(e) for e in nearby)):
                continue
            # The queue has already consumed the plates for this turret.
            # Do not walk back for them when the gun comes within reach.
            paid=wm.stock[TOWER] or wm.queued[TOWER]
            ready=max((max(wm.stock[k],reserve(wm,k)-10) for k in MAGAZINES),default=0)
            cost = (0 if paid else 40) + 4*max(0,wm.cfg["reflex"]["ammo_min"]-ready)
            keep = 40 if not nearby else 80
            if wm.stock["iron-plate"] < cost+keep and not (paid and ready>=5):
                # A ready furnace is a finite source. Do not camp at a
                # stopped one or spend the plates needed for the first drill.
                wanted = cost+keep-wm.stock["iron-plate"]
                from faiThink.skills.logistics_self import fetch
                if any(contents(e,"output")["iron-plate"]+contents(e)["iron-plate"] >= wanted
                       for e in wm.registry.sources(wm.surface,"iron-plate",wm.pos)):
                    if step:=fetch(wm,"iron-plate","guard-sector",count=max(wanted,100),minimum=wanted):
                        return step
                continue
        # Never consume the last plates needed to restart a mine. Place a
        # carried spare immediately. Otherwise wait for a ready batch.
        if not wm.stock[TOWER] and not wm.queued[TOWER] and wm.stock["iron-plate"]<60:
            from faiThink.skills.logistics_self import fetch
            return fetch(wm,"iron-plate","guard-sector",count=100,minimum=60-wm.stock["iron-plate"])
        prior=min((p for p in guards if dist(p["anchor"],pos)<=10 and
                   (p["status"]!="running" or len(p["parts"])<target)),
                  key=lambda p:dist(p["anchor"],pos),default=None)
        q,u,v,count=defense.flank(wm,dict(attack=area,source=area.get("source"),risk=0))
        pid=prior["id"] if prior else f"guard-sector-{round(q[0])}-{round(q[1])}"
        if step:=defense.cover(wm,pid,pos,u,v,target,radius=radius):
            if (getattr(step,"name",None)=="take" and step.args.get("item") in MAGAZINES
                    and step.expect.get("pos") and dist(wm.pos,step.expect["pos"])>8):
                item=step.args["item"]
                wm.local["sector_supply"]=dict(id=pid,item=item,before=reserve(wm,item),tick=wm.tick)
            if (getattr(step,"name",None)=="craft" and step.args.get("recipe")==TOWER
                    and (post:=wm.registry.projects.get(pid))):
                site=next((position(r) for r in post["parts"] if r["item"]==TOWER
                           and slot_key(wm.surface,position(r)) not in wm.registry.owned),None)
                if site:
                    wm.local["sector_order"]=dict(id=pid,pos=site,tick=wm.tick)
            return step


def construction_pending(wm):
    """Protect the entire current order, including partly collected ingredients.

    No discretionary defence procurement while the builder is saving up, walking
    to a site or crafting a batch. This covers old saves with an open shopping list.
    """
    bus = wm.mem.get("factory_bus")
    if not bus:
        return "M1.7" not in wm.mem["finished"]
    return pending_construction(wm, bus)


def save_battery(wm):
    """Stabilise a local battery. Return for a recently seen, almost destroyed one."""
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or not wm.complete or wm.mode!="normal" or not wm.fresh("self","view","world","inv")
            or "flamethrower" not in wm.done or PACK not in wm.done or not wm.mem.get("factory_bus")
            or wm.mem.get("expedition") or wm.mem.get("cargo")
            or any(e[1]=="unit" and dist(e[2:4],wm.pos)<25 for e in wm.view.get("enemies",()))):
        return
    critical=set()
    for tower in wm.registry.local(wm.surface,"flamethrower-turret"):
        p=wm.registry.projects.get(tower["project"],{})
        if (not p.get("front") or p.get("owner")!="self" or p.get("kind")!="flame"
                or p.get("status")=="abandoned"):
            continue
        if dist(wm.pos,tower["pos"])>20 and (
                dist(wm.pos,tower["pos"])>155 or not 0<=wm.tick-tower.get("last",-18001)<18000
                or tower.get("health",1)>=.12*tower.get("max_health",1) or wm.stock[TOWER] or wm.queued[TOWER]
                or any(dist(n["pos"],tower["pos"])<42 for n in wm.local.get("nests",{}).values())):
            continue
        e=wm.at(tower["pos"],tower["name"]) if wm.visible(tower["pos"]) else tower
        if (e and e.get("unit") and wm.registry.owns(wm.surface,e) and e.get("health")
                and e["health"]<.62*e.get("max_health",1)
                and not any(a[1]=="unit" and dist(a[2:4],e["pos"])<23 for a in wm.view.get("enemies",()))):
            critical.add(e["unit"])
    if not critical:
        return
    if wm.stock[PACK]:
        return repair(wm,target_units=critical)
    if not wm.queued:
        from faiThink.plan.economy import hand_bill
        from faiThink.skills.base import craft
        for amount in (3,1):
            bill=hand_bill({PACK:amount},wm.stock,wm.done)
            if not bill.missing and not bill.locked:
                return craft(wm,PACK,amount,"repair","就地制作修理包，抢修喷火炮塔")


def critical_post(wm):
    """Use carried materials to save a nearby loaded gun before the next wave."""
    if (not wm.mem.get("factory_bus") or wm.surface!="nauvis" or wm.queued or wm.stock[PACK]
            or "repair-pack" not in wm.done or wm.me.get("remote_view")):
        return
    from faiThink.plan.economy import hand_bill
    if not any(e.get("health",400)<.4*e.get("max_health",400) and rounds(e)
               and dist(e["pos"],wm.pos)<=22 for e in wm.registry.local(wm.surface,TOWER)):
        return
    bill=hand_bill({PACK:1},wm.stock,wm.done)
    if not bill.missing and not bill.locked:
        from faiThink.skills.base import craft
        return craft(wm,PACK,1,"repair","就地制作修理包，保护濒毁炮塔")


def prime_post(wm):
    """Load a newly placed gun before another urgent front requests the builder."""
    from faiThink.skills.military import reload_tower,AMMO
    from faiThink.skills.base import craft
    for e in wm.registry.local(wm.surface,TOWER):
        if not rounds(e) and e["project"].startswith("guard-") and dist(e["pos"],wm.pos)<=10:
            if not any(wm.stock[k]>=10 or reserve(wm,k)>=20 for k in MAGAZINES):
                # A distant outpost can be overrun during a minute-long
                # supply trip. Use spare plates and leave a drill reserve.
                if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.queued
                        or not wm.mem.get("factory_bus") or not wm.complete
                        or (dist(wm.pos,wm.local["base"])<105 and e["project"]!="guard-power"
                            and not any(a.get("lost",0)>=8 and 0<=wm.tick-a["tick"]<10800
                                        and dist(a["pos"],e["pos"])<=20
                                        for a in wm.local.get("breaches",())))
                        or not wm.registry.owns(wm.surface,wm.at(e["pos"],TOWER))
                        or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]):
                    return
                count=min(20-wm.stock[AMMO],(wm.stock["iron-plate"]-60)//4)
                if wm.stock[AMMO]+count>=10:
                    return craft(wm,AMMO,count,e["project"],"就地制作哨位首批弹匣")
                return
            step=reload_tower(wm,e,target=wm.cfg["reflex"]["ammo_min"])
            if step and step.name in ("insert","move_items"):
                return step


def reserve_from_bins(wm):
    """Take one real stack before a repair tour leaves empty posts behind."""
    from faiThink.skills.base import transfer
    if (wm.surface!="nauvis" or wm.mode!="normal" or wm.players or wm.mem.get("shared")
            or not wm.complete or wm.me.get("remote_view") or wm.mem.get("expedition")
            or wm.mem.get("cargo") or "blue" not in wm.mem.get("factory_bus",{}).get("stages",{})
            or not wm.fresh("self","view","world","inv") or any(wm.queued[k] for k in MAGAZINES)
            or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]+1
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<=30 for e in wm.view.get("enemies",()))):
        return
    raids=[a["pos"] for a in wm.local.get("breaches",()) if a.get("lost",0)>=8
           and 0<=wm.tick-a["tick"]<18000]
    if not raids:
        return
    low=sum(rounds(g)<5 and g["project"].startswith("guard-")
            and any(dist(g["pos"],q)<=25 for q in raids)
            for g in wm.registry.local(wm.surface,TOWER))
    ready=sum(reserve(wm,k) for k in MAGAZINES)
    if ready>=min(80,30+low*20):
        return
    # If the SMG itself is short, make one dedicated supply run. A
    # destroyed post no longer appears in the list of empty guns.
    if ready<10:
        from faiThink.skills.logistics_self import fetch
        choices=[]
        for item in MAGAZINES:
            pid="bus-pickup-"+item
            if wm.registry.projects.get(pid,{}).get("status") not in ("running","installed"):
                continue
            for source in wm.registry.sources(wm.surface,item,wm.pos):
                distance=dist(wm.pos,source["pos"])
                if (source["project"]==pid and distance<135 and contents(source)[item]>=20
                        and 0<=wm.tick-source["last"]<10800):
                    choices.append((distance+MAGAZINES.index(item)*15,item,pid))
        for _,item,pid in sorted(choices):
            if step:=fetch(wm,item,pid,count=100,minimum=20):
                step.reason="弹量告急，先补齐随身和防线弹匣"
                return step
    # Use nearby, observed bins when the character has firing reserves.
    for item in MAGAZINES:
        pid="bus-pickup-"+item
        pickup=wm.registry.projects.get(pid,{})
        if pickup.get("status") not in ("running","installed"):
            continue
        q=pickup.get("bins",{}).get(item,{}).get("pos")
        if not q or dist(q,wm.pos)>(55 if low>=2 else 43 if low else 30):
            continue
        row=wm.at(q)
        if (not wm.registry.owns(wm.surface,row) or row.get("summary")
                or wm.registry.owned[slot_key(wm.surface,q)]["project"]!=pid):
            continue
        n=contents(row)[item]
        if n>=max(20 if low else 50,min(80,30+low*20)-ready):
            return transfer(wm,"take",row,item,min(n,100),pid,"携带成批弹匣前往受袭工区")


def passing_ammo(wm):
    """Service a nearly empty breach on the current route, with no supply tour."""
    from faiThink.skills.base import craft
    from faiThink.skills.military import AMMO,unload,reload_tower
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or wm.mem.get("expedition") or wm.mem.get("cargo") or not wm.complete
            or "blue" not in wm.mem.get("factory_bus",{}).get("stages",{})
            or not wm.fresh("self","inv","world","view") or wm.mode!="normal"
            or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]
            or any(u[1]=="unit" and dist(wm.pos,u[2:4])<=25 for u in wm.view.get("enemies",()))):
        return
    raids=[r["pos"] for r in wm.local.get("breaches",()) if r["lost"]>=6
           and 0<=wm.tick-r["tick"]<18000 and dist(wm.pos,r["pos"])<=58]
    # A single magazine at a quiet guard also interrupts work on both
    # sides of the same 25-tile circle. Service it on the first crossing.
    guns=[]
    for e in wm.registry.local(wm.surface,TOWER):
        gap=dist(wm.pos,e["pos"])
        urgent=gap<25 and rounds(e)<2
        if (gap>34 or not e["project"].startswith("guard-") or rounds(e)>=5
                or not urgent and not any(dist(q,e["pos"])<=26 for q in raids)):
            continue
        row=wm.at(e["pos"],TOWER)
        if row and not row.get("summary") and wm.registry.owns(wm.surface,row) and rounds(row)<5:
            guns.append((rounds(row),gap,e))
    for left,gap,e in sorted(guns,key=lambda x:x[:2]):
        pid=e["project"]
        compatible=tuple(contents(e,"ammo")) or MAGAZINES
        for item in compatible:
            if wm.stock[item]>=10:
                step=reload_tower(wm,e,target=20,field=True)
                if step and step.name=="insert":
                    return step
            if reserve(wm,item)>=20 and not wm.queued[item]:
                if step:=unload(wm,pid,20-left,minimum=10,item=item,split_only=True):
                    return step
        if (AMMO not in compatible or wm.queued or wm.stock["iron-plate"]<160
                or reserve(wm,AMMO)>=20):
            continue
        return craft(wm,AMMO,20,pid,"沿途预制受袭哨位的弹匣")


def firing_position(wm,target,group,kite):
    """Pick a tile in the character's component. A one-tile pocket can look ideal."""
    from math import floor
    from faiThink.skills.egress import component
    from faiThink.skills.base import walk
    reachable=component(wm,tuple(map(floor,wm.pos)),limit=1200)
    options=[]
    for (x,y),steps in reachable.items():
        goal=[x+.5,y+.5]
        gap=dist(goal,target)
        if not 2<=steps<=38 or not (14 if kite else 11)<=gap<=16.4:
            continue
        if any(dist(goal,e[2:4])<(13 if kite else 9) for e in group):
            continue
        if any(dist(goal,n["pos"])<32 for n in wm.local.get("nests",{}).values()):
            continue
        options.append((steps+abs(gap-15.5),goal))
    for _,goal in sorted(options):
        step=walk(wm,goal,"从可达位置拦截袭击产线的虫群",tol=.65,project="home-defense")
        if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-1800)>900:
            return step


def mine_attack(wm,q):
    """A nearby raid on a confirmed extraction line, never a reason to chase a colony."""
    from faiThink.core.registry import slot_key,position
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.me.get("remote_view") or wm.players
            or wm.mem.get("shared") or wm.mem.get("cargo") or wm.mem.get("expedition")
            or wm.local.get("sortie") or wm.local.get("staging_raid") or not wm.complete
            or wm.mode!="normal" or not wm.fresh("view","world","self","inv")
            or not 17.9<dist(q,wm.pos)<=65 or dist(q,wm.local["base"])<=160
            or any(dist(q,v[2:4])<52 for v in wm.view.get("enemies",()) if v[1] in ("turret","unit-spawner"))
            or any(dist(q,n["pos"])<52 for n in wm.local.get("nests",{}).values())):
        return False
    near=[u for u in wm.view.get("enemies",()) if u[1]=="unit" and dist(u[2:4],q)<44]
    if (not near or len(near)>4 or any(u[0] not in ("small-biter","small-spitter","medium-biter")
                                         for u in near)):
        return False
    for hit in reversed(wm.local.get("attacks",())):
        if not 0<=wm.tick-hit["tick"]<1800 or not hit.get("pos") or dist(hit["pos"],q)>=13:
            continue
        key=slot_key(wm.surface,hit["pos"])
        for pid in wm.mem.get("factory_bus",{}).get("jobs",()):
            p=wm.registry.projects.get(pid,{})
            if (p.get("kind")=="belt-mine" and p.get("owner")=="self" and p.get("surface")==wm.surface
                    and p.get("installed") and p.get("status")!="abandoned"
                    and p.get("confirmed",{}).get(key)==hit.get("name") and hit.get("name")
                    and any(r["item"]=="electric-mining-drill" and dist(q,position(r))<32
                            for r in p["parts"])):
                return True
    return False


def intercept(wm,*,incident=None):
    """Reach the edge of SMG range of attackers, never advance towards a nest."""
    from faiThink.skills.base import walk
    from faiThink.reflex.reflex import strength
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or not wm.mem.get("factory_bus")
            or wm.mode!="normal" or not wm.fresh("view","world","self","inv")
            or wm.me.get("health",0)<.9*wm.me.get("max_health",250)):
        return
    active=wm.me.get("gun_index")
    if not any(i==active and name==GUN for i,name,*_ in slots(wm,"guns")):
        return
    if not any(i==active and k in MAGAZINES and n>=10 for i,k,n,*_ in slots(wm,"ammo")):
        return
    fights=[a["pos"] for a in wm.local.get("attacks",()) if 0<=wm.tick-a["tick"]<1800]
    if not fights:
        return
    units=[e for e in wm.view.get("enemies",()) if e[1]=="unit"]
    armored=any(k in ("heavy-armor","modular-armor","power-armor","power-armor-mk2","mech-armor")
                for _,k,*_ in slots(wm,"armor"))
    for e in sorted(units,key=lambda m:dist(wm.pos,m[2:4])):
        q=e[2:4]
        gap=dist(wm.pos,q)
        remote=dist(q,wm.local["base"])>160
        if incident is not None and dist(incident,q)>42:
            continue
        if (not 17.9<gap<(112 if armored else 88)
                or remote and not (armored and mine_attack(wm,q) and any(
                    i==active and k in ("piercing-rounds-magazine","uranium-rounds-magazine") and n>=16
                    for i,k,n,*_ in slots(wm,"ammo")))
                or not any(dist(q,p)<13 for p in fights)
                or any(dist(q,n["pos"])<52 for n in wm.local.get("nests",{}).values())):
            continue
        group=[a for a in units if dist(q,a[2:4])<39]
        load=sum(strength(a[0]) for a in group)
        # Engage a bounded raid at the edge of SMG range with armour
        # and a retreat path to an armed tower. A scattered scout in
        # front of a large wave must not lure the player into the swarm.
        # With a full armour-piercing magazine reserve, touch the edge
        # of a larger melee raid. Reflexes then fire while falling back.
        cover=any(rounds(g)>=5 and dist(g["pos"],q)<43 and wm.tick-g["last"]<900
                  for g in wm.registry.local(wm.surface,TOWER))
        kite=(armored and cover and wm.me.get("health",0)>=wm.me.get("max_health",250)*.96
              and any(i==active and k in ("piercing-rounds-magazine","uranium-rounds-magazine") and n>=25
                      for i,k,n,*_ in slots(wm,"ammo"))
              and all(a[0] in ("small-biter","medium-biter") for a in group))
        # A specific relief order can engage a bounded melee raid with
        # charged shields and AP even after the last fixed post was lost.
        # Reflexes keep moving and firing when the pack closes in.
        shield=(wm.frames["inv"].get("armor_grid") or {}).get("shield",0)
        engage=(incident is not None and "relief" in getattr(wm,"commanded",())
                and not wm.mem.get("decision_stop") and not remote and not wm.local.get("sortie")
                and shield>=170 and wm.me["health"]>=.97*wm.me.get("max_health",250)
                and armored and any(i==active and k in ("piercing-rounds-magazine","uranium-rounds-magazine")
                                    and n>=30 for i,k,n,*_ in slots(wm,"ammo"))
                and len(group)<=6 and load<=31 and sum(a[0]=="big-biter" for a in group)<=1
                and all(a[0] in ("small-biter","medium-biter","big-biter") for a in group)
                and all(dist(q,n["pos"])>=68 for n in wm.local.get("nests",{}).values()))
        if remote and load>9:
            continue
        if load>9 and not engage and not (armored and cover and load<=(38 if kite else 24) and all(a[0] in
                ("small-biter","small-spitter","medium-biter") for a in group)):
            continue
        # At the boundary of the view a loaded turret can already be
        # gone. Only defer to a fresh gun, or one seen after the last loss.
        if any(rounds(g) and dist(g["pos"],q)<=16 and
               (wm.tick-g["last"]<120 or (wm.tick-g["last"]<900 and not any(
                   a.get("lost") and a["tick"]>=g["last"] and dist(a["pos"],g["pos"])<=16
                   for a in wm.local.get("attacks",())))) for g in wm.registry.local(wm.surface,TOWER)):
            continue
        if engage:
            kite=True
            if gap>39:
                a=[b+(v-b)*32/gap for v,b in zip(wm.pos,q)]
                if all(dist(a,other[2:4])>23 for other in units):
                    return walk(wm,a,"持盾接近受袭区，复查虫群规模",tol=2,project="home-defense")
                continue
        if gap<=40:
            if step:=firing_position(wm,q,group,kite and load>9):
                return step
        if engage:
            continue
        from faiThink.skills.egress import staging_access
        for radius in ((16,15) if kite and load>9 else (14,12,10)):
            x,y=(b+(a-b)*radius/gap for a,b in zip(wm.pos,q))
            for dx,dy in ((0,0),(1,0),(-1,0),(0,1),(0,-1),(2,0),(-2,0)):
                goal=[x+dx,y+dy]
                if (wm.tile(goal)!="." or dist(goal,wm.pos)<2 or dist(goal,q)>16.7
                        or not staging_access(wm,goal)):
                    continue
                step=walk(wm,goal,"赶到受袭产线，进入冲锋枪射程",tol=1,project="home-defense")
                if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-1800)>900:
                    return step
    # Alerts extend past the edge of the view. Inspect a real loss in
    # our own network from outside weapon range before picking a fight.
    if incident is not None or not armored or units and any(dist(e[2:4],wm.pos)<42 for e in units):
        return
    for hit in reversed(wm.local.get("attacks",())):
        if not hit.get("lost") or not 0<=wm.tick-hit["tick"]<=480:
            continue
        pos=hit["pos"]
        gap=dist(wm.pos,pos)
        if (wm.visible(pos) or not 58<gap<=155 or dist(pos,wm.local["base"])>160
                or any(dist(pos,n["pos"])<60 for n in wm.local.get("nests",{}).values())
                or not any(dist(e["pos"],pos)<10 for e in wm.registry.local(wm.surface))):
            continue
        goal=[b+(a-b)*46/gap for a,b in zip(wm.pos,pos)]
        step=walk(wm,goal,"核实视野外的工厂破口",tol=4,project="home-defense")
        if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-900)>600:
            return step


def jobs(wm):
    if wm.me.get("remote_view") or not wm.complete:
        return []
    local=wm.local
    report=assess(wm)
    attack=report["attack"]
    conflict=bool(attack or report["source"])
    if local.get("sortie"):
        return [Job("sortie",728,lambda:sortie.advance(wm),exclusive=True)]
    research=Job("military-research",721,lambda:technology(wm,conflict))
    if not (conflict or "gun-turret" in wm.done or "military" in wm.done):
        return [research]
    # Never make structural work depend on an unavailable military product.
    # Routine patrols get one minute per cycle. A new breach opens an urgent window.
    period=wm.cfg["reflex"]["patrol_ticks"]
    urgent=bool(attack and wm.tick-attack["tick"]<7200)
    building = construction_pending(wm)
    starter = building and not wm.registry.projects.get("bus-power",{}).get("produced_tick")
    routine = not building and (urgent or (wm.tick-wm.mem.get("under_attack",0))%period < min(period,3600))
    # Queue the actual unlock as soon as automated black packs exist.
    # Keep optional weapons out of a busy launch research queue.
    front_tech=bool(wm.registry.projects.get("bus-"+BLACK,{}).get("produced_tick") and
                    ("flamethrower" not in wm.done or
                     ("laser-turret" not in wm.done and wm.mem.get("power",{}).get("capacity_kw",0)>=25000
                      and any(r["lost"]>=3 and r["waves"]>=2 for r in local.get("breaches",())))))
    if front_tech:
        research=Job("military-research",723,lambda:technology(wm,conflict,defenses_only=True))
    elif not urgent:
        research.priority = 490
    issued_plate(wm)
    needs_kit = ("military" in wm.done and (not reserve(wm,GUN) or not slots(wm,"armor")))
    # A severely damaged bus can have hundreds of injured segments. Treat a few
    # first, then arm the character before walking across the rest of the base.
    repairs=local.get("repairs",0)
    kit_first=needs_kit and repairs>=3
    deaths=wm.mem.get("deaths")
    # Looting can leave the SMG in the backpack and both pistols equipped.
    # Restore already-owned equipment before a long, exposed repair trip.
    restore=bool(deaths and wm.mem.get("recovered_death")==deaths[-1] and
                 wm.surface=="nauvis" and not wm.players and not wm.mem.get("shared")
                 and not wm.local.get("sortie") and wm.fresh("inv","self","view")
                 and not any(e[1]=="unit" and dist(e[2:4],wm.pos)<30 for e in wm.view.get("enemies",()))
                 and (recovered_armor(wm) or wm.stock[GUN] and
                      not any(row[1]==GUN for row in slots(wm,"guns"))))
    empty=any(not rounds(e) and not e["project"].startswith(sortie.FIELD)
              for e in wm.registry.local(wm.surface,TOWER))
    goal=local.get("refill_goal",{})
    gun=wm.registry.owned.get(goal.get("key"))
    pinned=bool(gun and gun.get("refilling") and wm.tick-goal["since"]<10800)
    rotating=pinned or (repairs>=3 and (wm.tick//5400)%2==0)
    from faiThink.plan.industry_screen import reinforce as screen,notice
    from faiThink.plan.workshop_guard import protect
    notice(wm)
    from faiThink.plan.brace import brace
    outpost=bool(wm.local.get("base") and dist(wm.pos,wm.local["base"])>110 and
             any(u[1]=="unit" and mine_attack(wm,u[2:4]) for u in wm.view.get("enemies",())))
    jobs=[research,
          Job("brace",727,lambda:brace(wm),ready=bool(local.get("swarm_front") and wm.stock[TOWER])),
          Job("workshop-guard",726,lambda:protect(wm),exclusive=bool(
              wm.queued[TOWER] and wm.mem.get("active_job",{}).get("name")=="workshop-guard")),
          Job("industry-screen",725,lambda:screen(wm),exclusive=bool(
              wm.queued[TOWER] and wm.mem.get("active_job",{}).get("name")=="industry-screen"
              and any(dist(wm.pos,r["anchor"])<16 for r in local.get("industry_screens",{}).values())
              and not any(e[1]=="unit" and dist(e[2:4],wm.pos)<44 for e in wm.view.get("enemies",())))),
          Job("prime-post",726,lambda:prime_post(wm),ready=empty,
              exclusive=bool(wm.queued["firearm-magazine"] and wm.mem.get("active_job",{}).get("name")=="prime-post"
                             and any(not rounds(e) and dist(e["pos"],wm.pos)<=10
                                     for e in wm.registry.local(wm.surface,TOWER)))),
          Job("intercept",730 if outpost else 725,lambda:intercept(wm),ready=urgent or outpost),
          Job("weapon",724,lambda:arm(wm,urgent=True,standby=True)),
          Job("passing-ammo",725,lambda:passing_ammo(wm)),
          Job("ammo-stock",725,lambda:reserve_from_bins(wm)),
          Job("field-reload",725,lambda:field_reload(wm)),
          Job("field-post",725,lambda:field_post(wm),exclusive=bool(
              wm.queued[TOWER] and (
                  (wm.mem.get("active_job",{}).get("name")=="field-post"
                   and 0<=wm.tick-local.get("sector_order",{}).get("tick",-1500)<(
                       1500 if local.get("sector_order",{}).get("outpost") else 600)
                   and dist(wm.pos,local["sector_order"]["pos"])<35)
                  or (wm.mem.get("active_job",{}).get("name") in ("field-post","prime-post")
                      and local.get("mine_watch",{}).get("lost",0)>=12
                      and 0<=wm.tick-local["mine_watch"]["tick"]<10800
                      and dist(wm.pos,local["mine_watch"]["pos"])<33))
              and not any(e[1]=="unit" and dist(e[2:4],wm.pos)<36 for e in wm.view.get("enemies",())))),
          Job("save-battery",725,lambda:save_battery(wm)),
          Job("repair-post",723,lambda:critical_post(wm)),
          Job("repair-near",719 if kit_first or rotating else 723,lambda:repair(wm,nearby=True),ready=bool(wm.stock[PACK])),
          Job("ammunition",723 if empty else 721 if rotating else 717,
              lambda:defense.resupply(wm,urgent=True,minimum_only=not urgent,protect_order=building),
              exclusive=urgent and pinned and any(wm.queued[k] for k in MAGAZINES)),
          Job("repair-base",720 if not kit_first else 718,lambda:repair(wm)),
          Job("replacement-armor",731,lambda:replacement(wm),ready=bool(deaths and needs_kit)),
          Job("personal-defense",731 if restore and recovered_armor(wm) else 727 if restore else 722 if kit_first else 718,
              lambda:loadout(wm,emergency=urgent))]
    if "gun-turret" not in wm.done:
        return jobs
    if wm.mem.get("factory_bus"):
        staging = wm.mem.get("active_job",{}).get("name")=="guard-power" and any(
            wm.queued[k] for k in (*MAGAZINES,TOWER,"stone-wall"))
        from faiThink.plan.progress import active_order, builder_focus
        busy=builder_focus(wm) or active_order(wm)
        station=wm.mem["factory_bus"].get("station_guard",{}).get("pos")
        # Two armed positions can cover construction of the AP works.
        # A third gun remains urgent under a direct attack on the plant.
        nearby=bool(station and urgent and dist(attack["pos"],station)<=20)
        minimum=2 if busy and not nearby else 3
        covered=bool(station and sum(rounds(e)>=wm.cfg["reflex"]["ammo_min"]//2
                     and dist(e["pos"],station)<=15 for e in wm.registry.local(wm.surface,TOWER))>=minimum)
        lost_station=bool(station and not any(rounds(e)>=5 and dist(e["pos"],station)<=15
                          for e in wm.registry.local(wm.surface,TOWER)))
        # A raid on a different side of town is not a signal to abandon
        # a distant survey for an optional fifth gun at a protected station.
        defer_extra=building and covered and not nearby
        # The next gun has been paid for and carried to this plant. A
        # lower urgency sector cannot claim it when the craft finishes.
        restoring=bool(station and (wm.queued[TOWER] or wm.stock[TOWER]) and
                       ((dist(wm.pos,station)<=45 and not covered and nearby) or
                        (wm.mem.get("active_job",{}).get("name")=="guard-power" and not covered)))
        priority=723 if lost_station or restoring else 562 if defer_extra else 710 if busy and covered else 721
        if broken_battery(wm):
            priority=724
        jobs.append(Job("guard-power",priority,lambda:guard_station(wm,report),exclusive=staging))
        jobs.append(Job("guard-breach",723,lambda:hold_sector(wm,emergency=True),
                        exclusive=bool(wm.queued[TOWER] and wm.mem.get("active_job",{}).get("name")=="guard-breach")))
        delivering=bool(wm.queued[TOWER] and wm.mem.get("active_job",{}).get("name")=="guard-sector")
        jobs.append(Job("guard-sector",722 if wm.stock[TOWER] or delivering else 716,
                        lambda:hold_sector(wm),exclusive=delivering))
        from faiThink.plan.district import power_damage,rebuilding
        if not power_damage(wm):
            jobs.append(Job("station-screen",725,lambda:rebuild_screen(wm),
                            exclusive=bool(wm.queued["stone-wall"] and
                                           wm.mem.get("active_job",{}).get("name")=="station-screen")))
            cut=any(p.get("reserve_ore")=="iron-ore" and rebuilding(p)
                    for p in wm.registry.projects.values())
            # Never chain a second bulk brick trip onto a protected build
            # window. Finish an order that is already on the way to the wall.
            bringing=wm.queued["stone-wall"] or wm.stock["stone-wall"] or wm.stock["stone-brick"]>=5
            defer_wall=builder_focus(wm) and building and not bringing and not nearby
            jobs.append(Job("shield-posts",719 if cut or defer_wall else 722,lambda:protect_posts(wm),exclusive=bool(
                wm.queued["stone-wall"] and wm.mem.get("active_job",{}).get("name")=="shield-posts")))
        if ("flamethrower" in wm.done and wm.surface=="nauvis" and not wm.mem.get("cargo")
                and wm.mem["factory_bus"].get("oil_connected") and not power_damage(wm)):
            # A single oil-fed pair at the worst breach can keep the next
            # wave from interrupting the builder. Further fronts take turns.
            lines=[p for p in wm.registry.projects.values() if p["kind"]=="flame"
                   and p["surface"]==wm.surface and p.get("front") and p["status"]!="abandoned"]
            from faiThink.plan import firewall
            firewall.verify_repaired(wm,lines)
            running=sum(p["status"]=="running" for p in lines)
            priority=720 if running else 723
            # Spare machine guns from a recalled sortie do not protect an
            # exposed oil trunk. Finish the paid battery during its turn.
            from faiThink.plan.siege import finishable_front
            paid=(wm.stock["flamethrower-turret"] or wm.queued["flamethrower-turret"]
                  or finishable_front(wm,lines))
            if (wm.mem["factory_bus"].get("siege_sites") and not wm.players and not wm.mem.get("shared")
                    and (paid or not wm.stock[TOWER]) and not wm.queued[TOWER] and not wm.mem.get("expedition")
                    and not wm.me.get("remote_view") and wm.complete and wm.fresh("view","inv","world")
                    and not any(e[1]=="unit" and dist(e[2:4],wm.pos)<36 for e in wm.view.get("enemies",()))):
                # Under sustained losses, protect the power plant first.
                # Allow two additional approaches a turn with the builder.
                from faiThink.plan.siege import priority_battery
                if priority_battery(wm):
                    from faiThink.plan.siege import overrun
                    urgent_line=paid and (overrun(wm) or any(p.get("owner")=="self" and
                        p["status"] in ("building","installed","planned","degraded") and not p.get("oil_span")
                        and wm.tick>=p.get("check_after",0) for p in lines))
                    # Leave a full minute in each cycle for other repairs.
                    priority=726 if urgent_line and wm.tick%9000<5400 else 724
                elif running<3 or any(p["status"]=="degraded" for p in lines):
                    priority=723
            from faiThink.plan import fire_crew
            jobs.append(Job("flame-crossfire",727,lambda:fire_crew.crossfire(wm,lines),exclusive=bool(
                wm.queued[TOWER] and wm.mem.get("active_job",{}).get("name")=="flame-crossfire"
                and not any(e[1]=="unit" and dist(e[2:4],wm.pos)<36 for e in wm.view.get("enemies",())))))
            jobs.append(Job("cover-breach",729,lambda:fire_crew.first_gun(wm,lines)))
            claimed=fire_crew.delivery(wm)
            if claimed!="workshop-flame":
                finish=fire_crew.finishing(wm)
                repair_priority=729 if fire_crew.urgent(wm,lines) else 728 if claimed else 727 if finish else 726
                jobs.append(Job("front-repair",repair_priority,lambda:fire_crew.propose(wm,lines),exclusive=finish))
            turn=wm.mem["factory_bus"].get("flank_crew") or {}
            reserved=bool(turn and 0<=wm.tick-turn["start"]<9600)
            jobs.append(Job("flank-crew",726,lambda:fire_crew.reinforce(wm,lines)))
            if not reserved or any(p["status"]!="running" for p in lines):
                jobs.append(Job("frontline",priority,lambda:defense.frontline(wm)))
            if running or wm.mem.get("flame_infill"):
                from faiThink.planners import flame_infill
                from faiThink.plan.siege import overrun
                if wm.mem.get("flame_infill") or (not reserved and wm.stock["flamethrower-turret"] and not overrun(wm)):
                    jobs.append(Job("fill-flame",728 if wm.mem.get("flame_infill") else 724,
                                    lambda:flame_infill.propose(wm)))
            if running:
                from faiThink.plan import workshop_flame
                bringing=bool((wm.stock["flamethrower-turret"] or wm.queued["flamethrower-turret"])
                              and any(p.get("workshop_spur") and p["status"]=="building" for p in lines))
                if claimed!="front-repair":
                    jobs.append(Job("workshop-flame",728 if claimed else 727 if bringing else 726,
                                    lambda:workshop_flame.propose(wm)))
                from faiThink.planners import flame_wing
                if not reserved:
                    jobs.append(Job("extend-flame",725 if wm.stock["flamethrower-turret"] else 724,
                                    lambda:flame_wing.propose(wm,lines)))
                walls=firewall.priority(wm,lines)
                jobs.append(Job("flame-wall",walls,lambda:firewall.propose(wm)))
            from faiThink.planners import mine_flame,flame_spur
            spur=flame_spur.dispatch(wm,lines) or any(flame_spur.active(wm,p) for p in lines)
            onsite=spur or any(p.get("oil_span") and p.get("owner")=="self" and p["surface"]==wm.surface
                       and p["status"] not in ("running","abandoned") and wm.tick>=p.get("check_after",0)
                       and dist(wm.pos,p["source"])<85 for p in lines)
            jobs.append(Job("mine-flame",727 if onsite else 725,lambda:mine_flame.propose(wm),
                            ready=spur or dist(wm.pos,wm.local["base"])>130))
        if "laser-turret" in wm.done:
            from faiThink.plan import laser
            jobs.append(Job("laser-stock",725,lambda:laser.carry(wm)))
            priority=laser.priority(wm)
            # A nearby funded tower only takes one short craft. Do not send
            # the builder away and recall them on every subsequent step.
            jobs.append(Job("laser-support",priority,lambda:laser.reinforce(wm),exclusive=bool(
                priority==725 and wm.queued[laser.LASER]
                and wm.mem.get("active_job",{}).get("name")=="laser-support")))
        from faiThink.skills.magazines import supply_post, priority as ammo_priority
        jobs.append(Job("magazines",ammo_priority(wm),lambda:supply_post(wm)))
    if conflict and (urgent or routine):
        # A covered starter site can wait for more guns. Never requisition
        # the last drill or boiler's plates for a second or third turret.
        covered = (starter and attack and attack.get("pos") and any(
            rounds(e)>=wm.cfg["reflex"]["ammo_min"] and dist(e["pos"],attack["pos"])<=15
            for e in wm.registry.local(wm.surface,TOWER)))
        jobs.append(Job("breach",711,lambda:defense.reinforce(wm,report),ready=not covered))
    if routine:
        jobs.extend([Job("ammunition-patrol",705,lambda:defense.resupply(wm)),
                     Job("arsenal",697,lambda:restock(wm),ready=BLACK in wm.done),
                     Job("preparedness",695,lambda:supplies(wm)),
                     Job("rebuild-guards",675,lambda:restored(wm,report))])
    if building and (conflict or local.get("staging_raid") or local.get("breaches")) and not wm.mem.get("cargo"):
        from faiThink.planners import raids
        staging=local.get("staging_raid")
        jobs.append(Job("short-sortie",726,lambda:raids.stage(wm),exclusive=bool(
            staging and wm.tick-staging["start"]<7200 and wm.queued and
            wm.mem.get("active_job",{}).get("name")=="short-sortie" and raids.allowed(wm))))
    if conflict and not wm.mem.get("cargo"):
        jobs.append(Job("counterattack",694,lambda:sortie.depart(wm,report),ready=routine))
    if urgent and not starter and not routine and "flamethrower" in wm.done:
        jobs.extend([Job("engine-stock",654,lambda:engine_pickup(wm)),
                     Job("flame-defense",653,lambda:defense.firewall(wm,report))])
    if routine and (conflict or GREEN in wm.done):
        jobs.extend([Job("engine-stock",654,lambda:engine_pickup(wm),ready="flamethrower" in wm.done),
                     Job("flame-defense",653,lambda:defense.firewall(wm,report),ready="flamethrower" in wm.done),
                     Job("perimeter",651,lambda:perimeter(wm,report)),
                     Job("fishing",646,lambda:fish(wm),ready=wm.stock["raw-fish"]<wm.cfg["reflex"]["raid_fish"]),
                     Job("patrol",641,lambda:defense.watch(wm,expand=bool(wm.mem.get("factory_bus"))))])
    if not urgent:
        # Let factory (570), bootstrap (590) and opening (510) claim the
        # next batch before routine patrols can touch inventory or furnaces.
        for job in jobs:
            # The alert often ends while the worker is already laying out
            # the oil pipe. Keep an in-flight or overrun front funded.
            if job.name=="front-repair" and job.priority>=728:
                continue
            if job.name not in ("cover-breach","workshop-flame","flank-crew","workshop-guard","short-sortie","mine-flame","military-research","frontline","flame-wall","fill-flame","extend-flame","field-post","industry-screen","prime-post","weapon","field-reload","passing-ammo","ammo-stock","save-battery","repair-post","repair-near","repair-base","ammunition","personal-defense","replacement-armor","guard-power","guard-breach","guard-sector","magazines","shield-posts","station-screen","laser-stock","laser-support"):
                job.priority = min(job.priority, 490)
    return jobs
