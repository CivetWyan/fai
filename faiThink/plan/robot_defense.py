"""Maintain the local construction port and wall exposed oil-fed workshops from behind it."""
from collections import Counter
from math import dist

from faiThink.core.registry import contents,position,slot_key
from faiThink.io.faibuild import FaiBuild
from faiThink.plan.firewall import supply
from faiThink.planners.firewall import WALL,axis,plan
from faiThink.skills import robots
from faiThink.skills.base import Step,approach,craft,transfer,walk

HUB="robot-port-1"
KIT="repair-pack"


def network(wm):
    port=wm.registry.projects.get(HUB,{})
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.mem.get("cargo") or wm.mem.get("expedition") or wm.me.get("remote_view")
            or port.get("owner")!="self" or port.get("surface")!=wm.surface or port.get("kind")!="logistics"
            or port.get("status")!="running" or wm.local.get("sortie") or wm.local.get("staging_raid")
            or not wm.complete or wm.mode!="normal" or not wm.fresh("inv","world","view","self")
            or not port.get("hub") or not port.get("provider")
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<34 for e in wm.view.get("enemies",()))):
        return
    hub=wm.at(port["hub"],"roboport")
    if (wm.registry.owns(wm.surface,hub) and wm.mem.get("power",{}).get("network")
            and hub.get("electric_net")==wm.mem["power"]["network"] and hub.get("status")!="no_power"
            and wm.registry.owned[slot_key(wm.surface,port["hub"])]["project"]==HUB):
        return port,hub


def replenish(wm):
    """The one-time construction kit can run dry while attacks continue."""
    if wm.queued or wm.me.get("cursor") or not (pair:=network(wm)):
        return
    port,hub=pair
    if ("repair-pack" not in wm.done or dist(wm.pos,hub["pos"])>42 or not hub.get("robots_in")
            or contents(hub,"repair_in")[KIT]>=2 or wm.tick-wm.mem.get("robot_repair_delivery",-9000)<9000
            or not any(e.get("health") and e.get("max_health") and e["health"]<.85*e["max_health"]
                    and robots.in_radius(hub,[dict(x=e["pos"][0],y=e["pos"][1])])
                    and wm.tick-e.get("last",-3600)<3600 for e in wm.registry.local(wm.surface))):
        return
    count=min(8,wm.stock[KIT]-3)
    if count<=0:
        from faiThink.plan.economy import hand_bill
        bill=hand_bill({KIT:8},wm.stock,wm.done)
        if not (bill.missing or bill.locked) and wm.stock["iron-plate"]>=32:
            return craft(wm,KIT,8-wm.stock[KIT],HUB,"为施工机器人补充维修包")
        return
    step=transfer(wm,"insert",hub,KIT,count,HUB,"保留随身维修包，补充机器人抢修库存")
    step.effects.update(robot_repair_delivery=wm.tick)
    return approach(wm,step)


def restore(wm):
    """Resupply verified destruction ghosts inside a previously pasted workshop."""
    from faiThink.plan.economy import hand_bill
    from faiThink.social.ownership import own_rebuild
    if (wm.queued or wm.me.get("cursor") or wm.frames["inv"].get("cursor_bp")
            or not (pair:=network(wm))):
        return
    # Send what is already made. Do not consume an emergency steam
    # rebuild's plates to make replacement assemblers for the workshop.
    from faiThink.plan.district import power_damage
    station=power_damage(wm)
    port,hub=pair
    dest=port["provider"]
    if dist(wm.pos,dest)>80 or not contents(hub,"robots_in")["construction-robot"]:
        return
    box=wm.at(dest,"passive-provider-chest")
    if (not wm.registry.owns(wm.surface,box) or not hub.get("logistic_net")
            or dist(port["hub"],dest)>4 or port.get("network")!=hub["logistic_net"]
            or box.get("logistic_net") not in (None,hub["logistic_net"])
            or wm.registry.owned[slot_key(wm.surface,dest)]["project"]!=HUB):
        return
    for pid,p in wm.registry.projects.items():
        if (not p.get("robot_done") or not p.get("pasted") or p.get("use_robots")!=HUB
                or p.get("status")=="abandoned" or not p.get("missing_units")
                or p.get("surface")!=wm.surface or p.get("owner")!="self"
                or not (p.get("robot_wall") or p.get("kind")=="belt-line" and p.get("transport")=="belt")):
            continue
        need=Counter()
        for r in p["parts"]:
            pos=position(r)
            k=slot_key(wm.surface,pos)
            if (k in p["missing_units"] and k not in wm.registry.owned and wm.visible(pos)
                    and robots.in_radius(hub,[r]) and own_rebuild(wm,pid,wm.at(pos,ghosts=True),r["item"])):
                need[r["item"]]+=1
        for item,n in sorted((need-contents(box)).items(),key=lambda pair:wm.stock[pair[0]]==0):
            if wm.tick-p.get("resupplied",{}).get(item,-5400)<3600:
                continue
            if station and (not wm.stock[item] or any(r["item"]==item and
                    slot_key(wm.surface,position(r)) not in wm.registry.owned for r in station["parts"])):
                continue
            if wm.stock[item]:
                step=transfer(wm,"insert",box,item,min(n,wm.stock[item]),pid,"让建设机器人按原位修复 "+item)
                step.expect.update(construction_material=True,robot_topoff=True)
                return step
            cost=hand_bill({item:n},wm.stock,wm.done)
            if cost.missing or cost.locked or cost.seconds>70 or not cost.crafts[item]:
                continue
            return craft(wm,item,min(cost.crafts[item],wm.cfg["executor"]["max_craft"]),pid,"准备机器人抢修件 "+item)


