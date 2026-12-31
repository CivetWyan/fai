"""Expand mining and research production. Run periodic jobs between atomic actions."""
import math
from collections import Counter

from faiThink.config import prototypes
from faiThink.core.registry import contents, slot_key
from faiThink.plan.economy import demand
from faiThink.plan.milestones import record
from faiThink.plan.scheduler import Job
from faiThink.planners.defense import watch
from faiThink.skills.base import walk
from faiThink.skills.electric import electric_mine
from faiThink.skills.mall import operate as operate_mall, check_output, limit_outputs, refill, supply_science, urgent_gears
from faiThink.skills.mall import reserve_inserters
from faiThink.skills.science import GREEN, RED, buffer_green, production_needed, refill as feed_line


def expansion(wm):
    cfg = wm.cfg["factory"]
    desired = {"iron-ore": cfg["electric_iron"], "copper-ore": cfg["electric_copper"],
               "coal": cfg["electric_coal"]}
    order = [("coal", 1), ("iron-ore", 2), ("iron-ore", 3), ("copper-ore", 2),
             ("iron-ore", 4), ("coal", 2)]
    order.extend((ore, n) for n in range(1, max(desired.values())+1) for ore in desired)
    for ore, n in order:
        if n > desired[ore]:
            continue
        if wm.registry.projects.get(f"electric-{ore}-{n}", {}).get("status") != "running":
            return n, ore


def smelting_gap(wm):
    """Expand direct-to-furnace mining as research lines start consuming plates."""
    projects = wm.registry.projects
    targets = Counter()
    for p in projects.values():
        if (p["surface"] == wm.surface and p.get("started") and p.get("target")
                and p.get("product", "").endswith("science-pack") and p["kind"] != "landing"):
            targets[p["product"]] += p["target"]
    if not targets[GREEN] or not projects.get("red-main", {}).get("started"):
        return
    required = demand(targets, wm.done)
    data = prototypes()
    speed = data["entities"]["electric-mining-drill"]["mining_speed"] * 60
    options = []
    for metal in ("iron", "copper"):
        ore, plate = metal+"-ore", metal+"-plate"
        cap = wm.cfg["factory"]["max_"+metal+"_smelters"]
        if not required[plate]:
            continue
        supplied = 0
        slot = None
        for i in range(1,cap+1):
            p = projects.get(f"electric-{ore}-{i}")
            if not p:
                slot = slot or i
            elif p["status"] != "running":
                # Resume partial installations even if the other metal runs short.
                return i, ore
            elif p["surface"] == wm.surface and p["product"] == plate:
                for d in p["parts"]:
                    if d["item"] in ("stone-furnace","steel-furnace"):
                        smelt = data["entities"][d["item"]]["crafting_speed"] * 60
                        supplied += min(speed,smelt/data["recipes"][plate]["energy"])
        if slot and supplied < required[plate]:
            # A full copper chest can cover a shortfall for several minutes.
            # Include one planning interval of observed stock when ranking sites.
            stock = sum(contents(e)[plate]+contents(e,"output")[plate]
                        for e in wm.registry.sources(wm.surface,plate,wm.pos))
            options.append(((supplied+stock/10)/required[plate], slot, ore))
    if options:
        _, slot, ore = min(options)
        return slot, ore


def visit(wm, p):
    if not wm.visible(p["anchor"]):
        return walk(wm, p["anchor"], "巡检建材区", project=p["id"])
    check_output(wm, p)
    return limit_outputs(wm, p) or refill(wm, p)


def needs_mall(wm, p):
    for item in ("transport-belt", "inserter"):
        entry = p["bins"][item]
        stock = wm.registry.owned.get(slot_key(wm.surface, entry["pos"]), {})
        if contents(stock)[item] < 75 or wm.tick-stock.get("last", 0) > 60*240:
            return True
    return False


async def science_line(wm, tactics, pid):
    lab = wm.registry.projects["lab-1"]
    pole = lab["pole"]
    if pid not in wm.registry.projects:
        if not wm.visible(pole) or math.dist(pole, wm.pos) > 37:
            return walk(wm, pole, "勘察科研扩建工地", project=pid)
    if pid == "green":
        return await tactics.line(pid, GREEN, 32, "transport-belt,inserter", pole,
                                  anchor=[pole[0]-42, pole[1]+25], size=(30, 13))
    # At exactly 30/min the loss of one craft at either window boundary
    # would require the small starter line to run concurrently.
    return await tactics.line(pid, RED, 32, "iron-plate,copper-plate", pole,
                              anchor=[pole[0]-28, pole[1]+6], size=(23, 18))


