"""Commit to one observable construction result across individual game actions."""
from collections import Counter
from dataclasses import dataclass
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.planners.fields import primary_drill

DRILL="electric-mining-drill"
TOWER="flamethrower-turret"


@dataclass(frozen=True)
class Goal:
    job: str
    site: str
    title: str
    remaining: int
    distance: int
    target: int = 1

    def choice(self):
        return dict(name=self.job,title=self.title,distance=self.distance)


def safe(wm,bus):
    return (wm.mem.get("goal")=="auto" and wm.surface=="nauvis" and bus.get("oil_connected")
            and wm.mode=="normal" and wm.complete and wm.fresh("world","view","inv","self")
            and not wm.players and not wm.mem.get("shared") and not wm.me.get("remote_view")
            and not wm.me.get("driving") and not wm.me.get("cursor")
            and not wm.mem.get("expedition") and not wm.mem.get("cargo") and not wm.local.get("sortie")
            and not wm.local.get("staging_raid") and wm.me.get("health",0)>=200
            and not any(e[1]=="unit" and dist(wm.pos,e[2:4])<48 for e in wm.view.get("enemies",()))
            and not any(0<=wm.tick-a["tick"]<720 and dist(wm.pos,a.get("pos") or wm.pos)<55
                        for a in wm.local.get("attacks",())))




def prior_grove(wm,center):
    """Only revisit the vicinity of a recent harvest. Pick a real tree on arrival."""
    trip=wm.local.get("wood_trip",{})
    origin=trip.get("origin")
    if (origin and trip.get("cut") and 0<=wm.tick-trip.get("tick",-90000)<90000
            and dist(origin,center)<92 and not wm.visible(origin)):
        return origin


def field_options(wm,bus):
    """Take a verified load to a known breach, or repair with materials found on site."""
    from faiThink.plan.district import rebuilding
    from faiThink.plan.field_repair import ore_source,station_feeder
    from faiThink.plan.supply_chain import missing
    from faiThink.plan.economy import hand_bill
    from faiThink.skills.logistics_self import pending_materials
    close_to_base=dist(wm.local["base"],wm.pos)<115
    for key in bus.get("jobs",()):
        site=wm.registry.projects.get(key)
        if (not site or not site.get("installed") or not rebuilding(site)
                or site.get("kind")!="belt-mine" or site.get("transport")!="belt"
                or site.get("owner")!="self" or site.get("surface")!=wm.surface
                or not (ore_source(site) or station_feeder(wm,site))
                or wm.tick<max(site.get("outpost_retry",0),site.get("check_after",0))):
            continue
        lost=missing(wm,site)
        if not lost or len(lost)>100 or wm.queued and not any(wm.queued[r["item"]] for r in lost):
            continue
        q=min((position(r) for r in lost),key=lambda xy:dist(wm.pos,xy))
        remote=close_to_base or dist(wm.pos,q)>112
        if (dist(wm.pos,q)>510 or dist(wm.local["base"],q)<135
                or any(dist(q,position(r))>70 for r in lost)
                or any(u[1] in ("unit","turret") and dist(q,u[2:4])<36 for u in wm.view.get("enemies",()))):
            continue
        need=Counter(r["item"] for r in lost)
        if set(need)-{DRILL,"small-electric-pole","medium-electric-pole",
                                       "transport-belt","fast-transport-belt","underground-belt","splitter"}:
            continue
        if not need[DRILL]:
            # A short missing section can isolate an otherwise intact field.
            # Require a confirmed outlet, a real loss and an affordable local bill.
            if (site.get("freight") or not ore_source(site) or len(lost)>24
                    or set(need)-{"transport-belt","underground-belt","small-electric-pole","medium-electric-pole"}
                    or not any(primary_drill(r) and dist(q,position(r))<48 and
                               (e:=wm.registry.owned.get(slot_key(wm.surface,position(r))))
                               and e["project"]==key and e["name"]==DRILL
                               and 0<=wm.tick-e["last"]<54000 and e.get("status")!="no_minable_resources"
                               for r in site["parts"])
                    or remote and (len(lost)<3 or (site.get("reserve_ore") or site.get("resource"))!="iron-ore")):
                continue
        if remote and (not ore_source(site) or site.get("freight")
                       or (site.get("reserve_ore") or site.get("resource"))!="iron-ore"
                       or wm.stock[DRILL]<min(3,need[DRILL]) or need[DRILL] and not any(primary_drill(r) for r in lost)
                       or any(0<=wm.tick-a["tick"]<900 and dist(a.get("pos") or q,q)<50
                              for a in wm.local.get("attacks",()))):
            continue
        # Never require the entire drill bank to be affordable before
        # reconnecting the first one. Keep the full registered plan.
        partial=dict(need)
        if need[DRILL]:
            partial[DRILL]=1
        bill=hand_bill(pending_materials(wm,partial),wm.stock,wm.done)
        trees=any(dist(q,xy)<=88 for xy in wm.view.get("trees",()))
        known=wm.stock[DRILL] and prior_grove(wm,q)
        if bill.locked or bill.missing and not ((trees or known) and set(bill.missing)=={"wood"}):
            continue
        # Reconnect the common feed and at least one drill. The rest of the
        # bank can be dispatched separately without reopening this milestone.
        yield ((bus.get("mission",{}).get("site")!=key,remote,not bool(site.get("power_restored"))),
               bool(bill.missing),round(dist(wm.pos,q)),key,len(lost),
               len(lost)-need[DRILL]+min(need[DRILL],max(1,wm.stock[DRILL])))


