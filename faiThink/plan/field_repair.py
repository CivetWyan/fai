"""Check off-screen destruction reports against the actual site before rebuilding."""
from collections import Counter
from math import dist

from faiThink.core.registry import position, slot_key
from faiThink.skills.base import walk
from faiThink.skills.military import TOWER, AMMO


def remember_loss(wm,hit):
    """Persist an exact last-seen position until the next actual view of it."""
    if (not hit.get("lost") or not hit.get("pos") or wm.surface!="nauvis" or wm.players
            or wm.mem.get("shared") or hit.get("surface",wm.surface)!=wm.surface):
        return
    if hit.get("name") in ("locomotive","cargo-wagon","fluid-wagon"):
        from faiThink.skills.rail_recovery import remember
        remember(wm,hit)
        return
    key=slot_key(wm.surface,hit["pos"])
    old=wm.registry.owned.get(key)
    if (not old or old["last"]>=hit["tick"] or (hit.get("name") and hit["name"]!=old["name"])):
        return
    pid=old["project"]
    if pid.startswith(("well-1","bus-","dual-")) or pid in ("silo-1","landing-nauvis"):
        checks=wm.local.setdefault("loss_checks",{})
        checks[key]=max(checks.get(key,0),hit["tick"])


def recover_losses(wm,store):
    """Recover outstanding construction checks without reviving old combat alerts."""
    if wm.surface!="nauvis" or not wm.mem.get("factory_bus") or not wm.registry.owned:
        return
    for row in store.recent("event",1200):
        e=row.get("event") or {}
        if (e.get("kind")=="alert" and e.get("type")=="entity_destroyed" and e.get("surface")==wm.surface
                and 0<=wm.tick-e.get("tick",-108001)<108000):
            remember_loss(wm,dict(pos=e.get("pos"),name=e.get("proto") or e.get("target"),tick=e["tick"],lost=True))


def ore_source(p):
    """Recognize remote extraction independently of whether a train carries its output."""
    if p.get("kind")!="belt-mine":
        return False
    raw={"iron-ore","copper-ore","stone","coal"}
    return bool(p.get("regional_mine") and p.get("reserve_ore") in raw or
                p.get("id","").startswith("bus-mine-regional-") and p.get("resource") in raw-{"coal"})


def iron_outage(wm):
    """An empty, fuelled furnace bank can have no working furnace at all."""
    if wm.surface!="nauvis" or not wm.complete or not wm.fresh("view","world","self","inv"):
        return False
    from faiThink.core.registry import contents
    pid="bus-materials"
    box=wm.registry.projects.get(pid,{}).get("bins",{}).get("iron-plate",{}).get("pos")
    e=box and wm.registry.owned.get(slot_key(wm.surface,box))
    if (not e or e["project"]!=pid or not 0<=wm.tick-e.get("last",-10800)<10800
            or contents(e)["iron-plate"]>=12):
        return False
    bank=[v for v in wm.registry.local(wm.surface)
          if v["project"] in ("bus-iron-plate","bus-second-iron-plate","bus-regional-iron-plate")
          and v["name"].endswith("-furnace") and 0<=wm.tick-v["last"]<10800]
    return len(bank)>=10 and sum(v.get("status")=="no_ingredients" for v in bank)*5>=len(bank)*4


def inspection_open(wm,ticket):
    """One depot stop and one finite outbound journey, even with many pickups."""
    age=wm.tick-ticket["start"]
    if not 0<=age<13800:
        return False
    if age<7200:
        return True
    return (ticket.get("severe") and 0<=wm.tick-ticket.get("depart",-7800)<7800
            and ticket["start"]<=ticket["depart"]<ticket["start"]+7200)


