"""A small warehouse for surplus construction material. Protect the live work order."""
import math
from collections import Counter

from faiThink.config import prototypes
from faiThink.core.registry import contents, position, slot_key
from faiThink.plan.economy import hand_bill
from faiThink.planners.site_select import Site
from faiThink.skills.base import part, transfer, walk
from faiThink.skills.build import build_list


def pending_parts(wm):
    """Keep components of the largest outstanding job in inventory during routine deliveries."""
    need = Counter()
    for p in wm.registry.projects.values():
        if p["surface"] == wm.surface and (p["status"] == "building" or
                (p["status"] == "degraded" and p["kind"] != "burner")):
            need |= Counter(d["item"] for d in p["parts"]
                            if slot_key(wm.surface, position(d)) not in wm.registry.owned)
    return need


def reserved(wm):
    keep = Counter({"coal": 50, "iron-plate": 100, "copper-plate": 50, "wood": 20,
                    "small-electric-pole": 10, "raw-fish": 100, "repair-pack": 10,
                    "gun-turret": 4, "flamethrower-turret": 3, "engine-unit": 15,
                    "flamethrower": 1, "flamethrower-ammo": 30, "shotgun": 1, "combat-shotgun": 1, "rocket-launcher": 1, "teslagun": 1,
                    "shotgun-shell": 40, "piercing-shotgun-shell": 40, "rocket": 40, "tesla-ammo": 40,
                    "submachine-gun": 1, "stone-wall": 40, "construction-robot": 10})
    cfg=wm.cfg["reflex"]
    for item in ("firearm-magazine","piercing-rounds-magazine","uranium-rounds-magazine"):
        keep[item]=cfg["raid_ammo"]
    keep["repair-pack"]=cfg["raid_repairs"]
    keep["gun-turret"]=max(4,cfg["raid_turrets"])
    for p in wm.registry.projects.values():
        if p["surface"] != wm.surface or p["status"] not in ("building", "degraded", "installed"):
            continue
        bill = Counter(d["item"] for d in p["parts"] if slot_key(wm.surface, position(d)) not in wm.registry.owned)
        keep |= bill
        keep |= hand_bill(bill - wm.stock, {}, wm.done).missing
    if cargo := wm.mem.get("cargo"):
        keep[cargo["item"]] = max(cargo["amount"], keep[cargo["item"]])
    if batch := wm.registry.projects.get("green",{}).get("staging"):
        keep["inserter"] = max(batch["goal"],keep["inserter"])
    if pending := wm.mem.get("pending"):
        item = pending.get("step", {}).get("args", {}).get("item")
        if item:
            keep[item] = wm.stock[item]
    return keep


def capacity(row, size=16):
    data = prototypes()["items"]
    return size - sum(math.ceil(n/data.get(k,{}).get("stack_size",1)) for k,n in contents(row).items())


def surplus(wm):
    data = prototypes()["items"]
    keep = reserved(wm)
    candidates = []
    for key, n in wm.stock.items():
        if (key in ("blueprint", "blueprint-book", "deconstruction-planner", "upgrade-planner",
                    "spidertron-remote") or key.endswith("science-pack") or key not in data):
            continue
        stack = data[key]["stack_size"]
        excess = n - keep[key]
        frees = math.ceil(n/stack) - math.ceil(keep[key]/stack)
        if frees > 0:
            candidates.append((frees, excess, key, stack))
    return sorted(candidates, reverse=True)


def manage(wm, prepare=False):
    free = wm.frames["inv"]["main"]["free"]
    if not prepare and free >= wm.cfg["executor"]["free_slots"]:
        return
    pid = "storage-" + wm.surface
    p = wm.registry.projects.get(pid)
    near = wm.local["base"]
    if not p:
        if not wm.visible(near):
            return walk(wm, near, "勘察仓库", project=pid)
        rows = Site(wm).locate([part("wooden-chest", i+0.5, 0.5) for i in range(3)],
                               near, radius=45, margin=1)
        if not rows:
            raise ValueError("没有安全仓储位置")
        p = wm.registry.register(pid, wm.surface, wm.tick, "storage", rows)
    if p["status"] != "running":
        ready, step = build_list(wm, p)
        if not ready:
            return step
        p.update(status="running", started=wm.tick)
    if free >= wm.cfg["executor"]["free_slots"]:
        return
    options = surplus(wm)
    if not options:
        return
    for box in p["parts"]:
        pos = position(box)
        seen = wm.registry.owned.get(slot_key(wm.surface, pos))
        if not seen or capacity(seen) <= 0:
            continue
        if not wm.visible(pos):
            return walk(wm, pos, "返回仓库", project=pid)
        row = wm.at(pos)
        if not wm.registry.owns(wm.surface, row) or row.get("summary"):
            continue
        for _, amount, item, stack in options:
            action = transfer(wm, "insert", row, item, min(amount, stack*capacity(row)), pid, "储存富余建材")
            if wm.mem["failures"].get(action.key, {}).get("count", 0) < wm.cfg["executor"]["retry_limit"]:
                return action
    return None
