"""Starter mining pairs. Plan from visible resource tiles, including actual drill output offsets."""
import math
from collections import Counter

from faiThink.config import prototypes
from faiThink.core.registry import contents, position, slot_key
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, Step, footprint, part, transfer, walk
from faiThink.skills.build import build_list, fuel_all
from faiThink.skills.gather import gather, scout
from faiThink.skills.logistics_self import collect, fetch, supply

PLATES = {"iron-ore": "iron-plate", "copper-ore": "copper-plate"}


def mine_pair(wm, ore, pid):
    """Find two clear footprints, direct drop onto the second. A hot furnace needs no inserter."""
    site = Site(wm)
    local = wm.view.get("resources", [])
    tiles = {(x, y): n for r in local if r["name"] == ore for x, y, n in r["tiles"]}
    other = {(x, y) for r in local if r["name"] != ore for x, y, n in r["tiles"]}
    found = []
    factory = wm.cfg["factory"]
    vx, vy = prototypes()["entities"]["burner-mining-drill"]["vector_to_place_result"]
    for x, y in sorted(tiles):
        cells = {(x+i, y+j) for i in (-1, 0) for j in (-1, 0)}
        if (len(cells & tiles.keys()) < wm.cfg["factory"]["mine_min_tiles"]
                or other & cells or not all(site.free(c) for c in cells)):
            continue
        richness = sum(tiles.get(c, 0) for c in cells)
        for facing, (dx, dy) in DELTAS.items():
            drill = part("burner-mining-drill", x, y, facing)
            if ore in PLATES:
                receiver = part("stone-furnace", x+2*dx, y+2*dy)
            else:
                # North is (0,-1). Rotate the prototype's offset by the chosen facing.
                rx, ry = -dy*vx-dx*vy, dx*vx-dy*vy
                receiver = part("wooden-chest", x+math.floor(rx)+0.5, y+math.floor(ry)+0.5)
            if not all(site.free(c) for c in footprint(receiver)):
                continue
            distance = math.dist((x, y), wm.local["base"]) + math.dist((x, y), wm.pos)*0.2
            cost = (max(0, factory["mine_reserve"]-richness), distance
                    - min(16, richness/300) + 0.4*len(footprint(receiver) & tiles.keys()))
            found.append((cost, [drill, receiver]))
    if not found:
        return None
    parts = min(found, key=lambda c: c[0])[1]
    out = position(parts[1])
    return wm.registry.register(pid, wm.surface, wm.tick, "burner", parts, resource=ore,
                                product=PLATES.get(ore, ore), burners=[position(parts[0])] + (
                                    [out] if ore in PLATES else []),
                                furnace=out if ore in PLATES else None,
                                outlet=out if ore not in PLATES else None)


def startup(wm, ore, pid):
    """Supply the pair, place it, prime both burners and wait for real production."""
    p = wm.registry.projects.get(pid)
    cfg = wm.cfg["factory"]
    if not p:
        bill = Counter({"burner-mining-drill": 1})
        bill["stone-furnace" if ore in PLATES else "wooden-chest"] = 1
        ready, action = supply(wm, bill, pid)
        if not ready:
            return action
        if wm.stock["coal"] < cfg["initial_fuel"] * (1 + (ore in PLATES)):
            return (fetch(wm, "coal", pid, minimum=cfg["mine_batch"])
                    or gather(wm, "coal", cfg["fuel_fill"], pid))
        p = mine_pair(wm, ore, pid)
        if not p:
            return scout(wm, ore, pid)
    ready, action = build_list(wm, p)
    if not ready:
        return action
    ready, action = fuel_all(wm, p, cfg["initial_fuel"], 1)
    if not ready:
        return action
    out = p["furnace"] or p["outlet"]
    row = wm.at(out)
    if not row:
        return walk(wm, out, "检查矿机落料", project=pid)
    if contents(row, "output" if p["furnace"] else "items")[p["product"]] or row.get("status") == "working":
        p.update(status="running", started=wm.tick)
    return None