def repair_field(wm,key,center):
    """Harvest, craft or install within one confirmed breach, never visit an unrelated depot."""
    from faiThink.plan.supply_chain import missing,eligible,repair
    from faiThink.plan.economy import hand_bill
    from faiThink.skills.logistics_self import pending_materials
    from faiThink.skills.base import craft
    from faiThink.skills.gather import timber,safe_route
    from faiThink.skills.district import short_batch
    site=wm.registry.projects[key]
    if not eligible(wm) or site.get("owner")!="self" or site.get("surface")!=wm.surface:
        return
    lost=missing(wm,site)
    need=Counter(r["item"] for r in lost)
    if not lost:
        return
    poles="small-electric-pole"
    # The accepted grove lies up to 88 tiles from the repair. Do not recall
    # a loaded miner at the 65-tile approach boundary before it cuts the tree.
    # Finish a short on-site reserve for adjacent outages in the same trip.
    if need[poles]>wm.stock[poles] and not wm.queued and dist(wm.pos,center)<=102:
        from faiThink.skills.gather import extra_timber
        if wm.stock["wood"]<12 and (step:=extra_timber(wm,key)):
            return step
        if hand_bill({poles:need[poles]},wm.stock,wm.done).missing["wood"]:
            if step:=timber(wm,key,scout_further=False,within=(center,88)):
                return step
            if wm.stock[DRILL] and (origin:=prior_grove(wm,center)) and safe_route(wm,"wood")(origin):
                from faiThink.skills.base import walk
                return walk(wm,origin,"复查矿场附近已采过木材的林地",tol=10,project=key)
            return
    if dist(wm.pos,center)>65 and (wm.stock[DRILL] or not need[DRILL]):
        from faiThink.skills.base import walk
        from faiThink.planners.mine_flame import resupply
        task=wm.mem["factory_bus"].get("mission",{})
        if (not task or 0<=wm.tick-task["start"]<1200) and (extra:=resupply(wm,site,center)):
            return extra
        return walk(wm,center,"携已备矿机前往确认受损的矿区" if need[DRILL] else "复通矿机下游断带和电杆",
                    tol=12,project=key)
    if not wm.queued:
        if need[poles]>wm.stock[poles]:
            wood=hand_bill({poles:need[poles]},wm.stock,wm.done)
            if not wood.missing and not wood.locked and wood.crafts[poles]:
                return craft(wm,poles,min(wood.crafts[poles],wm.cfg["executor"]["max_craft"]),key,
                             "先补齐现场断开的矿区电杆")
        for item in ("transport-belt","medium-electric-pole","underground-belt","splitter","fast-transport-belt"):
            if need[item]<=wm.stock[item]:
                continue
            bill=hand_bill({item:need[item]},wm.stock,wm.done)
            if not bill.locked and not bill.missing and bill.crafts[item]:
                return short_batch(wm,craft(wm,item,min(wm.cfg["executor"]["max_craft"],bill.crafts[item]),
                                            key,"先补足矿场公用出料带和电力支线"))
        if not wm.stock[DRILL]:
            other=pending_materials(wm,need)
            for n in range(min(need[DRILL],wm.cfg["executor"]["max_craft"]),0,-1):
                bill=hand_bill({**other,DRILL:n},wm.stock,wm.done)
                if not bill.locked and not bill.missing:
                    return short_batch(wm,craft(wm,DRILL,n,key,"保留线路材料，先恢复一批矿机"))
    step=repair(wm,site)
    if (step and step.name in ("walk_to","mine","place","place_series","repair","rotate","cut_tree")
            and dist(step.expect.get("destination") or step.expect.get("pos") or wm.pos,center)<=90):
        return step


