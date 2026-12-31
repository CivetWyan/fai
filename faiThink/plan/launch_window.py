"""Overlap Nauvis launch preparation with remote industrial construction."""
from math import dist

from faiThink.config import prototypes
from faiThink.core.registry import contents
from faiThink.plan.progress import safe_shift,survey_in_progress
from faiThink.plan.silo_stock import silo_order
from faiThink.planners.industry_bus import FLOOR
from faiThink.skills.launch import STARTER,opened
from faiThink.skills.logistics_self import supply


def starter_stock(wm):
    """Require the whole order at known outlets before sending a builder across the base."""
    if wm.stock[STARTER] or wm.queued[STARTER]:
        return True
    for ingredient in prototypes()["recipes"][STARTER]["ingredients"]:
        item=ingredient["name"]
        need=ingredient["amount"]-wm.stock[item]
        if need<=0:
            continue
        for src in wm.registry.sources(wm.surface,item,wm.pos):
            need-=contents(src)[item]+contents(src,"output")[item]
            if need<=0:
                break
        if need>0:
            return False
    return True


def stocked_flight(wm,silo):
    """Reclaim a short interrupted pickup only if both cargo and rocket were seen ready."""
    from faiThink.core.registry import slot_key
    order=silo.get("packing",{})
    stamp=order.get("stamp",{})
    remaining=order.get("remaining",{})
    if (not silo.get("silo") or stamp.get("before")!=len(silo.get("departures",()))
            or set(remaining)!={FLOOR} or remaining!=stamp.get("cargo")
            or not 0<remaining[FLOOR]<=50 or dist(wm.pos,wm.local["base"])>135):
        return False
    rocket=wm.registry.owned.get(slot_key(wm.surface,silo["silo"]),{})
    reading=rocket.get("rocket_observation",{})
    if (not stamp.get("unit") or rocket.get("unit")!=stamp["unit"] or rocket.get("project")!=silo["id"]
            or reading.get("state")!="rocket_ready" or not 0<=wm.tick-reading.get("tick",-36000)<36000):
        return False
    depot=wm.registry.projects.get("bus-pickup-"+FLOOR,{})
    pos=depot.get("bins",{}).get(FLOOR,{}).get("pos")
    if (not pos or depot.get("owner")!="self" or depot.get("surface")!=wm.surface
            or depot.get("status") not in ("running","installed") or depot.get("transport")!="belt"):
        return False
    e=wm.registry.owned.get(slot_key(wm.surface,pos),{})
    return bool(e.get("project")==depot["id"] and 0<=wm.tick-e.get("last",-10800)<10800
                and contents(e)[FLOOR]+wm.stock[FLOOR]>=remaining[FLOOR])


def pickup_tick(wm,silo):
    """A verified collection can finish its trip across a shift boundary, once."""
    from faiThink.core.registry import slot_key
    ticket=wm.mem.get("orbit_pickup")
    if (not ticket or ticket["site"]!=silo["id"] or not 0<=wm.tick-ticket["at"]<3600
            or ticket["before"]!=len(silo.get("departures",())) or not silo.get("silo")
            or not ticket["cargo"] or not wm.fresh("inv")
            or not all(wm.stock[item]>=n for item,n in ticket["cargo"].items())):
        return
    site=wm.registry.owned.get(slot_key(wm.surface,silo["silo"]),{})
    project=wm.registry.projects.get(ticket["order"],{})
    order=project.get("order",{})
    if (site.get("unit")==ticket["unit"] and site.get("project")==silo["id"]
            and project.get("silo_id")==silo["id"] and project.get("hub")==ticket["hub"]
            and project.get("index")==silo.get("platform",{}).get("index")
            and order.get("before")==ticket["before"] and order.get("cargo")==ticket["cargo"]):
        return ticket["at"]


