"""Start a material bus, fill individual buffers and verify each construction product."""
from collections import Counter

from faiThink.core.registry import contents, position, slot_key
from faiThink.plan.milestones import PLAYBOOK
from faiThink.planners.mall import layout
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import Step, craft, direction, part, transfer, walk
from faiThink.skills.build import build_list
from faiThink.skills.electric import nearest_pole
from faiThink.skills.logistics_self import collect, fetch, supply


def design(wm, source=None, pid="mall-1"):
    anchor = [wm.local["base"][0]-12, wm.local["base"][1]+9]
    source = source or nearest_pole(wm, anchor)
    if not source:
        raise ValueError("建材区缺少可用电源")
    if not wm.visible(source) or not wm.visible(anchor):
        return walk(wm, [(a+b)/2 for a, b in zip(anchor, source)], "勘察建材区", project=pid)
    parts, feeds, bins = layout(wm, anchor, source)
    wm.registry.register(pid, wm.surface, wm.tick, "mall", parts,
                         inputs=feeds, bins=bins, produced={}, anchor=position(parts[0]))
    return None


def check_output(wm, p):
    for item, spec in p["bins"].items():
        row = wm.at(spec["pos"])
        if wm.registry.owns(wm.surface, row) and contents(row)[item] > 0:
            p["produced"].setdefault(item, wm.view["t"])
    for d in p["parts"]:
        if d["item"] != "transport-belt":
            continue
        row = wm.at(position(d))
        if row and wm.registry.owns(wm.surface, row):
            for lane in (row.get("belt") or {}).values():
                for stack in lane:
                    p.setdefault("trunk", {})[stack[0]] = wm.view["t"]
    if set(PLAYBOOK["M2.2"]["products"]) <= set(p["produced"]):
        p["status"] = "running"


def relieve(wm, p, source):
    """Add loaders downstream of the gear machines to older layouts starved of plate."""
    if (p["status"] not in ("building", "commissioning") or
            "electronic-circuit" in p.get("produced", {})):
        return
    x, y = p["anchor"]
    if any(feed["pos"] == [x+14, y-2] for feed in p["inputs"]):
        return
    if not all(wm.visible([x+d, y-2]) for d in (9, 14)):
        return
    items, feeds, arms = [], [], []
    for k in (14, 9):
        chest = part("wooden-chest", x+k, y-2)
        arms.append(part("fast-inserter", x+k, y-1, "north"))
        feeds.append(dict(item="iron-plate", pos=position(chest), index=len(items)+len(p["parts"]),
                          batch=150, low=30))
        items.extend([chest, arms[-1]])
    if Site(wm).fits(items):
        electrify(wm, items, arms, nearest_pole(wm, [x+14, y-2]) or source)
        p["parts"].extend(items)
        p["inputs"] = feeds + p["inputs"]
        if "started" in p:
            for f in p["inputs"][2:]:
                f["filled"] = True
                f["served"] = wm.tick
        p["status"] = "building"


def limit_outputs(wm, p):
    """Pause an output arm on a full buffer. The machine stops when its own output fills up."""
    for item, spec in p["bins"].items():
        out = wm.at(spec["pos"])
        if not wm.registry.owns(wm.surface, out):
            continue
        stock = contents(out)[item]
        d = p["parts"][spec["arm"]]
        arm = wm.at(position(d))
        if not wm.registry.owns(wm.surface, arm):
            continue
        normal = direction(d["direction"])
        if stock >= spec["limit"]:
            spec["paused"] = True
        if stock < spec["limit"]*0.45:
            spec["paused"] = False
        if item not in ("transport-belt", "electronic-circuit", "iron-gear-wheel", "inserter"):
            continue
        desired = (normal+4) % 16 if spec.get("paused") else normal
        current = arm.get("dir",0)
        # A swing that started just before pausing can leave the arm holding
        # the product, facing a pole. Only resume directly into its own bin.
        reverse = (current-4)%16==desired
        resume = (desired==normal and reverse and (arm.get("hand") or [None])[0]==item)
        if current!=desired and (not arm.get("hand") or resume):
            return Step("rotate", dict(entity=arm["unit"],reverse=reverse),
                        dict(kind="property", field="dir", value=(current+(-4 if reverse else 4))%16,pos=arm["pos"]),
                        p["id"], "按库存调节出货")
    return None


def gear_inlet(p,feed):
    # Only the head of the belt can supply the two gear machines. Other iron
    # deliveries join the belt downstream and cannot be used as substitutes.
    return (feed["item"]=="iron-plate" and not feed.get("product")
            and feed["pos"][0] <= p["anchor"][0]+2)