def coal_start(wm,bus):
    """Restart the dry coal main before requiring the full reserve field to be paid for."""
    from faiThink.plan.economy import hand_bill
    from faiThink.plan.progress import safe_shift,survey_in_progress
    if (survey_in_progress(bus) or not safe_shift(wm,bus) or wm.queued and not wm.queued[DRILL]
            or wm.frames["inv"]["main"]["free"]<4):
        return
    if sum(e["project"]=="bus-power" and e.get("status")=="no_fuel" and 0<=wm.tick-e["last"]<36000
           for e in wm.registry.local(wm.surface,"boiler"))<2:
        return
    from faiThink.skills.reuse_drills import reclaim
    bill=hand_bill({DRILL:1},wm.stock,wm.done)
    need_recovery=(not (wm.stock[DRILL] or wm.queued[DRILL]) and
                   (wm.stock["iron-plate"]<55 or bill.missing or bill.locked))
    for key in bus.get("jobs",()):
        site=wm.registry.projects.get(key,{})
        if (site.get("reserve_ore")!="coal" or site.get("owner")!="self" or site.get("surface")!=wm.surface
                or not site.get("regional_mine") or site.get("kind")!="belt-mine" or site.get("installed")
                or site.get("freight") or site.get("transport")!="belt" or site.get("status")!="building"
                or not site.get("confirmed") or not site.get("field_departure")
                or wm.tick<max(site.get("coal_retry",0),site.get("check_after",0))):
            continue
        center=site["regional_mine"]
        if (dist(wm.pos,wm.local["base"])>125 and dist(wm.pos,center)>145 or
                any(e[1] in ("unit","turret") and dist(center,e[2:4])<40 for e in wm.view.get("enemies",()))):
            continue
        left=placed=0
        for row in site["parts"]:
            k=slot_key(wm.surface,position(row))
            if k in site.get("dry_slots",{}):
                continue
            e=wm.registry.owned.get(k)
            if e and e.get("project")==key and e["name"]==row["item"]:
                placed+=int(primary_drill(row))
            elif row["item"]==DRILL and not e:
                left+=int(primary_drill(row))
            else:
                break
        else:
            if left and placed<6 and (not need_recovery or reclaim(wm,key)):
                return Goal("start-coal",key,"缺煤，接通首批矿机",left,round(dist(wm.pos,center)),min(6-placed,left))


def install_coal(wm,key):
    from faiThink.skills.district import construct
    site=wm.registry.projects[key]
    wm.mem["factory_bus"]["current"]=key
    if wm.stock[DRILL]<6 and wm.stock["iron-plate"]<115:
        from faiThink.skills.reuse_drills import reclaim
        if step:=reclaim(wm,key):
            return step
    step=construct(wm,site)
    if not step or step.project!=key:
        return
    if step.name=="craft" and step.args.get("recipe")!=DRILL:
        return
    if step.name in ("place","place_series","walk_to","mine","craft"):
        return step


