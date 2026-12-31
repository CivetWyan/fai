"""Protect commissioned industry lying inside an oil turret's firing sector."""
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.planners import defense
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS,DIRECTIONS,direction,part
from faiThink.skills.military import reserve,TOWER,AP,rounds

FLAME="flamethrower-turret"


def notice(wm):
    """See the actual wreckage, even when fire produces no enemy destruction alert."""
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or not wm.complete or wm.players
            or wm.mem.get("shared") or not wm.fresh("view","world") or wm.me.get("remote_view")
            or not wm.mem.get("factory_bus",{}).get("oil_connected")):
        return
    if 0<=wm.tick-wm.local.get("screen_check",-300)<240:
        return
    wm.local["screen_check"]=wm.tick
    arcs=[]
    for g in wm.registry.local(wm.surface,FLAME):
        if dist(g["pos"],wm.pos)>105 or g.get("dir") not in DIRECTIONS.values():
            continue
        project=wm.registry.projects.get(g["project"],{})
        if project.get("owner")!="self" or project.get("kind")!="flame" or not project.get("front"):
            continue
        face=next(d for d,num in DIRECTIONS.items() if g["dir"]==num)
        arcs.append((g,DELTAS[face]))
    if not arcs:
        return
    for pid in wm.mem["factory_bus"]["jobs"]:
        p=wm.registry.projects[pid]
        if (p.get("kind") not in ("belt-science","belt-line","belt-smelt","belt-power")
                or p.get("owner")!="self" or p.get("transport")!="belt" or p["surface"]!=wm.surface
                or not p.get("installed") or p.get("status")=="abandoned"
                or not p.get("produced_tick") or wm.tick-p["produced_tick"]<12000):
            continue
        # Confirmed loss or verified recent replacement. A newly planned
        # machine and a manufacturing order are neither.
        points=[]
        for row in p["parts"]:
            q=position(row)
            if dist(q,wm.pos)>90:
                continue
            key=slot_key(wm.surface,q)
            if p.get("confirmed",{}).get(key)!=row["item"]:
                continue
            e=wm.registry.owned.get(key)
            if (not e and p.get("status") in ("degraded","building") and wm.visible(q)
                    or e and e["project"]==pid and 0<=wm.tick-e.get("first",-14400)<14400 and e["first"]>p["produced_tick"]+1800):
                points.append(q)
        if len(points)<8:
            continue
        for g,(u,v) in arcs:
            x,y=g["pos"]
            damaged=[]
            for a,b in points:
                forward=(a-x)*u+(b-y)*v
                side=(b-y)*u-(a-x)*v
                if 5<=forward<=28 and abs(side)<forward and dist([a,b],[x,y])<=30:
                    damaged.append(side)
            if len(damaged)<8:
                continue
            key="guard-screen-"+g["project"]
            screens=wm.local.setdefault("industry_screens",{})
            if key in screens and screens[key].get("unit")==g["unit"]:
                if len(damaged)<=screens[key]["loss"] or screens[key].get("project")!=pid:
                    continue
            side=max(-16,min(16,sum(damaged)/len(damaged)))
            screens[key]=dict(at=wm.tick,anchor=[x+34*u-side*v,y+34*v+side*u],
                project=pid,unit=g["unit"],origin=g["pos"],face=[u,v],loss=len(damaged))


def outer(wm):
    """Move the firing line beyond a proven casualty cluster inside a rear battery's arc."""
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.mem.get("goal")!="auto"
            or wm.me.get("remote_view") or not wm.complete or not wm.fresh("world","view")):
        return
    projects=wm.registry.projects
    for key,row in sorted(wm.local.get("industry_screens",{}).items(),key=lambda kv:-kv[1]["at"]):
        if row.get("loss",0)<16 or not 0<=wm.tick-row["at"]<108000 or not row.get("origin"):
            continue
        site=projects.get(row["project"],{})
        if (not site.get("installed") or site.get("owner")!="self" or site.get("status")=="abandoned"
                or site.get("surface")!=wm.surface or not site.get("produced_tick")
                or not any(g.get("unit")==row.get("unit") and g["pos"]==row["origin"]
                           for g in wm.registry.local(wm.surface,FLAME))):
            continue
        u,v=row["face"]
        # battery() offsets its reference seven tiles behind the anchor.
        # Even its deepest shift must clear the old 30 tile fire sector.
        x,y=row["anchor"]
        point=[x+12*u,y+12*v]
        tag="outer-"+key.removeprefix("guard-screen-flame-")
        facing=next((DIRECTIONS[k] for k,delta in DELTAS.items() if delta==(u,v)),None)
        if facing is None:
            continue
        if ("flame-"+tag in projects or wm.tick<wm.local.get("flame_deferred",{}).get(tag,0)
                or dist(point,wm.local["base"])>168
                or any(dist(point,n["pos"])<48 for n in wm.local.get("nests",{}).values())
                or any(e[1]=="unit" and dist(point,e[2:4])<38 for e in wm.view.get("enemies",()))
                or any(dist([x,y],position(d))<18 and direction(d.get("direction"))==facing
                       for p in projects.values() if p["kind"]=="flame" and p["surface"]==wm.surface
                       and p.get("status")!="abandoned" for d in p["parts"] if d["item"]==FLAME)):
            continue
        return point,tag,[],u,v


