"""Survey and upgrade legacy freight orders without giving up a live mine exit."""
from math import dist

from faiThink.plan.scheduler import Job
from faiThink.skills import rail_network as crew
from faiThink.skills.railway import cursor


def alignment(old):
    from faiThink.planners.railway import point
    from faiThink.plan.regional import centre
    spans=max(1,round((old["length"]-80)/96))
    return list(dict.fromkeys(centre(point(old["origin"],old["heading"],60+i*(old["length"]-60)/spans,20))
                              for i in range(spans+1)))


def survey(wm,bus,old,pid,store):
    from faiThink.plan.regional import survey_fields
    from faiThink.planners.rail_network import select
    try:
        scans,step=survey_fields(wm,pid,alignment(old),"右行双线、折返环与三座站台")
        if scans is None:
            return step
        parts,spec=select(wm,old,scans)
        wm.registry.register(pid,wm.surface,wm.tick,"rail-network",parts,**spec)
        info=dict(length=spec["length"],rail=spec["rail_cost"],equipment=spec["materials"])
    except ValueError as exc:
        info=dict(reason=str(exc))
        old["dual_retry"]=wm.tick+10800
    wm.field_scans={}
    store.commit(wm.tick,"dual_track",dict(project=pid,**info),wm.mem)


def assembling_here(wm,p):
    """A paid local craft should not launch a round trip to a different mine."""
    from faiThink.core.registry import position,slot_key
    active=wm.mem.get("active_job",{})
    if (not wm.queued or active.get("name")!="rail-network"
            or not 0<=wm.tick-active.get("last",0)<900 or not crew.project(wm,p)):
        return False
    if any(wm.queued[r["item"]] and dist(wm.pos,position(r))<52
           and slot_key(wm.surface,position(r)) not in wm.registry.owned for r in p["parts"]):
        return True
    # A new train is paid for at the engine depot. Keep the last seconds
    # of that order there even when the commissioning track is far away.
    ready=p.get("connected") and p.get("installed") and not p.get("switch_hold") and not p.get("auto_tick")
    return any(wm.queued[c["item"]] and (ready or dist(wm.pos,c["pos"])<52)
               for c in p["rolling"][len(p.get("cars",())):])


def starved_furnaces(wm,feed,branch):
    """Prioritize the ready second lane only on evidence of an exhausted source and idle furnaces."""
    from faiThink.core.registry import position,slot_key,contents
    ore=feed.get("reserve_ore")
    sites=wm.registry.projects
    if (ore not in ("copper-ore","iron-ore") or feed.get("exhausted")!=1
            or feed.get("rail_project")!=branch.get("id") or branch.get("mine")!=feed.get("id")
            or branch.get("product")!=ore or not branch.get("shared_with") or branch.get("auto_tick")
            or not feed.get("installed") or feed.get("status") not in ("running","installed")
            or not crew.project(wm,branch) or feed.get("owner")!="self" or feed.get("surface")!=wm.surface
            or not sites.get("silo-1",{}).get("departures")):
        return False
    original=sites.get("bus-second-"+ore,{})
    smelt=sites.get("bus-second-"+ore.replace("-ore","-plate"),{})
    if not all(p.get("owner")=="self" and p.get("surface")==wm.surface and
               p.get("status") in ("installed","running") for p in (original,smelt)):
        return False
    drills=[slot_key(wm.surface,position(r)) for r in original["parts"] if r["item"]=="electric-mining-drill"]
    if not drills or any(k not in original.get("dry_slots",{}) and
            wm.registry.owned.get(k,{}).get("status")!="no_minable_resources" for k in drills):
        return False
    ovens=[wm.registry.owned.get(slot_key(wm.surface,position(r)),{}) for r in smelt["parts"]
           if r["item"].endswith("-furnace")]
    return len(ovens)>=3 and all(e.get("project")==smelt["id"] and e.get("status")=="no_ingredients"
           and 0<=wm.tick-e.get("last",-36000)<36000 and not contents(e,"input")[ore] for e in ovens)


def paid_trip(wm,p):
    """Start a bounded delivery when all remaining cars and starter coal are in hand."""
    from collections import Counter
    if (not p.get("connected") or p.get("switch_hold") or not p.get("installed") or p.get("auto_tick")
            or p.get("status")!="installed" or not p.get("shared_with")
            or not p.get("rolling") or not crew.project(wm,p)):
        return False
    n=len(p.get("cars",()))
    need=Counter(c["item"] for c in p["rolling"][n:])
    if need-wm.stock or not n and wm.stock["coal"]<p.get("initial_coal",0):
        return False
    prior=p.get("commission_visit",{})
    elapsed=wm.tick-prior.get("tick",-10800)
    if prior.get("count")!=n or not 0<=elapsed<10800:
        p["commission_visit"]=dict(tick=wm.tick,count=n)
        elapsed=0
    return elapsed<7200