def replacement_load(wm,bus):
    """Collect a bounded load for nearby damaged mines on the same journey."""
    from faiThink.plan.supply_chain import missing
    from faiThink.plan.field_repair import ore_source
    from faiThink.skills.reuse_drills import reclaim
    if (wm.queued or dist(wm.pos,wm.local["base"])>108
            or wm.stock[DRILL]>=24 or wm.frames["inv"]["main"]["free"]<5):
        return
    debts=[]
    for key in bus.get("jobs",()):
        p=wm.registry.projects.get(key,{})
        if (not ore_source(p) or p.get("surface")!=wm.surface or p.get("owner")!="self"
                or p.get("transport")!="belt" or not p.get("installed")
                or p.get("status") not in ("degraded","building") or p.get("freight")
                or (p.get("reserve_ore") or p.get("resource"))!="iron-ore"
                or wm.tick<max(p.get("outpost_retry",0),p.get("check_after",0))):
            continue
        slots=[position(r) for r in missing(wm,p) if primary_drill(r)]
        if not slots or dist(wm.local["base"],slots[0])<135:
            continue
        debts.append((-len(slots),key,slots[0]))
    if not debts:
        return
    _,key,center=min(debts)
    count=min(24,sum(-n for n,_,q in debts if dist(q,center)<65))
    if count>wm.stock[DRILL] and wm.stock["iron-plate"]<max(200,count*10+40) and (step:=reclaim(wm,key)):
        needed=count-wm.stock[DRILL]
        return Goal("reuse-drills",key,"为受损铁矿回收闲置矿机",needed,round(dist(wm.pos,step.expect["pos"])),needed)


def repair_bin(wm,bill):
    """Only a real, capped construction outlet can fund a shortfall off site."""
    from faiThink.core.registry import contents
    plate="iron-plate"
    if (set(bill.missing)!={plate} or not 0<bill.missing[plate]<=200 or wm.queued
            or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]+2):
        return
    depot=wm.registry.projects.get("bus-materials",{})
    slot=depot.get("bins",{}).get(plate,{})
    pos=slot.get("pos")
    if (not pos or not slot.get("limit") or depot.get("owner")!="self"
            or depot.get("surface")!=wm.surface or depot.get("transport")!="belt"
            or depot.get("status") not in ("installed","running") or dist(wm.pos,pos)>155):
        return
    row=wm.registry.owned.get(slot_key(wm.surface,pos))
    if (not row or row["project"]!="bus-materials" or not row.get("unit")
            or contents(row)[plate]<bill.missing[plate] or not 0<=wm.tick-row["last"]<5400):
        return
    if wm.visible(pos):
        actual=wm.at(pos,row["name"])
        if (not wm.registry.owns(wm.surface,actual) or actual.get("type")!="container"
                or contents(actual)[plate]<bill.missing[plate]):
            return
    return row


def perimeter_feeds(wm,bus):
    """Reopen the local end of a commissioned stone/copper line.
    Never use a missing mine or an uncovered combat site as a belt order."""
    from faiThink.plan.supply_chain import missing
    for pid in bus.get("jobs",()):
        p=wm.registry.projects.get(pid,{})
        ore=p.get("reserve_ore") or p.get("resource")
        if (ore not in ("stone","copper-ore") or p.get("kind")!="belt-mine"
                or p.get("status") not in ("degraded","building") or not p.get("installed")
                or p.get("owner")!="self" or p.get("surface")!=wm.surface
                or p.get("transport")!="belt" or p.get("freight") or wm.tick<p.get("input_retry",0)):
            continue
        lost=missing(wm,p)
        if 0<len(lost)<=30 and all(
                r["item"] in ("transport-belt","underground-belt","fast-transport-belt","splitter")
                and dist(position(r),wm.local["base"])<=130
                and slot_key(wm.surface,position(r)) in p.get("missing_units",{})
                and all(dist(position(r),n["pos"])>45 for n in wm.local.get("nests",{}).values())
                for r in lost):
            yield p,lost


