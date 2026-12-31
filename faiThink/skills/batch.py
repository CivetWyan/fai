"""Small, buffered production cells for recipes that must run in a machine."""
from faiThink.config import prototypes
from faiThink.core.registry import contents, position, slot_key
from faiThink.plan.economy import unlocks, yield_per
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import part, transfer, walk
from faiThink.skills.build import build_list, fuel_all
from faiThink.skills.electric import nearest_pole
from faiThink.skills.logistics_self import collect, supply


def available(wm, recipe):
    row = prototypes()["recipes"].get(recipe)
    return bool(row and (row["enabled"] or recipe in unlocks(wm.done)))


def cell_parts(recipe, machine, n):
    book = prototypes()["recipes"]
    r = book[recipe]
    if any(i["type"] != "item" for i in r["ingredients"]+r["results"]):
        raise ValueError(f"{recipe} 需要流体接口")
    smelt = r["category"] == "smelting"
    if smelt:
        parts = [part(machine, 0, 0)]
        powered = []
        height = 1
    else:
        parts = [part(machine, 0.5, 0.5, recipe=recipe)]
        powered = parts[:]
        height = 2
    feeds = []
    if len(r["ingredients"]) > (2 if smelt else 5):
        raise ValueError(f"{recipe} 需要更多输入接口")
    for k, ingredient in enumerate(r["ingredients"]):
        x, y, dx, dy, face = [(0.5, -1.5, 0, -1, "north"), (-0.5, -1.5, 0, -1, "north"),
                              (1.5, -1.5, 0, -1, "north"), (-1.5, 0.5, -1, 0, "west"),
                              (2.5, 0.5, 1, 0, "east")][k]
        arm = part("inserter", x, y, face)
        parts.extend([arm, part("wooden-chest", x+dx, y+dy)])
        powered.append(arm)
        feeds.append(dict(index=len(parts)-1, item=ingredient["name"], batch=n*ingredient["amount"],
                          low=ingredient["amount"]))
    arm = part("inserter", 0.5, height+0.5, "north")
    powered.append(arm)
    parts.extend([arm, part("wooden-chest", 0.5, height+1.5)])
    return parts, [parts.index(e) for e in powered], feeds


def design(wm, pid, recipe, count, near, source, machine=None, product=None):
    r = prototypes()["recipes"][recipe]
    smelt = r["category"] == "smelting"
    product = product or recipe
    if not yield_per(r, product):
        raise ValueError(f"{recipe} 没有指定产品 {product}")
    if not machine:
        if smelt:
            machine = "steel-furnace" if wm.stock["steel-furnace"] else "stone-furnace"
        else:
            machine = "assembling-machine-2" if "automation-2" in wm.done else "assembling-machine-1"
    template, power, feeds = cell_parts(recipe, machine, count)
    rows = Site(wm).locate(template, near, margin=1)
    if not rows:
        raise ValueError(f"没有容纳 {recipe} 单元的空地")
    outlet = position(rows[-1])
    inputs = [dict(f, pos=position(rows[f["index"]])) for f in feeds]
    source = source or nearest_pole(wm, position(rows[0]))
    if not source:
        raise ValueError(f"{recipe} 缺少电源")
    electrify(wm, rows, [rows[i] for i in power], source)
    return wm.registry.register(pid, wm.surface, wm.tick, "smelt" if smelt else "batch", rows,
                                product=product, recipe=recipe, outlet=outlet, inputs=inputs,
                                burners=[position(rows[0])] if smelt else [], machine=position(rows[0]))


def observe(wm, p):
    if p["surface"] != wm.surface or p["status"] in ("degraded", "building", "abandoned"):
        return False
    row = wm.at(p["outlet"])
    machine = wm.at(p["machine"])
    if wm.registry.owns(wm.surface, machine) and machine.get("status") == "working":
        p["working_tick"] = wm.view["t"]
    if wm.registry.owns(wm.surface, row) and contents(row)[p["product"]] > 0:
        p.setdefault("produced_tick", wm.view["t"])
        p["status"] = "running"
    return bool(p.get("produced_tick") and p["status"] == "running")


def refill(wm, p, manufacture=True):
    pid = p["id"]
    for feed in p["inputs"]:
        pos, item, n = feed["pos"], feed["item"], feed["batch"]
        row = wm.at(pos)
        prev = row or wm.registry.owned.get(slot_key(wm.surface, pos), {})
        if contents(prev)[item] >= feed["low"]:
            continue
        if not wm.stock[item]:
            if manufacture and prototypes()["recipes"].get(item, {}).get("hand"):
                _, action = supply(wm, {item: n}, pid)
            else:
                action = collect(wm, item, pid, n, min(feed["low"]*2, n))
            if action:
                return action
            continue
        if not row:
            return walk(wm, pos, "补给 " + p["product"], project=pid)
        if wm.registry.owns(wm.surface, row):
            return transfer(wm, "insert", row, item, min(n, wm.stock[item]), pid, "补充 " + p["product"] + " 原料")


def cell(wm, recipe, count, pid=None, near=None, source=None, target=None, machine=None, product=None):
    """Count is the number of crafts per delivery. Target caps the stock awaiting pickup."""
    pid = pid or "cell-" + recipe
    if not available(wm, recipe):
        return None
    near = near or wm.local["base"]
    p = wm.registry.projects.get(pid)
    if not p:
        if not wm.visible(near):
            return walk(wm, near, "勘察 " + recipe + " 工地", project=pid)
        p = design(wm, pid, recipe, count, near, source, machine, product)
    if p["surface"] != wm.surface:
        return None
    if p["status"] in ("building", "degraded", "installed"):
        ready, action = build_list(wm, p)
        if not ready:
            return action
        if p["burners"]:
            ready, action = fuel_all(wm, p, wm.cfg["factory"]["fuel_fill"], 1)
            if not ready:
                return action
        p.update(status="commissioning", started=wm.tick)
    observe(wm, p)
    last = wm.registry.owned.get(slot_key(wm.surface, p["outlet"]), {})
    if target and contents(last)[p["product"]] >= target:
        return None
    return refill(wm, p)


def building_materials(wm, source=None, trial=False):
    """Commission steel and bricks first. Engines consume the buffered steel."""
    near = list(source or wm.local["base"])
    near[1] -= 12
    for item, n, limit in (("steel-plate", 36, 80), ("stone-brick", 30, 100), ("engine-unit", 10, 60)):
        if not available(wm, item):
            if trial:
                wm.mem["blocker"] = "等待解锁 " + item
            return None
        p = wm.registry.projects.get("cell-" + item)
        if not p or p["status"] != "running":
            if step := cell(wm, item, n, near=near, source=source, target=limit):
                return step
            if not p or not observe(wm, p):
                if p and not wm.visible(p["outlet"]):
                    return walk(wm, p["outlet"], "确认 " + item + " 出货", project=p["id"])
                return None
    if trial:
        wm.mem["goal_complete"] = True
