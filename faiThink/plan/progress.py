"""Track actual campaign gains independently of maintenance and repeated actions."""
from math import dist

from faiThink.skills.base import walk

AFTER = 75 * 60
MAINTENANCE = {"repair-pack", "firearm-magazine", "piercing-rounds-magazine",
               "uranium-rounds-magazine", "gun-turret", "stone-wall"}
INFRASTRUCTURE = {"defense", "wall", "storage", "relay"}


def evidence(wm):
    """Only count sites with placement receipts, completed science and real craft progress."""
    count = sum(len(p.get("confirmed", ())) for p in wm.registry.projects.values()
                if p["surface"] == wm.surface and (p["kind"] not in INFRASTRUCTURE
                    or (p["kind"]=="relay" and p["id"].startswith("well-1-relay-"))))
    return dict(placed=count, stages=len(wm.mem["finished"]), science=len(wm.mem.get("research", ())),
                launches=wm.mem.get("launched", 0))


def dispatch_due(wm,bus):
    """Reserve a planning pass between completed sites even while labs are active."""
    if (wm.mem.get("goal")!="auto" or wm.surface!="nauvis" or bus.get("surface")!=wm.surface
            or "blue" not in bus.get("stages",{}) or bus.get("installed") is None
            or wm.mem.get("expedition") or wm.mem.get("cargo") or wm.me.get("remote_view")):
        return False
    last=max(bus["installed"],bus.get("expansion_check",0))
    return wm.tick-last>=2700


def builder_focus(wm):
    bus=wm.mem.get("factory_bus",{})
    return bus.get("surface")==wm.surface and (
        wm.tick<bus.get("build_until",0) or dispatch_due(wm,bus))


def survey_in_progress(bus):
    return any(bus.get(key) for key in ("infill_order","metal_crew","regional_crew","mine_crew","silo_crew"))


def active_order(wm, job="factory"):
    """A fresh action on this specific site can finish before a routine patrol."""
    current=wm.mem.get("active_job",{})
    if current.get("name")!=job or not 0<=wm.tick-current.get("last",-1800)<1800:
        return False
    bus=wm.mem.get("factory_bus",{})
    if job=="factory" and bus.get("surface")==wm.surface and survey_in_progress(bus):
        return True
    site=wm.registry.projects.get(bus.get("current"))
    return bool(site and site.get("surface")==wm.surface and
                site.get("status") in ("building","planned","degraded"))


def waiting_for_order(wm, job="factory"):
    """Only hold the builder if a requested part is actually in the live queue."""
    if not wm.queued or not active_order(wm,job):
        return False
    bus=wm.mem["factory_bus"]
    if job=="factory" and bus.get("infill_order"):
        return any(wm.queued[item] for item in bus["infill_order"]["kit"])
    site=wm.registry.projects.get(bus.get("current"),{})
    if (job in ("repair-supply","finish-outpost") and site.get("installed") and site.get("owner")=="self"
            and site.get("kind")=="belt-mine" and not wm.players and not wm.mem.get("shared")
            and dist(wm.local["base"],wm.pos)>100):
        # A short field craft bypasses depot shopping. During that one
        # craft, a second project must not carry the order back to town.
        from faiThink.core.registry import slot_key,position
        for r in site.get("parts",()):
            if wm.queued[r["item"]] and dist(wm.pos,position(r))<52:
                key=slot_key(wm.surface,position(r))
                if (site.get("confirmed",{}).get(key)==r["item"] and key not in wm.registry.owned
                        and key not in site.get("dry_slots",{})):
                    return True
    return job!="finish-outpost" and any(wm.queued[item] for item in site.get("shopping",()))


def launch_work(wm,bus):
    """Keep the build clock while refits and material collection precede a new survey."""
    if (wm.mem.get("goal")!="auto" or wm.surface!="nauvis" or bus.get("surface")!=wm.surface
            or not bus.get("oil_connected") or "blue" not in bus.get("stages",{})
            or wm.mem.get("expedition") or wm.mem.get("cargo") or wm.me.get("remote_view")
            or wm.players or wm.mem.get("shared") or not wm.registry.projects.get(
                "bus-chemical-science-pack",{}).get("produced_tick")):
        return False
    from faiThink.plan.space_program import work_order
    for stage,tech in work_order(wm):
        if stage not in bus["stages"]:
            return tech in wm.done
    return False


def pending_construction(wm, bus):
    """Include the mandatory pickup built by extensions outside the belt jobs."""
    if survey_in_progress(bus) or dispatch_due(wm,bus) or launch_work(wm,bus):
        return True
    stages = bus.get("stages", {})
    # The pickup and the next survey are proposed on separate scheduler passes.
    if wm.mem.get("goal") == "auto":
        if "kiln" in stages and "second" not in stages:
            return True
        if "second" in stages and "blue" not in stages and "oil-gathering" in wm.done:
            well = wm.registry.projects.get("well-1", {})
            if well.get("status") != "running" or {"oil-processing", "automation-2", "engine"} <= wm.done:
                return True
    if any(stage in bus.get("survey_origin", {}) or stage in bus.get("survey", {})
           for stage in ("kiln", "second", "blue") if stage not in stages):
        return True
    if bus.get("launch_phase"):
        from faiThink.plan.space_program import work_order, lab_order
        if bus.get("launch_phase")=="M4.5" and lab_order(wm):
            return True
        for stage, tech in work_order(wm):
            if stage not in stages:
                if tech in wm.done and stage in bus.get("survey_origin", {}):
                    return True
                break
    pickups = [pid for pid in wm.registry.projects if pid.startswith("bus-pickup-")]
    for pid in (*bus["jobs"], "bus-metals", *pickups):
        project = wm.registry.projects.get(pid)
        if project and project.get("surface") == wm.surface and (
                project.get("status") in ("planned", "building", "degraded") or project.get("shopping")):
            return True
    return False