def repair_offer(wm,bus,*,only=None):
    """Fund a specific rocket feed and keep it across walking or crafting steps."""
    from faiThink.plan.field_repair import iron_outage
    from faiThink.plan.supply_chain import eligible,silo_gaps,input_time
    from faiThink.plan.economy import hand_bill
    from faiThink.skills.logistics_self import pending_materials
    current=bus.get("mission",{})
    if not ((only=="stone" or wm.registry.projects.get("silo-1",{}).get("departures"))
            and (current.get("job")=="launch-repair" or only=="stone" or dist(wm.pos,wm.local["base"])<=132)
            and not wm.queued["flamethrower-turret"] and eligible(wm)
            and (current.get("job")=="launch-repair" or only=="stone" or not iron_outage(wm))):
        return
    options=[]
    from itertools import chain
    feeds=perimeter_feeds(wm,bus) if only else chain(silo_gaps(wm,bus),perimeter_feeds(wm,bus))
    for p,lost in feeds:
        if only and (p.get("reserve_ore") or p.get("resource"))!=only:
            continue
        pid=p["id"]
        if (len(lost)>48 or wm.tick<p.get("check_after",0)
                or 0<bus.get("mission_retry",{}).get(pid,0)-wm.tick<=2700
                or input_time(wm,p,len(lost)).get("spent",0)>=5400):
            continue
        need=Counter(r["item"] for r in lost)
        if wm.queued and not any(wm.queued[item] for item in need):
            continue
        todo=pending_materials(wm,need)
        bill=hand_bill(todo,wm.stock,wm.done)
        if bill.locked or bill.seconds>96 or bill.missing and not repair_bin(wm,bill):
            continue
        d=round(min(dist(wm.pos,position(r)) for r in lost))
        if d>200 and current.get("site")!=pid:
            continue
        # Tie the job to an exact installed section. A change in what is
        # affordable at a second site cannot redirect this one mid-journey.
        score=d+int(1.4*bill.seconds)+min(20,len(lost))+40*bool(bill.missing)
        if p.get("reserve_ore")=="stone":
            score-=90
        options.append((current.get("site")!=pid,score,pid,len(lost),d,p.get("stage") or pid))
    if options:
        _,_,key,n,d,stage=min(options)
        title="打通防线石砖和铜板供料 " if wm.registry.projects[key].get("kind")=="belt-mine" else "修复火箭供应线路 "
        return Goal("launch-repair",key,title+stage,n,d,n)


def close_feed(wm,bus,key,*,only=None):
    """Craft only the deficit and repair the accepted site, never chase a different pickup."""
    from faiThink.plan.economy import hand_bill
    from faiThink.plan.supply_chain import missing,repair
    from faiThink.skills.base import craft
    from faiThink.skills.district import short_batch
    if not safe(wm,bus) or not (offer:=repair_offer(wm,bus,only=only)) or offer.site!=key:
        return
    p=wm.registry.projects[key]
    lost=missing(wm,p)
    need=Counter(r["item"] for r in lost)
    bus["current"]=key
    wm.mem["waiting"]=offer.title
    if not wm.queued:
        bill=hand_bill(need,wm.stock,wm.done)
        if bill.missing:
            from faiThink.skills.base import transfer,walk
            from faiThink.skills.logistics_self import builder_stack
            if not (source:=repair_bin(wm,bill)):
                return
            if not wm.visible(source["pos"]):
                return walk(wm,source["pos"],"复核抢修供料线的铁板库存",tol=4,project=key)
            count=builder_stack(wm,key,source,"iron-plate",bill.missing["iron-plate"])
            return transfer(wm,"take",source,"iron-plate",count,key,"按发射线路抢修清单取铁板")
        if bill.crafts:
            item=min(bill.crafts,key=lambda name:min(dist(wm.pos,position(r)) for r in lost if r["item"]==name))
            n=min(bill.crafts[item],wm.cfg["executor"]["max_craft"])
            return short_batch(wm,craft(wm,item,n,key,"按本段缺口制作 "+item))
    if not need & wm.stock and wm.queued:
        from faiThink.skills.base import walk
        target=min((position(r) for r in lost if wm.queued[r["item"]]),
                   key=lambda pos:dist(wm.pos,pos),default=None)
        if target and dist(wm.pos,target)>14:
            return walk(wm,target,"制作途中接近受损供料线路",tol=5,project=key)
        return
    step=repair(wm,p)
    if step and step.project==key and step.name in ("walk_to","place","place_series","rotate","mine","cut_tree","repair","set_recipe"):
        return step


