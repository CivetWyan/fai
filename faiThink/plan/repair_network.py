"""Construction robots for recurring losses across previously commissioned bus projects."""
from collections import Counter
from math import dist

from faiThink.config import prototypes
from faiThink.core.registry import contents,position,slot_key
from faiThink.plan.economy import hand_bill
from faiThink.planners import repair_port as sites
from faiThink.skills import robots
from faiThink.skills.base import craft,transfer,walk
from faiThink.social.ownership import own_rebuild

BOT="construction-robot"
PACK="repair-pack"
BINS=("steel-plate","iron-gear-wheel","electronic-circuit","advanced-circuit","flying-robot-frame",
      "iron-plate","copper-plate","pipe","inserter","transport-belt")
MATERIALS={"bus-materials","bus-metals","bus-tools","builder-circuits","defense-engines"}


def private(wm):
    return (wm.surface=="nauvis" and wm.mem.get("goal")=="auto" and wm.alive and wm.complete
            and not wm.me.get("remote_view") and not wm.players and not wm.mem.get("shared")
            and wm.fresh("view","self","inv","world") and wm.mem.get("factory_bus")
            and not wm.mem.get("expedition") and not wm.mem.get("cargo") and not wm.local.get("sortie")
            and not wm.local.get("staging_raid") and not wm.me.get("cursor")
            and not wm.frames["inv"].get("cursor_bp") and not wm.me.get("driving"))


def port_ready(wm,p):
    """Validate both owned endpoints on the same running network."""
    if (not p or p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("kind")!="logistics"
            or p.get("status")!="running" or not p.get("network") or not p.get("provider")
            or not p.get("hub") or dist(p["hub"],p["provider"])>4):
        return
    port=wm.at(p["hub"],sites.PORT)
    box=wm.at(p["provider"],sites.BOX)
    for e in (port,box):
        if (not wm.registry.owns(wm.surface,e) or e.get("deconstruct") or e.get("force")
                or wm.registry.owned[slot_key(wm.surface,e["pos"])]["project"]!=p["id"]):
            return
    if (port.get("logistic_net")==p["network"] and box.get("logistic_net") in (None,p["network"])
            and port.get("electric_net") and port.get("electric_net")==wm.mem.get("power",{}).get("network")
            and port.get("status") not in ("no_power","not_connected_to_electric_network")
            and port.get("construction_radius",0)>0):
        return port,box


def reconnected(wm,p):
    """A repowered roboport can receive a new network ID. Bind only
    the same two physical units observed at this port during the outage."""
    if pair:=port_ready(wm,p):
        if p.get("recover_network"):
            p.pop("recover_network")
        return pair
    recovery=p.get("recover_network")
    if not recovery or not private(wm) or not 0<=wm.tick-recovery[2]<5400:
        return
    hub=wm.at(p["hub"],sites.PORT)
    if (not hub or not (net:=hub.get("logistic_net")) or not contents(hub,"robots_in")[BOT]
            or any(other.get("kind")=="logistics" and other["id"]!=p["id"] and other.get("network")==net
                   and other.get("surface")==wm.surface and other.get("status")!="abandoned"
                   for other in wm.registry.projects.values())):
        return
    if (pair:=port_ready(wm,dict(p,network=net))) and [e.get("unit") for e in pair]==recovery[:2]:
        p.update(network=net,restored_power=wm.tick)
        p.pop("recover_network")
        return pair


def ghosts(wm,hub):
    need=Counter()
    seen=set()
    for pid,r,key in sites.losses(wm):
        pt=position(r)
        if key in seen or not wm.visible(pt) or not robots.in_radius(hub,[r]):
            continue
        e=wm.at(pt,ghosts=True)
        if own_rebuild(wm,pid,e,r["item"]) and not e.get("deconstruct"):
            seen.add(key)
            need[r["item"]]+=1
    return need


def supplied(wm,p,hub):
    # robots_in counts docked robots. All ten can be carrying belts while
    # the next load of pipes and inserters is still waiting in the backpack.
    return bool(contents(hub,"robots_in")[BOT] or
                p.get("repairs_only") and wm.mem.get(f'provided-{p["id"]}-{BOT}')
                and 0<=wm.tick-max([p.get("activated",-18000),*p.get("resupplied",{}).values()])<10800)


def disposable(wm,item):
    from faiThink.plan.field_repair import iron_outage
    protected={"transport-belt":8,"small-electric-pole":2}
    if item in protected and iron_outage(wm):
        return max(0,wm.stock[item]-protected[item])
    return wm.stock[item]