def held_attacks(wm):
    """Confirm that the active alert ended with an armed, healthy defence still standing."""
    from faiThink.core.registry import slot_key
    from faiThink.skills.military import TOWER,rounds
    hits=[a for a in wm.local.get("attacks",()) if 0<=wm.tick-a["tick"]<1500]
    if not hits or max(a["tick"] for a in hits)<wm.mem.get("under_attack",0):
        return False
    for a in hits:
        if a.get("lost") or not a.get("pos") or a.get("name") not in (TOWER,"laser-turret","flamethrower-turret"):
            return False
        e=wm.registry.owned.get(slot_key(wm.surface,a["pos"]))
        if (not e or e.get("name")!=a["name"] or e.get("last",0)<a["tick"]
                or not e.get("max_health") or e.get("health",0)<.74*e["max_health"]
                or wm.registry.projects.get(e["project"],{}).get("owner")!="self"
                or (a["name"]==TOWER and rounds(e)<6)
                or (a["name"]=="laser-turret" and e.get("status")!="working")
                or (a["name"]=="flamethrower-turret" and not any(
                    name in ("crude-oil","light-oil","heavy-oil") and amount>=30
                    for name,amount,*_ in e.get("fluid",())))
                or any(v[1]=="unit" and dist(v[2:4],a["pos"])<36 for v in wm.view.get("enemies",()))):
            return False
    return True


def production_shift(wm,bus):
    """Keep 90s of a quiet two-minute cycle for the next launch workshop."""
    if not launch_work(wm,bus):
        return False
    # Only a defended, producing factory can reduce routine patrol time.
    # Game time keeps a controller restart from resetting the cycle.
    started=wm.registry.projects["bus-chemical-science-pack"]["produced_tick"]
    if (wm.tick<started or (wm.tick-started)%7200>=5400
            or (wm.tick-wm.mem.get("under_attack",-1500)<1500 and not held_attacks(wm))
            or not wm.fresh("inv","world","view") or not any(p.get("kind")=="flame"
                and p.get("owner")=="self" and p.get("surface")==wm.surface and p.get("status")=="running"
                for p in wm.registry.projects.values())):
        return False
    from faiThink.skills.military import TOWER,rounds
    for gun in wm.registry.local(wm.surface,TOWER):
        if (dist(wm.pos,gun["pos"])<32 and (rounds(gun)<2 or
                (gun.get("health") is not None and gun["health"]<.4*(gun.get("max_health") or 400)))):
            return False
    return True


def priority_window(wm,bus):
    """Combine the normal build cycle with recovery after missed shifts."""
    if ("blue" not in bus.get("stages",{})
            or wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or wm.mem.get("expedition") or wm.mem.get("cargo") or wm.stock["gun-turret"]
            or wm.queued["gun-turret"] or wm.mode!="normal" or not wm.complete
            or any(u[1]=="unit" and dist(wm.pos,u[2:4])<=36 for u in wm.view.get("enemies",()))):
        return False
    if not 0<bus.get("build_shift",0)-wm.tick<=3600 and not production_shift(wm,bus):
        return False
    from faiThink.plan.district import power_damage
    if power_damage(wm) or (any(0<=wm.tick-a["tick"]<1500 for a in wm.local.get("attacks",()))
                            and not held_attacks(wm)):
        return False
    # A newly installed post still has to receive ammunition. General
    # patrols and rebuilding the next layer can wait for this shift.
    from faiThink.skills.military import TOWER,rounds
    return not any(dist(wm.pos,e["pos"])<15 and not rounds(e) for e in wm.registry.local(wm.surface,TOWER))


def survey_window(wm,bus,*,mining=False):
    """A hit on a defended building far away must not invalidate a field survey."""
    from faiThink.plan.district import power_damage
    from faiThink.planners.regional import MAX_AGE
    crew=bus.get("mine_crew" if mining else "metal_crew")
    # Travel to the seam precedes the first reading. Each actual scan
    # still expires individually after MAX_AGE.
    lifetime=2*MAX_AGE
    if (not crew or not 0<=wm.tick-crew.get("started",wm.tick-lifetime)<lifetime
            or wm.mem.get("goal")!="auto" or wm.surface!="nauvis" or not bus.get("oil_connected")
            or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or wm.mem.get("cargo") or wm.mem.get("expedition") or wm.mode!="normal"
            or not wm.complete or not wm.fresh("view","inv","self","world") or power_damage(wm)
            # A spare gun on the belt is useful on a survey, especially
            # after withdrawing from a sortie. Only active duty takes precedence.
            or wm.local.get("sortie") or wm.local.get("staging_raid") or wm.queued["gun-turret"]
            or any(e[1]=="unit" and dist(e[2:4],wm.pos)<45 for e in wm.view.get("enemies",()))):
        return False
    recent=[a for a in wm.local.get("attacks",()) if 0<=wm.tick-a["tick"]<1500]
    if any(a.get("lost") or not a.get("pos") or dist(a["pos"],wm.pos)<70 for a in recent):
        return False
    from faiThink.skills.military import TOWER,rounds
    return not any(dist(wm.pos,e["pos"])<20 and not rounds(e) for e in wm.registry.local(wm.surface,TOWER))