def maintenance(wm, urgent=True, *, boilers_only=False, exclude_steam=False):
    """A last-seen empty burner is a reason to visit, not permission to click a remembered unit."""
    cfg = wm.cfg["factory"]
    jobs = []
    for pid, p in wm.registry.projects.items():
        if p["surface"] != wm.surface or p["status"] not in ("running", "commissioning", "installed"):
            continue
        if p["kind"] not in ("burner", "steam", "smelt", "electric", "batch"):
            continue
        if exclude_steam and p["kind"]=="steam":
            continue
        if boilers_only and p["kind"]!="steam":
            continue
        if p["kind"]=="electric" and p.get("burners") and p.get("outlet"):
            # A furnace already holding several hundred plates can wait.
            # Otherwise the player keeps crossing the base to refuel sites
            # whose output has not been collected in an hour.
            stored = wm.registry.owned.get(slot_key(wm.surface,p["outlet"]),{})
            if contents(stored)[p["product"]]>=wm.cfg["factory"]["bulk_delivery"]:
                continue
        if p["kind"] == "burner" and p.get("resource") in PLATES:
            if any(q.get("resource") == p["resource"] and q["kind"] == "electric" and
                   q["status"] == "running" and q["surface"] == wm.surface
                   for q in wm.registry.projects.values()):
                bin = wm.registry.owned.get(slot_key(wm.surface, p["furnace"]), {})
                if contents(bin, "output")[p["product"]] >= cfg["plate_batch"]:
                    continue
        if p.get("resource") == "stone" and p.get("outlet"):
            bin = wm.registry.owned.get(slot_key(wm.surface, p["outlet"]), {})
            if contents(bin)["stone"] >= cfg["idle_mine_stock"]:
                continue
        for pos in p.get("burners", []):
            old = wm.registry.owned.get(slot_key(wm.surface, pos))
            if not old:
                continue
            count = sum(contents(old, "fuel").values())
            low = old.get("status") == "no_fuel" if urgent else count < cfg["fuel_low"]
            if p["kind"] == "steam":
                feed = wm.registry.projects.get("feed-"+pid, {})
                if feed.get("status") == "running" and old.get("status") != "no_fuel":
                    # The buffer service estimates consumption and visits the chest itself.
                    # Topping up the boiler in parallel keeps the arm idle and wastes a trip.
                    continue
                # 4 MJ per piece in a boiler, split the observed grid load between the sites.
                grid = wm.mem.get("power", {})
                share = min(p.get("capacity_kw", 900), grid.get("load_kw", 0) * 1800 /
                            max(1800, grid.get("capacity_kw", 0)))
                estimate = count - max(0, wm.tick-old["last"]) / 60 * share/4000
                low |= estimate <= cfg["boiler_low"]
            if not low:
                continue
            priority = 0 if p["kind"] == "steam" else (1 if p.get("resource") == "coal" else 2)
            jobs.append((priority, math.dist(pos, wm.pos), pid, pos))
    if not jobs:
        return None
    _, _, pid, pos = min(jobs)
    p = wm.registry.projects[pid]
    if not wm.stock["coal"] or (p["kind"] == "steam" and wm.stock["coal"] < cfg["boiler_low"]
                                and not wm.visible(pos)):
        amount = min(2*cfg["coal_reserve"], cfg["fuel_fill"]*len(jobs))
        if "electric-coal-2" in wm.registry.projects:
            amount = max(amount, 3*cfg["boiler_fill"])
        if p["kind"] == "steam":
            amount = max(cfg["boiler_fill"], amount)
        batch = collect(wm, "coal", pid, amount, cfg["mine_batch"])
        if batch:
            return batch
        if not wm.stock["coal"]:
            return gather(wm, "coal", 2*cfg["initial_fuel"] if p["status"]=="installed"
                          else cfg["coal_reserve"], pid)
    if wm.stock["coal"] < cfg["mine_batch"] and math.dist(wm.pos, pos) > 30:
        if action := fetch(wm, "coal", pid, minimum=cfg["mine_batch"]):
            return action
    if not wm.visible(pos):
        return walk(wm, pos, "前往设备补煤", project=pid)
    row = wm.at(pos)
    if not wm.registry.owns(wm.surface, row):
        return None
    bulk = p["kind"]=="steam" or (p["kind"]=="electric" and "M2.2" in wm.mem["finished"])
    amount = cfg["boiler_fill"] if bulk else cfg["fuel_fill"]
    # Do not empty a hand-mined stack into the first of two cold devices.
    if p["kind"] == "burner" and p["status"] == "installed":
        amount = cfg["initial_fuel"]
    n = min(wm.stock["coal"], amount-sum(contents(row, "fuel").values()))
    if n > 0:
        return transfer(wm, "fuel", row, "coal", n, pid, "维护补煤")
    return None


