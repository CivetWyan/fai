"""Use quiet gaps between jobs to prepare the builder's next repairs."""
from math import dist

from faiThink.core.registry import contents
from faiThink.plan.economy import hand_bill
from faiThink.skills.base import craft,transfer
from faiThink.skills.gather import safe_route,timber

# Only the builder's dedicated, capped pickups. Leave production belts and
# the contents of production machines alone even when they appear full.
BINS=(("bus-tools","transport-belt",32,100),("bus-tools","inserter",8,25),
      ("bus-tools","iron-gear-wheel",20,75),("builder-circuits","electronic-circuit",15,50),
      ("bus-materials","iron-plate",60,150),("bus-materials","copper-plate",20,75),
      ("bus-metals","steel-plate",15,40),("bus-pickup-regional-steel-plate","steel-plate",15,40),
      ("defense-engines","pipe",10,30))
JOB="reserve-tools"


def restock(wm):
    """Lowest-priority work, with a real need, a short radius and a finite target."""
    from faiThink.plan.progress import survey_in_progress
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or "blue" not in bus.get("stages",{})
            or wm.mode!="normal" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or not wm.complete or not wm.fresh("inv","self","view","world") or wm.queued
            or wm.mem.get("paused") or wm.mem.get("cargo") or wm.mem.get("expedition")
            or survey_in_progress(bus) or wm.mem.get("pending") or wm.me.get("cursor")
            or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]+5
            or wm.tick-wm.mem.get("under_attack",-1800)<1800
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<40 for e in wm.view.get("enemies",()))):
        return
    last=wm.mem.get("last_verified_tick")
    if last is None or last>wm.tick:
        start=bus.setdefault("standby_since",wm.tick)
        if start>wm.tick:
            start=bus["standby_since"]=wm.tick
        last=start
    if wm.tick-last<600 and wm.mem.get("active_job",{}).get("name")!=JOB:
        return
    stock=wm.stock
    if stock["small-electric-pole"]<4:
        bill=hand_bill({"small-electric-pole":6},stock,wm.done)
        if not bill.missing and not bill.locked:
            return craft(wm,"small-electric-pole",3,JOB,"空档预制抢修电杆")
        if bill.missing["wood"] and (step:=timber(wm,JOB,near=wm.pos)):
            return step
    safe=safe_route(wm,"wood")
    options=[]
    for key,item,low,target in BINS:
        if stock[item]>=low:
            continue
        p=wm.registry.projects.get(key,{})
        box=p.get("bins",{}).get(item,{})
        pos=box.get("pos")
        if (not pos or p.get("owner")!="self" or p.get("surface")!=wm.surface
                or p.get("transport")!="belt" or p.get("status") not in ("installed","running")
                or not box.get("limit") or dist(wm.pos,pos)>48 or not safe(pos) or not wm.visible(pos)):
            continue
        row=wm.at(pos)
        if not wm.registry.owns(wm.surface,row) or row.get("force") or row.get("deconstruct"):
            continue
        n=min(contents(row)[item],target-stock[item])
        if n>=low:
            options.append((dist(wm.pos,pos),row,item,n))
    if options:
        _,row,item,n=min(options,key=lambda q:q[0])
        return transfer(wm,"take",row,item,n,JOB,"空档补足下批施工物资 "+item)
