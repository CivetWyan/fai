"""Build the receiving side during rocket assembly, then verify real deliveries."""
from math import dist

from faiThink.core.registry import slot_key
from faiThink.plan.launch_window import paid_handover
from faiThink.plan.progress import safe_shift,survey_in_progress
from faiThink.plan.silo_stock import silo_order
from faiThink.planners.pack_loop import PAD,LABS,PID,WHITE
from faiThink.skills import pack_loop
from faiThink.skills.district import construct
from faiThink.skills.launch import opened,platform


def project(wm):
    silo=silo_order(wm)
    if (not silo or not silo.get("installed") or not silo.get("departures") or silo.get("packing")
            or not (ship:=platform(wm,silo)) or ship.get("location")!=wm.surface
            or not ship.get("hub") or ship.get("speed") or ship.get("connection")):
        return
    line=wm.registry.projects.get("orbit-white-"+str(ship["index"]),{})
    if (line.get("origin")==wm.surface and line.get("owner")=="self" and line.get("kind")=="orbital"
            and line.get("surface")==ship.get("surface") and line.get("hub")==ship["hub"].get("unit")
            and line.get("silo_id")==silo["id"] and line.get("product")==WHITE
            and line.get("status") not in ("abandoned","blocked") and line.get("plan")):
        return silo,line


def service(wm,store):
    bus=wm.mem.get("factory_bus",{})
    sites=wm.registry.projects
    pad=sites.get(PAD,{})
    if (pad.get("owner")!="self" or pad.get("transport")!="belt" or pad.get("kind")!="landing"
            or pad.get("surface")!=wm.surface or pad.get("received") or pad.get("status")=="abandoned"
            or PAD not in bus.get("jobs",()) or sites.get(LABS,{}).get("owner")!="self"
            or not sites[LABS].get("installed") or not wm.complete or not wm.fresh("self","world","inv","view")
            or wm.me.get("cursor") or wm.frames.get("inv",{}).get("cursor_bp")
            or wm.mem.get("corpse") or survey_in_progress(bus) or dist(wm.pos,wm.local["base"])>150
            or not (progress:=project(wm)) or not safe_shift(wm,bus,transit=True)):
        return
    silo,line=progress
    commissioned=bool(line.get("started"))
    gui=opened(wm)
    if gui and (not commissioned or gui.get("unit")!=wm.registry.owned.get(
            slot_key(wm.surface,pad["outlet"]),{}).get("unit")):
        return
    if not commissioned:
        observation=wm.registry.owned.get(slot_key(wm.surface,silo["silo"]),{}).get("rocket_observation",{})
        if (observation.get("state")!="building_rocket" or observation.get("parts",50)>=47
                or not 0<=wm.tick-observation.get("tick",-7200)<7200 or paid_handover(wm)):
            return
    # The loop may be 80+ placements. Bound each visit, with a longer
    # shift after the orbiting line is live. Recheck identity every turn.
    since=(wm.tick-line["created_tick"])%10800
    if not gui and since>=(7200 if commissioned else 3600):
        return
    loop=sites.get(PID)
    if loop and loop.get("status") in ("planned","building","degraded"):
        if (loop.get("owner")=="self" and loop.get("surface")==wm.surface
                and loop.get("transport")=="belt" and PID in bus["jobs"]):
            bus["current"]=PID
            return construct(wm,loop)
        return
    if not loop and not commissioned and pad["status"]=="reserved" and (
            not {"circuit-network","fast-inserter"}<=wm.done or wm.queued):
        return
    ready,step=pack_loop.prepare(wm,store)
    if not ready:
        return step
    if not loop and not commissioned:
        return
    if pad["status"]=="reserved":
        pad["status"]="planned"
        bus.pop("installed",None)
    if pad["status"] in ("planned","building","degraded"):
        bus["current"]=PAD
        return construct(wm,pad)
    if commissioned:
        from faiThink.skills.landing import landing
        return landing(wm,on_first_batch=True)
