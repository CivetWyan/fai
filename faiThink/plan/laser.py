"""Power-backed defence at repeatedly damaged sectors of an established factory."""
from math import dist

from faiThink.core.registry import contents,position
from faiThink.plan.regional import brownout
from faiThink.planners.branches import reserve
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import footprint,part,walk
from faiThink.skills.district import construct
from faiThink.skills.electric import nearest_pole
from faiThink.skills.military import rounds,TOWER

LASER="laser-turret"


def targets(wm):
    """Keep the existing ammunition-fed defence available during a blackout."""
    recent=wm.cfg["reflex"]["incident_ticks"]
    posts=[p["anchor"] for p in wm.registry.projects.values() if p["kind"]=="laser-post"
           and p["surface"]==wm.surface and p["status"]!="abandoned"]
    guns=[e["pos"] for e in wm.registry.local(wm.surface,TOWER)
          if rounds(e)>=5 and not e["project"].startswith("counterattack-")]
    options=[]
    for hit in wm.local.get("breaches",()):
        if not 0<=wm.tick-hit["tick"]<recent or hit["waves"]<2 or hit["lost"]<3:
            continue
        q=hit["pos"]
        if not any(dist(pos,q)<20 for pos in guns):
            continue
        count=sum(dist(pos,q)<20 for pos in posts)
        maximum=2 if hit["lost"]>=6 and hit["waves"]>=3 else 1
        if count>=maximum:
            continue
        options.append((count,-min(10,hit["lost"]),-hit["tick"],q))
    yield from (q for *_,q in sorted(options))


def layout(wm,q):
    home=wm.local["base"]
    length=max(1,dist(home,q))
    inside=[a+8*(b-a)/length for a,b in zip(q,home)]
    grid=wm.mem["power"]["network"]
    source=nearest_pole(wm,inside,grid)
    if not source or not wm.visible(source) or dist(source,inside)>34:
        return
    site=Site(wm)
    # Keep the tile outside a workshop available to the next belt.
    protected=reserve(wm.mem["factory_bus"].get("spares",()))
    site.busy.update(protected)
    for radius in (3,7):
        rows=site.locate([part(LASER,0,0)],inside,radius=radius,land_only=False)
        if not rows:
            continue
        anchor=position(rows[0])
        if dist(q,anchor)>14:
            continue
        if any(max(abs(x+.5-source[0]),abs(y+.5-source[1]))<wm.cfg["factory"]["pole_supply"]
               for x,y in footprint(rows[0])):
            return rows
        try:
            electrify(wm,rows,rows[:1],source)
        except ValueError:
            continue
        if len(rows)<=7 and site.fits(rows):
            return [*reversed(rows[1:]),rows[0]]


def service(wm,p):
    if p["status"]!="installed":
        if step:=construct(wm,p):
            return step
        if p["status"]!="installed":
            return
    q=p["anchor"]
    if not wm.visible(q):
        return walk(wm,q,"确认激光炮塔接入主电网",tol=6,project=p["id"])
    row=wm.at(q,LASER)
    if (row and wm.registry.owns(wm.surface,row)
            and row.get("electric_net")==wm.mem["power"]["network"] and
            row.get("status") not in ("no_power","low_power","not_plugged_in_electric_network")):
        p.update(status="running",started=wm.tick,last_build=wm.tick)
    else:
        p["check_after"]=wm.tick+1800


def enabled(wm):
    grid=wm.mem.get("power",{})
    return (LASER in wm.done and wm.surface=="nauvis" and wm.mem.get("goal")=="auto"
            and wm.mem.get("factory_bus",{}).get("oil_connected") and wm.complete
            and not (wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
                     or wm.mem.get("expedition") or wm.mem.get("cargo"))
            and wm.mode=="normal" and wm.fresh("inv","self","world","view")
            and grid.get("network") and grid.get("capacity_kw",0)>=25000 and not brownout(wm)
            and not any(e[1]=="unit" and dist(e[2:4],wm.pos)<40 for e in wm.view.get("enemies",())))