def regional_quarry(wm,bus,p):
    """Reserve a turn between railway deliveries when the last local drill is drying up."""
    if (not p.get("regional_mine") or p.get("rail_project") or p.get("ore_source")
            or p.get("reserve_ore")!="stone" or p.get("resource")!="stone"
            or p.get("owner")!="self" or p.get("surface")!=wm.surface
            or p.get("status") not in ("building","planned","degraded") or p.get("installed") is not None
            or wm.tick<p.get("kiln_retry",0)):
        return False
    if (bus.get("current")==p["id"] and dist(wm.pos,p["regional_mine"])<=90 and
            0<=wm.tick-p.get("kiln_clock",{}).get("tick",-5400)<5400):
        return True
    local={k for k in bus["jobs"] if k in ("bus-mine-stone","bus-expand-stone")
           or wm.registry.projects[k].get("reserve_ore")=="stone" and k!=p["id"]
           and wm.registry.projects[k].get("installed") is not None}
    seen=[e for e in wm.registry.local(wm.surface,"electric-mining-drill") if e["project"] in local]
    dry=sum(e.get("status")=="no_minable_resources" for e in seen)
    if not dry or len(seen)-dry>1:
        return False
    from faiThink.plan.rail_reserve import duty
    return bool(dry==len(seen) or not duty(wm,bus))


def resume_quarry(wm,p):
    """A partly installed local quarry is still useful after its first turn expires."""
    if (p.get("kind")!="belt-mine" or p.get("transport")!="belt"
            or p.get("id") not in wm.mem["factory_bus"].get("jobs",()) or not p.get("parts")
            or wm.tick<p.get("kiln_retry",0)):
        return False
    if p.get("regional_mine"):
        return regional_quarry(wm,wm.mem["factory_bus"],p)
    from faiThink.core.registry import position,slot_key
    installed=sum(1 for row in p["parts"] if (e:=wm.registry.owned.get(slot_key(wm.surface,position(row))))
                  and e["project"]==p["id"] and row["item"]==e["name"])
    if installed*2<len(p["parts"]):
        return False
    starters=[e for e in wm.registry.local(wm.surface,"electric-mining-drill")
              if e["project"]=="bus-mine-stone"]
    return (bool(starters) and all(e.get("status")=="no_minable_resources" for e in starters)
            or any(e["project"]=="bus-stone-brick" and e["name"].endswith("-furnace")
                   and e.get("status")=="no_ingredients" and 0<=wm.tick-e.get("last",-18000)<18000
                   for e in wm.registry.local(wm.surface)))


def kiln_duty(wm,bus):
    """Keep a short stone infill separate from an older, unpaid remote coal mine."""
    if ("kiln" not in bus.get("stages",{}) or wm.surface!="nauvis" or wm.mem.get("goal")!="auto"
            or not bus.get("oil_connected") or bus.get("mine_crew") or bus.get("metal_crew")
            or bus.get("silo_crew") or bus.get("regional_crew")
            or survey_in_progress(bus) or wm.tick<bus.get("recheck",{}).get("stone",0)
            or not safe_shift(wm,bus) or workshop_shift(wm,bus) or expansion_shift(wm,bus)):
        return False
    from faiThink.plan.feed_repair import replacement
    if dist(wm.pos,wm.local["base"])>=135:
        site=wm.registry.projects.get(bus.get("current"),{})
        if (not site.get("regional_mine") or dist(wm.pos,site["regional_mine"])>90
                or not resume_quarry(wm,site)):
            return False
    pending=any(p.get("reserve_ore")=="stone" and p.get("owner")=="self"
                and p.get("surface")==wm.surface and not p.get("installed")
                and p.get("status") in ("planned","building","degraded")
                and (0<=wm.tick-p.get("created_tick",wm.tick)<7200 or resume_quarry(wm,p))
                for p in wm.registry.projects.values())
    if pending or replacement(wm,"stone") is not None:
        return True
    from faiThink.plan.feed_repair import deposits,links
    from faiThink.plan.regional import need_remote, deposits as options, STONE_MIN
    from faiThink.core.registry import position
    if wm.tick<bus.get("remote_retry",{}).get("stone",0):
        return False
    groups=list(deposits(wm,"stone"))
    return bool(len(groups)==1 and len(groups[0])>=4 and need_remote(wm,"stone",groups)==0
                and options(wm,"stone",[position(r) for r in links(wm,"stone",0)],STONE_MIN))


def mine_priority(wm,bus):
    """A confirmed supply deficit must not wait forever behind routine patrols."""
    if survey_window(wm,bus,mining=True):
        return 725
    if not bus or not bus.get("oil_connected") or wm.mem.get("goal")!="auto":
        return 720
    if crew:=bus.get("mine_crew"):
        # Drop an expired travel order promptly. A fresh survey still
        # has to qualify below and recheck every observed frame.
        from faiThink.planners.regional import MAX_AGE
        if not 0<=wm.tick-crew.get("started",wm.tick)<2*MAX_AGE:
            return 725
        return 721
    if not safe_shift(wm,bus) or bus.get("regional_crew") or bus.get("metal_crew") or bus.get("silo_crew"):
        return 720
    from faiThink.plan.feed_repair import deposits
    from faiThink.plan.regional import need_remote
    from faiThink.plan.rail_reserve import duty
    from faiThink.plan.feed_repair import coal_relief
    if coal_relief(wm,bus):
        return 726
    if kiln_duty(wm,bus) or duty(wm,bus):
        return 725
    for ore in ("iron-ore","copper-ore","coal"):
        if wm.tick<max(bus.get("remote_retry",{}).get(ore,0),bus.get("recheck",{}).get(ore,0)):
            continue
        groups=list(deposits(wm,ore))
        if groups and need_remote(wm,ore,groups) is not None:
            return 724
    return 720


