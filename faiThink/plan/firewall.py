"""Give each fuelled front one bounded turn for a wall and staggered teeth."""
from math import dist

from faiThink.core.registry import contents, position, slot_key
from faiThink.planners.firewall import WALL, armed, axis, plan
from faiThink.skills.base import craft, place, walk
from faiThink.skills.logistics_self import fetch
from faiThink.skills.placement import available, clear_mark, series

BRICK="stone-brick"


def at_outpost(wm,line):
    """Use walls already in the backpack after a mine visit, without another supply trip."""
    if (not line.get("oil_span") or line.get("surface")!=wm.surface
            or line.get("owner")!="self" or line.get("status")!="running"
            or not line.get("front") or line.get("wall_retry",0)>wm.tick or not wm.stock[WALL]):
        return False
    site=wm.registry.projects.get("wall-"+line["id"],{})
    return bool(site.get("status") not in ("running","abandoned") and axis(line)
                and dist(wm.pos,axis(line)[0])<50)


def verify_repaired(wm,lines):
    """Observe a fully rebuilt oil line even if another job won the next tick."""
    if (wm.surface!="nauvis" or not wm.complete or wm.me.get("remote_view") or wm.players
            or wm.mem.get("shared") or not wm.fresh("view","world")):
        return
    for line in lines:
        if (line.get("status") not in ("degraded","building","installed") or not line.get("installed")
                or not line.get("oil") or line.get("owner")!="self" or line.get("surface")!=wm.surface
                or not line.get("front") or not axis(line) or not armed(wm,line)):
            continue
        for row in line["parts"]:
            key=slot_key(wm.surface,position(row))
            e=wm.registry.owned.get(key)
            if (not e or e.get("project")!=line["id"] or e.get("name")!=row["item"]
                    or wm.visible(position(row)) and not wm.registry.owns(wm.surface,wm.at(position(row),row["item"]))):
                break
        else:
            line.update(status="running",started=wm.tick,repaired_tick=wm.tick)
            line.pop("check_after",None)


def threatened(wm,line):
    """One bounded wall shift for a previously armed front that lost real structures."""
    if (not line or line.get("owner")!="self" or line.get("surface")!=wm.surface or line.get("oil_span")
            or line.get("status")!="running" or not line.get("front") or not (basis:=axis(line))
            or not 0<=wm.tick-line.get("repaired_tick",-99999)<43200 or wm.tick<line.get("wall_retry",0)):
        return False
    wall=wm.registry.projects.get("wall-"+line["id"])
    if (not wall or not wall.get("confirmed") or wall.get("robot_wall") or wall.get("owner")!="self"
            or wall.get("flame_wall")!=line["id"] or wall.get("surface")!=wm.surface
            or wall.get("status") in ("running","abandoned")):
        return False
    return any(h.get("waves",0)>=2 and h.get("lost",0)>=5 and 0<=wm.tick-h["tick"]<72000
               and dist(basis[0],h["pos"])<36 for h in wm.local.get("breaches",()))


def priority(wm,lines):
    if any(at_outpost(wm,line) for line in lines):
        return 726
    bus=wm.mem["factory_bus"]
    if wm.tick<max(bus.get("wall_retry",0),bus.get("wall_pause",0)) or bus.get("port_shift"):
        return 724
    turn=bus.get("wall_turn")
    if turn and 0<=wm.tick-turn["start"]<6300:
        return 729 if threatened(wm,wm.registry.projects.get(turn["line"])) else 724
    return 729 if any(threatened(wm,p) for p in lines) else 724


def next_front(wm):
    """Prioritise broken walls and the busiest approaches, then extend outward."""
    choices=[]
    for key,line in wm.registry.projects.items():
        if (line.get("kind")!="flame" or line["surface"]!=wm.surface or line.get("owner")!="self"
                or line.get("status")!="running" or not line.get("front") or not axis(line)
                or line.get("wall_retry",0)>wm.tick):
            continue
        center,face=axis(line)
        if dist(wm.local["base"],center)>180 and not at_outpost(wm,line):
            continue
        if dist(wm.pos,wm.local["base"])>135 and not at_outpost(wm,line):
            continue
        p=wm.registry.projects.get("wall-"+key)
        if p and (p.get("robot_wall") or p["status"] in ("running","abandoned") or p.get("flame_wall")!=key
                  or p.get("owner")!="self" or p["surface"]!=wm.surface):
            continue
        hits=[r for r in wm.local.get("breaches",()) if dist(r["pos"],center)<26
              and 0<=wm.tick-r.get("tick",-108000)<108000]
        pressure=max((r.get("waves",0)*5+min(r.get("lost",0),30) for r in hits),default=0)
        score=dist(wm.pos,center)-pressure*3
        choices.append((not threatened(wm,line),not p,not bool(hits),score,key))
    if choices:
        return wm.registry.projects[min(choices)[-1]]