def staged_manifest(wm,silo):
    """Reconcile an interrupted order against a fresh rocket, hub and its own buffer."""
    from faiThink.core.registry import position,slot_key
    from faiThink.skills.launch import platform
    index=silo.get("platform",{}).get("index")
    if (not index or not silo.get("silo") or wm.surface!=silo.get("surface")
            or not wm.fresh("world","inv") or wm.players or wm.mem.get("shared")):
        return False
    site=wm.registry.owned.get(slot_key(wm.surface,silo["silo"]),{})
    last=site.get("rocket_observation",{})
    if (site.get("project")!=silo["id"] or site.get("name")!="rocket-silo" or not site.get("unit")
            or last.get("state")!="rocket_ready" or not 0<=wm.tick-last.get("tick",-7200)<7200):
        return False
    ship=platform(wm,silo)
    if not ship or ship.get("index")!=index or ship.get("location")!=wm.surface:
        return False
    hub=ship.get("hub") or {}
    if not hub.get("unit") or hub.get("contents_truncated"):
        return False
    available=wm.stock.copy()
    hold=wm.registry.projects.get(silo["id"]+"-cargo",{})
    if hold.get("owner")=="self" and hold.get("surface")==wm.surface:
        for r in hold.get("parts",()):
            row=wm.registry.owned.get(slot_key(wm.surface,position(r)),{})
            if (row.get("project")==hold["id"] and row.get("name")=="steel-chest"
                    and 0<=wm.tick-row["last"]<7200 and dist(row["pos"],silo["silo"])<=28):
                available.update(contents(row))
    for prefix in ("orbit-collector-","orbit-white-"):
        project=wm.registry.projects.get(prefix+str(index),{})
        order=project.get("order",{})
        cargo=order.get("cargo",{})
        if (project.get("owner")=="self" and project.get("index")==index and project.get("hub")==hub["unit"]
                and project.get("silo_id")==silo["id"] and order.get("before")==len(silo.get("departures",()))
                and cargo and all(available[item]>=n>0 for item,n in cargo.items())):
            stock=contents(hub,"contents")
            target=project.get("plan",{}).get("material",{})
            if all(target.get(item,0)-stock[item]>=n for item,n in cargo.items()):
                return True
    return False


def finish_manifest(wm,bus,silo):
    """Bound a final pickup or loaded manifest to the current departure."""
    packing=silo.get("packing",{})
    watch=bus.get("launch_window",{})
    n=len(silo.get("departures",()))
    if not n:
        return False
    if pickup_tick(wm,silo) is not None or staged_manifest(wm,silo):
        return True
    receipt=wm.mem.get("manifest_receipt",{})
    if (receipt.get("site")==silo["id"] and receipt.get("before")==n
            and 0<=wm.tick-receipt["at"]<2100 and dist(wm.pos,silo["silo"])<=34):
        from faiThink.core.registry import slot_key
        building=wm.registry.owned.get(slot_key(wm.surface,silo["silo"]),{})
        if building.get("unit")==receipt["unit"] and building.get("project")==silo["id"]:
            return True
    if watch.get("stamp")!=["orbit",n] or not 0<=wm.tick-watch["at"]<8100:
        return False
    if packing.get("stamp",{}).get("before")!=n or not packing.get("remaining"):
        # prepare_manifest clears its shopping list when the crew has
        # everything in hand, before it has reached the silo.
        index=silo.get("platform",{}).get("index")
        for name in ("orbit-collector-","orbit-white-"):
            p=wm.registry.projects.get(name+str(index),{})
            order=p.get("order",{})
            if (order.get("before")==n and order.get("cargo") and p.get("silo_id")==silo["id"]
                    and all(wm.stock[k]+wm.queued[k]>=v for k,v in order["cargo"].items())):
                return True
        return False
    job=wm.mem.get("active_job",{})
    return (job.get("name")=="launch-window" and 0<=wm.tick-job["last"]<600 or
            all(wm.stock[k]+wm.queued[k]>=v for k,v in packing["remaining"].items())
            or wm.tick-watch["at"]<5400 and stocked_flight(wm,silo))


def ready_in_orbit(wm,silo):
    """Start the remote build when the last actual delivery has arrived, even during ground cooldown."""
    from faiThink.skills.launch import platform
    ship=platform(wm,silo)
    if not ship or not (hub:=ship.get("hub")) or hub.get("contents_truncated") or not wm.fresh("world"):
        return False
    for prefix in ("orbit-collector-","orbit-white-"):
        p=wm.registry.projects.get(prefix+str(ship["index"]),{})
        if (not p.get("started") and p.get("silo_id")==silo["id"] and p.get("hub")==hub.get("unit")
                and p.get("plan",{}).get("material") and p.get("surface")==ship.get("surface")):
            stock=contents(hub,"contents")
            return bool(p.get("provisioned") or all(stock[k]>=v for k,v in p["plan"]["material"].items()))
    return False