def retire_depleted(wm):
    """Recover only identified, owned equipment. The next opening pass selects a new patch."""
    for pid, p in list(wm.registry.projects.items()):
        if p["surface"] != wm.surface or p["kind"] not in ("burner","electric"):
            continue
        drill = wm.at(p.get("drill") or position(p["parts"][0]))
        if not p.get("retiring"):
            if not (drill and drill.get("status") == "no_minable_resources"
                    and wm.registry.owns(wm.surface, drill)):
                continue
            p.update(retiring=True, status="depleted")
        for device in p["parts"]:
            if device["item"].endswith("electric-pole"):
                continue
            pos = position(device)
            if not wm.visible(pos):
                return walk(wm, pos, "回收枯竭矿点", project=pid)
            row = wm.at(pos)
            owner = wm.registry.owned.get(slot_key(wm.surface, pos))
            if (row and owner and owner["project"] == pid and wm.registry.owns(wm.surface, row)):
                return Step("pickup", dict(entity=row.get("unit") or pos),
                            dict(kind="absent", pos=pos, name=row["name"]), pid, "回收枯竭矿点")
        wm.mem.setdefault("retired", []).append(dict(id=pid, surface=wm.surface, tick=wm.tick, bbox=p["bbox"]))
        # Another line may depend on this span. Keep its ownership, including
        # confirmed units, separate from the next mine that will reuse the ID.
        poles = [d for d in p["parts"] if d["item"].endswith("electric-pole")]
        if poles:
            relay = wm.registry.register(f"retained-{pid}-{wm.tick}",wm.surface,wm.tick,
                                         "relay",poles,pole=position(poles[-1]))
            relay.update(status="running",started=wm.tick)
            for d in poles:
                key = slot_key(wm.surface,position(d))
                old = wm.registry.owned.get(key)
                if old and old.get("project")==pid:
                    old["project"] = relay["id"]
                    relay.setdefault("confirmed",{})[key] = d["item"]
        del wm.registry.projects[pid]
        wm.mem["plan_version"] += 1
    return None


def mine_order(wm):
    cfg = wm.cfg["factory"]
    order = [("iron-ore", 1), ("coal", 1), ("copper-ore", 1), ("stone", 1)]
    for i in range(2, max(cfg[f"{name}_pairs"] for name in ("coal", "iron", "stone", "copper")) + 1):
        for ore in ("iron-ore", "coal", "copper-ore", "stone"):
            if cfg[f"{ore.split('-')[0]}_pairs"] >= i:
                order.append((ore, i))
    return order


def mining_options(wm, ahead=False):
    """A round can be reordered only after every essential resource has a source."""
    options, level = [], None
    if "M1.2" in wm.mem["finished"]:
        return options
    for ore, n in mine_order(wm):
        pid = f"starter-{ore}-{n}"
        p = wm.registry.projects.get(pid)
        if p and (p["status"] == "running" or ahead):
            continue
        if n == 1 or p:
            return []
        if level is not None and n != level:
            break
        level = n
        options.append(pid)
    return options


def opening(wm, preferred=None):
    """First pair uses the starting kit. Subsequent construction pays its own material bill."""
    progress = wm.mem["finished"]
    order = mine_order(wm)
    options = mining_options(wm)
    planned = wm.mem.get("current_pair")
    if options and planned not in options:
        planned = preferred if preferred in options else options[0]
        wm.mem["current_pair"] = planned
    # A destroyed coal mine used to hold the opening lock while the last
    # iron source was gone. First recover a drill, then rebuild that source.
    iron = [pair for pair in order if pair[0]=="iron-ore"]
    if not any(wm.registry.projects.get(f"starter-iron-ore-{i}",{}).get("status")=="running"
               for _,i in iron):
        planned = "starter-iron-ore-1"
    if planned and wm.registry.projects.get(planned, {}).get("status") != "running":
        order.sort(key=lambda pair: f"starter-{pair[0]}-{pair[1]}" != planned)
    for ore, i in order:
        pid = f"starter-{ore}-{i}"
        if wm.registry.projects.get(pid, {}).get("status") == "running":
            continue
        if (ore, i) == ("coal", 1) and "M1.1" not in progress:
            wm.mem["milestone"] = "M1.1"
            desired = 50 + max(0, 5-wm.stock["stone-furnace"])*5
            if wm.stock["stone"] < desired and not wm.queued:
                return False, gather(wm, "stone", desired-wm.stock["stone"], "opening")
            if wm.stock["wood"] < 20:
                return False, gather(wm, "wood", 20-wm.stock["wood"], "opening")
            ready, action = supply(wm, {"stone-furnace": 5}, "opening")
            if not ready:
                return False, action
            progress.append("M1.1")
        wm.mem["milestone"] = "M1.2"
        return False, startup(wm, ore, pid)
    if "M1.2" not in progress:
        progress.append("M1.2")
    if {"steam-power", "electronics"} <= wm.done:
        if "M1.3" not in progress:
            progress.append("M1.3")
        return True, None
    wm.mem["milestone"] = "M1.3"
    for name, product in (("steam-power", "iron-plate"), ("electronics", "copper-plate")):
        if name not in wm.done and (step := fetch(wm, product, "opening")):
            return False, step
    return False, maintenance(wm, urgent=False)