def outstanding(wm,job,site):
    """Only durable world observations can close a construction or launch order."""
    if job=="restore-hub":
        from faiThink.plan.repair_network import reconnected
        return int(not reconnected(wm,site))
    if job=="launch-window":
        return -len(site.get("departures",()))
    if job=="screen-field":
        from faiThink.plan.mine_screen import armed
        return int(not armed(wm,site))
    if job=="reuse-drills":
        return -wm.stock[DRILL]
    item={"workshop-flame":TOWER,"front-repair":TOWER,"rearm-field":TOWER,"start-coal":DRILL}.get(job)
    return sum(1 for row in site["parts"] if (not item or row["item"]==item)
               and (job!="start-coal" or primary_drill(row))
               and (k:=slot_key(wm.surface,position(row))) not in site.get("dry_slots",{})
               and not ((e:=wm.registry.owned.get(k)) and e.get("project")==site["id"]
                        and e["name"]==row["item"]))


def offers(wm,bus,jobs):
    """A model can choose a local tool, never provide its arguments or a target."""
    from faiThink.plan.progress import survey_in_progress
    if not safe(wm,bus) or survey_in_progress(bus):
        return []
    options=[]
    sites=wm.registry.projects
    from faiThink.plan.mine_screen import exposed
    if guard:=exposed(wm,bus):
        pid,distance=guard
        options.append(Goal("screen-field",pid,"恢复矿场受袭一侧的炮塔并装弹",1,distance))
    fields=(f for f in field_options(wm,bus) if not 0<bus.get("mission_retry",{}).get(f[3],0)-wm.tick<=2700)
    if field:=min(fields,default=None):
        _,_,distance,key,n,goal=field
        options.append(Goal("repair-field",key,"运送矿机，复通矿线",n,distance,goal))
    if fuel:=coal_start(wm,bus):
        options.append(fuel)
    if load:=replacement_load(wm,bus):
        if options and options[0].job=="repair-field" and options[0].distance>112:
            options.insert(0,load)
        else:
            options.append(load)
    order=bus.get("turret_delivery",{})
    if (order and 0<=wm.tick-order["at"]<4200 and order.get("job") in ("front-repair","workshop-flame")
            and (wm.stock[TOWER] or wm.queued[TOWER]) and (site:=sites.get(order["site"]))):
        absent=[r for r in site["parts"] if r["item"]==TOWER and slot_key(wm.surface,position(r)) not in wm.registry.owned]
        if absent:
            options.append(Goal(order["job"],site["id"],"送达已制喷火炮塔",len(absent),
                                round(min(dist(wm.pos,position(r)) for r in absent))))
    silo=sites.get("silo-1")
    if silo and silo.get("departures") and silo.get("silo"):
        from faiThink.plan.launch_window import finish_manifest
        if finish_manifest(wm,bus,silo):
            options.append(Goal("launch-window",silo["id"],"完成已备货发射",
                                -len(silo["departures"]),round(dist(wm.pos,silo["silo"]))))
    if "robot-port-1" in sites:
        from faiThink.plan.repair_network import outage
        if order:=outage(wm,bus):
            pid,d,n=order
            options.append(Goal("restore-hub",pid,f"恢复建筑机器人供电，覆盖 {n} 处损失",1,d))
    if any(j.name=="launch-repair" and j.ready and not j.exclusive for j in jobs) and (section:=repair_offer(wm,bus)):
        options.append(section)
    from faiThink.planners.mine_flame import rearm
    for key,site in sites.items():
        if site.get("oil_span") and (supply:=rearm(wm,site,preview=True)):
            n,distance=supply
            options.append(Goal("rearm-field",key,"恢复矿区喷火防线",n,distance,n))
            break
    ready={j.name for j in jobs if j.ready and not j.exclusive and wm.tick>=wm.mem.get("deferred",{}).get(j.name,0)}
    ready.update(name for name in ("start-coal","repair-field","reuse-drills","rearm-field","screen-field","restore-hub") if wm.tick>=wm.mem.get("deferred",{}).get(name,0))
    return [g for g in options if g.job in ready and (p:=sites.get(g.site)) and p.get("owner")=="self"
            and p.get("surface")==wm.surface and wm.tick>=p.get("check_after",0)]