def cargo_work(wm,silo,*,inspection=False):
    """A damaged takeoff for one part need not block a mixed launch.
    Return the next real bill only after the last receipt reached this hub.
    """
    from collections import Counter
    from faiThink.core.registry import slot_key
    from faiThink.planners.orbit import manifests
    from faiThink.skills.launch import platform
    if (not silo.get("departures") or not silo.get("silo") or wm.surface!=silo.get("surface")
            or wm.me.get("remote_view") or wm.mem.get("shared") or wm.players
            or not wm.fresh("world","inv") or not (index:=silo.get("platform",{}).get("index"))):
        return
    row=wm.registry.owned.get(slot_key(wm.surface,silo["silo"]),{})
    reading=row.get("rocket_observation",{})
    if (row.get("project")!=silo["id"] or row.get("name")!="rocket-silo" or not row.get("unit")
            or not isinstance(reading.get("tick"),int) or reading["tick"]>wm.tick):
        return
    if inspection:
        if (wm.tick-reading["tick"]<18000 or wm.visible(silo["silo"]) or not wm.complete
                or not wm.fresh("self","view") or opened(wm)):
            return
    elif wm.tick-reading["tick"]>=18000 or reading.get("parts",0)<25:
        return
    ship=platform(wm,silo)
    if (not ship or ship.get("index")!=index or ship.get("location")!=wm.surface
            or not (hub:=ship.get("hub")) or not hub.get("unit") or hub.get("contents_truncated")):
        return
    stock=contents(hub,"contents")
    trips=len(silo["departures"])
    for prefix in ("orbit-collector-","orbit-white-"):
        p=wm.registry.projects.get(prefix+str(index),{})
        if (p.get("owner")!="self" or p.get("silo_id")!=silo["id"] or p.get("index")!=index
                or p.get("started") or p.get("pasted") or p.get("hub")!=hub["unit"]
                or not p.get("plan",{}).get("material")):
            continue
        need=Counter(p["plan"]["material"])-stock
        order=p.get("order",{})
        if not need:
            return
        if order and order.get("before")!=trips:
            if (order.get("before")!=trips-1 or not order.get("cargo")
                    or any(stock[i]<n+order["stock"].get(i,0) for i,n in order["cargo"].items())):
                return
            order={}
        cargo=order.get("cargo") or manifests(need)[0]
        if any(qty>need[item] for item,qty in cargo.items()):
            return
        if cargo.get(FLOOR,0)>20:
            return
        # It is safe to shop and queue a small residual hand craft even
        # without the original outlet. The launch skill still inspects the bay.
        return cargo


def paid_handover(wm):
    """Leave the first external sortie pending while a funded launch is being collected."""
    silo=silo_order(wm)
    if not silo or not silo.get("installed"):
        return False
    if silo.get("departures"):
        return finish_manifest(wm,wm.mem["factory_bus"],silo) or ready_in_orbit(wm,silo)
    if wm.stock[STARTER] or wm.queued[STARTER] or silo.get("staged_starter"):
        return True
    bus=wm.mem["factory_bus"]
    if FLOOR not in bus.get("stages",{}):
        return False
    watch=bus.get("launch_window",{})
    # Even an unreachable pickup should eventually yield to the other teams.
    if watch.get("stamp")==["first",0] and 5400<=wm.tick-watch["at"]<9000:
        return False
    return starter_stock(wm)


def first(wm,silo):
    """Shop once for the kit, then let launch() reconcile any unfinished departure."""
    from faiThink.skills.launch import launch
    if (not silo.get("platform",{}).get("index") and not wm.stock[STARTER]
            and not silo.get("departures") and not silo.get("staged_starter")):
        if not starter_stock(wm):
            wm.mem["waiting"]="等候启动包所需的地基、处理器和钢材"
            return
        return supply(wm,{STARTER:1},silo["id"])[1]
    return launch(wm)


def reconnect_pickup(wm,pickup):
    """The inserter can be supplied by an isolated pole belonging to the robot workshop."""
    from faiThink.core.registry import position,slot_key
    from faiThink.skills.wiring import repair
    power=wm.mem.get("power",{})
    cold={n["id"] for n in power.get("networks",()) if n.get("generation_kw")==0}
    if not cold or pickup.get("owner")!="self" or pickup.get("surface")!=wm.surface:
        return
    for r in pickup.get("parts",()):
        if not r["item"].endswith("inserter"):
            continue
        e=wm.registry.owned.get(slot_key(wm.surface,position(r)),{})
        if e.get("project")!=pickup["id"] or e.get("electric_net") not in cold:
            continue
        if action:=repair(wm,{e["electric_net"]}):
            return action