def feed_priority(wm,feed,p):
    """Time-box the kit purchase, then keep the existing safe stop and track checks."""
    if not starved_furnaces(wm,feed,p):
        return False
    clock=p.get("restock_since")
    if clock is None or not 0<=wm.tick-clock<14400:
        p["restock_since"]=clock=wm.tick
    return paid_trip(wm,p) or wm.tick-clock<10800


def jobs(wm,bus,store):
    from faiThink.plan.progress import safe_shift,survey_in_progress
    from faiThink.skills.freight import project
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.me.get("remote_view") or not wm.complete or not wm.fresh("inv","self","view","world")):
        return []
    # Never leave a held locomotive waiting for a survey or a workshop window.
    for branch in wm.registry.projects.values():
        if branch.get("kind")=="rail-network" and branch.get("switch_hold") and crew.project(wm,branch):
            return [Job("rail-network",729,lambda:crew.construct(wm,branch))]
    inspection=None
    for key in bus.get("jobs",()):
        old=wm.registry.projects[key]
        fresh=old.get("rail_project")
        if not fresh and ((not project(old) and not old.get("replaced_by")) or not old.get("produced_tick")):
            continue
        pid=fresh or old.get("replaced_by") or "dual-"+old["district"]
        p=wm.registry.projects.get(pid)
        if p and cursor(wm) and p.get("held")==cursor(wm):
            return [Job("rail-network",729,lambda:crew.construct(wm,p))]
        free=safe_shift(wm,bus,transit=True) and not survey_in_progress(bus)
        from faiThink.skills import rail_recovery as recovery
        if p and not p.get("auto_tick") and p.get("primed") and crew.project(wm,p):
            from faiThink.skills.train_order import reconcile
            reconcile(wm,p)
        if p and p.get("auto_tick") and recovery.missing(wm,p):
            if free and wm.tick>=p.get("retry",0):
                if step:=recovery.inspect(wm,p):
                    return [Job("rail-inspect",726,lambda:step)]
        if (p and p.get("auto_tick") and p["status"] in ("running","installed")
                and not recovery.check_needed(wm,p)):
            from faiThink.skills.train_order import monitor
            from faiThink.skills.retire_train import propose
            monitor(wm,p,passive=True)
            if free and (not p.get("produced_tick") or not fresh and len(old.get("recovered",()))<3):
                change=bool(p.get("produced_tick") and not old.get("retired") and p.get("previous")==key)
                inspection=Job("rail-delivery",727 if change else 725,lambda p=p:monitor(wm,p) or propose(wm,p))
            continue
        if not free:
            return []
        if fresh and (not p or not old.get("installed")):
            continue
        if not p:
            if wm.tick>=old.get("dual_retry",0) and old["status"]=="running":
                return [Job("rail-survey",726,lambda:survey(wm,bus,old,pid,store))]
            continue
        if wm.tick<p.get("retry",0):
            continue
        from faiThink.plan.district import mine_repair
        away=dist(wm.pos,wm.local["base"])>115
        onsite=any(dist(wm.pos,r["start"])<=55 for r in p["rails"])
        active=wm.mem.get("active_job",{})
        driving=active.get("name")=="rail-network" and 0<=wm.tick-active.get("last",0)<1800
        # The far side of the map is not this site. Never recall a paid
        # western mine repair to an eastern construction zone at radius 115.
        if away and not onsite and not driving:
            continue
        urgent=bool(fresh and feed_priority(wm,old,p))
        if urgent:
            # A craft can be paid at the depot hundreds of tiles away from the
            # branch. Hold only the actual kit, never a different production job.
            queue=driving and wm.queued and not p.get("connected") and (
                wm.queued["rail"] or any(wm.queued[r["item"]] for r in p["parts"]))
            return [Job("rail-network",729,lambda:crew.construct(wm,p),
                        exclusive=bool(queue or assembling_here(wm,p)))]
        if not onsite and mine_repair(wm):
            continue
        age=(wm.tick-p["created_tick"])%10800
        loaded=(not p.get("laid") and (wm.stock["rail"] or wm.queued["rail"])
                or not p.get("auto_tick") and p.get("installed") and
                (p.get("cars") or wm.stock["locomotive"] or wm.queued["locomotive"]))
        carrying=(driving and 6600<=age<8400 and wm.tick-active.get("at",0)<5400 and loaded)
        if away or age<6600 or carrying:
            return [Job("rail-network",726,lambda:crew.construct(wm,p),exclusive=assembling_here(wm,p))]
    return [inspection] if inspection else []
