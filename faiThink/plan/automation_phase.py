"""Develop the robot network, higher-tier science packs and feeds for the first launch."""
from faiThink.core.registry import contents, slot_key
from faiThink.plan.chemical_phase import Line, feed_cell, produce, reserve
from faiThink.plan.milestones import record
from faiThink.plan.scheduler import Job
from faiThink.skills.automation import outfit, connect_mall, solar
from faiThink.skills.base import walk
from faiThink.skills.batch import available
from faiThink.skills.chemistry import production
from faiThink.skills.electric import electric_mine, nearest_pole
from faiThink.skills.launch import launch
from faiThink.skills.robots import network

LINES = {
    "robot-circuits": Line("electronic-circuit", 90, "iron-plate,copper-plate", (-22,-27), (16,19)),
    "frames": Line("flying-robot-frame", 8, "electric-engine-unit,battery,steel-plate,electronic-circuit",
                   (6,8), (24,15)),
    "lightweight": Line("low-density-structure", 16, "steel-plate,copper-plate,plastic-bar",
                        (-32,13), (30,14)),
    "purple": Line("production-science-pack", 16, "electric-furnace,productivity-module,rail",
                   (7,-29), (11,17)),
    "yellow": Line("utility-science-pack", 16, "low-density-structure,processing-unit,flying-robot-frame",
                   (-34,-35), (17,11)),
}
SUPPORT = (
    ("iron-stick", 80, 300), ("rail", 200, 1200), ("productivity-module", 36, 120),
    ("electric-furnace", 20, 70), ("solar-panel", 10, 60), ("accumulator", 16, 50),
    ("space-platform-foundation", 30, 350),
)


def underserved(wm, p, stock):
    for item, n in stock.items():
        spec = p.get("bins", {}).get(item)
        if not spec:
            continue
        row = wm.registry.owned.get(slot_key(p["surface"], spec["pos"]), {})
        if contents(row)[item] < n:
            return True
    return False


def hub_ready(wm, source):
    mall = wm.registry.projects.get("mall-1")
    near = [sum(c)/2 for c in zip(*mall["bbox"])] if mall else source
    if not wm.visible(near):
        return walk(wm, near, "确定机器人基地位置", project="robot-port-1")
    return network(wm, source, near=near)[1]


async def factory(wm, tactics, pid, fallback):
    spec = LINES[pid]
    ports = [q for q in wm.registry.projects.values() if q["kind"] == "logistics"
             and q["surface"] == wm.surface and q.get("network") and q.get("status") == "running"]
    old = wm.registry.projects.get(pid, {})
    if old.get("use_robots"):
        ports = [wm.registry.projects[old["use_robots"]]]
    if not ports:
        return None
    # A connected line keeps its original assignment, including while the AI is delivering elsewhere.
    for q in ports:
        if not old and not wm.visible(q["hub"]):
            return walk(wm, q["hub"], "确认蓝图施工中心", project=pid)
        source = nearest_pole(wm, q["hub"], wm.mem.get("power",{}).get("network")) or fallback
        try:
            return await produce(wm, tactics, pid, spec, source, q["id"])
        except ValueError:
            if pid in wm.registry.projects or q is ports[-1]:
                raise
    return None


async def trial(wm, tactics, source):
    for pid in ("purple", "yellow"):
        p = wm.registry.projects.get(pid)
        if not p or not p.get("started") or p.get("status") == "degraded":
            return await factory(wm, tactics, pid, source)
        wm.registry.measure(wm, p, wm.cfg["factory"])
        if action := await factory(wm, tactics, pid, source):
            return action
    if all(wm.registry.projects[pid].get("rates", {}).get("measured", 0) >= 15 and
           wm.registry.projects[pid]["status"] == "running" for pid in ("purple", "yellow")):
        wm.mem["goal_complete"] = True