def inserter_inlet(p,feed):
    """Only top up a plate loader between the gear machines and the inserter pickup."""
    return (feed["item"]=="iron-plate" and not feed.get("product") and not gear_inlet(p,feed)
            and feed["pos"][0] <= p["bins"]["inserter"]["pos"][0]-2)


def urgent_gears(wm, p):
    line = wm.registry.projects.get("green")
    if not line or not line.get("started"):
        return False
    def count(pos,item):
        row = wm.at(pos) or wm.registry.owned.get(slot_key(wm.surface,pos),{})
        return contents(row)[item]
    if sum(count(f["pos"],"iron-plate") for f in p["inputs"] if gear_inlet(p,f)) >= 120:
        return False
    return any(count(f["pos"],f["item"])+count(p["bins"][f["item"]]["pos"],f["item"])
               < f["per_min"]*5 for f in line["inputs"])


def reserve_inserters(wm,p,line):
    """Use spare finished components when a dry inserter belt would starve green science."""
    from faiThink.skills.storage import pending_parts
    if line["status"] not in ("commissioning","running") or not line.get("started"):
        return
    def count(pos,item):
        return contents(wm.at(pos) or wm.registry.owned.get(slot_key(wm.surface,pos),{}))[item]
    feed = next((f for f in line["inputs"] if f["item"]=="inserter"),None)
    if not feed or not all(k in p["bins"] for k in ("inserter","electronic-circuit","iron-gear-wheel")):
        return
    keep = pending_parts(wm)
    carry = max(0,wm.stock["inserter"]-keep["inserter"])
    available = count(feed["pos"],"inserter") + count(p["bins"]["inserter"]["pos"],"inserter")
    desired = line.get("staging",{}).get("goal",int(6*feed["per_min"]))
    need = desired-available-carry-wm.queued["inserter"]
    if (available>feed["per_min"]*3 or need<=0 or wm.frames["inv"]["main"]["free"]<7
            or any(item!="inserter" for item in wm.queued)):
        return
    components = ("electronic-circuit","iron-gear-wheel","iron-plate")
    remaining = Counter({k:max(0,wm.stock[k]-keep[k]) for k in components})
    # Pull from full output bins only. A small trickle should stay in the mall.
    target = min(need,*(remaining[k]+count(p["bins"][k]["pos"],k) for k in components[:2]))
    if line.get("staging") and target<60 and not wm.queued:
        # Use loose materials when the circuit output is below a transport
        # batch. The normal crafting bill still reserves unfinished buildings.
        from faiThink.plan.economy import hand_bill
        stock=wm.stock-keep
        for n in (20,10):
            quantity=min(n,need,wm.cfg["executor"]["max_craft"])
            if not hand_bill({"inserter":stock["inserter"]+quantity},stock,wm.done).missing:
                return craft(wm,"inserter",quantity,line["id"],"用随身余料合并绿瓶补给")
    if target<60 and min(remaining.values())<min(need,20):
        return
    if min(remaining.values())>=min(target,wm.cfg["executor"]["max_craft"]) and target:
        n = min(target,wm.cfg["executor"]["max_craft"])
        return craft(wm,"inserter",n,line["id"],"用建材区余量补制绿瓶原料")
    for item in components:
        if (short:=target-remaining[item])<=0:
            continue
        if step := fetch(wm,item,line["id"],count=short,minimum=min(40,short)):
            return step
        return