def urgent_inspection(wm):
    """Finish a single interrupted inspection before the last construction stock runs out."""
    bus=wm.mem.get("factory_bus",{})
    if (not bus or wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.me.get("remote_view")
            or wm.mem.get("expedition") or wm.mem.get("cargo") or wm.players or wm.mem.get("shared")
            or wm.mode!="normal" or not wm.complete or wm.local.get("sortie") or wm.local.get("staging_raid")):
        return False
    ticket=bus.get("iron_visit",{})
    if ticket and (not 0<=wm.tick-ticket["start"]<18000 or
                   not ticket.get("severe") and wm.tick-ticket["start"]>=10800 and iron_outage(wm)):
        bus.pop("iron_visit",None)
        ticket={}
    if ticket and not inspection_open(wm,ticket):
        return False
    if not ticket and (wm.queued or dist(wm.pos,wm.local["base"])>116):
        return False
    reports=list(pending_losses(wm))
    if not ticket and not iron_outage(wm):
        # Do not wait for the last plate to leave the depot after a repeat
        # hit on the high-impact feeder. The alert prompts a site visit only.
        def repeat_pole(e):
            p=wm.registry.projects[e["project"]]
            receipt=p.get("power_restored",{})
            return (e.get("name") in ("small-electric-pole","medium-electric-pole")
                    and receipt.get("observed",0)>=12 and receipt.get("working",0)>=6
                    and receipt.get("grid")==wm.mem.get("power",{}).get("network")
                    and sum(r["name"]=="electric-mining-drill" and r["project"]==e["project"]
                            and dist(e["pos"],r["pos"])<=28 for r in reports)>=2)
        reports=[e for e in reports if repeat_pole(e)]
    for e in reports:
        p=wm.registry.projects[e["project"]]
        if (p.get("owner")=="self" and p.get("transport")=="belt" and p.get("installed") and ore_source(p)
                and (p.get("reserve_ore") or p.get("resource"))=="iron-ore"
                and dist(e["pos"],wm.local["base"])>125 and not wm.visible(e["pos"])
                and (not ticket or ticket["pid"]==e["project"])):
            if not ticket:
                bus["iron_visit"]=dict(pid=e["project"],start=wm.tick)
            return True
    bus.pop("iron_visit",None)
    return False


def visit_priority(wm):
    """A severed large iron feed gets one bounded trip ahead of routine deliveries."""
    if not urgent_inspection(wm):
        return 724
    visit=wm.mem["factory_bus"]["iron_visit"]
    if not visit.get("severe"):
        # A lone alarm still uses the existing rank. Only count related
        # losses from the same line. The actual rebuild requires a new view.
        losses=[e for e in pending_losses(wm) if e["project"]==visit["pid"]]
        for pole in losses:
            if pole["name"] not in ("small-electric-pole","medium-electric-pole"):
                continue
            nearby=Counter(e["name"] for e in losses if dist(pole["pos"],e["pos"])<=42)
            if nearby["transport-belt"] and iron_outage(wm):
                # A single lost feeder pole and conveyor can stop every drill
                # with no drill casualties. Verify both before rebuilding.
                visit.update(severe=True,severed=True)
                break
            if nearby["electric-mining-drill"]>=2 and nearby.total()>=8:
                visit["severe"]=True
                break
    return 729 if visit.get("severe") else 726


def ore_reports(wm,reports,active):
    # Do not add up unrelated alerts at opposite ends of the base.
    groups={}
    for e in reports:
        groups.setdefault(e["project"],[]).append(e)
    if active.get("name")=="inspect-reserve" and 0<=wm.tick-active["last"]<3600:
        if trip:=groups.get(wm.local.get("inspection")):
            return trip
    ticket=wm.mem.get("factory_bus",{}).get("iron_visit",{})
    if ticket.get("pid") in groups and inspection_open(wm,ticket):
        return groups[ticket["pid"]]
    if dist(wm.pos,wm.local["base"])<=115:
        severe=[rows for rows in groups.values() if len(rows)>=12 or
                len(rows)>=6 and sum(e["name"]=="electric-mining-drill" for e in rows)>=2]
        if severe:
            return min(severe,key=lambda rows:
                       min(dist(wm.pos,e["pos"]) for e in rows)-2*min(36,len(rows)))
    # A minor loss needs corroboration by actual furnace starvation.
    hot=[e for e in wm.registry.local(wm.surface) if e["project"] in ("bus-iron-plate","bus-second-iron-plate")
         and e["name"].endswith("-furnace") and 0<=wm.tick-e["last"]<7200]
    if (len(hot)<6 or sum(e.get("status")=="no_ingredients" for e in hot)*2<len(hot)
            or not any(e.get("status")=="working" for e in hot) and not iron_outage(wm)):
        return []
    projects=wm.registry.projects
    return [e for e in reports if (projects[e["project"]].get("reserve_ore")
            or projects[e["project"]].get("resource"))=="iron-ore"]