def reserved(wm):
    label=(wm.frames.get("inv",{}).get("cursor_bp") or {}).get("label")
    if label:
        return next((p for p in wm.registry.projects.values() if p.get("robot_wall")
                and p.get("owner")=="self" and p.get("surface")==wm.surface
                and p.get("blueprint_sha256") and label.startswith("faiBuild · "+p["blueprint_sha256"][:16])),None)


async def walls(wm):
    from faiThink.social.ownership import may_build
    from faiThink.skills.base import footprint
    from faiThink.plan.progress import survey_in_progress
    bus=wm.mem.get("factory_bus",{})
    held=reserved(wm)
    if (not bus or wm.surface!="nauvis" or wm.players or wm.mem.get("shared")
            or not wm.fresh("inv","world","self","view") or wm.me.get("remote_view")):
        return
    if held and (held.get("pasted") or not network(wm)):
        return Step("stow_hand",{},dict(kind="cursor",value=None),held["id"],"收起机器人城墙蓝图")
    if not held and (survey_in_progress(bus) or wm.queued or wm.me.get("cursor")
            or wm.frames["inv"].get("cursor_bp") or wm.mem.get("expedition") or wm.mem.get("cargo")
            or wm.local.get("sortie") or wm.local.get("staging_raid") or dist(wm.pos,wm.local["base"])>135
            or wm.mode!="normal" or wm.tick<bus.get("robot_wall_retry",0)):
        return
    for key,line in wm.registry.projects.items():
        if (not line.get("workshop_spur") or line.get("owner")!="self" or line["surface"]!=wm.surface
                or line.get("status")!="running" or not axis(line)):
            continue
        pid="wall-"+key
        site=wm.registry.projects.get(pid)
        if held and held!=site:
            continue
        if site and (not site.get("robot_wall") or site.get("use_robots")!=HUB
                or site.get("status") in ("running","abandoned") or site.get("owner")!="self"):
            continue
        if not held:
            now=site.get("robot_progress",{}).get("built",0) if site else -1
            watch=bus.setdefault("wall_visit",{})
            if watch.get("key")!=[pid,now]:
                watch.update(key=[pid,now],at=wm.tick)
            if not 0<=wm.tick-watch["at"]<5400:
                bus.pop("wall_visit",None)
                bus["robot_wall_retry"]=wm.tick+3600
                return
        if site and not site.get("pasted") and wm.stock[WALL]<len(site["parts"]):
            return supply(wm,pid,len(site["parts"])-wm.stock[WALL])
        if not (pair:=network(wm)):
            return
        port,hub=pair
        if not site:
            if (not contents(hub,"robots_in")["construction-robot"] or not wm.visible(axis(line)[0])
                    or wm.tick-port.get("wall_scan",-600)<600):
                return
            port["wall_scan"]=wm.tick
            if not (design:=plan(wm,line,hub=hub)):
                return
            site=wm.registry.register(pid,wm.surface,wm.tick,"wall",**design,robot_wall=True,
                    use_robots=HUB,original_count=len(design["parts"]))
            return
        if not site.get("pasted"):
            cells={cell for r in site["parts"] for cell in footprint(r)}
            if (not robots.in_radius(hub,site["parts"]) or not may_build(wm,cells)
                    or any(wm.at(position(r),ghosts=True) for r in site["parts"])):
                if held:
                    return Step("stow_hand",{},dict(kind="cursor",value=None),pid,"城墙落点暂不可用，收回蓝图")
                return
        if (not held and not site.get("pasted") and dist(wm.pos,port["hub"])>12):
            return walk(wm,port["hub"],"从机器人平台内侧施工车间城墙",tol=4,project=pid)
        ready,step=await robots.construct(wm,site,FaiBuild())
        if ready:
            bus.pop("wall_visit",None)
        return step


