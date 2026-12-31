"""Treat the physical ore feed as a dependency of every metal-consuming repair."""
from collections import Counter
from math import dist

from faiThink.core.registry import contents,position,slot_key
from faiThink.plan.economy import hand_bill
from faiThink.skills.logistics_self import pending_materials


def missing(wm,p):
    dry=p.get("dry_slots",{})
    return [r for r in p["parts"] if (k:=slot_key(wm.surface,position(r))) not in wm.registry.owned
            and k not in dry and p.get("confirmed",{}).get(k)==r["item"]]


def starved(wm,product):
    """Require both an empty builder bin and recent shortage at multiple real furnaces."""
    sites=wm.registry.projects
    if product not in ("iron-plate","copper-plate"):
        return False
    chest=sites.get("bus-materials",{}).get("bins",{}).get(product,{}).get("pos")
    row=wm.registry.owned.get(slot_key(wm.surface,chest)) if chest else None
    if (not row or row["project"]!="bus-materials" or contents(row)[product]>=30 or
            not 0<=wm.tick-row.get("last",-30000)<=21600):
        return False
    furnaces=[e for e in wm.registry.local(wm.surface) if e["name"].endswith("-furnace")
              and e.get("project") in ("bus-"+product,"bus-second-"+product,"bus-regional-"+product)
              and 0<=wm.tick-e.get("last",-30000)<21600]
    return len(furnaces)>=4 and sum(e.get("status")=="no_ingredients" for e in furnaces)*3>=2*len(furnaces)


def eligible(wm):
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or not bus.get("oil_connected") or wm.mem.get("cargo") or wm.mem.get("expedition")
            or not wm.complete or not wm.fresh("view","world","self","inv") or wm.mode!="normal"
            or wm.me.get("cursor") or wm.me.get("remote_view") or wm.me.get("driving")
            or wm.queued["gun-turret"] or wm.queued["laser-turret"] or wm.local.get("sortie")
            or any(u[1]=="unit" and dist(wm.pos,u[2:4])<45 for u in wm.view.get("enemies",()))
            or any(0<=wm.tick-a["tick"]<900 and dist(wm.pos,a.get("pos",wm.pos))<55
                   for a in wm.local.get("attacks",()))):
        return False
    from faiThink.plan.district import power_damage
    return not power_damage(wm)


def outpost_priority(wm,bus):
    """Keep the crew with the drills it just ordered while it is still in the field."""
    if (wm.surface!="nauvis" or not (wm.stock["electric-mining-drill"] or wm.queued["electric-mining-drill"])
            or dist(wm.pos,wm.local["base"])<100):
        return 726
    for pid in bus.get("jobs",()):
        p=wm.registry.projects[pid]
        if (p.get("kind")!="belt-mine" or not p.get("installed") or p.get("surface")!=wm.surface
                or p.get("owner")!="self" or p.get("transport")!="belt" or wm.tick<p.get("outpost_retry",0)
                or p.get("status") not in ("degraded","building") or
                not 0<=wm.tick-p.get("outpost_work",{}).get("tick",-6000)<6000):
            continue
        if any(r["item"]=="electric-mining-drill" and dist(wm.pos,position(r))<160 for r in missing(wm,p)):
            return 729
    return 726


