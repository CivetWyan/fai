"""Commission a large two-step steel block in pairs, keeping the surveyed feed and outlet."""
from collections import Counter
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.skills.base import footprint

SITE="bus-regional-steel-plate"
FURNACE="steel-furnace"
POLE="small-electric-pole"


def pending(wm):
    p=wm.registry.projects.get(SITE)
    if (not p or p.get("kind")!="belt-smelt" or p["surface"]!=wm.surface or wm.surface!="nauvis"
            or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared") or wm.mem.get("cargo")
            or wm.mem.get("expedition") or p.get("owner")!="self" or p.get("transport")!="belt"
            or p.get("installed") or p.get("status") not in ("building","planned")):
        return
    if any(r["item"]==FURNACE and slot_key(wm.surface,position(r)) not in wm.registry.owned for r in p["parts"]):
        return p


def outlet(wm,ready):
    """Join a short, paid steel output while the first pair is being commissioned."""
    site=pending(wm)
    if not site or not site.get("pole_audit") or not wm.complete or wm.queued or not wm.fresh("inv","view","world"):
        return
    stage=site.get("stage")
    jobs=wm.mem.get("factory_bus",{}).get("stages",{}).get(stage,())
    if not stage or SITE not in jobs or not all(
            wm.registry.projects.get(pid,{}).get("status") in ("running","installed","commissioning")
            for pid in jobs[:jobs.index(SITE)]):
        return
    for p in ready:
        if (p["id"] not in jobs or not p["id"].startswith(SITE+"-link-") or p.get("stage")!=stage
                or p["surface"]!=wm.surface or p.get("kind")!="district" or p.get("owner")!="self"
                or p.get("transport")!="belt" or p.get("installed") or not 1<=len(p["parts"])<=12
                or any(r["item"]!="transport-belt" or r.get("material")!="steel-plate" for r in p["parts"])):
            continue
        missing=[position(r) for r in p["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned]
        if (len(missing)<=wm.stock["transport-belt"] and
                all(wm.visible(q) and dist(q,wm.pos)<60 for q in missing)):
            return p


def ahead(wm):
    """Let one new belt workshop use the wait for kiln output after steel is flowing."""
    from faiThink.core.registry import contents
    from faiThink.plan.space_program import work_order
    from faiThink.plan.economy import hand_bill
    from faiThink.planners.industry_bus import GREEN_CHIP
    p=pending(wm)
    bus=wm.mem.get("factory_bus",{})
    if (not p or not p.get("pole_audit") or wm.queued[FURNACE] or wm.stock[FURNACE] or not wm.complete
            or not wm.fresh("inv","view","world") or wm.mode!="normal" or not bus.get("oil_connected")
            or "blue" not in bus.get("stages",{}) or any(e[1]=="unit" and dist(e[2:4],wm.pos)<44
                                                     for e in wm.view.get("enemies",()))):
        return
    active=0
    lost=Counter()
    for r in p["parts"]:
        key=slot_key(wm.surface,position(r))
        e=wm.registry.owned.get(key)
        if not e:
            if r["item"]!=FURNACE or key in p.get("confirmed",{}):
                return
            lost[FURNACE]+=1
        elif (r.get("section")=="steel-plate" and e["project"]==SITE and e["name"]==FURNACE
                and e.get("products_finished",0)>0):
            active+=1
    if active<4 or not lost or lost[FURNACE]>12:
        return
    # Retain the unfinished order. Resume it when there is a useful batch,
    # even if the new line still has open connections.
    wanted=min(lost[FURNACE],4)
    bill=hand_bill({FURNACE:wanted},wm.stock,wm.done)
    if bill.locked or not bill.missing["stone-brick"] or set(bill.missing)!={"stone-brick"}:
        return
    target=min(bill.missing["stone-brick"],30)
    if any(contents(e)["stone-brick"]+contents(e,"output")["stone-brick"]>=target
           for e in wm.registry.sources(wm.surface,"stone-brick",wm.pos)):
        return
    for stage,tech in work_order(wm):
        if stage not in ("battery",GREEN_CHIP) or tech not in wm.done:
            return
        if stage not in bus["stages"] or any(wm.registry.projects[pid]["status"] in ("building","planned")
                                            for pid in bus["stages"][stage]):
            if bus.get("survey",{}).get(stage,0)<3:
                return stage
            return
        # Don't leapfrog a project whose takeoff has not been connected.
        if not wm.registry.projects.get("bus-pickup-"+stage,{}).get("installed"):
            return


def reduce_order(wm,p):
    """Remove only unbuilt, redundant poles after checking electricity and all material links."""
    if p.get("pole_audit") or not wm.complete or wm.queued or not wm.fresh("view","world"):
        return
    from faiThink.planners.branches import foundation
    from faiThink.planners.bus_audit import audit
    from faiThink.planners.bus_blocks import Block
    bus=wm.mem["factory_bus"]
    if SITE not in bus["jobs"] or "lanes" not in bus:
        return
    here={tuple(position(r)):r for r in p["parts"] if r["item"]==POLE}
    if len(here)<16 or not all(wm.visible(q) for q in here):
        return
    root=wm.registry.projects.get("steam-1",{}).get("pole")
    base=foundation(wm)
    fixed=set()
    for r in base.rows:
        if r["item"] in (POLE,"medium-electric-pole") and tuple(position(r)) not in here:
            fixed.add(tuple(position(r)))
    if root:
        fixed.add(tuple(root))
    # A removed vertex must leave all adjacent wire spans connected. Never
    # plan to use a neighbouring workshop for the smelter's own inserters.
    active=set(here)
    arms={tile for r in p["parts"] if r["item"].endswith("inserter") for tile in footprint(r)}
    def covers(q,cell):
        return all(abs(u+.5-v)<2.5 for u,v in zip(cell,q))
    coverage={q:{cell for cell in arms if covers(q,cell)} for q in active}
    for q in sorted(here):
        key=slot_key(wm.surface,q)
        if key in p.get("confirmed",{}) or key in wm.registry.owned or wm.at(q,ghosts=True):
            continue
        remaining=active-{q}
        if not coverage[q]<=set().union(*(coverage[r] for r in remaining)):
            continue
        neighbors={r for r in fixed|remaining if dist(r,q)<=7.5}
        if not neighbors:
            continue
        reached={next(iter(neighbors))}
        while extra:={r for r in neighbors-reached if any(dist(s,r)<=7.5 for s in reached)}:
            reached.update(extra)
        if neighbors==reached:
            active=remaining
    omitted=set(here)-active
    def keep(r):
        return r["item"]!=POLE or tuple(position(r)) not in omitted
    if omitted:
        trial=Block("existing",[r for r in base.rows if keep(r)],lanes=bus["lanes"])
        try:
            report=audit([trial],root)
        except ValueError:
            return
        if report["issues"]:
            return
        p["parts"]=[r for r in p["parts"] if keep(r)]
        bus["count"]-=len(omitted)
        reset_order(p)
    p["pole_audit"]=dict(at=wm.tick,original=len(here),retained=len(active))


def reset_order(p):
    for key in ("shopping","shopping_left","collecting"):
        p.pop(key,None)


def batch(wm,p,missing):
    """Fit logistics first. Match each iron furnace to a steel furnace before the next pair."""
    furnaces=[r for r in missing if r["item"]==FURNACE]
    if not furnaces:
        return missing
    links=[r for r in missing if r["item"]!=FURNACE]
    if links:
        # Even when wood runs out, lay the long belts from carried stock.
        chosen=[r for r in links if r["item"] not in (POLE,"medium-electric-pole")]
        # Keep pole orders small enough to fit on hand even in a desert.
        # All uninstalled poles remain in the next audit and work order.
        rows=chosen or links[:8]
    else:
        groups={}
        for r in furnaces:
            groups.setdefault(r.get("section"),[]).append(r)
        # If only one half was paid for, always finish its counterpart.
        rows=[]
        while groups and len(rows)<4:
            name=max(groups,key=lambda k:len(groups[k]))
            rows.append(groups[name].pop(0))
            if not groups[name]:
                del groups[name]
    need=Counter(r["item"] for r in rows)
    if any(n>need[k] for k,n in p.get("shopping",{}).items()):
        reset_order(p)
    return rows
