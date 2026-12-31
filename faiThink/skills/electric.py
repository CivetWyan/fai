"""Electric mining, direct smelting, buffered output and initial pole runs."""
import math
from collections import Counter

from faiThink.config import prototypes
from faiThink.core.registry import contents, position, slot_key
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, footprint, part, walk
from faiThink.skills.build import build_list, fuel_all
from faiThink.skills.gather import scout
from faiThink.skills.mining import PLATES


def nearest_pole(wm, point, network=None):
    seen = [e for e in wm.registry.local(wm.surface)
            if e["name"] in ("small-electric-pole", "medium-electric-pole", "substation")
            and e.get("electric_net") and (not network or e["electric_net"] == network)]
    return min((e["pos"] for e in seen), key=lambda p: math.dist(point, p), default=None)


def near_both(wm, a, b, pid):
    if wm.visible(a) and wm.visible(b):
        return None
    dest = [(x+y)/2 for x, y in zip(a, b)]
    if math.dist(wm.pos, dest) <= 5:
        # A long crossing needs an intermediate relay.
        return None
    return walk(wm, dest, "勘察供电路径", project=pid)


def electric_site(wm, resource, smelt=True):
    site = Site(wm)
    drills = prototypes()["entities"]["electric-mining-drill"]
    radius = math.floor(drills["resource_searching_radius"])
    tiles = {(x, y): n for r in wm.view["resources"] if r["name"] == resource for x, y, n in r["tiles"]}
    foreign = {(x, y) for r in wm.view["resources"] if r["name"] != resource for x, y, _ in r["tiles"]}
    if not tiles:
        return
    offsets = [(i, j) for i in range(-radius, radius+1) for j in range(-radius, radius+1)]
    furnace = "steel-furnace" if "advanced-material-processing" in wm.done and wm.stock["steel-furnace"] else "stone-furnace"
    candidates = []
    centre = wm.local["base"]
    for x, y in sorted(tiles):
        patch = {(x+i, y+j) for i, j in offsets}
        if patch & foreign or len(patch & tiles.keys()) < 4:
            continue
        point = x+0.5, y+0.5
        drill = part("electric-mining-drill", *point)
        if not site.fits([drill]):
            continue
        richness = sum(tiles.get(cell, 0) for cell in patch)
        source = nearest_pole(wm, point) or centre
        distance = math.dist(point, source) + 0.2*math.dist(centre, point)
        for face, (u, v) in DELTAS.items():
            mine = dict(drill, direction=face)
            if smelt and resource in PLATES:
                reverse = next(d for d, dv in DELTAS.items() if dv == (-u, -v))
                variants = [
                    [part(furnace, x+0.5+2.5*u+offset*v, y+0.5+2.5*v+offset*u),
                     part("inserter", x+0.5+4*u, y+0.5+4*v, reverse),
                     part("wooden-chest", x+0.5+5*u, y+0.5+5*v)] for offset in (-0.5, 0.5)]
            else:
                variants = [[part("wooden-chest", x+0.5+2*u, y+0.5+2*v)]]
            for parts in variants:
                if not site.fits(parts):
                    continue
                avoid = sum(cell in tiles for d in parts for cell in footprint(d))
                score = distance + avoid*2 - min(30, richness/400)
                candidates.append((score, [mine, *parts]))
    if candidates:
        return min(candidates, key=lambda r: r[0])[1]


def electric_mine(wm, ore, index=1, smelt=True, *, pid=None):
    pid = pid or f"electric-{ore}-{index}" + ("" if smelt else "-raw")
    if "electric-mining-drill" not in wm.done:
        return None
    p = wm.registry.projects.get(pid)
    if not p:
        hint = wm.registry.projects.get(f"starter-{ore}-1", {}).get("parts")
        if hint and wm.registry.projects[f"starter-{ore}-1"]["surface"] == wm.surface:
            pos = position(hint[0])
            source = nearest_pole(wm, pos)
            if source and (step := near_both(wm, source, pos, pid)):
                return step
        parts = electric_site(wm, ore, smelt)
        if not parts:
            return scout(wm, ore, pid)
        drill, out = parts[0], position(parts[-1])
        source = nearest_pole(wm, position(drill))
        if not source:
            raise ValueError("缺少已知供电点")
        if step := near_both(wm, source, position(drill), pid):
            return step
        burners = [position(parts[1])] if len(parts) == 4 else []
        electrify(wm, parts, [drill] + ([parts[2]] if burners else []), source)
        p = wm.registry.register(pid, wm.surface, wm.tick, "electric", parts,
                                 resource=ore, product=PLATES[ore] if burners else ore,
                                 burners=burners, drill=position(drill), outlet=out)
    if p["status"] == "running":
        return None
    built, action = build_list(wm, p)
    if not built:
        return action
    if p["burners"]:
        ready, action = fuel_all(wm, p, wm.cfg["factory"]["fuel_fill"], 1)
        if not ready:
            return action
    row = wm.at(p["outlet"])
    drill = wm.at(p["drill"])
    if not drill or not row:
        return walk(wm, p["drill"], "核验电力矿区", project=pid)
    if drill.get("status") in ("no_power", "not_connected_to_electric_network"):
        wm.mem["blocker"] = "电力矿机等电"
    if (drill.get("electric_net") and drill.get("status") not in ("no_power","not_connected_to_electric_network")
            and contents(row)[p["product"]]):
        p.update(status="running", started=wm.tick)
        wm.mem.pop("blocker", None)
    return None


def running_mines(wm, resource):
    return [p for p in wm.registry.projects.values() if p["surface"] == wm.surface and
            p["kind"] == "electric" and p["status"] == "running" and p["resource"] == resource]