def field_window(wm,bus):
    """Keep a paid remote line moving through distant hits on intact fortifications."""
    site=wm.registry.projects.get(bus.get("current"),{})
    if (site.get("status")!="building" or site.get("installed") or len(site.get("parts",()))<80
            or site.get("surface")!=wm.surface or site.get("owner")!="self" or site.get("transport")!="belt"
            or site.get("id") not in bus.get("jobs",()) or not site.get("stage","").startswith("regional-")
            or not launch_work(wm,bus) or wm.mode!="normal" or not wm.complete
            or not wm.fresh("inv","self","world","view") or wm.stock["gun-turret"] or wm.queued["gun-turret"]
            or not site.get("field_departure") or site["field_departure"]>wm.tick
            or any(a[1]=="unit" and dist(a[2:4],wm.pos)<48 for a in wm.view.get("enemies",()))):
        return False
    from faiThink.plan.district import power_damage
    from faiThink.skills.military import rounds,TOWER
    if (power_damage(wm) or any(dist(e["pos"],wm.pos)<25 and rounds(e)<2
            for e in wm.registry.local(wm.surface,TOWER))):
        return False
    recent=[a for a in wm.local.get("attacks",()) if 0<=wm.tick-a["tick"]<1500]
    if not recent and wm.tick-wm.mem.get("under_attack",-1500)<1500:
        return False
    if any(a.get("lost") or a.get("name") not in (TOWER,"flamethrower-turret","stone-wall","laser-turret")
           or not a.get("pos") or dist(a["pos"],wm.pos)<70 for a in recent):
        return False
    from faiThink.core.registry import slot_key,position
    # A loaded trip across the 3-4 survey windows of a regional line
    # can take longer than a normal production shift. Include the return
    # from a required ammo or rescue detour. Only actual placements renew it.
    paid=False
    recent_work=wm.tick-site["field_departure"]<4500
    belts=wm.stock["transport-belt"]
    for row in site["parts"]:
        key=slot_key(wm.surface,position(row))
        e=wm.registry.owned.get(key)
        if e and e["project"]==site["id"] and 0<=wm.tick-e.get("first",-9000)<9000:
            recent_work=True
        elif not e and row["item"]=="transport-belt" and key not in site.get("dry_slots",{}):
            paid=belts>0
        if paid and recent_work:
            return True
    return False


def workshop_order(wm,bus):
    """The first real, unfinished launch workshop, including its incoming belts."""
    if wm.mem.get("goal")!="auto" or "blue" not in bus.get("stages",{}):
        return []
    from faiThink.plan.space_program import WORKS,LAB_WORKS
    from faiThink.planners.industry_bus import CPU_GREEN
    from faiThink.planners.nauvis_metals import LINES,HULL_STEEL
    from faiThink.planners.blue_iron import STAGE as BLUE_IRON
    metals=["regional-"+item for item in LINES]
    from faiThink.plan.fuel_balance import STAGE as GAS_RECOVERY
    from faiThink.planners.circuit_feeds import STAGES as CIRCUIT_FEEDS
    for stage in ("rocket",BLUE_IRON,*CIRCUIT_FEEDS,*metals,HULL_STEEL,CPU_GREEN,GAS_RECOVERY,*(s for s,_ in (*WORKS,*LAB_WORKS))):
        rows=[wm.registry.projects[pid] for pid in bus["stages"].get(stage,())
              if pid in wm.registry.projects]
        open_rows=[p for p in rows if p.get("owner")=="self" and p.get("surface")==wm.surface
                   # Attacks mark even a half-built conveyor as degraded.
                   # Only the first installation completes this work order.
                   and p.get("installed") is None and p.get("status") in ("planned","building","degraded")
                   and p.get("transport")=="belt" and p.get("parts")]
        if open_rows:
            return open_rows
    return []


def conveyor(site):
    # Some stage-specific feeder links are registered as districts. Their
    # bill tells them apart from a whole assembly or chemical workshop.
    return (site.get("kind")=="belt-line" or site.get("kind")=="district"
            and "-link-" in site.get("id","") and bool(site.get("parts"))
            and all(r["item"].endswith(("transport-belt","underground-belt","splitter"))
                    for r in site["parts"]))


def paid_link(wm,bus,site):
    """An already started factory belt with its last batch in the backpack."""
    from collections import Counter
    from faiThink.core.registry import position,slot_key
    if (not conveyor(site) or site.get("installed") or site.get("owner")!="self"
            or site.get("transport")!="belt" or site.get("surface")!=wm.surface
            or site.get("id")!=bus.get("current") or len(site.get("parts",()))<40
            or not wm.complete or not wm.fresh("inv","view","world","self")):
        return False
    need=Counter()
    placed=0
    for r in site["parts"]:
        key=slot_key(wm.surface,position(r))
        e=wm.registry.owned.get(key)
        if e:
            if e.get("project")!=site["id"] or e.get("name")!=r["item"]:
                return False
            placed+=1
        elif key not in site.get("dry_slots",{}):
            need[r["item"]]+=1
    return bool(placed and 0<need.total()<=36 and not need-wm.stock)


def field_progress(wm,bus,site,clock):
    """Let a loaded survey-to-mine trip finish while the actual distance is shrinking."""
    from faiThink.core.registry import position,slot_key
    silo=site.get("stage")=="rocket-silo" and site.get("kind")=="district"
    regional=site.get("stage","").startswith("regional-") and site.get("field_departure")
    if (bus.get("current")!=site["id"] or not 0<clock.get("until",0)-wm.tick<=2100
            or not wm.complete or not wm.fresh("inv","view","world","self")):
        return
    # Returning from an alarm may take the entire window. Credit only
    # movement toward a paid mark while actually assigned to its factory.
    if not (silo or regional and dist(wm.pos,wm.local["base"])>=95 or
            wm.mem.get("active_job",{}).get("name")=="factory" and paid_link(wm,bus,site)):
        return
    pending=[r for r in site["parts"] if (key:=slot_key(wm.surface,position(r))) not in wm.registry.owned
             and key not in site.get("dry_slots",{})]
    stock=wm.stock
    if not pending or not any(stock[r["item"]] or wm.queued[r["item"]] for r in pending):
        return
    distance=min(dist(wm.pos,position(r)) for r in pending)
    # A failed walk, patrol loop or stationary crafting cannot keep extending
    # the clock. Only placements reset the maximum extra travel time.
    if distance>clock.get("closest",float("inf"))-8:
        return
    clock["closest"]=distance
    end=clock.setdefault("extra_until",wm.tick+6300)
    clock["until"]=max(clock["until"],min(wm.tick+2400,end))