class Missions:
    """Reconsider a funded job on delivery, expiry, loss of access or a stalled build."""
    def __init__(self,wm,store):
        self.wm,self.store=wm,store
        self.options=[]
        self.selected=None
        self.source=None

    def signature(self):
        return tuple((g.job,g.site,g.remaining) for g in self.options)

    def finish(self,bus,state):
        task=bus.pop("mission")
        wm=self.wm
        elapsed=max(0,wm.tick-task["start"])//60
        bus["mission_results"]=(bus.get("mission_results",[])+[[task["job"],state,elapsed]])[-3:]
        self.store.commit(wm.tick,"mission_end",dict(task,state=state),wm.mem)

    def review(self,bus):
        wm=self.wm
        task=bus.get("mission")
        if not task:
            return
        p=wm.registry.projects.get(task["site"])
        if not p or p.get("surface")!=wm.surface or p.get("owner")!="self" or p.get("status")=="abandoned":
            state="invalid"
        else:
            left=outstanding(wm,task["job"],p)
            if (task["job"]=="repair-field" and not task.get("surveyed") and left>task["best"]
                    and any(wm.visible(position(r)) for r in p["parts"] if primary_drill(r))):
                # A wider view can reveal a broken feed in addition to the
                # original drill losses. Rebase once, keep the deadline.
                from faiThink.plan.supply_chain import missing
                drills=sum(r["item"]==DRILL for r in missing(wm,p))
                task.update(best=left,surveyed=wm.tick,until=max(0,drills-max(1,wm.stock[DRILL])))
            if task["job"]=="launch-window":
                from faiThink.plan.launch_window import pickup_tick
                taken=pickup_tick(wm,p)
                if taken is not None and taken>=task["start"]:
                    task.update(progress=max(taken,task["progress"]),walking_only=False)
            if left<task["best"]:
                task.update(best=left,progress=wm.tick,walking_only=False)
            complete=left<=task["until"]
            if complete and task["job"]=="rearm-field":
                from faiThink.planners.firewall import armed
                complete=p.get("status")=="running" or armed(wm,p)
            if complete and task["job"]=="repair-field":
                from faiThink.plan.supply_chain import missing
                complete=all(row["item"]==DRILL for row in missing(wm,p))
            if complete:
                state="confirmed"
            elif (not 0<=wm.tick-task["start"]<10800 or wm.tick-task["progress"]>=5400
                  or wm.tick-task["last"]>=2400 or wm.tick<wm.mem.get("deferred",{}).get(task["job"],0)):
                state="replan"
                bus.setdefault("mission_retry",{})[task["site"]]=wm.tick+2700
            else:
                return task["job"]
        self.finish(bus,state)

    def prepare(self,bus,jobs,strategy):
        wm=self.wm
        self.selected=self.source=None
        self.options=[]
        if not bus or wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared"):
            return
        active=self.review(bus)
        retry=bus.get("mission_retry",{})
        self.options=[g for g in offers(wm,bus,jobs) if not 0<retry.get(g.site,0)-wm.tick<=2700]
        if not self.options:
            return
        by_job={g.job:g for g in self.options}
        saved=bus.get("mission",{})
        choice=strategy.preferred("Q9") if getattr(strategy,"mission_key",None)==self.signature() else None
        if active:
            if active not in by_job or saved.get("site")!=by_job[active].site:
                return
            # A reply may arrive after several steps. Keep useful movement and any
            # physical work. Allow one reroute for an unproductive local order.
            if (choice in by_job and choice!=active and saved["source"]=="local"
                    and saved.get("walking_only") and wm.tick-saved["progress"]>=1200
                    and by_job[active].distance>=saved["distance"]-12 and not wm.queued
                    and not wm.frames.get("inv",{}).get("opened")):
                if by_job[choice].site!=saved["site"]:
                    bus.setdefault("mission_retry",{})[saved["site"]]=wm.tick+1200
                self.finish(bus,"redirected")
                chosen,source=choice,"model"
            else:
                chosen,source=active,"continue"
        else:
            chosen,source=(choice,"model") if choice in by_job else (self.options[0].job,"local")
        self.selected,self.source=by_job[chosen],source
        from faiThink.plan.scheduler import Job
        pid=self.selected.site
        if chosen=="screen-field":
            from faiThink.plan.mine_screen import restore
            jobs.append(Job(chosen,728,lambda:restore(wm,wm.registry.projects[pid]),
                            exclusive=bool(wm.queued["gun-turret"])))
        elif chosen=="start-coal":
            jobs.append(Job(chosen,728,lambda:install_coal(wm,pid)))
        elif chosen=="reuse-drills":
            from faiThink.skills.reuse_drills import reclaim
            jobs.append(Job(chosen,728,lambda:reclaim(wm,pid)))
        elif chosen=="rearm-field":
            from faiThink.planners.mine_flame import rearm
            jobs.append(Job(chosen,728,lambda:rearm(wm,wm.registry.projects[pid])))
        elif chosen=="restore-hub":
            from faiThink.plan.repair_network import restore as energize
            jobs.append(Job(chosen,728,lambda:energize(wm,bus,pid)))
        elif chosen=="repair-field":
            site=wm.registry.projects[pid]
            from faiThink.plan.supply_chain import missing
            center=min((position(r) for r in missing(wm,site)),key=lambda q:dist(wm.pos,q))
            jobs.append(Job(chosen,728,lambda:repair_field(wm,pid,center)))
        for job in jobs:
            if job.name==chosen:
                job.priority=max(728,job.priority)
                if chosen=="launch-repair":
                    job.propose=lambda:close_feed(wm,bus,pid)

    def selected_step(self,step,bus,strategy):
        goal=self.selected
        wm=self.wm
        if (not goal or not step or wm.mem.get("active_job",{}).get("name")!=goal.job
                or goal.job!="launch-window" and step.project!=goal.site and not (
                    goal.job=="restore-hub" and step.project==bus.get("bridging")
                    and wm.registry.projects.get(step.project,{}).get("district")=="reconnect")):
            return
        if "mission" in bus:
            task=bus["mission"]
            task["last"]=wm.tick
            if step.name!="walk_to":
                task["walking_only"]=False
            return
        base=-wm.stock[DRILL] if goal.job=="reuse-drills" else goal.remaining
        task=bus["mission"]=dict(job=goal.job,site=goal.site,source=self.source,start=wm.tick,
                                 best=base,progress=wm.tick,last=wm.tick,until=base-goal.target,
                                 distance=goal.distance,walking_only=step.name=="walk_to")
        self.store.commit(wm.tick,"mission_start",dict(task),wm.mem)
        if self.source=="model":
            strategy.used("Q9",goal.job,self.options[0].job)