def reinforce(wm):
    """Build at most one pair per exposed flame line, out beyond its impact zone."""
    screens=wm.local.get("industry_screens",{})
    if (not screens or wm.mem.get("goal")!="auto" or wm.surface!="nauvis" or not wm.complete
            or not wm.fresh("self","inv","world","view") or wm.mode!="normal" or wm.players
            or wm.mem.get("shared") or wm.me.get("remote_view") or wm.mem.get("expedition")
            or wm.mem.get("cargo") or "gun-turret" not in wm.done or wm.queued and not wm.queued[TOWER]
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<44 for e in wm.view.get("enemies",()))):
        return
    from faiThink.plan.district import power_damage
    from faiThink.plan.economy import hand_bill
    if power_damage(wm):
        return
    for key,r in sorted(screens.items(),key=lambda t:dist(t[1]["anchor"],wm.pos)):
        q=r["anchor"]
        p=wm.registry.projects.get(key)
        industry=wm.registry.projects.get(r["project"],{})
        if (not r.get("origin") or not any(g.get("unit")==r.get("unit") and g["pos"]==r["origin"]
                      for g in wm.registry.local(wm.surface,FLAME))
                or industry.get("owner")!="self" or industry.get("surface")!=wm.surface
                or industry.get("status") not in ("installed","commissioning","running")
                or dist(wm.pos,q)>87 or not wm.visible(q) or reserve(wm,AP)<32
                or any(dist(q,n["pos"])<58 for n in wm.local.get("nests",{}).values())
                or any(e[1]=="unit" and dist(q,e[2:4])<40 for e in wm.view.get("enemies",()))):
            continue
        if p and (p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("kind")!="defense"):
            continue
        guns=[g for g in wm.registry.local(wm.surface,TOWER) if dist(q,g["pos"])<13]
        if len(guns)>=2 or any(rounds(g)<6 for g in guns):
            continue
        paid=wm.stock[TOWER] or wm.queued[TOWER]
        if paid and wm.local.get("sector_order") and wm.mem.get("active_job",{}).get("name")!="industry-screen":
            order=wm.local["sector_order"]
            if slot_key(wm.surface,order["pos"]) not in wm.registry.owned and 0<=wm.tick-order["tick"]<3600:
                continue
        if not paid:
            bill=hand_bill({TOWER:1,"iron-plate":45},wm.stock,wm.done)
            if bill.missing or bill.locked:
                continue
        if not p or all(slot_key(wm.surface,position(d)) in wm.registry.owned for d in p["parts"]):
            if p and len(p["parts"])>=2:
                continue
            u,v=r["face"]
            offset=6 if guns else 0
            site=Site(wm)
            rows=site.locate([part(TOWER,0,0)],[q[0]-offset*v,q[1]+offset*u],radius=3,land_only=False)
            if not rows or any(dist(g["pos"],position(rows[0]))<31 for g in wm.registry.local(wm.surface,FLAME)):
                continue
            if not p:
                p=wm.registry.register(key,wm.surface,wm.tick,"defense",rows,protects=r["project"])
            else:
                p["parts"].extend(rows)
                p["status"]="building"
        step=defense.service(wm,p)
        if step and (step.name in ("place","insert","move_items") or
                     step.name=="craft" and step.args.get("recipe")==TOWER or
                     paid and step.name=="walk_to" and dist(step.expect["pos"],q)<dist(wm.pos,q)):
            return step
