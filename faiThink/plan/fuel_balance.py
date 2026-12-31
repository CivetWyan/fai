"""Commission an extra consumer on an established refinery before its shared header fills."""
from faiThink.core.registry import contents,slot_key
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.bus_blocks import Block
from faiThink.planners.site_select import Site

STAGE="solid-fuel-recovery"


def commission(wm,store):
    bus=wm.mem["factory_bus"]
    line=wm.registry.projects.get("bus-rocket-fuel")
    if (not line or line.get("owner")!="self" or line.get("surface")!=wm.surface or wm.surface!="nauvis"
            or line.get("status") not in ("installed","running") or STAGE in bus.get("stages",{})
            or wm.players or wm.mem.get("shared") or wm.mem.get("goal")!="auto" or not wm.complete
            or not wm.fresh("view","world") or wm.tick<bus.get("recheck_fuel",0)):
        return
    recipe="solid-fuel-from-petroleum-gas"
    if any(r.get("recipe")==recipe for r in line["parts"]):
        bus["recheck_fuel"]=wm.tick+36000
        return
    from faiThink.plan.extensions import register
    from faiThink.plan.economy import unlocks
    if recipe not in unlocks(wm.done):
        return
    bus["recheck_fuel"]=wm.tick+240
    fb=FaiBuild()
    for offset in (3,5):
        q=fb._call("fuel_balance","branch",line["parts"],offset=offset)
        if not q:
            continue
        src=q["supply"]
        entries=[wm.registry.owned.get(slot_key(wm.surface,pos),{}) for pos in (src,q["delivery"])]
        if (any(e.get("project")!=line["id"] for e in entries)
                or contents(entries[0],"fluid")["petroleum-gas"]<=0):
            continue
        block=Block(STAGE,q["parts"])
        if not all(wm.visible(x) for x in block.cells()):
            continue
        site=Site(wm)
        if not all(site.free(x) for x in block.cells()):
            continue
        # The only exposed input taps one verified straight stretch of the
        # gas header. The opposite exposed end faces our new plant.
        try:
            register(wm,store,STAGE,[block],[])
        except ValueError as exc:
            bus["fuel_obstruction"]=str(exc)[:180]
            continue
        bus.pop("fuel_obstruction",None)
        return