def deliver(wm,p,hub,box,item,need):
    count=min(disposable(wm,item),need[item]-contents(box)[item],prototypes()["items"][item]["stack_size"])
    if (count<=0 or not supplied(wm,p,hub) or
            wm.tick-p.get("resupplied",{}).get(item,-3600)<2400):
        return
    step=transfer(wm,"insert",box,item,count,p["id"],"按施工范围内已核实的损失补发 "+item)
    step.expect.update(construction_material=True,robot_topoff=True,repair_stock=True)
    return step


def permission(wm,step):
    p=wm.registry.projects.get(step.project)
    if (not private(wm) or step.name!="insert" or step.channel!="do"
            or step.args.get("item") not in sites.SPARES or not (pair:=port_ready(wm,p))
            or deliver(wm,p,*pair,step.args["item"],ghosts(wm,pair[0]))!=step):
        return "requires visible confirmed destruction ghosts and an owned active construction port"


def pickup(wm,order,project):
    """Price by actual products in capped personal bins. Prefer full stacks over GUI splits."""
    choices=[]
    for item,n in order.items():
        if n<=0 or item not in BINS:
            continue
        for e in wm.registry.sources(wm.surface,item,wm.pos):
            dep=wm.registry.projects.get(e["project"],{})
            if (e["project"] not in MATERIALS and not e["project"].startswith("bus-pickup-")
                    or dep.get("surface")!="nauvis" or dep.get("owner")!="self"
                    or dep.get("transport")!="belt" or e["pos"]!=dep.get("bins",{}).get(item,{}).get("pos")
                    or dep.get("status") not in ("installed","running")):
                continue
            if wm.visible(e["pos"]):
                e=wm.at(e["pos"],e["name"])
                if not wm.registry.owns(wm.surface,e):
                    continue
            elif not 0<=wm.tick-e["last"]<126000:
                continue
            have=contents(e)[item]
            if have<min(n,8):
                continue
            stack=prototypes()["items"][item]["stack_size"]
            count=min(have,stack*((n+stack-1)//stack))
            if item=="flying-robot-frame":
                count=min(have,max(n,min(20,(have+1)//2)))
            choices.append((dist(wm.pos,e["pos"]),item,n,count,e))
    if choices:
        _,item,n,count,e=min(choices,key=lambda v:v[0])
        if not wm.visible(e["pos"]):
            move=walk(wm,e["pos"],"成批领取机器人抢修物资 "+item,4,project)
            move.expect["pickup_item"]=item
            return move
        return transfer(wm,"take",e,item,count,project,"领取抢修网络的建材 "+item)


def kit(wm,p):
    need=Counter(r["item"] for r in p["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned)
    for item,cfg in ((BOT,"fleet"),(PACK,"repair_packs")):
        if not wm.mem.get(f'provided-{p["id"]}-{item}'):
            need[item]=wm.cfg["robots"][cfg]
    return need


def build(wm,p):
    if not wm.queued:
        need=kit(wm,p)
        bill=hand_bill(need,wm.stock,wm.done,factory=BINS)
        if bill.missing and (step:=pickup(wm,bill.missing,p["id"])):
            return step
        # Craft and carry the fleet with the port. Do not walk back
        # to collect frames after commissioning a distant site.
        if not bill.missing and not bill.locked:
            for item,n in bill.crafts.items():
                return craft(wm,item,min(n,wm.cfg["executor"]["max_craft"]),p["id"],"装配抢修网络 "+item)
    ready,step=robots.network(wm,None,p["id"])
    if ready:
        p["installed"]=p.setdefault("activated",wm.tick)
    return step


def start(wm,bus):
    projects=wm.registry.projects
    ports=[p for p in projects.values() if p.get("repairs_only") and p.get("owner")=="self"
           and p.get("surface")==wm.surface and p.get("status")!="abandoned"]
    if any(p.get("status")!="running" for p in ports):
        return next(p for p in ports if p.get("status")!="running")
    if (len(ports)>=2 or any(wm.tick-p.get("activated",wm.tick)<21600 for p in ports)
            or not (main:=projects.get(sites.PRIMARY)) or main.get("status")!="running"
            or main.get("owner")!="self" or not main.get("hub") or wm.queued
            or wm.tick<bus.get("port_review",0)):
        return
    bus["port_review"]=wm.tick+3600
    if not (request:=sites.demand(wm)):
        return
    # A real construction supply is required before reserving a site.
    for item,min_count in (("advanced-circuit",47),("flying-robot-frame",wm.cfg["robots"]["fleet"])):
        if wm.stock[item]+sum(contents(e)[item] for e in wm.registry.sources(wm.surface,item,wm.pos))<min_count:
            return
    bus["port_target"]=request[0]
    return request


def expand(wm):
    from faiThink.plan.district import power_damage
    from faiThink.plan.progress import survey_in_progress
    bus=wm.mem.get("factory_bus")
    if (not bus or wm.tick<bus.get("port_break",0) or not private(wm) or wm.mode!="normal"
            or "construction-robotics" not in wm.done or "rocket-silo" not in bus.get("stages",{})
            or wm.frames["inv"]["main"].get("free",0)<7 or power_damage(wm) or survey_in_progress(bus)
            or wm.queued["flamethrower-turret"] or wm.queued["laser-turret"] or wm.queued["gun-turret"]
            or dist(wm.pos,wm.local["base"])>165 or wm.me.get("health",0)<.85*wm.me.get("max_health",250)
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<35 for e in wm.view.get("enemies",()))):
        return
    # The defending worker can be on the final leg with two finished
    # turrets. Do not divert them to the frame bin in the same shift.
    front=bus.get("front_repair")
    if (front and front.get("breached") and 0<=wm.tick-front["start"]<8400
            and wm.stock["flamethrower-turret"] and wm.tick>=wm.mem.get("deferred",{}).get("front-repair",0)):
        return
    turn=bus.get("port_shift")
    if turn and not 0<=wm.tick-turn["at"]<14400:
        bus.pop("port_shift",None)
        bus["port_break"]=wm.tick+7200
        return
    if turn and turn.get("site"):
        p=wm.registry.projects.get(turn["site"])
        if not p or not p.get("repairs_only") or p.get("owner")!="self" or p.get("surface")!=wm.surface:
            bus.pop("port_shift",None)
            return
    else:
        req=sites.demand(wm) if turn else start(wm,bus)
        if not req:
            bus.pop("port_shift",None)
            return
        if not turn:
            turn=bus["port_shift"]=dict(at=wm.tick)
        if isinstance(req,dict):
            p=req
        else:
            target=req[0]
            if dist(wm.pos,target)>50:
                return walk(wm,target,"到防线内侧勘察维修机器人覆盖范围",5,"robot-workshop")
            if not (option:=sites.layout(wm,req)):
                bus.pop("port_shift",None)
                bus["port_break"]=wm.tick+5400
                return
            parts,count=option
            key=sites.PREFIX+str(wm.tick)
            p=wm.registry.register(key,wm.surface,wm.tick,"logistics",parts,repairs_only=True,
                hub=position(parts[0]),provider=position(parts[1]),storage=position(parts[2]),lost_at_plan=count)
        turn["site"]=p["id"]
    step=build(wm,p)
    if p.get("status")=="running":
        bus.pop("port_shift",None)
        bus["port_review"]=wm.tick+10800
    return step

def outage(wm,bus):
    """Inspect a disconnected builder hub before dispatching workers to its ghosts."""
    if (not private(wm) or wm.mode!="normal" or wm.local.get("staging_raid")
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<45 for e in wm.view.get("enemies",()))
            or wm.me.get("health",0)<200):
        return
    power=wm.mem.get("power",{})
    grid=power.get("network")
    if not grid or wm.queued and not wm.queued["small-electric-pole"]:
        return
    from faiThink.plan.district import power_damage
    if power_damage(wm):
        return
    choices=[]
    for pid,p in wm.registry.projects.items():
        if (pid!=sites.PRIMARY and not p.get("repairs_only") or p.get("kind")!="logistics"
                or p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("status")!="running"
                or not p.get("hub") or not p.get("provider") or not p.get("network")
                or dist(p["hub"],wm.pos)>218 or wm.tick<p.get("power_retry",0)):
            continue
        saved=wm.registry.owned.get(slot_key(wm.surface,p["hub"]),{})
        if (saved.get("project")!=pid or saved.get("name")!=sites.PORT or not saved.get("unit")
                or not 0<=wm.tick-saved.get("last",-36000)<36000):
            continue
        hub=saved
        if wm.visible(p["hub"]):
            hub=wm.at(p["hub"],sites.PORT)
            if not wm.registry.owns(wm.surface,hub) or hub.get("deconstruct"):
                continue
        net=hub.get("electric_net")
        if (not net or net==grid or hub.get("status") not in ("low_power","no_power","not_connected_to_electric_network")
                or not any(n["id"]==net and n.get("generation_kw")==0 for n in power.get("networks",()))
                or not contents(hub,"robots_in")[BOT] or hub.get("construction_radius",0)<1):
            continue
        count=sum(robots.in_radius(hub,[r]) for _,r,_ in sites.losses(wm))
        if count>=10:
            choices.append((bus.get("mission",{}).get("site")!=pid,-count,pid,round(dist(wm.pos,p["hub"]))))
    if choices:
        _,neg,pid,d=min(choices)
        return pid,d,-neg


def restore(wm,bus,pid):
    """A remembered outage permits a visit. Only live owned terminals permit a new span."""
    from faiThink.skills.grid_repair import isolated_port,reconnect,affordable
    if not (order:=outage(wm,bus)) or order[0]!=pid:
        return
    p=wm.registry.projects[pid]
    if not wm.visible(p["hub"]) or dist(wm.pos,p["hub"])>48:
        return walk(wm,p["hub"],"核实机器人抢修站孤网和附近供电杆",tol=10,project=pid)
    if not isolated_port(wm,p):
        return
    current=wm.registry.projects.get(bus.get("bridging"),{})
    if current and current.get("status") not in ("installed","running"):
        if (current.get("owner")!="self" or current.get("surface")!=wm.surface
                or current.get("district")!="reconnect" or not current.get("from_grid")
                or dist(current["from_grid"],p["hub"])>18):
            return
    if not wm.queued and not affordable(wm,2):
        return
    if step:=reconnect(wm,port=p):
        port=wm.at(p["hub"],sites.PORT)
        box=wm.at(p["provider"],sites.BOX)
        if wm.registry.owns(wm.surface,box):
            p["recover_network"]=[port["unit"],box["unit"],wm.tick]
        return step
    if not wm.queued and not bus.get("bridging"):
        p["power_retry"]=wm.tick+2700


def cart(wm,turn):
    """Keep one real depot trip when crossing out of the hub's view.
    A receipt authorises travel only. Re-read both ends before each transfer."""
    order=turn.get("load")
    if not order:
        return
    p=wm.registry.projects.get(turn["port"])
    item=order["item"]
    if (p and p.get("surface")==wm.surface and p.get("owner")=="self" and p.get("status")=="running"
            and p.get("network")==order["net"] and p.get("provider") and p.get("hub")
            and 0<=wm.tick-order["at"]<3000 and item in ("transport-belt","pipe","inserter")
            and dist(wm.pos,p["hub"])<150):
        stored=wm.registry.owned.get(slot_key(wm.surface,p["hub"]),{})
        if (stored.get("unit")==order["unit"] and stored.get("project")==p["id"]
                and (not wm.visible(p["hub"]) or port_ready(wm,p))
                and any(r["item"]==item and robots.in_radius(stored,[r]) for _,r,_ in sites.losses(wm))):
            if not disposable(wm,item):
                if step:=pickup(wm,{item:order["count"]},p["id"]):
                    return step
            elif not (pair:=port_ready(wm,p)) or dist(wm.pos,p["provider"])>12:
                return walk(wm,p["provider"],"携带已核实的抢修材料返回机器人站",tol=4,project=p["id"])
            elif step:=deliver(wm,p,*pair,item,ghosts(wm,pair[0])):
                return step
    turn.pop("load",None)


def sectors(wm):
    """Observations can justify travelling to a port. They never authorise
    dispensing parts without a fresh read of the ghosts at the destination."""
    if (not private(wm) or wm.tick<wm.mem["factory_bus"].get("port_service_pause",0)
            or wm.queued or any(e[1]=="unit" and dist(wm.pos,e[2:4])<33 for e in wm.view.get("enemies",()))):
        return []
    turn=wm.mem["factory_bus"].get("port_service",{})
    losses=list(sites.losses(wm))
    regions=[]
    for p in wm.registry.projects.values():
        if (p.get("kind")!="logistics" or p.get("owner")!="self" or p["surface"]!=wm.surface
                or p.get("status")!="running" or not p.get("network") or not p.get("hub") or not p.get("provider")
                or not (p["id"]==sites.PRIMARY or p.get("repairs_only"))
                or turn.get("port")==p["id"] and 5400<=wm.tick-turn["at"]<9000
                or 0<=wm.tick-p.get("robot_check",-3600)<1800 or dist(wm.pos,p["hub"])>330):
            continue
        h,b=[wm.registry.owned.get(slot_key(wm.surface,p[k]),{}) for k in ("hub","provider")]
        if (h.get("name")!=sites.PORT or b.get("name")!=sites.BOX
                or not all(e.get("project")==p["id"] and e.get("unit") and 0<=wm.tick-e["last"]<36000 for e in (h,b))
                or h.get("electric_net")!=wm.mem.get("power",{}).get("network") or not h.get("construction_radius")
                or not supplied(wm,p,h)):
            continue
        need=Counter(r["item"] for _,r,_ in losses if robots.in_radius(h,[r]))-contents(b)
        left=sum(need.values())
        carried=sum(min(disposable(wm,k),n) for k,n in need.items())
        if left>=5 and (carried or wm.stock["iron-plate"]>25):
            regions.append((p["id"],p["hub"],left,carried))
    return sorted(regions,key=lambda a:(-a[3],-a[2],dist(a[1],wm.pos)))


def replenish(wm):
    """Supply a real ghost batch or craft it at the port. No speculative stockpiling."""
    from faiThink.plan.district import power_damage
    from faiThink.plan.director import observed_shift,live_grid
    target=getattr(wm,"repair_target",None)
    if (not private(wm) or wm.queued or not (wm.mode=="normal" or target and observed_shift(wm))
            or power_damage(wm) and not (target and live_grid(wm,"drones"))
            or wm.me.get("health",0)<.8*wm.me.get("max_health",250)
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<33 for e in wm.view.get("enemies",()))):
        return
    bus=wm.mem["factory_bus"]
    if wm.tick<bus.get("port_service_pause",0):
        return
    turns=bus.get("port_service")
    if target and turns and turns["port"]!=target:
        turns=None
    if turns and not 0<=wm.tick-turns["at"]<5400:
        bus.pop("port_service",None)
        # Expired local visits must not cancel a fresh, independently
        # submitted dispatch when the crew is now far from that port.
        if not target or 0<=wm.tick-turns["at"]<9000:
            bus["port_service_pause"]=turns["at"]+9000
            return
        turns=None
    if turns and (step:=cart(wm,turns)):
        return step
    if target:
        p=wm.registry.projects.get(target)
        if not p or not p.get("hub") or p.get("owner")!="self":
            return
        if dist(wm.pos,p["hub"])>43 or not wm.visible(p["hub"]):
            if any(r[0]==target for r in sectors(wm)):
                return walk(wm,p["hub"],"到选定机器人站核实损坏工位和实际库存",tol=8,project=target)
            return
    candidates=[]
    for p in wm.registry.projects.values():
        if (target and p["id"]!=target or p["id"]!=sites.PRIMARY and not p.get("repairs_only") or not p.get("hub")
                or dist(p["hub"],wm.pos)>75 or not (pair:=reconnected(wm,p))):
            continue
        hub,box=pair
        if not supplied(wm,p,hub):
            continue
        need=ghosts(wm,hub)
        for item,n in (need-contents(box)).items():
            if wm.tick-p.get("resupplied",{}).get(item,-3600)<2400:
                continue
            score=dist(box["pos"],wm.pos)-min(100,n)-35*bool(disposable(wm,item))
            if turns and turns["port"]==p["id"]:
                score-=20
            candidates.append((score,p,hub,box,item,n,need))
    for _,p,hub,box,item,n,need in sorted(candidates,key=lambda e:e[0]):
        step=deliver(wm,p,hub,box,item,need)
        if not step and not disposable(wm,item) and dist(wm.pos,hub["pos"])<48:
            n=min(n,100 if item in ("transport-belt","pipe") else 12)
            if item in ("transport-belt","pipe","inserter") and n>=10:
                step=pickup(wm,{item:n},p["id"])
                if step:
                    turns=bus.setdefault("port_service",dict(at=wm.tick,port=p["id"]))
                    turns.update(port=p["id"],load=dict(at=wm.tick,item=item,count=n,
                                                        unit=hub["unit"],net=p["network"]))
            if not step:
                bill=hand_bill({item:n+wm.stock[item]},wm.stock,wm.done)
                if (not bill.locked and not bill.missing and bill.seconds<=50 and bill.crafts[item]
                        and not wm.queued and wm.stock["iron-plate"]>25):
                    step=craft(wm,item,min(bill.crafts[item],wm.cfg["executor"]["max_craft"]),p["id"],
                               "按已确认的机器人施工缺口制作 "+item)
        if step:
            if target and bus.get("port_service",{}).get("port")!=target:
                bus["port_service"]=dict(at=wm.tick,port=target)
            bus.setdefault("port_service",dict(at=wm.tick,port=p["id"]))
            return step
    if target:
        wm.registry.projects[target]["robot_check"]=wm.tick