def outpost(wm):
    """Installation of an affordable first batch must survive a wider survey of the same mine."""
    from faiThink.plan.district import rebuilding
    from faiThink.plan.field_repair import ore_source,station_feeder
    from faiThink.skills.base import craft
    drill="electric-mining-drill"
    stock=wm.stock
    paid=stock[drill] or wm.queued[drill]
    if not eligible(wm) or not (paid or stock["iron-plate"]>=10 and dist(wm.pos,wm.local["base"])>85):
        return
    bus=wm.mem["factory_bus"]
    choices=[]
    for pid in bus["jobs"]:
        p=wm.registry.projects[pid]
        if (not (ore_source(p) or station_feeder(wm,p)) or not p.get("installed") or not rebuilding(p)
                or p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("transport")!="belt"
                or wm.tick<p.get("outpost_retry",0)):
            continue
        rows=missing(wm,p)
        drills=[position(r) for r in rows if r["item"]==drill]
        if not drills:
            continue
        target=min(drills,key=lambda q:dist(wm.pos,q))
        if dist(target,wm.local["base"])<105 or any(dist(target,position(r))>64 for r in rows):
            continue
        recent=max((e["first"] for r in p["parts"] if dist(target,position(r))<48 and
                   (e:=wm.registry.owned.get(slot_key(wm.surface,position(r))))
                   and e["project"]==pid),default=0)
        if not paid and (dist(target,wm.pos)>48 or recent<=p["installed"] or
                         not 0<=wm.tick-recent<3600 or wm.queued):
            continue
        if dist(target,wm.pos)>85 and (recent<=p["installed"] or not 0<=wm.tick-recent<13500):
            continue
        left=Counter(r["item"] for r in rows if r["item"]!=drill)
        needed=pending_materials(wm,left)
        bill=hand_bill(needed,stock,wm.done)
        if bill.missing or bill.locked:
            continue
        if not paid:
            for count in range(min(len(drills),wm.cfg["executor"]["max_craft"]),0,-1):
                batch=hand_bill({**needed,drill:count},stock,wm.done)
                if not batch.missing and not batch.locked:
                    bill=batch
                    break
            else:
                continue
        choices.append((-recent,dist(wm.pos,target),pid,bill,len(rows)))
    if not choices:
        return
    _,_,pid,bill,n=min(choices)
    p=wm.registry.projects[pid]
    state=p.get("outpost_work",{})
    if state.get("left")!=n or wm.tick<state.get("tick",0):
        p["outpost_work"]=dict(tick=wm.tick,left=n)
    elif wm.tick-state["tick"]>6000:
        p.pop("outpost_work",None)
        p["outpost_retry"]=wm.tick+7200
        return
    # Carry the remaining poles so the first placed drill can actually work.
    if not wm.queued:
        for item in ("small-electric-pole","medium-electric-pole","underground-belt","transport-belt"):
            if bill.crafts[item]>0:
                return craft(wm,item,min(bill.crafts[item],wm.cfg["executor"]["max_craft"]),pid,
                             "配齐已备矿机的电杆和出矿带")
        if not paid and bill.crafts[drill]:
            return craft(wm,drill,bill.crafts[drill],pid,"离矿前就地补足可负担的矿机")
    if stock[drill]:
        return repair(wm,p)


def idle_steel(wm,site,bill,*,survey=False):
    """Use only a witnessed, stranded part-batch to close a complete iron feed bill."""
    from faiThink.plan.field_repair import iron_outage
    plate="iron-plate"
    if survey:
        visit=wm.mem.get("factory_bus",{}).get("iron_visit",{})
        if (not visit.get("severed") or site["id"]!=visit.get("pid")
                or not 0<=wm.tick-visit["start"]<7200 or site.get("owner")!="self"
                or site.get("kind")!="belt-mine" or bill.missing[plate]>6):
            return
    elif not site["id"].startswith("bus-regional-iron-plate-link-mine-"):
        return
    if (wm.queued
            or set(bill.missing)!={plate} or not 0<bill.missing[plate]<=20
            or bill.locked or not iron_outage(wm) or not eligible(wm)
            or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]):
        return
    if any(contents(e)[plate] or contents(e,"output")[plate] for e in
           wm.registry.sources(wm.surface,plate,wm.pos) if 0<=wm.tick-e["last"]<1800):
        return
    options=[]
    known=[]
    for e in wm.registry.local(wm.surface):
        if (e.get("project") not in ("bus-steel-plate","bus-regional-steel-plate")
                or not e["name"].endswith("furnace") or not e.get("unit")
                or dist(wm.pos,e["pos"])>119):
            continue
        bank=wm.registry.projects.get(e["project"],{})
        if (bank.get("product")!="steel-plate" or bank.get("kind")!="belt-smelt"
                or bank.get("owner")!="self" or bank.get("surface")!=wm.surface
                or not bank.get("installed") or bank.get("status")=="abandoned"):
            continue
        if not wm.visible(e["pos"]):
            if (survey and 0<=wm.tick-e.get("last",-15000)<15000 and e.get("status")=="no_ingredients"
                    and 0<(n:=contents(e,"input")[plate])<5):
                known.append((dist(wm.pos,e["pos"]),e["pos"],n))
            continue
        row=wm.find(e["unit"])
        if (not wm.registry.owns(wm.surface,row) or row.get("status")!="no_ingredients"
                or not 0<(n:=contents(row,"input")[plate])<5):
            continue
        options.append((n<bill.missing[plate],dist(wm.pos,row["pos"]),-n,e["unit"],row))
    if options and sum(-opt[2] for opt in options)>=bill.missing[plate]:
        from faiThink.skills.base import transfer
        _,_,neg,_,row=min(options)
        return transfer(wm,"take",row,plate,min(-neg,bill.missing[plate]),site["id"],
                        "回收停工钢炉零散铁板，接通矿带")
    if known and sum(k[2] for k in known)+sum(-opt[2] for opt in options)>=bill.missing[plate]:
        from faiThink.skills.base import walk
        return walk(wm,min(known)[1],"核实矿区抢修用的停炉余料",project=site["id"])


