"""Protect the first oil-fed defence by finishing its actual science dependency chain."""
from math import dist

from faiThink.core.registry import contents, position, slot_key
from faiThink.planners import flow, green_support
from faiThink.skills.arsenal import BLACK

AP="piercing-rounds-magazine"
BLUE="chemical-science-pack"
# Save the lines the builder uses, and restore the existing laboratory
# feed. Neither a second copper bank nor an unfinished distant station
# should indefinitely precede the weapons needed to protect them.
SUPPLY=("bus-materials","bus-tools","bus-station","bus-mine-station-coal",
        "bus-mine-iron-ore","bus-link-mine-iron-ore-","bus-iron-plate","bus-link-smelting-iron-plate",
        "bus-reserve-iron-ore-","bus-second-grid","bus-second-link-second-iron-ore-",
        "bus-second-iron-ore","bus-second-link-kiln-coal-c-","bus-second-iron-plate",
        "bus-second-link-second-iron-plate-","bus-mine-copper-ore","bus-link-mine-copper-ore-","bus-expand-copper-ore",
        "bus-copper-plate","bus-link-smelting-copper-plate","bus-production","bus-automation-science-pack",
        "bus-link-production-","bus-logistic-science-pack","bus-green-iron-feed-","bus-green-inserter-feed-",
        "bus-blue-link-laboratory-packs","bus-chemical-labs","bus-mine-factory-coal",
        "bus-kiln-","bus-steel-plate","bus-mine-stone","bus-stone-brick","bus-"+AP,"bus-pickup-"+AP)


def remember(wm,bus):
    """Keep the strongest approaches and recent incursions after the combat alert expires."""
    if (wm.surface!="nauvis" or "blue" not in bus.get("stages",{}) or wm.mem.get("shared") or wm.players
            or wm.mem.get("goal")!="auto" or not bus.get("oil_connected")):
        return
    flow.observe(wm,bus)
    sites=bus.get("siege_sites",[])
    for hit in wm.local.get("breaches",()):
        if (hit.get("lost",0)<25 or not hit.get("pos") or
                not 0<=wm.tick-hit.get("tick",-999999)<wm.cfg["reflex"]["incident_ticks"]):
            continue
        previous=next((a for a in sites if dist(hit["pos"],a["pos"])<22),None)
        if previous and previous["lost"]>=hit["lost"]:
            continue
        if previous:
            sites.remove(previous)
        sites.append(dict(pos=list(hit["pos"]),lost=hit["lost"],waves=hit.get("waves",1),tick=hit["tick"]))
        sites.sort(key=lambda a:(-a["lost"],-a["waves"],-a["tick"]))
        sites[4:]=sorted(sites[4:],key=lambda a:-a["tick"])[:2]
    if sites:
        bus["siege_sites"]=sites


def severe(wm):
    return (bool(wm.mem.get("factory_bus",{}).get("siege_sites")) or
            any(b.get("lost",0)>=25 for b in wm.local.get("breaches",())))


def needed(wm):
    bus=wm.mem.get("factory_bus",{})
    stages=bus.get("stages",{})
    if (wm.surface!="nauvis" or bus.get("surface")!=wm.surface or wm.mem.get("goal")!="auto"
            or not bus.get("oil_connected") or not {"blue",AP}<=stages.keys()
            or BLACK not in wm.done or "flamethrower" in wm.done
            or not wm.registry.projects.get("bus-"+BLUE,{}).get("produced_tick")
            or not severe(wm)
            or wm.me.get("remote_view") or wm.mem.get("shared") or wm.players
            or wm.mem.get("expedition") or wm.mem.get("cargo") or not wm.complete
            or wm.mode!="normal" or not wm.fresh("view","world")
            or wm.stock["gun-turret"] or wm.queued["gun-turret"]
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<=36 for e in wm.view.get("enemies",()))):
        return False
    from faiThink.plan.district import power_damage
    if power_damage(wm):
        return False
    if BLACK in stages:
        return bool(flow.due(wm) or any(wm.registry.projects[k]["status"] in ("building","planned","degraded")
                    for k in (*stages[BLACK],*stages.get(flow.STAGE,()))))
    return bus.get("survey",{}).get(BLACK,0)<6