def supply_science(wm, p, gears=False, circuits=False, plates=False):
    """Feed both plate lanes and the inserter cell in batches, even during long builds."""
    from faiThink.skills.storage import reserved
    reserve = reserved(wm)
    pid = p["id"]
    def amount(pos, item):
        return contents(wm.at(pos) or wm.registry.owned.get(slot_key(wm.surface, pos), {}))[item]

    bins = p["bins"]
    inserters = amount(bins["inserter"]["pos"], "inserter")
    belts = amount(bins["transport-belt"]["pos"], "transport-belt")
    low_inserters = False
    if circuits or plates:
        # A full green-circuit bin may be just a few tiles from a starved
        # inserter cell. This transfer doesn't compete for iron or copper.
        line = wm.registry.projects.get("green",{})
        if line.get("status")=="degraded" or not line.get("started") or not any(
                f["item"]=="inserter" and amount(f["pos"],"inserter")+inserters < f["per_min"]*8
                for f in line.get("inputs",[])):
            return
        low_inserters = any(f["item"]=="inserter" and amount(f["pos"],"inserter")+inserters < f["per_min"]*4
                            for f in line["inputs"])
    if min(inserters, belts) >= 320 and not gears:
        return None
    feeds = []
    for f in p["inputs"]:
        item = f["item"]
        if circuits and item!="electronic-circuit":
            continue
        if plates and (f.get("product") or gear_inlet(p,f) or item not in ("copper-plate","iron-plate")):
            continue
        if plates and item=="iron-plate" and not inserter_inlet(p,f) and any(
                inserter_inlet(p,b) and amount(b["pos"],item)>80 for b in p["inputs"]):
            continue
        if gears and not gear_inlet(p,f):
            continue
        if f.get("product") and f["product"] != "inserter":
            continue
        if item == "electronic-circuit":
            if inserters >= 320 or amount(f["pos"], item) > 25:
                continue
            if amount(bins[item]["pos"], item) + wm.stock[item] < 45:
                continue
        elif amount(f["pos"], item) >= 60:
            continue
        feeding = low_inserters and inserter_inlet(p,f)
        staging = wm.registry.projects.get("green",{}).get("staging")
        interval = 3600 if feeding else 7200 if item=="electronic-circuit" or staging else 18000
        if not gears and wm.tick - f.get("last_batch", -interval) < interval:
            continue
        feeds.append(f)
    for f in sorted(feeds, key=lambda r: (r["item"] != "electronic-circuit",
                                           low_inserters and not inserter_inlet(p,r),
                                           r.get("last_batch", 0), r.get("served", 0))):
        item, pos = f["item"], f["pos"]
        qty = 300 if item == "electronic-circuit" else 550 if gear_inlet(p,f) else 450
        stock = wm.stock[item] - reserve[item]
        minimum = 150 if gear_inlet(p,f) else 40
        if stock < minimum:
            if not any(contents(src)[item] >= 40 for src in wm.registry.sources(wm.surface, item, wm.pos)):
                if stock < 40:
                    continue
            elif action := collect(wm, item, pid, qty + reserve[item], minimum,
                                   feed=f, keep=reserve[item], capacity=qty):
                return action
            elif stock < 40:
                continue
        box = wm.at(pos)
        if not box:
            return walk(wm, pos, "把整批原料送到建材区", project=pid)
        if wm.registry.owns(wm.surface, box):
            action = transfer(wm, "insert", box, item, min(qty, stock), pid, "准备绿瓶所需的机械臂和传送带")
            action.expect["mall_feed"] = f["index"]
            return action
    return None


def refill(wm, p):
    pid = p["id"]
    produced = p["produced"]
    def priority(feed):
        # Fill the plate belts first, then prime every other production station.
        return (feed.get("filled", False), feed.get("served", 0), feed["index"])
    for f in sorted(p["inputs"], key=priority):
        item, pos = f["item"], f["pos"]
        if f.get("product") and p["bins"][f["product"]].get("paused"):
            continue
        row = wm.at(pos)
        previous = row or wm.registry.owned.get(slot_key(wm.surface, pos), {})
        have = contents(previous)[item]
        if have >= f["low"]:
            if not f.get("filled"):
                f.update(filled=True, served=wm.tick)
            continue
        if f.get("filled"):
            f["served"] = latest_tick = max(f.get("served", 0), f.get("last_batch", 0))
            if wm.tick - latest_tick < 1800:
                continue
        n = f["batch"]
        if item == "electronic-circuit" and item not in produced:
            continue
        if wm.stock[item] < min(n, 10) and item in ("copper-cable", "wood", "stone"):
            ready, action = supply(wm, {item: n}, pid)
            if action:
                return action
            if not ready:
                continue
        if item == "electronic-circuit" and not wm.stock[item]:
            src = wm.at(p["bins"][item]["pos"])
            if not src or contents(src)[item] < min(n, 10):
                continue
        if not wm.stock[item]:
            if item == "electronic-circuit":
                # This is a true intermediate made at the mall. Don't strip plates from
                # the next project to hand-craft it while the mall is running.
                if action := collect(wm, item, pid, n, min(n, 5)):
                    return action
                continue
            if action := collect(wm, item, pid, n, min(n, wm.cfg["factory"]["plate_batch"])):
                return action
            continue
        if not row:
            return walk(wm, pos, "向建材区送货", project=pid)
        if wm.registry.owns(wm.surface, row):
            count = min(wm.stock[item], n)
            f["last_batch"] = wm.tick
            return transfer(wm, "insert", row, item, count, pid, "补充建材原料")
    return None


def operate(wm, source=None, pid="mall-1"):
    p = wm.registry.projects.get(pid)
    if not p:
        action = design(wm, source, pid)
        if action:
            return action
        p = wm.registry.projects[pid]
    relieve(wm, p, source)
    if p["status"] in ("building", "degraded", "installed"):
        ready, action = build_list(wm, p)
        if not ready:
            return action
        p.update(status="commissioning", started=wm.tick)
    if not wm.visible(p["anchor"]):
        return walk(wm, p["anchor"], "检查建材区", project=pid)
    check_output(wm, p)
    return limit_outputs(wm, p) or refill(wm, p)