def restore_feed(wm,site):
    """Protect the last few plates until an affordable ore conveyor is craftable."""
    from faiThink.plan.field_repair import iron_outage
    from faiThink.skills.base import craft
    if not eligible(wm):
        return
    if iron_outage(wm) and site["id"].startswith("bus-regional-iron-plate-link-mine-"):
        need=Counter(e["item"] for e in missing(wm,site))
        due=pending_materials(wm,need)
        bill=hand_bill(due,wm.stock,wm.done)
        if bill.missing or bill.locked:
            return idle_steel(wm,site,bill)
        if not wm.queued:
            for item in ("underground-belt","splitter","transport-belt"):
                if due[item]>wm.stock[item] and bill.crafts[item]:
                    return craft(wm,item,min(10,bill.crafts[item]),site["id"],"优先制作断铁矿带的缺件")
    return repair(wm,site)


def paid_feed(wm):
    """Prefer a complete, affordable belt repair over spending the last plates on downstream work."""
    if not eligible(wm):
        return
    from faiThink.plan.district import rebuilding
    bus=wm.mem["factory_bus"]
    for product in ("iron-plate","copper-plate"):
        stage="regional-"+product
        if stage not in bus.get("stages",{}) or not starved(wm,product):
            continue
        for pid in bus["stages"][stage]:
            p=wm.registry.projects.get(pid,{})
            if (not pid.startswith("bus-"+stage+"-link-mine-") or not rebuilding(p)
                    or p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("transport")!="belt"
                    or not p.get("installed") or wm.tick<p.get("feed_retry",0)):
                continue
            lost=missing(wm,p)
            if not lost or any(e.get("material")!=product.replace("-plate","-ore") for e in lost):
                continue
            need=Counter(e["item"] for e in lost)
            bill=hand_bill(pending_materials(wm,need),wm.stock,wm.done)
            if bill.locked or bill.missing and not idle_steel(wm,p,bill):
                continue
            state=p.get("feed_repair",{})
            if state.get("left")!=len(lost) or wm.tick<state.get("tick",0):
                p["feed_repair"]=dict(tick=wm.tick,left=len(lost))
            elif wm.tick-state["tick"]>6000:
                p.pop("feed_repair",None)
                p["feed_retry"]=wm.tick+3600
                continue
            return p


def constrained(wm,site):
    """Fresh input alarms on a majority of the final machines survive a single early batch."""
    if not site.get("produced_tick"):
        return True
    # Destroyed machines cannot report shortages. Count only actual
    # installed positions, never an unfinished row on a new construction site.
    if (site.get("status") in ("degraded","building") and site.get("installed")
            and site.get("owner")=="self" and site["surface"]==wm.surface and missing(wm,site)):
        return True
    product=site["product"]
    rows=[r for r in site.get("parts",()) if r.get("recipe")==product]
    if not rows:
        return False
    short=0
    for r in rows:
        e=wm.registry.owned.get(slot_key(wm.surface,position(r)))
        if (e and e["project"]==site["id"] and e.get("recipe")==product
                and e.get("last",0)>=site["produced_tick"] and 0<=wm.tick-e["last"]<=14400
                and e.get("status") in ("item_ingredient_shortage","fluid_ingredient_shortage","no_ingredients")):
            short+=1
    return 2*short>len(rows)