def gun_plan(wm):
    label=(wm.frames.get("inv",{}).get("cursor_bp") or {}).get("label")
    if label:
        return next((p for p in wm.registry.projects.values() if p.get("robot_gun")
                     and p.get("owner")=="self" and p.get("surface")==wm.surface
                     and p.get("blueprint_sha256") and label=="faiBuild · "+p["blueprint_sha256"][:16]),None)


def gun(wm):
    """Finish a funded pair from the construction port without crossing the field of fire."""
    from faiThink.skills.base import direction,footprint
    from faiThink.social.ownership import may_build
    from faiThink.planners.flame import TURRET
    held=gun_plan(wm)
    if wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared"):
        return
    if held:
        stow=Step("stow_hand",{},dict(kind="cursor",value=None),held["id"],"收起喷火炮塔施工蓝图")
        if held.get("pasted") or not robots.approved_rows(held):
            return stow
    else:
        stow=None
        if wm.me.get("cursor") or wm.frames["inv"].get("cursor_bp") or wm.queued:
            return
    if not (pair:=network(wm)):
        return stow
    port,hub=pair
    if (not hub.get("logistic_net") or port.get("network")!=hub["logistic_net"]
            or not contents(hub,"robots_in")["construction-robot"] and not held):
        return stow
    box=wm.at(port["provider"],"passive-provider-chest")
    if (not wm.registry.owns(wm.surface,box) or wm.registry.owned[slot_key(wm.surface,box["pos"])]["project"]!=HUB
            or dist(hub["pos"],box["pos"])>4 or box.get("logistic_net") not in (None,hub["logistic_net"])):
        return stow
    for line in ([held] if held else wm.registry.projects.values()):
        if (line.get("kind")!="flame" or not line.get("workshop_spur") or not line.get("front")
                or line.get("transport")!="pipe" or line.get("owner")!="self" or line.get("surface")!=wm.surface
                or line.get("status") not in ("building","planned","degraded","installed")
                or line.get("use_robots") not in (None,HUB) or not line.get("oil")):
            continue
        work=line.get("robot_gun")
        pid=line["id"]
        if not work:
            if (line.get("pasted") or line.get("blueprint_sha256") or not wm.stock[TURRET]
                    or wm.tick<line.get("robot_gun_retry",0) or line.get("use_robots")):
                continue
            missing=[(i,r) for i,r in enumerate(line["parts"])
                     if slot_key(wm.surface,position(r)) not in wm.registry.owned]
            if len(missing)!=1 or missing[0][1]["item"]!=TURRET:
                continue
            i,row=missing[0]
            if (not robots.in_radius(hub,[row]) or not wm.visible(position(row))
                    or wm.at(position(row),ghosts=True) or not may_build(wm,footprint(row))):
                continue
            if not any(e["project"]==pid and 0<=wm.tick-e["last"]<360
                       and contents(e,"fluid")[line["oil"]]>0 for e in wm.registry.local(wm.surface,TURRET)):
                continue
            work=line["robot_gun"]=dict(index=i,row=dict(row),start=wm.tick)
            line.update(use_robots=HUB,original_count=1)
        if not (rows:=robots.approved_rows(line)):
            continue
        pos=position(rows[0])
        if not robots.in_radius(hub,rows) or not wm.visible(pos):
            continue
        if not line.get("pasted"):
            if (not wm.stock[TURRET] or not may_build(wm,footprint(rows[0])) or wm.at(pos,ghosts=True)
                    or not 0<=wm.tick-work["start"]<4200):
                if not held and not line.get("blueprint_sha256"):
                    for key in ("robot_gun","original_count","use_robots"):
                        line.pop(key,None)
                    line["robot_gun_retry"]=wm.tick+3600
                return stow
            if not held and dist(wm.pos,hub["pos"])>14:
                return walk(wm,hub["pos"],"在机器人站内侧搭建车间第二座喷火炮塔",tol=5,project=pid)
            return robots.belt_blueprint(wm,line,FaiBuild())
        if line["pasted"].get("targets")!=robots.targets(rows):
            continue
        actual=wm.at(pos,ghosts=True)
        if not actual or actual.get("force"):
            continue
        if actual["name"]==TURRET and actual.get("dir")==direction(rows[0]["direction"]):
            owner=wm.registry.owned.get(slot_key(wm.surface,pos))
            if not owner and actual.get("unit"):
                wm.registry.installed(wm.surface,actual,pid,wm.tick)
                line["robot_done"]=wm.tick
                line.pop("check_after",None)
            continue
        if (actual.get("ghost")!=TURRET or not wm.stock[TURRET] or contents(box)[TURRET]
                or line.get("robot_delivery",{}).get(TURRET) or not 0<=wm.tick-line["pasted"]["at"]<7200):
            continue
        step=transfer(wm,"insert",box,TURRET,1,pid,"向同网供货箱投放第二座喷火炮塔")
        step.expect["construction_material"]=True
        return step
    return stow