def reserve_alerts(wm):
    """A grouped alert may outlive all individual watch messages on a long trip."""
    if wm.surface!="nauvis" or wm.mem.get("shared") or wm.players:
        return
    for pid,p in wm.registry.projects.items():
        pos=p.get("regional_mine")
        if (not pos or not ore_source(p)
                or p.get("transport")!="belt" or p.get("owner")!="self" or p["surface"]!=wm.surface
                or p["status"]!="running" or not p.get("installed")):
            continue
        hit=max((a for a in wm.local.get("breaches",()) if a.get("lost",0)>=6 and a.get("pos")
                and 0<=wm.tick-a["tick"]<108000 and a["tick"]>p["installed"] and dist(a["pos"],pos)<=35),
                key=lambda a:a["tick"],default=None)
        if not hit:
            continue
        # Only request a look. The registry still needs a complete, fresh
        # visible footprint before declaring any machine lost.
        nearby=[r for r in p["parts"] if dist(position(r),hit["pos"])<=24]
        for r in sorted(nearby,key=lambda r:dist(position(r),hit["pos"])):
            key=slot_key(wm.surface,position(r))
            e=wm.registry.owned.get(key)
            if (e and e["project"]==pid and e["name"]==p.get("confirmed",{}).get(key)
                    and e["last"]<hit["tick"]):
                yield key,hit["tick"]
                break


def pending_losses(wm):
    # A destruction alert can arrive hundreds of tiles from the player.
    # It is evidence for a visit, never permission to remove an entity.
    local=wm.local
    checks=local.setdefault("loss_checks", {})
    owned=wm.registry.owned
    projects=wm.registry.projects
    for key,tick in reserve_alerts(wm):
        checks[key]=max(checks.get(key,0),tick)
    for hit in local.get("attacks",()):
        remember_loss(wm,hit)
    for key,tick in list(checks.items()):
        e=owned.get(key)
        if (not e or e["last"]>=tick or e["project"] not in projects
                or projects[e["project"]]["status"]=="abandoned"):
            checks.pop(key,None)
            continue
        if e["surface"]==wm.surface:
            yield e


def station_feeder(wm,p):
    """A coal feed commissioned with a working regional generator bank."""
    if (p.get("owner")!="self" or p.get("transport")!="belt" or p.get("surface")!=wm.surface
            or not p.get("installed") or p.get("stage")!="regional-station"
            or not (p.get("kind")=="belt-mine" and p.get("resource")=="coal"
                    or p.get("kind")=="district" and "-link-mine-" in p["id"] and p["id"].endswith("-coal"))):
        return False
    station=wm.registry.projects.get("bus-regional-station",{})
    return bool(station.get("owner")=="self" and station.get("surface")==wm.surface
                and station.get("kind")=="belt-power" and station.get("produced_tick"))