def jobs(wm, store, tactics):
    projects = wm.registry.projects
    for pid,p in projects.items():
        if (p["kind"]!="electric" or p["surface"]!=wm.surface or p["status"] not in ("degraded","installed")
                or not p.get("started")):
            continue
        ore = p["resource"]
        remaining = sum(q["kind"]=="electric" and q["surface"]==wm.surface and
                        q.get("resource")==ore and q["status"]=="running" for q in projects.values())
        # Reserve output trapped in a damaged smelter for rebuilding its own grid.
        # Keep a second damaged site from displacing a nearly completed first one.
        # Restore the supply needed for repairs before repeatedly hand-mining
        # fuel for an entire factory. A lone electric coal drill cannot feed it.
        minimum = 2 if ore in ("coal","copper-ore") and projects.get("green") else 1
        priority = 683 if not remaining else 681 if remaining<minimum else 667 if ore=="coal" else 645
        yield Job("rebuild-"+pid,priority,
                  lambda p=p: electric_mine(wm,p["resource"],pid=p["id"]))
    for pid in ("green","red-main","red"):
        line = projects.get(pid)
        if line and line["status"]=="degraded" and line["surface"]==wm.surface:
            yield Job("restore-"+pid,678,lambda line=line: restore(wm,line))
    for name in ("M2.1", "M2.2", "M2.3", "M2.4", "M2.5"):
        if name not in wm.mem["finished"] and not record(wm, store, name):
            wm.mem["milestone"] = name
            break
    p = projects.get("mall-1")
    if (pending := expansion(wm)):
        i, ore = pending
        # Existing lines can keep working from reserves while a mine is
        # under repair. Do not hide their supply jobs behind the expansion.
        initial = not p or p["status"]!="running"
        yield Job("grow-mines", 500, lambda i=i,ore=ore: electric_mine(wm,ore,i), exclusive=initial)
        if initial:
            return
    if p and p.get("replacing"):
        from faiThink.skills.automation import connect_mall
        yield Job("provider-upgrade", 515, lambda: connect_mall(wm))
        return
    if not p or p["status"] != "running":
        if "fast-inserter" in wm.done:
            yield Job("mall", 495, lambda: operate_mall(wm), exclusive=True)
        return
    check_output(wm, p)
    yield Job("stock-control", 673, lambda: limit_outputs(wm,p), ready=wm.visible(p["anchor"]))
    if projects.get("green"):
        green = projects["green"]
        need_green = production_needed(wm,green)
        if need_green and green.get("started") and green["status"] in ("commissioning","running"):
            yield Job("group-deliveries",664,lambda: buffer_green(wm,green,p))
            yield Job("spare-inserters",661,lambda: reserve_inserters(wm,p,green))
            yield Job("green-inputs", 660, lambda: feed_line(wm,green))
        red = projects.get("red-main")
        if red and red.get("started") and red["status"] in ("commissioning","running"):
            yield Job("red-inputs", 658, lambda: feed_line(wm,red))
            if (red.get("target",30)<=30 and (starter:=projects.get("red"))
                    and starter.get("started") and starter["status"]!="degraded"):
                # Five assemblers have no slack for the sampling boundary.
                # Give the small line one delivery before another expansion.
                priority = 663 if red.get("rates",{}).get("measured",0)>=25 else 653
                yield Job("extra-red",priority,lambda: feed_line(wm,starter))
        yield Job("inserter-feed", 659, lambda: supply_science(wm,p,circuits=True), ready=need_green)
        yield Job("gear-feed", 657, lambda: supply_science(wm,p,gears=True), ready=need_green and urgent_gears(wm,p))
        yield Job("circuit-plates", 654, lambda: supply_science(wm,p,plates=True), ready=need_green)
        # If the finished goods already exist, let the new line collect them before
        # starting another round trip for more plate. Once started, refill() takes over.
        yield Job("prepare-green", 465, lambda: supply_science(wm, p), ready=need_green)
    for pid, product in [("green", GREEN), ("red-main", RED)]:
        line = projects.get(pid)
        if product not in wm.done:
            continue
        if not line or not line.get("started") or line["status"] == "degraded":
            yield Job(pid, 490, lambda pid=pid: science_line(wm, tactics, pid))
            break
    yield Job("mall-refill", 460 if needs_mall(wm, p) else 180, lambda: visit(wm, p), p["anchor"])
    yield Job("protect", 450, lambda: watch(wm, expand=True))
    if all(projects.get(k, {}).get("started") for k in ("green", "red-main")):
        from faiThink.plan.chemical_phase import jobs as chemical_jobs
        from faiThink.skills.power import research_center
        if gap := smelting_gap(wm):
            index, material = gap
            plate = material.replace("-ore", "-plate")
            available = sum(contents(row)[plate] + contents(row,"output")[plate]
                            for row in wm.registry.sources(wm.surface,plate,wm.pos))
            # Frequent small withdrawals otherwise starve the task that would
            # resolve the shortfall. Emergencies and boiler fuel still go first.
            # Picking up materials can change the reserve tier halfway through
            # construction. Keep the priority until this particular site is live.
            pending = projects.get(f"electric-{material}-{index}")
            priority = 655 if pending or available < 900 else 548 if available < 1500 else 470
            yield Job("sustain-plates", priority, lambda: electric_mine(wm, material, index))
        if projects.get("electric-iron-ore-7",{}).get("status")=="running":
            for i in range(3, min(5,len([q for q in projects.values() if q["kind"]=="steam"]))+1):
                if projects.get(f"electric-coal-{i}",{}).get("status")!="running":
                    yield Job("sustain-coal",656,lambda i=i: electric_mine(wm,"coal",i))
                    break
        if projects.get("lab-center", {}).get("status") != "running":
            yield Job("more-labs", 640, lambda: research_center(wm))
        yield from chemical_jobs(wm, store, tactics)


def restore(wm,p):
    """Rebuild an existing owned line from its frozen plan before refilling it."""
    from faiThink.skills.build import build_list
    ready,step = build_list(wm,p)
    if not ready:
        return step
    p.update(status="commissioning",repaired=wm.tick)