def finish_batch(wm,bus,site,clock):
    """A recent placement may buy one short extension to finish the kit in hand."""
    from collections import Counter
    from faiThink.core.registry import position,slot_key
    # A placement started at the shift boundary may not be confirmed
    # until the following observation. Keep the last few inserters with
    # their silo if they are already in hand, before another job takes over.
    remaining=clock.get("until",0)-wm.tick
    recent=(-300<=remaining<=0 and clock.get("until") and
            wm.mem.get("active_job",{}).get("name")=="factory")
    if (clock.get("finished_shift") or not (recent or 0<remaining<=900)
            or bus.get("current")!=site["id"] or not (site.get("kind")=="silo" or conveyor(site))
            or not wm.complete or not wm.fresh("view","world","inv","self")):
        return
    pending=[r for r in site["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned]
    if (not pending or len(pending)>36 or any(dist(position(r),wm.pos)>42 for r in pending)
            or Counter(r["item"] for r in pending)-wm.stock):
        return
    clock.update(until=wm.tick+2400,finished_shift=True)


def workshop_delivery(wm,step):
    """Complete an active shopping leg using verified receipts, with a hard shift limit."""
    bus=wm.mem.get("factory_bus",{})
    clock=bus.get("workshop_clock",{})
    pid=clock.get("site")
    if (not pid or bus.get("current")!=pid or wm.surface!="nauvis" or wm.players or wm.mem.get("shared")
            or wm.mem.get("active_job",{}).get("name")!="factory"
            or not -600<=clock.get("until",0)-wm.tick<=2100 or clock.get("batch_end",0)<=wm.tick):
        return
    site=wm.registry.projects.get(pid,{})
    port=step.project=="robot-port-1" and site.get("district")=="space-platform-foundation"
    if (not (port or step.project==pid) or site.get("installed") or site.get("owner")!="self"
            or site.get("transport")!="belt" or site.get("surface")!=wm.surface):
        return
    if step.name=="walk_to":
        order=step.expect.get("pickup_order") or step.expect.get("workshop_source")
        if not order or not order.get("source") or not order.get("unit"):
            return
        from faiThink.core.registry import slot_key,contents
        source=wm.registry.owned.get(slot_key(wm.surface,order["source"]),{})
        available=max(contents(source,k)[order["item"]] for k in ("items","output"))
        if (source.get("unit")!=order["unit"] or available<order["minimum"]
                or wm.registry.projects.get(source.get("project"),{}).get("owner")!="self"):
            return
        # Retracing the same stretch cannot keep the shift alive.
        key=str(order["unit"])
        approach=clock.setdefault("delivery_distance",{})
        gap=dist(wm.pos,order["source"])
        if gap>approach.get(key,float("inf"))-5:
            return
        approach[key]=gap
    elif step.name not in ("take","insert","place","craft","place_blueprint","import_blueprint"):
        return
    elif not port and step.name=="place":
        return
    end=min(wm.tick+2100,clock["batch_end"])
    if end>clock["until"]:
        clock.update(until=end,retry=max(clock.get("retry",0),end+1800))


def workshop_clock(wm,bus):
    """Rebuilding a lost belt or a new guard post never counts towards launch construction."""
    order=workshop_order(wm,bus)
    if not order:
        bus.pop("workshop_clock",None)
        if launch_work(wm,bus):
            bus.setdefault("dispatch_since",wm.tick)
        else:
            bus.pop("dispatch_since",None)
        return
    bus.pop("dispatch_since",None)
    site=order[0]
    clock=bus.get("workshop_clock",{})
    marks=len(site.get("confirmed",{}))
    if clock.get("site")!=site["id"] or clock.get("last",0)>wm.tick:
        start=max(wm.tick-7200,min(wm.tick,site.get("created_tick",wm.tick)))
        # Consecutive taps, branches and machines belong to one order.
        # A transition must not send the worker back to town for one pass.
        old=wm.registry.projects.get(clock.get("site"),{})
        batch=old.get("stage") and old.get("stage")==site.get("stage")
        if batch and old.get("installed") is not None and 0<clock.get("until",0)-wm.tick<=4200:
            clock.update(site=site["id"],marks=marks,last=wm.tick,credit=marks)
            clock.pop("closest",None)
            clock.pop("extra_until",None)
            return
        clock=bus["workshop_clock"]=dict(site=site["id"],marks=marks,last=start)
    if marks>clock["marks"]:
        # A long line used to lose most of its window to the trip back from
        # an alarm. Buy time only with *new* receipts on the active order.
        # Never count walking, shopping, repeated repairs or an unrelated job.
        end=clock.get("until",0)
        if (0<end-wm.tick<=3000 and len(site["parts"])>=40 and marks<len(site["parts"])
                and bus.get("current")==site["id"] and clock.get("batch_end")
                and marks-clock.get("credit",marks)>=8 and not site.get("field_departure")
                and wm.mem.get("active_job",{}).get("name")=="factory"):
            clock["until"]=max(end,min(wm.tick+3900,clock["batch_end"]))
            clock["retry"]=max(clock.get("retry",0),clock["until"]+2400)
            clock["credit"]=marks
        finish_batch(wm,bus,site,clock)
        clock.update(marks=marks,last=wm.tick)
        clock.pop("closest",None)
        clock.pop("extra_until",None)
    field_progress(wm,bus,site,clock)
    # A bounded shift can finish several successive placements. A blocked
    # or unaffordable workshop must still leave time for its upstream repairs.
    if wm.tick-clock["last"]>=5400 and wm.tick>=clock.get("retry",0):
        clock.update(until=wm.tick+4200,retry=wm.tick+7200,batch_end=wm.tick+9000,credit=marks)
        clock.pop("delivery_distance",None)
        clock.pop("finished_shift",None)
        clock.pop("closest",None)
        clock.pop("extra_until",None)


def safe_shift(wm,bus,*,transit=False,finishing=False,workshop=False):
    """Distant repairs can wait. Never walk out of a live local fight."""
    # Brief mirror lag immediately after a placement should not dispatch
    # a paid crew across the factory and then straight back. Each action
    # still needs the normal fresh frames and its own verification.
    from faiThink.plan.workshop_guard import sheltered,shielded_receipt
    from faiThink.plan.director import packing
    finishing=finishing or (transit and workshop and "launch" in getattr(wm,"commanded",()) and bool(packing(wm)))
    grace=(finishing and wm.mode=="caution" and wm.lag<2*wm.cfg["reflex"]["lag_caution_ticks"]
           and wm.fresh("self") and wm.me.get("health",0)>=.8*wm.me.get("max_health",250)
           and not any(u[1]=="unit" and dist(wm.pos,u[2:4])<64 for u in wm.view.get("enemies",())))
    if (wm.surface!="nauvis" or wm.players
            or wm.mem.get("shared") or wm.me.get("remote_view") or not (wm.mode=="normal" or grace)
            or not wm.complete or not wm.fresh("inv","view","world") or not bus.get("oil_connected")
            or wm.mem.get("expedition") or wm.mem.get("cargo") or wm.local.get("sortie")
            or wm.local.get("staging_raid") or wm.queued["gun-turret"] or wm.queued["laser-turret"]
            or (any(u[1]=="unit" and dist(wm.pos,u[2:4])<42 for u in wm.view.get("enemies",()))
                and not (workshop and sheltered(wm,bus))) or
            (any(0<=wm.tick-a["tick"]<1200 and dist(wm.pos,a.get("pos") or wm.pos)<55
                 for a in wm.local.get("attacks",()))
             and not (workshop and transit and shielded_receipt(wm,bus)))):
        return False
    from faiThink.plan.district import power_damage
    from faiThink.skills.military import rounds,TOWER
    from faiThink.plan.director import live_grid
    if (power_damage(wm) and not (workshop and transit and live_grid(wm,"launch"))) or not transit and any(dist(wm.pos,g["pos"])<25 and rounds(g)<2
                                              for g in wm.registry.local(wm.surface,TOWER)):
        return False
    return True


def oil_team(wm,bus):
    """Keep a fully equipped crew at a surveyed infill until the header is built."""
    from collections import Counter
    from faiThink.core.registry import position,slot_key
    from faiThink.plan.petroleum import PID
    site=wm.registry.projects.get(PID)
    if (not site or site["status"] not in ("building","planned","degraded") or site.get("installed")
            or PID not in bus.get("jobs",()) or site.get("owner")!="self" or site["surface"]!=wm.surface
            or wm.mem.get("goal")!="auto" or not safe_shift(wm,bus)):
        return
    last=site["created_tick"]
    need=Counter()
    for row in site["parts"]:
        if e:=wm.registry.owned.get(slot_key(wm.surface,position(row))):
            if e["project"]!=PID:
                return
            last=max(last,e["first"])
        else:
            need[row["item"]]+=1
    if 0<=wm.tick-last<10800 and not need-wm.stock-wm.queued:
        return site


def expansion_shift(wm,bus):
    """A new survey needs a turn even if a different belt breaks every minute."""
    if order:=bus.get("infill_order"):
        # Keep an oilfield kit together even when the plant is damaged.
        # Only a committed crew travelling or collecting its actual parts
        # gets this time. The controller still expires the order separately.
        if (safe_shift(wm,bus) and launch_work(wm,bus) and not workshop_order(wm,bus)
                and 0<=wm.tick-order.get("created",-36000)<36000
                and (not wm.queued or any(wm.queued[item] for item in order["kit"]))):
            return True
    if bus.get("metal_crew") or bus.get("silo_crew"):
        from faiThink.planners.regional import MAX_AGE
        crew=bus.get("metal_crew") or bus["silo_crew"]
        # Keep successive views of a single route within their shelf life.
        return (crew.get("dispatched") and 0<=wm.tick-crew["started"]<2*MAX_AGE
                and safe_shift(wm,bus) and launch_work(wm,bus))
    age=wm.tick-bus.get("dispatch_since",wm.tick)
    if (age<3600 or (age-3600)%9000>=5400 or survey_in_progress(bus)
            or wm.queued or dist(wm.pos,wm.local["base"])>145
            or wm.me.get("health",0)<.8*wm.me.get("max_health",250)):
        return False
    return launch_work(wm,bus) and safe_shift(wm,bus) and not workshop_order(wm,bus)


def workshop_shift(wm,bus):
    """Permit work through distant damage, keeping emergency and power jobs first."""
    clock=bus.get("workshop_clock",{})
    if not 0<clock.get("until",0)-wm.tick<=4200:
        return False
    site=wm.registry.projects.get(clock["site"],{})
    finishing=(wm.mode=="caution" and wm.mem.get("active_job",{}).get("name")=="factory"
               and 0<=wm.tick-clock.get("last",-720)<720 and paid_link(wm,bus,site))
    if not safe_shift(wm,bus,finishing=finishing,workshop=site.get("id") in bus.get("stages",{}).get("space-platform-foundation",())):
        return False
    if dist(wm.pos,wm.local["base"])>135 and not site.get("stage","").startswith("regional-"):
        # Large refineries can straddle the original home radius. Continue
        # inside the active worksite without extending a shift on travel.
        from faiThink.core.registry import position
        if (bus.get("current")!=site.get("id") or site.get("owner")!="self"
                or site.get("surface")!=wm.surface
                or (not conveyor(site) and site.get("stage") not in ("solid-fuel-recovery","rocket-silo"))
                or not any(dist(wm.pos,position(row))<24 for row in site["parts"])):
            return False
    return (site.get("status") in ("planned","building","degraded") and site.get("installed") is None
            and bool(workshop_order(wm,bus)))


def construction_priority(wm,*,disconnected=False,surveying=False):
    """Give the protected minute priority over far-away routine repairs."""
    bus=wm.mem.get("factory_bus",{})
    from faiThink.plan import siege
    if expansion_shift(wm,bus):
        # An equally ranked, several-hundred-tile ore belt can keep the
        # previous job indefinitely. Give an overdue survey a single turn.
        if bus.get("silo_crew") or wm.tick-max(bus.get("dispatch_since",wm.tick),
                                              bus.get("expansion_check",0))>=7200:
            return 726
        return 725
    if workshop_shift(wm,bus):
        # An assigned line competes with a reserve belt of several hundred
        # tiles. Give the launch order its bounded turn even during a haul.
        pid=bus["workshop_clock"]["site"]
        site=wm.registry.projects[pid]
        if (pid in bus["stages"].get("rocket-silo",()) or paid_link(wm,bus,site)
                or site.get("id") in bus["stages"].get("space-platform-foundation",())
                and wm.me.get("health",0)>=.8*wm.me.get("max_health",250)
                and (wm.stock["roboport"] or wm.queued["roboport"] or site.get("use_robots")
                     or wm.registry.projects.get("robot-port-1",{}).get("confirmed"))):
            return 726
        return 725
    from faiThink.planners import circuit_feeds
    if (circuit_feeds.required(wm,bus) and not surveying and not wm.queued
            and dist(wm.pos,wm.local["base"])<105 and wm.tick-wm.mem.get("under_attack",-10000)>=900
            and safe_shift(wm,bus)):
        return 726
    if oil_team(wm,bus):
        return 725
    if surveying and not disconnected and survey_window(wm,bus):
        return 724
    if siege.needed(wm) or priority_window(wm,bus) or (not disconnected and field_window(wm,bus)):
        return 724
    if dispatch_due(wm,bus):
        return 722
    if disconnected or surveying:
        # A single broken feeder must not *lower* a protected repair
        # below a rolling series of refills at the same priority.
        if disconnected and "blue" in bus.get("stages",{}) and builder_focus(wm):
            return 722
        return 721
    if "blue" in bus.get("stages",{}) and (builder_focus(wm) or active_order(wm)):
        # A tie gives the previous patrol first refusal, so each top-up
        # could start another one for as long as attacks remain in memory.
        if builder_focus(wm) and (wm.mem.get("industrial",{}).get("alert") or bus.get("build_missed",0)>=2):
            return 722
        return 721
    return 719 if builder_focus(wm) or active_order(wm) else 570


def construction_clock(wm,mark):
    """Research can advance for hours while the builder services the same posts."""
    bus=wm.mem.get("factory_bus")
    if not bus or bus.get("surface")!=wm.surface:
        return
    if not pending_construction(wm, bus):
        for field in ("build_since","build_until","build_count","build_missed","build_shift"):
            bus.pop(field,None)
        return
    if mark["placed"] != bus.get("build_count") or bus.get("build_since",wm.tick)>wm.tick:
        bus.update(build_since=wm.tick,build_count=mark["placed"],build_missed=0)
    if wm.tick-bus["build_since"]>=AFTER:
        # Give the crew one uninterrupted minute for actual work. Reflexes,
        # active fighting, power failures, empty guns and serious repairs win.
        # Packs can be consumed for minutes while no new construction
        # happens. A second missed window outranks routine patrols even
        # when research is still moving.
        bus.update(build_since=wm.tick,build_until=wm.tick+3600,build_missed=bus.get("build_missed",0)+1)
        # After six missed shifts the entire construction queue may
        # be oscillating between patrols. Keep a protected minute in
        # each cycle until something new is actually installed.
        if bus["build_missed"]==4 or bus["build_missed"]>=6:
            bus["build_shift"]=wm.tick+3600


def monitor(wm, store):
    memory = wm.mem
    if (not wm.alive or memory.get("paused") or wm.mode == "blind" or wm.me.get("remote_view")
            or wm.surface != "nauvis" or memory.get("expedition")):
        memory.pop("industrial", None)
        return
    now = wm.tick
    state = memory.setdefault("industrial", {"since": now})
    if state["since"] > now:
        state = memory["industrial"] = {"since": now}
    mark = evidence(wm)
    # A field crew may work for minutes between two calls to district.advance.
    # The control panel reports currently owned sites, including any losses.
    bus=memory.get("factory_bus")
    if bus and bus.get("surface")==wm.surface:
        from faiThink.plan.siege import remember
        from faiThink.planners.fields import register_fields
        register_fields(wm)
        remember(wm,bus)
        from faiThink.planners import blue_iron,circuit_feeds
        blue_iron.observe(wm,bus)
        circuit_feeds.observe(wm,bus)
        workshop_clock(wm,bus)
        from faiThink.plan.security import watch_mine
        watch_mine(wm)
        jobs=set(bus.get("jobs",()))
        bus["assembled"]=sum(e.get("project") in jobs for e in wm.registry.owned.values())
    construction_clock(wm,mark)
    advanced = any(value > state.get(key, 0) for key,value in mark.items())
    state.update(mark)
    research = wm.research
    if research.get("current") and wm.fresh("research"):
        name, value = research["current"], research.get("progress") or 0
        best = state.setdefault("observed", {})
        if value > best.get(name, 0):
            advanced = True
            best[name] = value
    # A new order alone cannot reset the timer. Observe a diminishing queue
    # and the corresponding output in the character's inventory.
    stock, queue = wm.stock, wm.queued
    advanced |= any(queue[item] < n and stock[item] > before
                    for item, (n,before) in state.get("craft", {}).items())
    state["craft"] = {item:[n,stock[item]] for item,n in queue.items() if item not in MAINTENANCE}
    if advanced:
        if state.get("alert"):
            store.commit(now, "industry_resumed", dict(since=state["since"], progress=mark))
        state["since"] = now
        for field in ("alert", "reported", "visit", "checked", "sweep", "next", "missing"):
            state.pop(field, None)
    elapsed = now - state["since"]
    if elapsed < AFTER:
        return
    missing = memory.get("shortage") or {}
    if missing:
        state["missing"] = list(missing)[:4]
    if missing:
        reason = "施工缺料 " + "、".join(f"{item} × {missing[item]}" for item in state["missing"])
    elif wm.research_stalled:
        reason = "科研停滞，检查供电、原矿和科技包"
    elif memory.get("blocked_job"):
        reason = "任务受阻 " + memory["blocked_job"]
    else:
        reason = "检查当前工地与物资供应"
    state["alert"] = f"工业建设和科研已 {elapsed//60} 秒无进展 · {reason}"
    if now - state.get("reported", -3600) >= 3600:
        state["reported"] = now
        store.commit(now, "industry_stalled", dict(since=state["since"],reason=reason,
                     job=memory.get("active_job",{}).get("name"), tech=research.get("current"),
                     shortage=missing, stage=memory.get("milestone")))


def inspect_supply(wm):
    """Re-observe stale sites once per stall. Existing repair jobs use the new evidence."""
    state = wm.mem.get("industrial", {})
    bus = wm.mem.get("factory_bus")
    if (not bus or not state.get("alert") or wm.tick < state.get("next", 0) or not wm.complete
            or not wm.fresh("view") or wm.queued or wm.me.get("remote_view")
            or wm.surface != bus["surface"] or wm.mem.get("paused")):
        return
    if not (wm.research_stalled or state.get("missing") or bus.get("installed")):
        return
    # While there is no shortage the lack of new buildings is expected
    # on an oil survey. A supply tour must not recall the surveyor every
    # 75 seconds. Do not give the same exemption to a stuck walk.
    if bus.get("oil_departure") and "well-1" not in wm.registry.projects and not wm.research_stalled:
        # Wood is gathered in the field. A trip to a working boiler or
        # furnace cannot replenish poles, and breaks an active harvest.
        if bus.get("relay_order") and set(state.get("missing",()))<= {"wood"}:
            return
        if (wm.local.get("targets",{}).get("well-1") and not state.get("missing")
                and wm.tick-wm.mem.get("active_job",{}).get("last",-3600)<1200):
            return
    if (bus.get("oil_departure") and "well-1" not in wm.registry.projects
            and not wm.research_stalled and not state.get("missing")):
        scout = wm.local.get("scouting", {}).get("well-1:crude-oil", {})
        if 0 <= wm.tick - scout.get("progress", -10000) < 2700:
            return
    # Active threats and the initial recovery have priority over diagnosis.
    if wm.tick-wm.mem.get("under_attack", -10000) < 1800:
        return
    visit = state.get("visit")
    if visit:
        if wm.visible(visit["pos"]) or wm.tick-visit["at"] > 2700:
            state.pop("visit", None)
            state["next"] = wm.tick+1200
            return
        return walk(wm, visit["pos"], visit["why"], tol=5, project="inspect-supply")
    candidates = []
    # A full diagnostic round must not disqualify the same factory forever.
    # Revisit a site only if its last observation has itself gone stale.
    if not 0<=wm.tick-state.setdefault("sweep",wm.tick)<10800:
        state.update(sweep=wm.tick,checked=[])
    checked = state.setdefault("checked", [])
    stale = min(max(state["since"],wm.tick-10800),wm.tick-3600)
    labels = {"boiler":"锅炉进煤与供水", "electric-mining-drill":"矿区余量和出矿带",
              "lab":"实验室供电和科技包", "stone-furnace":"熔炉原料和燃料",
              "steel-furnace":"熔炉原料和燃料","oil-refinery":"炼油厂进油",
              "chemical-plant":"化工原料与供电","assembling-machine-1":"装配原料",
              "assembling-machine-2":"装配原料"}
    dry = any(e.get("status")=="no_power" and e["last"]>=stale for e in wm.registry.local(wm.surface))
    for e in wm.registry.local(wm.surface):
        pid = e["project"]
        if e["name"] not in labels or pid in checked or pid not in bus["jobs"] or e["last"]>=stale:
            continue
        p = wm.registry.projects[pid]
        if p["status"] not in ("installed","running","commissioning"):
            continue
        if e["name"]=="boiler":
            priority = 0 if dry else 2
        elif e["name"]=="electric-mining-drill":
            priority = 0 if p.get("resource","").replace("-ore","-plate") in state.get("missing",()) else 1
        elif e["name"]=="lab":
            priority = 2
        else:
            priority = 3
        candidates.append((priority,e["last"],dist(wm.pos,e["pos"]),e))
    if not candidates:
        state["next"] = wm.tick+1800
        return
    from faiThink.skills.gather import safe_route
    safe = safe_route(wm, "wood")
    for *_,e in sorted(candidates,key=lambda c:c[:3]):
        if wm.visible(e["pos"]) or not safe(e["pos"]):
            continue
        checked.append(e["project"])
        why = "工业停滞，回访"+labels[e["name"]]
        state["visit"] = dict(pos=e["pos"], why=why, at=wm.tick)
        return walk(wm, e["pos"], why, tol=5, project="inspect-supply")
    state["next"] = wm.tick+1800