async def dispatch(wm):
    from faiThink.plan.space_program import materials
    from faiThink.skills.orbit import orbital
    from faiThink.skills.landing import science_platform
    bus=wm.mem.get("factory_bus",{})
    if (FLOOR not in bus.get("stages",{}) or not (silo:=silo_order(wm)) or not silo.get("installed")
            or wm.me.get("cursor") or wm.me.get("health",0)<200 or survey_in_progress(bus)
            or not safe_shift(wm,bus,transit=True,workshop=True,finishing=bool(
                opened(wm).get("silo") or finish_manifest(wm,bus,silo))) or not wm.fresh("self")
            or science_platform(wm)):
        return
    if dist(wm.pos,wm.local["base"])>155:
        from faiThink.plan.director import packing
        if ("launch" in getattr(wm,"commanded",()) and not wm.mem.get("decision_stop")
                and not opened(wm) and packing(wm)):
            from faiThink.skills.base import walk
            return walk(wm,wm.local["base"],"返回基地完成在途发射备货",tol=20,project=silo["id"])
        return
    pickup=wm.registry.projects.get("bus-pickup-"+FLOOR,{})
    site=wm.registry.projects.get("bus-"+FLOOR,{})
    finished=silo.get("platform",{}).get("hub") and any(d.get("first") for d in silo.get("departures",()))
    # An unfinished GUI handover or paid starter can use the full shift.
    continuing=opened(wm).get("silo") or (finished and (
        finish_manifest(wm,bus,silo) or ready_in_orbit(wm,silo))) or (not finished and
               (wm.stock[STARTER] or wm.queued[STARTER] or silo.get("staged_starter")))
    if (not continuing and finished and "launch" in getattr(wm,"commanded",())
            and not wm.mem.get("decision_stop") and cargo_work(wm,silo,inspection=True)):
        from faiThink.skills.base import walk
        return walk(wm,silo["silo"],"上次读数过期，复核下一批轨道物资的发射井",tol=7,project=silo["id"])
    if not continuing and finished and (cargo:=cargo_work(wm,silo)):
        if "launch" in getattr(wm,"commanded",()) and not wm.mem.get("decision_stop") and not opened(wm):
            from faiThink.plan.flight_supply import for_manifest,restore
            if needed:=for_manifest(wm,cargo):
                return restore(wm,needed[0][1])
        return await orbital(wm)
    if not continuing:
        if pickup.get("installed") and not opened(wm).get("silo"):
            if step:=reconnect_pickup(wm,pickup):
                return step
        if not site.get("installed") or wm.queued:
            return
        if pickup.get("status") not in ("installed","running"):
            if site.get("status") not in ("installed","running") or not site.get("confirmed"):
                return
            phase="pickup"
        elif not finished:
            if not silo.get("platform",{}).get("index") and not starter_stock(wm):
                # A remote bin is a snapshot. Revisit a productive line after it
                # has had time to fill, without repeatedly commuting to an empty belt.
                slot=pickup.get("bins",{}).get(FLOOR,{}).get("pos")
                if (not slot or not site.get("produced_tick") or wm.visible(slot)
                        or 1500<=wm.tick-pickup.get("stock_check",-7200)<7200):
                    return
                from faiThink.skills.base import walk
                if wm.tick-pickup.get("stock_check",-7200)>=7200:
                    pickup["stock_check"]=wm.tick
                return walk(wm,slot,"复核平台地基库存",project=pickup["id"])
            phase="first"
        else:
            phase="orbit"
        # Preserve room for regular steel, power and circuit work when
        # packing cannot progress, e.g. a rocket is still being assembled.
        watch=bus.setdefault("launch_window",{})
        stamp=[phase,len(silo.get("departures",()))]
        if watch.get("stamp")!=stamp or wm.tick-watch["at"]>=9000:
            watch.update(stamp=stamp,at=wm.tick)
        if not 0<=wm.tick-watch["at"]<5400:
            return
        if phase=="pickup":
            return materials(wm,FLOOR)[1]
    if not finished:
        return first(wm,silo)
    return await orbital(wm)
