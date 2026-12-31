"""Steam starter geometry, rotated to the actual water edge."""
import math

from faiThink.core.registry import position
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, footprint, part, walk
from faiThink.skills.build import build_list, fuel_all
from faiThink.skills.gather import scout

NAMES = tuple(DELTAS)


def rotate(v, turns):
    x, y = v
    for _ in range(turns):
        x, y = -y, x
    return x, y


def plant(x, y, turns, engines=1):
    def place(name, dx, dy, idx=0):
        a, b = rotate((dx, dy), turns)
        return part(name, x+0.5+a, y+0.5+b, NAMES[(idx+turns) % 4])
    parts = [place("offshore-pump", 0, 0, 3), place("pipe", 1, 0),
             place("boiler", 3, -0.5), place("steam-engine", 3, -4),
             place("small-electric-pole", 5, -4)]
    if engines > 1:
        parts.extend([place("steam-engine", 3, -9), place("small-electric-pole", 5, -8)])
    return parts


def extend_row(wm):
    """Connect the next two engines to the unused water outlet of an owned boiler."""
    site = Site(wm)
    choices = []
    for p in wm.registry.projects.values():
        if p["surface"]!=wm.surface or p["kind"]!="steam" or p["status"]!="running":
            continue
        if len(p["parts"])<5 or p["parts"][2]["item"]!="boiler":
            continue
        boiler = p["parts"][2]
        old = wm.at(position(boiler),"boiler")
        if (not wm.registry.owns(wm.surface,old) or old.get("status") in
                ("no_input_fluid","fluid_ingredient_shortage")):
            continue
        turns = NAMES.index(boiler["direction"])
        dx,dy = rotate((2,.5),turns)
        x,y = boiler["x"]+dx,boiler["y"]+dy
        rows = plant(math.floor(x),math.floor(y),turns,2)
        rows[0] = part("pipe",x,y,fluid="water")
        rows[1]["fluid"] = "water"
        if not site.fits(rows):
            continue
        # Keep the new run away from unrelated fluid neighbours.
        ports = [position(r) for r in rows[:2]]
        if any(e["type"] in ("pipe","pipe-to-ground","storage-tank","pump")
               and any(math.dist(pos,e["pos"])<1.05 for pos in ports)
               for e in wm.view["entities"] if "type" in e):
            continue
        choices.append((math.dist(wm.pos,position(rows[2])),p["id"],rows))
    if choices:
        _,parent,parts = min(choices)
        return parts,parent
    return [],None


def steam_site(wm, engines=1):
    site = Site(wm)
    x0, y0 = wm.view["origin"]
    water = {(x0+i, y0+j) for j, row in enumerate(wm.view.get("fluid_grid", []))
             for i, c in enumerate(row) if wm.view.get("fluid_legend", {}).get(c) == "water"}
    choices = []
    for x, y in sorted(water):
        for k in range(4):
            dx, dy = rotate((1, 0), k)
            if not ((x+dy, y-dx) in water and (x-dy, y+dx) in water):
                continue
            a, b = x+dx, y+dy
            if not all(site.free((a+dy*i, b-dx*i)) for i in (-1, 0, 1)):
                continue
            parts = plant(a, b, k, engines)
            if not site.fits(parts):
                continue
            penalty = sum(wm.tile(t, "resource_grid") == "R" for e in parts for t in footprint(e))
            score = math.dist(wm.local["base"], position(parts[4])) + 5*penalty
            if any(math.dist([a, b], q) < 4 for q in wm.local.get("rejected_pumps", [])):
                continue
            choices.append((score, parts))
    return min(choices, key=lambda r: r[0])[1] if choices else []