def supply(wm,pid,needed):
    from faiThink.planners.furnace_start import pending
    reserve=40 if pending(wm) else 0
    count=min((wm.stock[BRICK]-reserve)//5,needed,wm.cfg["executor"]["max_craft"])
    if count>0:
        return craft(wm,WALL,count,pid,"预制喷火防线石墙")
    minimum=min(50,needed*5)
    if (wm.frames["inv"]["main"]["free"]>wm.cfg["executor"]["free_slots"]
            and any(contents(e)[BRICK]+contents(e,"output")[BRICK]>=minimum
                    for e in wm.registry.sources(wm.surface,BRICK,wm.pos))):
        return fetch(wm,BRICK,pid,count=100,minimum=minimum)


def build(wm,p,missing):
    """Build the solid screen first and keep the player on its inner side."""
    pid=p["id"]
    u,v=p["face"]
    x,y=p["center"]
    depth=p["depth"]
    level=min(r["rank"] for r in missing)
    rows=[r for r in missing if r["rank"]==level]
    def order(r):
        a,b=position(r)
        return dist(wm.pos,(a,b)),abs((a-x)*v+(b-y)*u)
    rows.sort(key=order)
    inside=(wm.pos[0]-x)*u+(wm.pos[1]-y)*v
    if inside<depth-.6 and wm.stock[WALL]:
        for r in rows:
            if not available(wm,r,p):
                continue
            step=place(r,pid,"铺设喷火防线主墙" if level==0 else f"铺设第 {level} 排梅花桩")
            if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-1800)<1800:
                continue
            return series(wm,p,rows,r) or step
    # These marks were checked at survey time. Check again after every
    # supply trip and never walk through the comb to place its last row.
    for r in rows:
        pos=position(r)
        if wm.visible(pos) and (wm.tile(pos)!="." or not clear_mark(wm,p,r)):
            continue
        shift=2+(level+1 if level else 0)
        q=[pos[0]-shift*u,pos[1]-shift*v]
        if dist(wm.pos,q)<1.3:
            return
        if wm.visible(q) and (wm.tile(q)!="." or wm.at(q,ghosts=True)):
            continue
        step=walk(wm,q,"从内侧通道接近喷火防线",tol=.7,project=pid)
        if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-1800)>=1800:
            return step


def propose(wm):
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or not bus.get("oil_connected") or wm.mem.get("goal")!="auto"
            or not {"flamethrower","stone-wall"}<=wm.done or wm.players or wm.mem.get("shared")
            or wm.mem.get("expedition") or wm.mem.get("cargo") or wm.me.get("remote_view")
            or not wm.complete or not wm.fresh("self","view","world","inv") or wm.mode!="normal"
            or wm.local.get("sortie") or wm.local.get("staging_raid") or wm.queued and not wm.queued[WALL]
            or wm.tick<bus.get("wall_retry",0) or wm.tick-wm.mem.get("under_attack",-600)<240
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<36 for e in wm.view.get("enemies",()))):
        return
    from faiThink.plan.district import power_damage
    if power_damage(wm):
        return
    turn=bus.get("wall_turn",{})
    line=wm.registry.projects.get(turn.get("line"))
    if turn and (not line or line["status"]!="running" or line.get("owner")!="self"
                 or line["surface"]!=wm.surface or not 0<=wm.tick-turn["start"]<6300):
        bus.pop("wall_turn",None)
        bus["wall_retry"]=wm.tick+2100
        if line and threatened(wm,line):
            bus["wall_pause"]=wm.tick+6000
        return
    if not line:
        if not (line:=next_front(wm)):
            return
        bus["wall_turn"]=dict(line=line["id"],start=wm.tick)
    pid="wall-"+line["id"]
    center,face=axis(line)
    def leave(cooldown):
        if threatened(wm,line):
            bus["wall_pause"]=wm.tick+3600
        bus.pop("wall_turn",None)
        line["wall_retry"]=wm.tick+cooldown
        bus["wall_retry"]=wm.tick+600
    p=wm.registry.projects.get(pid)
    missing=[r for r in p["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned] if p else []
    if p and not missing:
        p.update(status="running",started=wm.tick)
        leave(7200)
        bus["wall_retry"]=wm.tick+5400
        return
    # An apparently clear tile can be inside a persistent flame. Do not
    # send the builder out after the reflex just withdrew them from it.
    if any(dist(e[2:4],center)<23 and (e[1]=="fire" or e[0].startswith("fire-flame")
           or e[1]=="unit") for e in wm.view.get("enemies",())) or any(
            e["name"].startswith("fire-flame") and dist(e["pos"],center)<23
            for e in wm.view.get("entities",())):
        return leave(1800)
    if line.get("oil_span") and not at_outpost(wm,line):
        return leave(3600)
    if not wm.stock[WALL] and not wm.queued[WALL]:
        # Fetch from existing capped takeoffs only. No dedicated wall trip
        # to a quarry and no diversion of the furnace construction reserve.
        if step:=supply(wm,pid,len(missing) if p else 16):
            return step
        return leave(3600)
    if not p:
        if dist(wm.pos,center)>36:
            return walk(wm,center,"勘察喷火防线主墙与梅花桩",tol=6,project=pid)
        design=plan(wm,line)
        if not design:
            return leave(18000)
        p=wm.registry.register(pid,wm.surface,wm.tick,"wall",**design)
        missing=p["parts"]
    if dist(wm.pos,center)<36 and not armed(wm,line):
        return leave(3600)
    if step:=build(wm,p,missing):
        return step
    if not wm.queued[WALL]:
        leave(3600)