def shared_pipe_breaks(wm,stages):
    """Trace a damaged header through its planned, reciprocal underground pairs."""
    from collections import defaultdict
    from faiThink.plan.district import rebuilding
    from faiThink.io.faibuild import FaiBuild
    from faiThink.skills.base import direction,footprint
    by_fluid=defaultdict(list)
    damaged=defaultdict(set)
    for stage,keys in stages.items():
        for key in keys:
            p=wm.registry.projects.get(key,{})
            if (p.get("stage")!=stage or p.get("owner")!="self" or p.get("surface")!=wm.surface
                    or p.get("transport")!="belt" or not p.get("installed")
                    or p.get("status")=="abandoned" or not key.startswith("bus-fluid-")):
                continue
            lost=missing(wm,p) if rebuilding(p) else []
            for row in p["parts"]:
                fluid=row.get("fluid")
                if not fluid or row["item"] not in ("pipe","pipe-to-ground"):
                    continue
                if row in lost:
                    damaged[fluid].add(len(by_fluid[fluid]))
                by_fluid[fluid].append((key,stage,row))
    links=defaultdict(set)
    if not damaged:
        return links
    fb=FaiBuild()
    for fluid,indices in damaged.items():
        model=fb._call("layout","Build")
        pipes=by_fluid[fluid]
        for _,_,r in pipes:
            model.add(r["item"],*min(footprint(r)),direction(r.get("direction")))
        while indices:
            n=indices.pop()
            peers=fb._call("pipe_segments","component",model,n)
            homes={pipes[i][0] for i in peers & (indices|{n})}
            indices-=peers
            for i in peers:
                links[pipes[i][1]].update(homes)
    return links


def silo_gaps(wm,bus):
    """Keep the three physical rocket feeds repairable even with a full output buffer."""
    from faiThink.plan.silo_stock import silo_order
    from faiThink.plan.district import rebuilding
    silo=silo_order(wm)
    if not silo or not silo.get("installed") or not silo.get("departures"):
        return
    for stage in ("rocket-silo","processing-unit","rocket-fuel","low-density-structure",
                  "processor-circuits","advanced-circuit","electronic-circuit"):
        for key in bus.get("stages",{}).get(stage,()):
            site=wm.registry.projects.get(key,{})
            if (not rebuilding(site) or site.get("stage")!=stage or site.get("transport")!="belt"
                    or not site.get("installed") or site.get("owner")!="self"
                    or site.get("surface")!=wm.surface or site.get("freight")
                    or site.get("kind") not in ("belt-line","district")
                    or wm.tick<site.get("input_retry",0)):
                continue
            lost=missing(wm,site)
            if lost and all(dist(position(r),wm.local["base"])<=165 for r in lost):
                yield site,lost


def critical_inputs(wm):
    """Trace physical inputs back from an unproven or still starved launch product."""
    from faiThink.planners.industry_bus import CPU,LDS,FUEL,ELECTRIC,FRAME,FLOOR,YELLOW,PURPLE
    from faiThink.plan.district import rebuilding
    bus=wm.mem["factory_bus"]
    sites=wm.registry.projects
    stages=bus["stages"]
    upstream={}
    # Regional furnaces feed the existing bus. A later tap has the
    # material name on its port, not the furnace's stage as its source.
    feeds={}
    for edge in bus.get("links",()):
        if edge.get("source") in stages:
            upstream.setdefault(edge.get("target"),[]).append(edge["source"])
            item=edge.get("item")
            if item in ("iron-plate","copper-plate","steel-plate") and edge.get("target")=="existing-"+item:
                feeds.setdefault(item,[]).append(edge["source"])
    for edge in bus.get("links",()):
        item=edge.get("item")
        if item and edge.get("source")==str(edge.get("target"))+"-take-"+item:
            if item in stages:
                upstream.setdefault(edge["target"],[]).append(item)
            if item in feeds:
                upstream.setdefault(edge["target"],[]).extend(feeds[item])
    relays=shared_pipe_breaks(wm,stages)
    visited=set()
    seen=set()
    def affected(stage):
        if stage in visited:
            return
        visited.add(stage)
        for donor in upstream.get(stage,()):
            yield from affected(donor)
        for key in [*sorted(relays.get(stage,())),*stages.get(stage,())]:
            if key in seen:
                continue
            p=sites.get(key)
            if (not p or (p.get("stage")!=stage and key not in relays.get(stage,()))
                    or p.get("owner")!="self" or p.get("surface")!=wm.surface
                    or not p.get("installed") or p.get("transport")!="belt" or p.get("freight")
                    or p.get("kind") not in ("belt-line","belt-science","district","belt-smelt") or not rebuilding(p)
                    or wm.tick<p.get("input_retry",0)):
                continue
            lost=missing(wm,p)
            if not lost or any(dist(position(r),wm.local["base"])>165 for r in lost):
                continue
            seen.add(key)
            yield p,lost
    for site,lost in silo_gaps(wm,bus):
        seen.add(site["id"])
        yield site,lost
    # The engine and pipe takeoffs for the flamethrower screen run
    # through the chemical science workshop. Losing its splitter can
    # stop both research and the parts needed to protect new workshops.
    chemistry=sites.get("bus-chemical-science-pack",{})
    if ("rocket-silo" in stages and chemistry.get("produced_tick")
            and chemistry.get("id") in stages.get("blue",()) and constrained(wm,chemistry)):
        yield from affected("blue")
    for product in (CPU,LDS,FUEL,ELECTRIC,FRAME,FLOOR,YELLOW,PURPLE):
        target=sites.get("bus-"+product,{})
        if (target.get("product")!=product or not constrained(wm,target)
                or not target.get("installed") or target.get("owner")!="self"
                or target.get("surface")!=wm.surface or product not in stages):
            continue
        # First delivery can still be pending while a paid core is
        # destroyed. Only its witnessed losses qualify before all links.
        if any(not sites.get(k,{}).get("installed") for k in stages[product]):
            if (target.get("id") in stages[product] and target["id"] not in seen
                    and target.get("transport")=="belt" and not target.get("freight")
                    and rebuilding(target) and target.get("input_retry",0)<=wm.tick
                    and (lost:=missing(wm,target)) and all(dist(position(r),wm.local["base"])<=165 for r in lost)):
                seen.add(target["id"])
                yield target,lost
            continue
        yield from affected(product)