def stage_inspection(wm,target,reports):
    """One bounded depot visit if a major raid would require a second long trip."""
    from faiThink.core.registry import contents
    projects=wm.registry.projects
    if (dist(target["pos"],wm.local["base"])<210 or dist(wm.pos,wm.local["base"])>115
            or wm.frames["inv"]["main"].get("free",0)<8):
        return
    nearby=[e for e in reports if dist(target["pos"],e["pos"])<=58]
    drills=sum(e["name"]=="electric-mining-drill" for e in nearby)
    if len(nearby)<12 or drills<3:
        return
    shortages=[]
    for pid,item,goal in (("bus-materials","iron-plate",min(320,100+10*drills)),
                          ("bus-tools","iron-gear-wheel",min(120,20+5*drills)),
                          ("bus-tools","transport-belt",max(40,min(90,len(nearby))))):
        depot=projects.get(pid,{})
        pos=depot.get("bins",{}).get(item,{}).get("pos")
        if (not pos or wm.stock[item]>=goal or depot.get("owner")!="self"
                or depot.get("surface")!=wm.surface or depot.get("transport")!="belt"
                or depot.get("status") not in ("running","installed")):
            continue
        saved=wm.registry.owned.get(slot_key(wm.surface,pos),{})
        if saved.get("project")!=pid or not 0<=wm.tick-saved.get("last",0)<=18000:
            continue
        if contents(saved)[item]>=max(25,goal-wm.stock[item]):
            shortages.append((dist(wm.pos,pos),pos))
    if len(shortages)<2:
        return
    order=wm.local.get("inspection_load",{})
    if order.get("project")==target["project"] and 0<=wm.tick-order["at"]<10800:
        if wm.tick-order["at"]>=2100:
            return
    else:
        order=wm.local["inspection_load"]=dict(at=wm.tick,project=target["project"])
    _,pos=min(shortages)
    if wm.visible(pos) and dist(wm.pos,pos)<94:
        return
    if (dist(wm.pos,pos)+dist(pos,target["pos"])-dist(wm.pos,target["pos"])
            >dist(target["pos"],wm.local["base"])*.85):
        return
    # The previous reading justifies a walk only. On arrival all transfers
    # use the fresh, owner-checked inventory below.
    return walk(wm,pos,"远矿集中报损，先核实可用的抢修备料",4,"inspect-damage")


def inspection_belts(wm,target,ticket):
    """Bring a few repair belts even if the workshop has already run out of plate."""
    from faiThink.plan.economy import hand_bill
    from faiThink.plan.supply_chain import idle_steel
    from faiThink.skills.base import craft
    if (not ticket.get("severed") or ticket.get("pid")!=target["project"] or ticket.get("depart")
            or wm.queued or not 0<=wm.tick-ticket["start"]<7200 or dist(wm.pos,wm.local["base"])>116
            or not iron_outage(wm) or wm.stock["transport-belt"]>=4):
        return
    for n in (4,2):
        if wm.stock["transport-belt"]>=n:
            break
        bill=hand_bill({"transport-belt":n},wm.stock,wm.done)
        if not bill.locked and not bill.missing and bill.crafts["transport-belt"]:
            return craft(wm,"transport-belt",bill.crafts["transport-belt"],target["project"],
                         "随身备好铁矿抢修带")
        if step:=idle_steel(wm,wm.registry.projects[target["project"]],bill,survey=True):
            return step