def room(wm):
    """Budget for installed and in-flight lasers on this grid, not destroyed emplacements."""
    from faiThink.core.registry import slot_key
    active=0
    for p in posts_near_first(wm):
        if p["status"]=="abandoned":
            continue
        key=slot_key(wm.surface,p["anchor"])
        if key in wm.registry.owned or (key not in p.get("confirmed",{}) and p["status"]=="building"):
            active+=1
    return active<min(16,max(8,int(wm.mem.get("power",{}).get("capacity_kw",0)//3000)))


def resupply_sites(wm):
    from faiThink.core.registry import slot_key
    if room(wm):
        yield from targets(wm)
    for p in posts_near_first(wm):
        key=slot_key(wm.surface,p["anchor"])
        if (p.get("owner")=="self" and p.get("status") in ("degraded","building")
                and p.get("confirmed",{}).get(key)==LASER and key not in wm.registry.owned):
            yield p["anchor"]


def carry(wm,*,outpost=None):
    """Pick up two battery sets at a nearby capped construction bin before a return to the front."""
    from faiThink.core.registry import slot_key
    from faiThink.skills.base import transfer
    if (not enabled(wm) or wm.queued or wm.stock[LASER] or wm.stock["battery"]>=12
            or wm.stock["steel-plate"]<30 or wm.stock["electronic-circuit"]<20
            or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]+2):
        return
    pid="bus-pickup-battery"
    pickup=wm.registry.projects.get(pid,{})
    spec=pickup.get("bins",{}).get("battery",{})
    q=spec.get("pos")
    if (pickup.get("owner")!="self" or pickup.get("surface")!=wm.surface
            or pickup.get("status") not in ("installed","running") or pickup.get("transport")!="belt"
            or not q or not spec.get("limit") or not wm.visible(q)
            or dist(wm.pos,q)>(98 if outpost else 42)
            or not any(outpost is None or dist(hit,outpost)<52 for hit in resupply_sites(wm))):
        return
    e=wm.at(q)
    if (not e or e.get("type")!="container" or e.get("usable_slots")!=spec["limit"]
            or not wm.registry.owns(wm.surface,e)
            or wm.registry.owned[slot_key(wm.surface,q)]["project"]!=pid):
        return
    n=min(contents(e)["battery"],24-wm.stock["battery"])
    if n+wm.stock["battery"]>=12:
        return transfer(wm,"take",e,"battery",n,pid,"为受袭矿区预留激光炮塔电池")


def posts_near_first(wm):
    return sorted((p for p in wm.registry.projects.values()
                   if p.get("kind")=="laser-post" and p.get("surface")==wm.surface),
                  key=lambda p:dist(wm.pos,p["anchor"]))


def nearby_emergency(wm):
    """Use a paid tower at a nearby breach while a distant post awaits its gun."""
    if wm.tick<wm.mem.get("factory_bus",{}).get("laser_retry",0):
        return False
    paid=wm.stock[LASER] or (wm.stock["battery"]>=12 and wm.stock["steel-plate"]>=30
                              and wm.stock["electronic-circuit"]>=20)
    if not paid:
        return False
    remote=dist(wm.pos,wm.local["base"])>125
    return any(dist(wm.pos,q)<35 and wm.visible(q) and (remote or any(
        a["pos"]==q and a["lost"]>=10 and wm.tick-a["tick"]<18000 for a in wm.local.get("breaches",())))
        for q in targets(wm))


def priority(wm):
    """Protect deployment on the threatened site, without reserving a long supply trip."""
    if not enabled(wm):
        return 715
    emergency=nearby_emergency(wm)
    paid=wm.stock[LASER] or wm.queued[LASER] or (
        wm.stock["battery"]>=12 and wm.stock["steel-plate"]>=30 and wm.stock["electronic-circuit"]>=20)
    for p in posts_near_first(wm):
        if p["status"] not in ("running","abandoned") and wm.tick>=p.get("check_after",0):
            if emergency and dist(wm.pos,p["anchor"])>60:
                continue
            close=dist(wm.pos,p["anchor"])<=42
            recent=(wm.stock[LASER] or wm.queued[LASER]) and (
                0<=wm.tick-p.get("last_build",-3600)<3600 and wm.visible(p["anchor"]))
            from faiThink.core.registry import slot_key
            anchor=wm.registry.owned.get(slot_key(wm.surface,p["anchor"]),{})
            placed=(anchor.get("project")==p["id"] and anchor.get("name")==LASER
                    and (close or 0<=wm.tick-anchor.get("first",-10800)<10800))
            if placed or close and p["status"]=="installed":
                return 726
            return 725 if recent or close and paid else 715
    if paid and any(dist(wm.pos,q)<=42 and wm.visible(q) for q in targets(wm)):
        return 725
    return 715


def paid_connection(wm,p):
    """A tower already deployed is still paid for when only its feeder poles remain."""
    from collections import Counter
    from faiThink.core.registry import slot_key
    from faiThink.plan.economy import hand_bill
    if (p.get("owner")!="self" or p.get("surface")!=wm.surface or dist(wm.pos,p["anchor"])>42
            or not enabled(wm) or not wm.registry.owns(wm.surface,wm.at(p["anchor"],LASER))):
        return False
    owner=wm.registry.owned.get(slot_key(wm.surface,p["anchor"]),{})
    if owner.get("project")!=p["id"]:
        return False
    missing=Counter(r["item"] for r in p["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned)
    if set(missing)-{"small-electric-pole","medium-electric-pole"}:
        return False
    bill=hand_bill(missing,wm.stock+wm.queued,wm.done)
    return not (bill.missing or bill.locked)


def reinforce(wm):
    """Buy at most one post at a time from actual spare batteries and steel."""
    power=wm.mem.get("power",{})
    bus=wm.mem.get("factory_bus")
    if (not bus or LASER not in wm.done or wm.surface!="nauvis" or wm.players or wm.mem.get("shared")
            or wm.mem.get("expedition") or wm.mem.get("cargo") or not wm.complete
            or not power.get("network") or power.get("capacity_kw",0)<25000 or brownout(wm)):
        return
    posts=posts_near_first(wm)
    emergency=nearby_emergency(wm)
    for p in posts:
        if p["status"] not in ("running","abandoned") and wm.tick>=p.get("check_after",0):
            if emergency and dist(wm.pos,p["anchor"])>60:
                continue
            paid_here=(dist(wm.pos,p["anchor"])<42 and (wm.stock[LASER] or wm.queued[LASER]
                       or wm.stock["battery"]>=12 and wm.stock["steel-plate"]>=30 and wm.stock["electronic-circuit"]>=20))
            if (not paid_here and wm.tick-p.get("last_build",p.get("created_tick",wm.tick))>10800
                    and not paid_connection(wm,p)):
                p.update(check_after=wm.tick+10800,last_build=wm.tick)
                return
            return service(wm,p)
    if (not room(wm) or wm.tick<bus.get("laser_retry",0) or wm.queued
            or wm.registry.projects.get("bus-pickup-battery",{}).get("status") not in ("running","installed")):
        return
    if not wm.stock[LASER]:
        for item,n in (("battery",12),("steel-plate",30),("electronic-circuit",20)):
            if wm.stock[item]+sum(contents(e)[item] for e in wm.registry.sources(wm.surface,item,wm.pos)
                                      if wm.tick-e["last"]<10800)<n:
                return
    pid="laser-post-"+str(len(posts)+1)
    for q in targets(wm):
        if (dist(q,wm.local["base"])>125 and not wm.stock[LASER]
                and (wm.stock["battery"]<12 or wm.stock["steel-plate"]<20 or wm.stock["electronic-circuit"]<20)):
            continue
        if not wm.visible(q) or dist(wm.pos,q)>(35 if emergency else 72):
            continue
        rows=layout(wm,q)
        if not rows:
            continue
        p=wm.registry.register(pid,wm.surface,wm.tick,"laser-post",rows,
                       anchor=position(rows[-1]),last_build=wm.tick,label="激光炮塔与供电支线")
        bus["laser_retry"]=wm.tick+7200
        return service(wm,p)
    bus["laser_retry"]=wm.tick+900