def input_time(wm,p,n):
    """Charge only the intervals when the crew was actually on this repair."""
    progress=p.get("input_progress",{})
    if progress.get("n")!=n or progress.get("t",0)>wm.tick:
        return {}
    job=wm.mem.get("active_job",{})
    previous=progress.get("last",wm.tick)
    active=(wm.mem["factory_bus"].get("current")==p["id"] and job.get("name")=="launch-repair"
            and job.get("at",wm.tick)<=previous and 0<=wm.tick-job.get("last",0)<1800)
    return dict(progress,spent=progress.get("spent",0)+(max(0,wm.tick-previous) if active else 0))


def affordable_patch(wm,lost):
    """A pair of destroyed assemblers must not demote their already funded conveyor."""
    if not lost or len(lost)>24:
        return False
    need=Counter(r["item"] for r in lost)
    if not need-wm.stock:
        return True
    bill=hand_bill(pending_materials(wm,need),wm.stock,wm.done)
    return not bill.missing and not bill.locked and bill.seconds<=90


def pole_trip(wm,p,lost):
    """Let a local repair reach a distant grove and return with replacement poles."""
    trip=p.get("pole_trip",{})
    if (not trip or not 0<=wm.tick-trip["start"]<6600 or not 0<=wm.tick-trip["last"]<1200
            or dist(wm.local["base"],wm.pos)>415 or not p.get("installed")
            or p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("transport")!="belt"
            or not any(r["item"]=="small-electric-pole" for r in lost)):
        return False
    return True


def paid_recovery(wm,p,lost):
    """Rebuild in batches when a raid took out an entire commissioned workshop."""
    if affordable_patch(wm,lost) or pole_trip(wm,p,lost):
        return True
    if (p.get("stage") not in ("processing-unit","rocket-fuel","low-density-structure","rocket-silo")
            or not p.get("installed") or p.get("owner")!="self" or p.get("surface")!=wm.surface
            or not lost or p.get("input_retry",0)>wm.tick):
        return False
    need=Counter(r["item"] for r in lost)
    if (need["small-electric-pole"] and p.get("pole_obstructions") and len(lost)<=16
            and wm.tick-p.get("pole_trip",{}).get("start",-14400)>=14400
            and p.get("shopping",{}).get("small-electric-pole") and p.get("repair_batch")):
        # A matching ghost must be repaired with a wooden pole. The rest
        # of the stock might already have been installed in a prior batch.
        return True
    if sum((need & wm.stock).values())>=min(8,len(lost)):
        return True
    # Finish the remaining shopping list, including a tree for power poles,
    # only if this project has already received a batch in this repair.
    mark=p.get("repair_batch",{})
    return (len(lost)<mark.get("start",0) and 0<=wm.tick-mark.get("at",-10800)<10800)