def depot(wm, *, nearby=False):
    """Use the original capped chests. Repair the arms too, even if the bins survived."""
    from faiThink.plan.district import rebuilding
    if wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view"):
        return
    candidates=[]
    for key in ("bus-metals","defense-engines"):
        p=wm.registry.projects.get(key,{})
        if (not rebuilding(p) or p.get("transport")!="belt" or p.get("kind")!="pickup"
                or p.get("surface")!=wm.surface or p.get("owner")!="self"):
            continue
        absent=[r for r in p["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned]
        distance=min((dist(wm.pos,position(r)) for r in absent),default=0)
        if nearby and (distance>18 or (absent and not any(wm.stock[r["item"]] for r in absent))):
            continue
        candidates.append((distance,key,p))
    if candidates:
        return min(candidates)[2]


def priority_work(wm,jobs):
    """Return a repair or a workshop stage. Use the normal physical installer for both."""
    from faiThink.plan.district import rebuilding
    bus=wm.mem["factory_bus"]
    stages=bus["stages"]
    if p:=depot(wm,nearby=True):
        return p,None
    critical=[p for p in jobs if rebuilding(p) and p["id"].startswith(SUPPLY)]
    if critical:
        return min(critical,key=lambda p:next(i for i,prefix in enumerate(SUPPLY)
                                               if p["id"].startswith(prefix))),None
    lab=wm.registry.projects.get("bus-laboratory",{})
    if (rebuilding(lab) and any(r.get("material")=="packs" and
            slot_key(wm.surface,position(r)) not in wm.registry.owned for r in lab["parts"])):
        return lab,None
    if p:=depot(wm):
        return p,None
    for stage in (*green_support.RECIPES,BLACK):
        if stage not in stages:
            if stage==BLACK or green_support.due(wm,stage):
                return None,stage
            continue
        for key in stages[stage]:
            p=wm.registry.projects[key]
            if p["status"] in ("planned","building","degraded"):
                return p,None
    if flow.due(wm):
        return None,flow.STAGE
    for key in stages.get(flow.STAGE,()):
        p=wm.registry.projects[key]
        if p["status"] in ("planned","building","degraded"):
            return p,None
    return None,None


def devastated(wm, hit):
    """Check a large breach against missing receipts, not the size of a new work order."""
    if hit["lost"]<12 or wm.tick-hit["tick"]>=18000:
        return False
    from faiThink.plan.district import rebuilding
    missing=set()
    for key in wm.mem["factory_bus"]["jobs"]:
        p=wm.registry.projects.get(key,{})
        if (not rebuilding(p) or p.get("surface")!=wm.surface or p.get("owner")!="self"
                or p.get("transport")!="belt" or not p.get("confirmed")):
            continue
        for r in p["parts"]:
            if dist(position(r),hit["pos"])>32:
                continue
            slot=slot_key(wm.surface,position(r))
            if (p["confirmed"].get(slot)==r["item"] and slot not in wm.registry.owned
                    and slot not in p.get("dry_slots",{})):
                missing.add(slot)
                if len(missing)>=40:
                    return True
    return False


def exposed_station(wm,hit):
    """Place the line beyond the generator row even when the alert is behind it."""
    if hit.get("lost",0)<10 or hit.get("waves",0)<2:
        return
    q=hit["pos"]
    for key in wm.mem["factory_bus"].get("jobs",()):
        p=wm.registry.projects.get(key,{})
        if (p.get("kind")!="belt-power" or not p.get("installed") or p.get("owner")!="self"
                or p.get("surface")!=wm.surface or p.get("status")=="abandoned"):
            continue
        row=[position(r) for r in p["parts"] if r["item"] in ("boiler","steam-engine")
             and dist(q,position(r))<=26]
        if len(row)>=3:
            return row


def overrun(wm):
    """Recover the outer approach even if no loaded gun survived there."""
    bus=wm.mem.get("factory_bus",{})
    if not bus.get("siege_sites") or wm.players or wm.mem.get("shared") or wm.surface!="nauvis":
        return
    # A single moving raid can generate several 20-tile incident records.
    # Cluster by time as well as distance. Never sum the duplicate archive.
    areas=[a for a in wm.local.get("breaches",()) if a.get("pos") and a.get("lost",0)>=8
           and 0<=wm.tick-a.get("tick",-36001)<36000 and dist(a["pos"],wm.local["base"])<150]
    if not areas or wm.tick<wm.local.get("flame_retry",0):
        return
    towers=[position(r) for p in wm.registry.projects.values() if p["kind"]=="flame"
            and p["surface"]==wm.surface and p["status"]!="abandoned"
            for r in p["parts"] if r["item"]=="flamethrower-turret"]
    for a in sorted(areas,key=lambda a:-a["tick"]):
        group=[b for b in areas if abs(b["tick"]-a["tick"])<5400 and dist(a["pos"],b["pos"])<=32]
        station=exposed_station(wm,a)
        if (not station and (sum(b["lost"] for b in group)<48 or sum(b.get("waves",1) for b in group)<3)
                and not devastated(wm,a)):
            continue
        # Prefer a known nearby nest outside the works to a diagonal
        # estimate from spawn. Anchor at the exposed edge, not the last lab.
        home=wm.local["base"]
        origin=max(group,key=lambda b:b["lost"])["pos"]
        nests=[n["pos"] for n in wm.local.get("nests",{}).values() if "spawner" in n.get("name","")
               and dist(origin,n["pos"])<=180 and dist(n["pos"],home)>dist(origin,home)
               and sum((q-p)*(p-h) for q,p,h in zip(n["pos"],origin,home))>0]
        dx,dy=[x-y for x,y in zip(origin,home)]
        if nests:
            target=min(nests,key=lambda pos:dist(pos,origin))
            a1,b1=[x-y for x,y in zip(target,origin)]
            # A diagonal bearing can have positive dot product while its
            # rounded cardinal direction points BACK into the works.
            if (a1*dx if abs(a1)>abs(b1) else b1*dy)>0:
                dx,dy=a1,b1
        u,v=((1 if dx>0 else -1),0) if abs(dx)>abs(dy) else (0,(1 if dy>0 else -1))
        q=max((b["pos"] for b in group),key=lambda p:p[0]*u+p[1]*v)
        tag=f"front-{round(q[0]/16)}-{round(q[1]/16)}-{u}-{v}"
        depth=12
        if station:
            depth+=max(0,max((x-q[0])*u+(y-q[1])*v for x,y in station))+2
        point=[q[0]+depth*u,q[1]+depth*v]
        if ("flame-"+tag in wm.registry.projects or wm.tick<wm.local.get("flame_deferred",{}).get(tag,0)
                or any(dist(q,pos)<=23 for pos in towers)
                or any(e[1]=="unit" and dist(e[2:4],point)<35 for e in wm.view.get("enemies",()))
                or not any(e["project"].startswith("bus-") and dist(q,e["pos"])<=26
                           for e in wm.registry.local(wm.surface))):
            continue
        return point,tag,[],u,v


def finishable_front(wm,lines):
    """A paid first gun and its remaining pipes belong to a single site visit."""
    if wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or not wm.complete:
        return False
    from collections import Counter
    from faiThink.plan.economy import hand_bill
    from faiThink.planners.flame import TURRET
    for p in lines:
        if (p.get("owner")!="self" or not p.get("front") or p.get("oil_span") or p["surface"]!=wm.surface
                or p["status"] not in ("building","installed","degraded") or wm.tick<p.get("check_after",0)):
            continue
        marks=[(r,wm.registry.owned.get(slot_key(wm.surface,position(r)))) for r in p["parts"]]
        # A mounted but dry first gun is exposed until all the pipes
        # are in. A missing second gun must not send the crew shopping.
        dry=(not p.get("installed") and any(e and r["item"]==TURRET and e.get("project")==p["id"]
             and not contents(e,"fluid")[p.get("oil","crude-oil")] for r,e in marks))
        need=Counter(r["item"] for r,e in marks if not e)
        if dry and need["pipe"]+need["pipe-to-ground"] and need.total()<=24:
            need.pop(TURRET,None)
        elif not any(e and r["item"]==TURRET and e.get("project")==p["id"]
                     and 0<=wm.tick-e.get("first",-5400)<5400 and dist(position(r),wm.pos)<72 for r,e in marks):
            continue
        if need.total()>(24 if dry else 16):
            continue
        price=hand_bill(need-wm.queued,wm.stock,wm.done)
        if not price.locked and not price.missing:
            return True
    return False


def priority_battery(wm):
    """Let a defended plant and a recently overrun approach get separate batteries."""
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or not bus.get("siege_sites")
            or not bus.get("oil_connected") or "flamethrower" not in wm.done
            or wm.mem.get("expedition") or wm.mem.get("cargo") or wm.me.get("remote_view")):
        return False
    projects=wm.registry.projects
    lines=[p for p in projects.values() if p["kind"]=="flame" and p.get("front")
           and p["surface"]==wm.surface and p.get("owner")=="self" and p["status"]!="abandoned"]
    from faiThink.plan.district import rebuilding
    if any(rebuilding(projects.get(k,{})) for k in bus.get("oil_segments",())):
        return True
    # Keep paid crossings and new towers together on one trip, even when
    # the incident ages out. A pressurisation check can wait its turn.
    if any(p["status"] in ("building","planned","degraded") and p.get("check_after",0)<=wm.tick
           for p in lines):
        return True
    running=[p for p in lines if p["status"]=="running"]
    if not running:
        return True
    if overrun(wm):
        return True
    if len(running)>=3:
        return False
    guns=[position(r) for p in running for r in p["parts"] if r["item"]=="flamethrower-turret"]
    return any(a.get("lost",0)>=12 and a.get("waves",0)>=3 and a.get("pos")
               and 0<=wm.tick-a.get("tick",-18001)<18000
               and not any(dist(a["pos"],pos)<=22 for pos in guns)
               for a in wm.local.get("breaches",()))


def restore_oil_defence(wm):
    """Repair the minimum physical chain for an oil-fed battery before rebuilding spare labs."""
    from faiThink.plan.district import rebuilding
    from faiThink.skills.district import construct
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or not bus.get("oil_connected")
            or wm.mem.get("goal")!="auto" or not bus.get("siege_sites")
            or wm.me.get("remote_view") or not wm.complete or not wm.fresh("view","world","inv")
            or wm.mem.get("expedition") or wm.mem.get("cargo") or "flamethrower" not in wm.done):
        return
    projects=wm.registry.projects
    order=["bus-oil-","bus-petrochem"]
    if not wm.stock["flamethrower-turret"]:
        def available(item):
            # Registry sources include formerly empty bins due for a visit.
            # Only actual material can spare the builder a feed-line repair.
            return wm.stock[item]+sum(contents(e)[item]+contents(e,"output")[item]
                                       for e in wm.registry.sources(wm.surface,item,wm.pos))
        from faiThink.config import prototypes
        cost={q["name"]:q["amount"] for q in prototypes()["recipes"]["flamethrower-turret"]["ingredients"]}
        if available("steel-plate")<cost["steel-plate"]:
            order.extend(("bus-mine-iron-ore","bus-link-mine-iron-ore-","bus-link-smelting-iron-plate",
                          "bus-kiln-grid","bus-kiln-link-iron-","bus-kiln-link-kiln-coal-",
                          "bus-steel-plate","bus-blue-link-steel-plate-"))
        if available("engine-unit")<cost["engine-unit"]:
            # A full construction bin cannot supply the engine assemblers.
            # Repair their steel belt even when personal turret steel is paid.
            order.extend(("bus-blue-link-steel-plate-","bus-blue-link-engine-","bus-"+BLUE))
    broken=[k for k in bus.get("jobs",()) if k.startswith(tuple(order)) and rebuilding(projects[k])]
    for key in sorted(broken,key=lambda k:next(i for i,prefix in enumerate(order) if k.startswith(prefix))):
        p=projects[key]
        if p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("transport") not in ("belt","pipe"):
            continue
        if key=="bus-steel-plate":
            absent=[r for r in p["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned]
            if absent and all(r["item"]=="steel-furnace" for r in absent):
                continue
        if key=="bus-petrochem":
            # A refinery uses the same steel as the battery. Only the
            # crude header is required for the first oil-fed turret.
            if not any(r.get("fluid")=="crude-oil" and r["item"] in ("pipe","pipe-to-ground") and
                       slot_key(wm.surface,position(r)) not in wm.registry.owned for r in p["parts"]):
                continue
            bus["current"]=key
            return construct(wm,p,header="crude-oil")
        bus["current"]=key
        if step:=construct(wm,p):
            return step
        if p["status"]=="building":
            return


def defence_upgrade(wm):
    """Use the stocked military labs during a siege, leaving the silo in the queue."""
    if "flamethrower" not in wm.done:
        return "flamethrower"
    if (wm.mem.get("expedition") or wm.mem.get("cargo") or wm.mem.get("launched")
            or not wm.mem.get("factory_bus",{}).get("oil_connected")):
        return
    lines=[p for p in wm.registry.projects.values() if p.get("kind")=="flame"
           and p.get("front") and p["surface"]==wm.surface and p.get("owner")=="self"
           and p.get("status")=="running"]
    if len(lines)<2:
        return
    # Do not make blue science or an unbuilt battery workshop a new
    # dependency of the defences already firing on this map.
    if "refined-flammables-1" not in wm.done:
        return "refined-flammables-1"
    if ("laser" in wm.done and "laser-turret" not in wm.done
            and wm.mem.get("power",{}).get("capacity_kw",0)>=25000
            and wm.registry.projects.get("bus-battery",{}).get("produced_tick")
            and any(contents(e,"input")[BLUE]>0 and 0<=wm.tick-e["last"]<7200
                    for e in wm.registry.local(wm.surface,"lab") if e["project"]=="bus-chemical-labs")):
        return "laser-turret"
    if ("physical-projectile-damage-2" in wm.done and "physical-projectile-damage-3" not in wm.done
            and sum(e["project"].startswith("guard-") for e in wm.registry.local(wm.surface,"gun-turret"))>=3):
        return "physical-projectile-damage-3"
    if ("rocketry" not in wm.done and {"explosives","flamethrower","rocket-silo"}<=wm.done
            and wm.local.get("raids") and any(e.get("name","").endswith("-spawner")
                for e in wm.local.get("nests",{}).values())):
        return "rocketry"
    from faiThink.planners.ordnance import speed_upgrade
    if "rocket" in wm.mem.get("factory_bus",{}).get("stages",{}):
        return speed_upgrade(wm)


def rush_research(wm):
    """Move a limited set of defence upgrades forward only after real lab intake."""
    from faiThink.skills.base import Step,research
    from faiThink.social.ownership import can_research
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or not wm.complete
            or wm.me.get("remote_view") or wm.mem.get("goal")!="auto" or not can_research(wm)
            or not wm.fresh("world","research") or not {BLACK,"flammables"}<=wm.done
            or not wm.registry.projects.get("bus-"+BLACK,{}).get("produced_tick")
            or not severe(wm)
            or not any(e["project"]=="bus-chemical-labs" and contents(e,"input")[BLACK]>0
                       and 0<=wm.tick-e["last"]<7200 for e in wm.registry.local(wm.surface,"lab"))):
        return
    tech=defence_upgrade(wm)
    if not tech or wm.research.get("current")==tech:
        return
    queue=wm.research.get("queue") or []
    if tech in queue:
        return Step("prioritize_research",dict(tech=tech),dict(kind="research",tech=tech,first=True),
                    "research","黑瓶已送达，优先研究防线升级 "+tech)
    # Leave existing research and all accumulated progress intact.
    if len(queue)<min(7,wm.cfg["factory"]["research_queue"]+1):
        return research(tech)