def steam(wm, pid="steam-1", engines=1):
    p = wm.registry.projects.get(pid)
    if not p:
        parts = steam_site(wm, engines)
        if not parts:
            return False, scout(wm, "water", pid, wm.local.get("water"))
        p = wm.registry.register(pid, wm.surface, wm.tick, "steam", parts, capacity_kw=900*engines,
                                 burners=[position(parts[2])], pole=position(parts[4]))
    if p["status"] in ("running", "commissioning"):
        return True, None
    # Offshore pump collision shapes can close a tile beside the displayed 1x1 centre.
    # Keep the working generation equipment and re-route only unbuilt wire connections.
    if pid != "steam-1":
        from faiThink.skills.electric import nearest_pole
        from faiThink.core.registry import slot_key
        poles = [r for r in p["parts"] if r["item"] == "small-electric-pole"]
        bad = [r for r in poles if wm.visible(position(r)) and wm.tile(position(r)) != "." and
               slot_key(wm.surface, position(r)) not in wm.registry.owned]
        if bad:
            network = wm.mem.get("power", {}).get("network")
            start = nearest_pole(wm, position(bad[0]), network)
            if start and wm.visible(start):
                revised = [r for r in p["parts"] if r not in bad]
                electrify(wm, revised, [r for r in revised if r["item"] == "steam-engine"], start)
                p["parts"] = revised
                p["rerouted"] = wm.tick
                if p["pole"] in [position(r) for r in bad]:
                    p["pole"] = next(position(r) for r in revised if r["item"] == "small-electric-pole")
    ready, step = build_list(wm, p)
    if not ready:
        return False, step
    ready, step = fuel_all(wm, p, wm.cfg["factory"]["boiler_fill"], 1)
    if not ready:
        return False, step
    boiler = wm.at(p["burners"][0])
    engine = wm.at(position(p["parts"][3]))
    if not boiler or not engine:
        return False, walk(wm, p["pole"], "观察蒸汽机", project=pid)
    if boiler.get("status") in ("no_input_fluid", "fluid_ingredient_shortage"):
        wm.mem["blocker"] = "锅炉缺水"
        return False, None
    # A connected generator idles until a consumer is attached. Commission with the lab.
    if engine.get("electric_net") and boiler.get("status") not in ("no_fuel", "no_power"):
        p.update(status="commissioning", started=wm.tick)
        return True, None
    return False, None


def lab_array(wm, source, pid="lab-1"):
    p = wm.registry.projects.get(pid)
    if not p:
        local = [part("lab", 0.5, 0.5), part("inserter", 0.5, 2.5, "south"),
                 part("wooden-chest", 0.5, 3.5), part("small-electric-pole", 2.5, 1.5)]
        parts = Site(wm).locate(local, source, margin=1)
        if not parts:
            return False, walk(wm, source, "实验室选址", project=pid)
        electrify(wm, parts, parts[:2], source)
        p = wm.registry.register(pid, wm.surface, wm.tick, "lab", parts,
                                 feeder=position(parts[2]), lab=position(parts[0]), pole=position(parts[3]))
    ready, step = build_list(wm, p)
    if not ready:
        return False, step
    lab = wm.at(p["lab"])
    if not lab:
        return False, walk(wm, p["lab"], "观察实验室", project=pid)
    if lab.get("status") in ("no_power", "not_connected_to_electric_network"):
        wm.mem["blocker"] = "实验室未通电"
        return False, None
    if lab.get("status") == "working":
        p["status"] = "running"
    return True, None


def research_layout():
    """The central lab feeds three branches. Every link can transfer mixed packs."""
    rows = [part("steel-chest", 0.5, 3.5), part("fast-inserter", 0.5, 2.5, "south"),
            part("lab", 0.5, 0.5)]
    for dx, dy, face in ((1,0,"west"), (-1,0,"east"), (0,-1,"south")):
        for n in (1, 2, 3):
            rows.extend([part("fast-inserter", 0.5+(4*n-2)*dx, 0.5+(4*n-2)*dy, face),
                         part("lab", 0.5+4*n*dx, 0.5+4*n*dy)])
    return rows


def research_center(wm, pid="lab-center"):
    p = wm.registry.projects.get(pid)
    initial = wm.registry.projects["lab-1"]
    source = initial["pole"]
    if not p:
        if not wm.visible(source):
            return walk(wm, source, "勘察科研中心", project=pid)
        rows = research_layout()
        # The first steel is needed for the oil industry. A wooden buffer can hold 16 stacks.
        if wm.stock["steel-chest"] == 0:
            rows[0]["item"] = "wooden-chest"
        parts = Site(wm).locate(rows, [source[0]-12, source[1]+12], radius=65, margin=1)
        if not parts:
            raise ValueError("科研中心没有足够空地")
        electrify(wm, parts, parts[1:], source)
        p = wm.registry.register(pid, wm.surface, wm.tick, "lab", parts,
                                 feeder=position(parts[0]), lab=position(parts[2]), pole=source)
    ready, action = build_list(wm, p)
    if not ready:
        return action
    row = wm.at(p["lab"])
    if not row:
        return walk(wm, p["lab"], "检查实验室供电", project=pid)
    if row.get("electric_net") and row.get("status") not in ("no_power", "not_connected_to_electric_network"):
        p.update(status="running", started=wm.tick)
    return None
