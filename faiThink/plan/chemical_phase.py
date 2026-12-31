"""From steel and oil to measured blue science. No knowledge of a map seed."""
from dataclasses import dataclass

from faiThink.core.registry import contents, slot_key
from faiThink.plan.milestones import record
from faiThink.plan.scheduler import Job
from faiThink.skills.base import walk
from faiThink.skills.batch import available, cell
from faiThink.skills.electric import nearest_pole
from faiThink.skills.oil import oil
from faiThink.skills.science import refill


@dataclass(frozen=True)
class Line:
    item: str
    rate: int
    base: str
    offset: tuple
    size: tuple


LINES = {
    "circuits": Line("advanced-circuit", 24, "copper-plate,electronic-circuit,plastic-bar", (-25,-51), (14,39)),
    "engines": Line("engine-unit", 16, "steel-plate,iron-gear-wheel,pipe", (6,-54), (14,23)),
    "blue": Line("chemical-science-pack", 16, "advanced-circuit,engine-unit,sulfur", (-40,-50), (14,38)),
}


async def produce(wm, tactics, pid, spec, source, robot_port=None):
    p = wm.registry.projects.get(pid)
    if not p:
        if not available(wm, spec.item):
            return None
        if not wm.visible(source):
            return walk(wm, source, "勘察 " + spec.item + " 工地", project=pid)
    if not p or not p.get("started") or p["status"] == "degraded":
        anchor = [x+d for x, d in zip(source, spec.offset)]
        return await tactics.line(pid, spec.item, spec.rate, spec.base, source,
                                  anchor=anchor, size=spec.size, robot_port=robot_port)
    wm.registry.measure(wm, p, wm.cfg["factory"])
    if not wm.visible(p["outlet"]) and p["status"] == "commissioning":
        return walk(wm, p["outlet"], "核对 " + spec.item + " 产出", project=pid)
    return refill(wm, p)


async def trial_line(wm, tactics, pid, source):
    p = wm.registry.projects.get(pid)
    if p and p.get("started"):
        row = wm.at(p["outlet"])
        if wm.registry.owns(wm.surface, row) and contents(row)[p["product"]] > 0:
            p.setdefault("produced_tick", wm.tick)
            if pid == "circuits" or (p["status"] == "running" and p["rates"]["measured"] >= 15):
                wm.mem["goal_complete"] = True
                return None
    port = wm.registry.projects.get("robot-port-1")
    return await produce(wm, tactics, pid, LINES[pid], source, port["id"] if port else None)


def reserve(wm, p):
    old = wm.registry.owned.get(slot_key(p["surface"], p["outlet"]), {})
    return contents(old)[p["product"]]


def feed_cell(wm, pid, item, count, cap):
    p = wm.registry.projects.get(pid)
    if p and p["status"] == "running" and reserve(wm, p) >= cap:
        return None
    return cell(wm, item, count, pid=pid, target=cap)


def jobs(wm, store, tactics):
    projects = wm.registry.projects
    finished = wm.mem["finished"]
    for n in ("M3.1", "M3.2", "M3.3", "M3.4", "M3.5"):
        if n not in finished and not record(wm, store, n):
            if {"M2.3", "M2.4"} <= set(finished):
                wm.mem["milestone"] = n
            break
    source = projects["lab-1"]["pole"]
    for item, n, cap in (("steel-plate", 40, 120), ("stone-brick", 30, 100)):
        pid = "cell-" + item
        if available(wm, item):
            p = projects.get(pid, {})
            # A first batch can smelt while the character scouts for oil.
            # Do not let repeated scouting trips preempt building the furnaces.
            priority = 530 if p.get("status") != "running" else (475 if reserve(wm,p)<n else 355)
            yield Job(pid, priority,
                      lambda i=item, pid=pid, n=n, cap=cap: feed_cell(wm, pid, i, n, cap))
    if not {"M2.3", "M2.4"} <= set(finished):
        return
    foundry=projects.get("cell-steel-plate",{})
    if "oil-gathering" in wm.done and (foundry.get("started") or "well-1" in projects):
        plant = projects.get("refinery-1")
        if not plant or plant["status"] != "running":
            yield Job("refining", 470, lambda: oil(wm))
        else:
            row = wm.registry.owned.get(slot_key(wm.surface, plant["bins"]["plastic-bar"]["pos"]), {})
            sulfur = wm.registry.owned.get(slot_key(wm.surface, plant["bins"]["sulfur"]["pos"]), {})
            if contents(row)["plastic-bar"] < 250 or contents(sulfur)["sulfur"] < 180:
                yield Job("refining", 395, lambda: oil(wm))
    if "engine" in wm.done:
        for i in range(2, 6):
            pid = f"steel-{i}"
            if projects.get(pid, {}).get("status") != "running":
                yield Job("steel-capacity", 420, lambda pid=pid: feed_cell(wm, pid, "steel-plate", 40, 80))
                break
            yield Job(pid, 350, lambda pid=pid: feed_cell(wm, pid, "steel-plate", 40, 80))
    for pid in ("engines", "circuits", "blue"):
        spec = LINES[pid]
        if not available(wm, spec.item):
            continue
        if pid == "circuits" and projects.get("refinery-1", {}).get("status") != "running":
            continue
        if pid == "blue" and not all(projects.get(k, {}).get("started") for k in ("engines", "circuits")):
            continue
        p = projects.get(pid)
        if not p or not p.get("started") or p["status"] == "degraded":
            yield Job(pid, 430, lambda pid=pid, spec=spec: produce(wm, tactics, pid, spec, source))
            break
        if pid != "blue" and reserve(wm, p) < spec.rate*18:
            yield Job("feed-" + pid, 405, lambda pid=pid, spec=spec: produce(wm, tactics, pid, spec, source))
    if projects.get("blue", {}).get("started"):
        from faiThink.plan.automation_phase import jobs as automation_jobs
        yield from automation_jobs(wm, store, tactics)
