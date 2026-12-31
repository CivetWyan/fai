"""Dispatch short audited belt connections between rocket orders."""
from math import dist

from faiThink.planners import boiler_feed,circuit_feeds as feeds,copper_support
from faiThink.skills.district import construct


def pending(wm,bus):
    # Build the receiving belt before the tap, so a supply route does not
    # start accumulating plates at a dead end on the far side of the base.
    for stage in (*feeds.STAGES,boiler_feed.STAGE):
        for pid in reversed(bus.get("stages",{}).get(stage,())):
            p=wm.registry.projects.get(pid,{})
            if (p.get("surface")==wm.surface and p.get("owner")=="self" and p.get("transport")=="belt"
                    and p.get("stage")==stage and not p.get("installed") and p.get("parts")
                    and p.get("status") in ("planned","building","degraded")):
                return p


async def service(wm,store):
    from faiThink.plan.extensions import survey
    from faiThink.plan.progress import safe_shift,survey_in_progress
    from faiThink.plan.silo_stock import silo_order
    bus=wm.mem.get("factory_bus",{})
    silo=silo_order(wm)
    if (not silo or not silo.get("departures") or silo.get("packing")
            or wm.me.get("cursor") or wm.frames.get("inv",{}).get("opened")
            or wm.mem.get("corpse") or survey_in_progress(bus)
            or bus.get("feed_retry",0)>wm.tick or dist(wm.pos,wm.local["base"])>145):
        return
    work=pending(wm,bus)
    stage=work["stage"] if work else feeds.required(wm,bus)
    if not stage and boiler_feed.due(wm,bus):
        stage=boiler_feed.STAGE
    if not stage or not safe_shift(wm,bus):
        return
    if not work and (wm.queued or stage in copper_support.STAGES and not copper_support.surplus(wm,stage)):
        return
    mark=[stage,work["id"],len(work.get("confirmed",{}))] if work else [stage,"survey",0]
    clock=bus.get("feed_trip",{})
    if mark!=clock.get("mark"):
        bus["feed_trip"]=dict(mark=mark,at=wm.tick)
    elif not 0<=wm.tick-clock["at"]<5400:
        bus.pop("feed_trip")
        bus["feed_retry"]=wm.tick+5400
        return
    if work:
        bus["current"]=work["id"]
        return construct(wm,work)
    return await survey(wm,store,stage)