def jobs(wm, store, tactics):
    projects, finished = wm.registry.projects, wm.mem["finished"]
    if wm.surface != "nauvis":
        return
    source = projects["lab-1"]["pole"]
    if "M3.5" in finished:
        for key in ("M4.1","M4.2","M4.3","M4.4","M4.5","M4.6","M4.7"):
            record(wm, store, key)
        wm.mem["milestone"] = next((key for key in ("M4.1","M4.2","M4.3","M4.4","M4.5","M4.6","M4.7")
                                     if key not in finished), "M5.1")

    for kind, require, stock in (
            ("acid", "processing-unit", {"battery": 300, "processing-unit": 320}),
            ("advanced", "electric-engine", {"electric-engine-unit": 240, "rocket-fuel": 350}),
            ("concrete", "concrete", {"concrete": 1100})):
        if require not in wm.done:
            continue
        pid = "chemical-"+kind
        plant = projects.get(pid)
        if kind == "concrete" and projects.get("electric-iron-ore-1-raw", {}).get("status") != "running":
            yield Job("ore-for-concrete", 375, lambda: electric_mine(wm, "iron-ore", smelt=False))
        if not plant or plant["status"] != "running" or underserved(wm, plant, stock):
            yield Job(pid, 410 if not plant or not plant.get("started") else 347,
                      lambda k=kind: production(wm, k))
    if "construction-robotics" not in wm.done:
        return
    hub = projects.get("robot-port-1")
    if not hub or hub["status"] != "running":
        yield Job("robot-network", 400, lambda: hub_ready(wm, source))
    elif "logistic-robotics" in wm.done and not hub.get("connected_mall"):
        yield Job("provider-upgrade", 387, lambda: connect_mall(wm))
    if not wm.mem.get("personal_ready"):
        yield Job("personal", 392, lambda: outfit(wm))
    if projects.get("solar-1", {}).get("status") != "running":
        yield Job("solar", 373, lambda: solar(wm))
    if (projects.get("rail-1",{}).get("kind")=="rail-network"
            and projects["rail-1"].get("status")!="running"):
        from faiThink.skills.railway import railway
        yield Job("rail", 371, lambda: railway(wm))
    if hub and hub["status"] == "running":
        for pid, spec in LINES.items():
            if not available(wm, spec.item):
                continue
            p = projects.get(pid)
            if not p or not p.get("started") or p["status"] == "degraded":
                yield Job(pid, 390 if pid == "robot-circuits" else 376,
                          lambda pid=pid: factory(wm, tactics, pid, source))
                break
            if not spec.item.endswith("science-pack") and reserve(wm, p) < spec.rate*15:
                yield Job("feed-"+pid, 340, lambda pid=pid: factory(wm, tactics, pid, source))
    for item, n, cap in SUPPORT:
        if not available(wm, item):
            continue
        pid = "cell-"+item
        p = projects.get(pid)
        if not p or p["status"] != "running" or reserve(wm, p) < cap:
            yield Job(pid, 365 if not p or not p.get("started") else 333,
                      lambda pid=pid, item=item, n=n, cap=cap: feed_cell(wm, pid, item, n, cap))
    if {"M4.1", "M4.2", "M4.5"} <= set(finished):
        for key in ("M5.1","M5.2","M5.3","M5.4","M5.5","M5.6"):
            if not record(wm, store, key):
                wm.mem["milestone"] = key
                break
        if "M5.1" in finished and "M5.3" not in finished:
            yield Job("launch", 410, lambda: launch(wm))
        if "M5.3" in finished and "M5.4" not in finished:
            from faiThink.skills.orbit import orbital
            yield Job("orbit", 415, lambda: orbital(wm))
        if "M5.4" in finished and "M5.5" not in finished:
            from faiThink.skills.landing import landing
            yield Job("landing", 415, lambda: landing(wm))
        if "M5.5" in finished and "M5.6" not in finished:
            from faiThink.planners.expedition import cleared
            from faiThink.skills.flight import flight
            if cleared(wm.done):
                yield Job("flight", 415, lambda: flight(wm))