def repair_priority(wm,bus):
    """Finish an affordable patch at the engine shop during a break in construction."""
    for p,lost in silo_gaps(wm,bus):
        if paid_recovery(wm,p,lost):
            return 728
    site=wm.registry.projects.get("bus-chemical-science-pack",{})
    if ("rocket-silo" in bus.get("stages",{}) and site.get("produced_tick")
            and site.get("status") in ("building","degraded") and site.get("installed")
            and site.get("owner")=="self" and site.get("surface")==wm.surface
            and wm.tick>=site.get("input_retry",0) and (lost:=missing(wm,site))
            and len(lost)<=8 and min(dist(wm.pos,position(r)) for r in lost)<88):
        bill=hand_bill(Counter(r["item"] for r in lost),wm.stock,wm.done)
        if not bill.locked and not bill.missing:
            return 726
    return 725


def restore_inputs(wm):
    """Use the gaps between expansion shifts to restart actual production."""
    from faiThink.plan.progress import workshop_shift,expansion_shift,survey_in_progress
    bus=wm.mem.get("factory_bus",{})
    job=wm.mem.get("active_job",{})
    finishing=(job.get("name")=="launch-repair" and 0<=wm.tick-job.get("at",0)<2400
               and 0<=wm.tick-job.get("last",0)<900)
    outside=dist(wm.local["base"],wm.pos)>132
    urgent={p["id"] for p,lost in silo_gaps(wm,bus)
            if paid_recovery(wm,p,lost)}
    if (not bus.get("stages") or not eligible(wm)
            or survey_in_progress(bus) or not urgent and (expansion_shift(wm,bus) or workshop_shift(wm,bus) and not finishing)
            or wm.local.get("staging_raid") or wm.queued["flamethrower-turret"]):
        return
    from faiThink.skills.district import construct
    candidates=[]
    for p,lost in critical_inputs(wm):
        if urgent and p["id"] not in urgent:
            continue
        distance=min(dist(wm.pos,position(r)) for r in lost)
        # An authorized repair can be as far as 165 tiles from home.
        # Crossing the dispatch radius on the final leg must not send
        # the builder straight back to a competing job inside it.
        if outside and not (p["id"] in urgent and (distance<48 or pole_trip(wm,p,lost))):
            last=p.get("input_progress",{}).get("last",-900)
            # A perimeter detour can still be two walking segments from
            # a visible target when the player crosses the base radius.
            if (distance>2*wm.cfg["executor"]["walk_segment"] or bus.get("current")!=p["id"]
                    or not (0<=wm.tick-last<900 or job.get("name")=="launch-repair"
                            and 0<=wm.tick-job.get("last",0)<900)):
                continue
        before=input_time(wm,p,len(lost))
        if before.get("spent",0)>=5400 and not pole_trip(wm,p,lost):
            # The timber round trip has its own non-renewable time limit.
            # Do not keep a trip alive by walking or crafting alone.
            p.pop("input_progress",None)
            p["input_retry"]=wm.tick+3600
            continue
        continued=(bus.get("current")==p["id"] and wm.mem.get("active_job",{}).get("name")=="launch-repair")
        chemistry=p["id"]=="bus-chemical-science-pack" and repair_priority(wm,bus)>725
        candidates.append((not continued,not chemistry,distance,p["id"],len(lost)))
    if not candidates:
        return
    _,_,_,pid,n=min(candidates)
    p=wm.registry.projects[pid]
    before=input_time(wm,p,n) or dict(t=wm.tick,n=n,spent=0)
    p["input_progress"]=dict(before,last=wm.tick)
    if pid in urgent and n>=8 and (n>p.get("repair_batch",{}).get("start",0)
            or wm.tick-p.get("repair_batch",{}).get("at",-10800)>=10800):
        p["repair_batch"]=dict(start=n,at=wm.tick)
    bus["current"]=pid
    wm.mem["waiting"]="复通发射物料上游 · "+pid.removeprefix("bus-")
    step=construct(wm,p)
    trip=p.get("pole_trip",{})
    if step and (step.expect.get("gather")=="wood" or step.name=="mine" and step.expect.get("item")=="wood"):
        if wm.tick-trip.get("start",-14400)>=14400 and p.get("shopping",{}).get("small-electric-pole"):
            trip=p["pole_trip"]=dict(start=wm.tick)
    if step and trip and 0<=wm.tick-trip["start"]<6600:
        trip["last"]=wm.tick
    return step


def repair(wm,p):
    from faiThink.skills.district import construct
    bus=wm.mem["factory_bus"]
    bus["current"]=p["id"]
    wm.mem["waiting"]=("继续安装已备矿机" if p.get("kind")=="belt-mine" else "先恢复缺料炉组的已建矿带")
    return construct(wm,p)