def inspect_reserve(wm,*,fuel=False):
    """Investigate starved smelters or a reported mass loss on a running boiler feed."""
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.mem.get("goal")!="auto"
            or not wm.complete or wm.me.get("remote_view") or wm.mode!="normal"
            or wm.mem.get("cargo") or wm.mem.get("expedition") or not wm.fresh("view","world","self","inv")
            or not wm.mem.get("factory_bus") or any(e[1]=="unit" and dist(e[2:4],wm.pos)<40
                                                    for e in wm.view.get("enemies",()))):
        return
    projects=wm.registry.projects
    def source(p):
        if fuel:
            return station_feeder(wm,p)
        return (p.get("owner")=="self" and p.get("surface")==wm.surface and p.get("kind")=="belt-mine"
                and p.get("transport")=="belt" and p.get("installed") and
                ore_source(p))
    reports=[e for e in pending_losses(wm) if source(projects[e["project"]]) and not wm.visible(e["pos"])
             and dist(e["pos"],wm.local["base"])>125]
    if not reports:
        return
    from faiThink.plan.district import power_damage
    if power_damage(wm):
        return
    active=wm.mem.get("active_job",{})
    observed=reports
    if fuel:
        if active.get("name")!="inspect-fuel" or not 0<=wm.tick-active["last"]<3600:
            if len(reports)<6 or dist(wm.pos,wm.local["base"])>110:
                return
    elif not (reports:=ore_reports(wm,reports,active)):
        return
    target=min(reports,key=lambda e:dist(wm.pos,e["pos"]))
    if not fuel:
        wm.local["inspection"]=target["project"]
        if step:=stage_inspection(wm,target,observed):
            return step
    if (dist(wm.pos,wm.local["base"])<115 and wm.frames["inv"]["main"].get("free",0)>=8
            and (len(reports)>=6 or any(a.get("lost",0)>=12 and a.get("pos") and dist(target["pos"],a["pos"])<=28
                    for a in wm.local.get("breaches",())))):
        # Load only from visible, capped builder bins before a long inspection.
        # No requisition or handcraft here. The exact bill comes from the site.
        from faiThink.skills.base import transfer
        from faiThink.core.registry import contents
        bins={"bus-tools":{"transport-belt":100,"iron-gear-wheel":100},
              "bus-materials":{"iron-plate":250,"copper-plate":60}}
        bins["builder-circuits"]={"electronic-circuit":100}
        drills=sum(e["name"]=="electric-mining-drill" and dist(target["pos"],e["pos"])<56 for e in observed)
        if drills>=6:
            bins["bus-tools"]["iron-gear-wheel"]=min(180,80+5*drills)
            bins["bus-materials"]["iron-plate"]=min(420,220+10*drills)
            bins["bus-materials"]["copper-plate"]=100
        from faiThink.skills.military import AP,reserve
        if reserve(wm,AP)<65:
            bins["bus-pickup-"+AP]={AP:100}
        if not fuel and wm.stock["battery"]<12 and not wm.stock["laser-turret"] and "laser-turret" in wm.done:
            from faiThink.plan.laser import carry
            if step:=carry(wm,outpost=target["pos"]):
                return step
        if not fuel:
            from faiThink.planners.mine_flame import stock_for_visit
            stock_for_visit(wm,target["pos"],bins)
        cargo=[]
        for pid,items in bins.items():
            p=wm.registry.projects.get(pid,{})
            if p.get("owner")!="self" or p.get("transport")!="belt":
                continue
            for item,want in items.items():
                pos=p.get("bins",{}).get(item,{}).get("pos")
                low=max(want//2,want-25) if drills>=6 and item!="transport-belt" else want//2
                if not pos or wm.stock[item]>=low or dist(wm.pos,pos)>98 or not wm.visible(pos):
                    continue
                e=wm.at(pos)
                if (not e or not wm.registry.owns(wm.surface,e) or e.get("type")!="container"
                        or wm.registry.owned[slot_key(wm.surface,pos)]["project"]!=pid):
                    continue
                count=min(want-wm.stock[item],contents(e)[item])
                if count>=(min(30,want//2) if drills>=6 else want//2):
                    cargo.append((dist(wm.pos,pos),item,count,e))
        if cargo:
            _,item,count,e=min(cargo)
            from faiThink.skills.logistics_self import builder_stack
            source=wm.registry.owned[slot_key(wm.surface,e["pos"])]
            count=min(contents(e)[item],builder_stack(wm,target["project"],source,item,count))
            return transfer(wm,"take",e,item,count,"inspect-damage","出发前装载矿场抢修材料 "+item)
    ticket=wm.mem["factory_bus"].get("iron_visit",{})
    if not fuel and (step:=inspection_belts(wm,target,ticket)):
        return step
    if (not fuel and ticket.get("pid")==target["project"] and ticket.get("severe")
            and 0<=wm.tick-ticket["start"]<7200 and (wm.stock["iron-plate"]>=80
            and wm.stock["transport-belt"]>=25 or ticket.get("severed") and
            (wm.stock["transport-belt"]>=2 or wm.queued["transport-belt"]))):
        ticket.setdefault("depart",wm.tick)
    reason="核查蒸汽电站供煤线的成片损毁警报" if fuel else "核查远端矿区损毁和供料"
    return walk(wm,target["pos"],reason,tol=5,project="inspect-damage")


def mine_kit(wm):
    """Finish a single depot trip for a verified large drill loss.

    A partially affordable mine otherwise competes with its own gun escort
    at every waypoint. Only stage real stocks from designated builder bins.
    """
    from faiThink.plan.district import rebuilding,power_damage
    from faiThink.plan.economy import hand_bill
    from faiThink.skills.logistics_self import pending_materials
    from faiThink.skills.military import AP,reserve
    from faiThink.core.registry import contents
    from faiThink.skills.base import transfer
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.mem.get("goal")!="auto"
            or not wm.complete or wm.me.get("remote_view") or wm.mode!="normal"
            or wm.mem.get("cargo") or wm.mem.get("expedition") or not wm.fresh("view","world","self","inv")
            or not bus or wm.queued or wm.frames["inv"]["main"].get("free",0)<5
            or power_damage(wm) or any(e[1]=="unit" and dist(e[2:4],wm.pos)<40
                                      for e in wm.view.get("enemies",()))):
        return
    mines=[]
    for pid in bus.get("jobs",()):
        p=wm.registry.projects.get(pid,{})
        if (p.get("kind")!="belt-mine" or not p.get("installed") or not rebuilding(p)
                or p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("transport")!="belt"
                or not (ore_source(p) or station_feeder(wm,p))):
            continue
        lost=[r for r in p["parts"] if (key:=slot_key(wm.surface,position(r))) not in wm.registry.owned
              and key not in p.get("dry_slots",{}) and p.get("confirmed",{}).get(key)==r["item"]]
        drills=[position(r) for r in lost if r["item"]=="electric-mining-drill"]
        if drills:
            mines.append((-len(drills),dist(wm.pos,drills[0]),pid,drills[0],Counter(r["item"] for r in lost)))
    if not mines or min(mines)[0]>-3:
        return
    _,_,pid,center,_=min(mines)
    lost=sum((items for _,_,_,pos,items in mines if dist(center,pos)<60),Counter())
    bill=hand_bill(pending_materials(wm,lost),wm.stock,wm.done)
    home=dist(wm.pos,wm.local["base"])<100
    stage=wm.mem.get("active_job",{})
    loading=home and stage.get("name")=="mine-kit" and 0<=wm.tick-stage["last"]<1200
    from faiThink.skills.gather import extra_timber,timber
    if not home and (step:=extra_timber(wm,pid)):
        return step
    if bill.locked or (not bill.missing and not loading):
        return
    # A paid mine can still be stranded by a single wooden pole ghost.
    # Finish loading the drill kit in town before seeking a distant grove.
    if bill.missing["wood"] and wm.view.get("trees"):
        step=timber(wm,pid,scout_further=False)
        if step:
            return step
    count=lost["electric-mining-drill"]
    bins=[("bus-materials","iron-plate",min(420,180+10*count)),
          ("bus-tools","iron-gear-wheel",min(180,60+5*count)),
          ("builder-circuits","electronic-circuit",min(150,60+3*count)),
          ("bus-tools","transport-belt",min(200,60+lost["transport-belt"])),
          ("bus-materials","copper-plate",65),("bus-pickup-"+AP,AP,100)]
    for source,item,target in bins:
        have=reserve(wm,item) if item==AP else wm.stock[item]
        if not bill.missing[item] and (not home or have>=target*.65):
            continue
        p=wm.registry.projects.get(source,{})
        pos=p.get("bins",{}).get(item,{}).get("pos")
        if not pos or p.get("owner")!="self" or p.get("transport")!="belt" or p.get("surface")!=wm.surface:
            continue
        e=wm.registry.owned.get(slot_key(wm.surface,pos))
        if not e or e["project"]!=source or e.get("name") not in ("wooden-chest","iron-chest","steel-chest"):
            continue
        if not wm.visible(pos):
            if contents(e)[item]>=min(30,max(1,bill.missing[item])) and (not home or bill.missing[item]):
                return walk(wm,pos,"回库备齐矿场抢修件 "+item,project=pid)
            continue
        box=wm.at(pos)
        if not box or box.get("type")!="container" or not wm.registry.owns(wm.surface,box):
            continue
        n=min(contents(box)[item],max(bill.missing[item],target-have))
        if n>=min(20,bill.missing[item] or 20):
            from faiThink.skills.logistics_self import builder_stack
            n=min(contents(box)[item],builder_stack(wm,pid,e,item,n))
            return transfer(wm,"take",box,item,n,pid,"装载矿场抢修件 "+item)
    mine=wm.registry.projects[pid]
    if (set(bill.missing)=={"wood"} and lost["small-electric-pole"] and bus.get("oil_connected")
            and wm.tick>=mine.get("timber_retry",0)):
        if not 0<=wm.tick-mine.setdefault("timber_start",wm.tick)<4800:
            mine.pop("timber_start",None)
            mine["timber_retry"]=wm.tick+5400
            return
        return timber(wm,pid)


def oil_kit(wm,well,reports):
    """Carry a replacement pump and guards together on the long trip to the well."""
    from faiThink.skills.logistics_self import supply
    projects=wm.registry.projects
    q=well["drill"]
    # Stage only once per incident. Once on site, normal supply and
    # construction handle the exact bill read back from the world.
    guard=well["guard"]
    if guard.get("departed"):
        return
    bill=Counter(e["name"] for e in reports if dist(e["pos"],q)<24)
    for pid,p in projects.items():
        if not pid.startswith(("well-1","bus-oil-")) or p["status"]!="degraded":
            continue
        for r in p["parts"]:
            if (dist(position(r),q)<24 and slot_key(wm.surface,position(r)) not in wm.registry.owned):
                bill[r["item"]]+=1
    guns=sum(dist(e["pos"],q)<=15 for e in wm.registry.local(wm.surface,TOWER))
    count=max(0,guard["count"]-guns)
    if count:
        bill[TOWER]=count
        bill[AMMO]=count*wm.cfg["reflex"]["ammo_min"]
    if bill:
        ready,step=supply(wm,bill,"well-1")
        if step or (not ready and wm.queued):
            return step
    guard["departed"]=wm.tick


def respond(wm):
    if not wm.mem.get("factory_bus") or wm.surface!="nauvis" or wm.me.get("remote_view") or not (
            wm.complete and wm.fresh("inv","view","world")):
        return
    projects=wm.registry.projects
    reports=list(pending_losses(wm))
    well=projects.get("well-1")
    if well and well.get("started"):
        from faiThink.skills.oil import transmission, well as restore
        from faiThink.planners.defense import cover
        q=well["drill"]
        hit=max((r for r in wm.local.get("attacks",()) if r.get("lost") and
                 r.get("name") in ("pumpjack","pipe","pipe-to-ground","small-electric-pole")
                 and dist(r["pos"],q)<24 and r["tick"]>=well["created_tick"]),
                key=lambda r:r["tick"],default=None)
        guard=well.get("guard")
        if hit and (not guard or hit["tick"]>guard["tick"]):
            x,y=(a-b for a,b in zip(q,wm.local["base"]))
            u,v=((1 if x>=0 else -1),0) if abs(x)>=abs(y) else (0,(1 if y>=0 else -1))
            n=3 if guard and hit["tick"]-guard["tick"]>1200 else 2
            guard=well["guard"]=dict(tick=hit["tick"],u=u,v=v,count=max((guard or {}).get("count",0),n))
        if guard and not guard.get("departed"):
            wm.mem["waiting"]="准备油井抢修件、机枪炮塔和弹药"
            step=oil_kit(wm,well,reports)
            if step or not guard.get("departed"):
                return step
        # Restore previously commissioned relay spans as well as the pump.
        if any(k.startswith("well-1-relay-") and p["status"]!="running" for k,p in projects.items()):
            ready,step=transmission(wm,q,"well-1")
            if not ready:
                return step
        if guard:
            if step:=cover(wm,"guard-well",q,guard["u"],guard["v"],guard["count"]):
                return step
        if well["status"]!="running":
            wm.mem["waiting"]="核实并恢复抽油机和油井电源"
            ready,step=restore(wm)
            if not ready:
                return step
    if reports:
        target=min(reports,key=lambda e:dist(wm.pos,e["pos"]))
        if not wm.visible(target["pos"]):
            return walk(wm,target["pos"],"核实远处厂区的损毁警报",tol=5,project="inspect-damage")
