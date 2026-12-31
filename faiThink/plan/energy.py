"""Account for connected electric machines using faiBuild's exported active power."""
import json
from collections import Counter
from functools import cache

from faiThink.config import BUILD
from faiThink.core.registry import position, slot_key
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import part, walk
from faiThink.skills.build import build_list
from faiThink.skills.electric import nearest_pole
from faiThink.skills.power import extend_row, steam, steam_site


@cache
def table():
    return json.loads((BUILD / "data" / "industry.json").read_text(encoding="utf-8"))["energy"]


def nominal(item):
    item_data = table().get(item, {})
    return item_data.get("active_kw", 0) + item_data.get("drain_kw", 0)


def budget(wm, reserve=0):
    generation, demand = Counter(), Counter()
    peak = 0
    for e in wm.registry.local(wm.surface):
        name, net = e["name"], e.get("electric_net")
        if not net:
            continue
        peak += nominal(name)
        demand[net] += nominal(name)
        if name == "steam-engine" and e.get("status") in ("working", "low_power", "full_output"):
            generation[net] += table()[name]["output_kw"]
    main = max(generation, key=generation.get, default=None)
    # A disconnected generator must not be credited to the main grid.
    power = dict(network=main, capacity_kw=generation[main] if main else 0,
                 load_kw=round(peak, 2), reserve_kw=round(reserve, 2), estimate="connected-nameplate",
                 networks=[dict(id=net, generation_kw=generation[net], load_kw=round(n, 2))
                           for net, n in demand.items()])
    wm.mem["power"] = power
    return power


def planned(wm):
    load = 0
    for project in wm.registry.projects.values():
        if project["surface"] != wm.surface or project["status"] not in ("building", "degraded"):
            continue
        for d in project["parts"]:
            if slot_key(wm.surface, position(d)) not in wm.registry.owned:
                load += nominal(d["item"])
    return load


def extend_first(wm):
    initial = wm.registry.projects["steam-1"]
    pid = "engine-2"
    p = wm.registry.projects.get(pid)
    if not p:
        x, y = position(initial["parts"][3])
        a, b = initial["burners"][0]
        pole = initial["pole"]
        dx, dy = (x-a)/3.5, (y-b)/3.5
        parts = [part("steam-engine", x+5*dx, y+5*dy, initial["parts"][3]["direction"]),
                 part("small-electric-pole", pole[0]+4*dx, pole[1]+4*dy)]
        if not all(wm.visible(position(r)) for r in parts):
            return walk(wm, pole, "复核电厂空位", project=pid)
        if not Site(wm).fits(parts):
            initial["cannot_extend"] = True
            return None
        p = wm.registry.register(pid, wm.surface, wm.tick, "generator", parts,
                                 pole=position(parts[1]), capacity_kw=900)
    ready, step = build_list(wm, p)
    if not ready:
        return step
    row = wm.at(position(p["parts"][0]))
    if not row:
        return walk(wm, p["pole"], "检查扩建机组", project=pid)
    if row.get("status") == "working" and row.get("electric_net"):
        p.update(status="running", started=wm.tick)
    return None


def expand_power(wm, reserve=0):
    first = wm.registry.projects.get("steam-1")
    if not first:
        return
    reserve += planned(wm)
    pwr = budget(wm, reserve)
    cfg = wm.cfg["factory"]
    incomplete = next((p for p in wm.registry.projects.values()
                       if p["kind"] in ("steam", "generator") and p["surface"] == wm.surface
                       and p["status"] != "running"), None)
    if not incomplete and (pwr["load_kw"] + reserve)*cfg["power_reserve"] <= pwr["capacity_kw"]:
        return
    if not first.get("cannot_extend") and wm.registry.projects.get("engine-2", {}).get("status") != "running":
        return extend_first(wm)
    if incomplete:
        pid = incomplete["id"]
    else:
        if not wm.visible(first["pole"]):
            return walk(wm, first["pole"], "寻找新发电机组的位置", project="power")
        parts,parent = extend_row(wm)
        if not parts:
            parts = steam_site(wm,2)
        if not parts:
            raise ValueError("发电厂需要新的水岸")
        source = nearest_pole(wm, position(parts[4]), pwr["network"])
        if not source:
            raise ValueError("未找到供电网络")
        if not wm.visible(source):
            return walk(wm, source, "勘察高负载供电干线", project="power")
        electrify(wm, parts, [], source)
        i = sum(p["kind"] == "steam" for p in wm.registry.projects.values()) + 1
        pid = f"steam-{i}"
        wm.registry.register(pid, wm.surface, wm.tick, "steam", parts,
                             burners=[position(parts[2])], pole=position(parts[4]), capacity_kw=1800,
                             water_from=parent)
    ready, action = steam(wm, pid, 2)
    if ready:
        p = wm.registry.projects[pid]
        engines = [wm.at(position(row)) for row in p["parts"] if row["item"] == "steam-engine"]
        if not all(engines):
            return walk(wm, p["pole"], "检查新增机组", project=pid)
        if all(e.get("status") == "working" and e.get("electric_net") for e in engines):
            p.update(status="running", started=wm.tick)
    return action
