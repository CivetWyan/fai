"""Stock several minutes of boiler fuel even when the character is far away."""
import math

from faiThink.core.registry import contents, position, slot_key
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, footprint, part, transfer, walk
from faiThink.skills.build import build_list
from faiThink.skills.logistics_self import collect


def design(wm, plant):
    boiler = next(d for d in plant["parts"] if d["item"] == "boiler")
    site = Site(wm)
    choices = []
    for x, y in sorted(footprint(boiler)):
        for face, (dx, dy) in DELTAS.items():
            arm = part("burner-inserter", x+dx+0.5, y+dy+0.5, face)
            chest = part("wooden-chest", x+dx*2+0.5, y+dy*2+0.5)
            if not site.fits([arm, chest]):
                continue
            choices.append((math.dist(position(chest), wm.local["base"]), [arm, chest]))
    if not choices:
        return None
    parts = min(choices, key=lambda c: c[0])[1]
    return wm.registry.register("feed-" + plant["id"], wm.surface, wm.tick, "boiler-feed", parts,
                                plant=plant["id"], chest=position(parts[1]), arm=position(parts[0]))


def stocked(wm, plant):
    """Only discount manual visits after seeing the inserter with fuel in its own burner."""
    p = wm.registry.projects.get("feed-" + plant["id"])
    if not p or p["status"] != "running":
        return False
    box = wm.registry.owned.get(slot_key(wm.surface, p["chest"]), {})
    elapsed = max(0, wm.tick - box.get("last", 0)) / 60
    remaining = contents(box)["coal"] - elapsed*(plant.get("capacity_kw", 1800)/4000 + 0.03)
    return remaining >= wm.cfg["factory"]["buffer_low"]


def service(wm, urgent=False):
    cfg = wm.cfg["factory"]
    plants = [p for p in wm.registry.projects.values() if p["kind"] == "steam" and
              p["surface"] == wm.surface and p["status"] == "running"]
    for plant in sorted(plants, key=lambda p: math.dist(wm.pos, p["burners"][0])):
        if stocked(wm, plant):
            continue
        pid = "feed-" + plant["id"]
        p = wm.registry.projects.get(pid)
        if urgent and not (p and p["status"] in ("running","installed")):
            continue
        if not p:
            if plant.get("feed_no_room", 0) > wm.tick:
                continue
            if not wm.visible(plant["burners"][0]):
                return walk(wm, plant["burners"][0], "勘察锅炉自动上煤", project=pid)
            p = design(wm, plant)
            if not p:
                plant["feed_no_room"] = wm.tick+36000
                continue
        if p["status"] in ("building", "degraded"):
            ready, action = build_list(wm, p)
            if not ready:
                return action
        old = wm.registry.owned.get(slot_key(wm.surface, p["chest"]), {})
        box = wm.at(p["chest"])
        count = contents(box or old)["coal"]
        if not box and (count >= cfg["buffer_low"] or wm.stock["coal"] >= cfg["buffer_low"]):
            return walk(wm, p["chest"], "巡检锅炉煤箱", project=pid)
        if count <= cfg["buffer_low"] or (box and count < cfg["buffer_size"]//2 and wm.stock["coal"]):
            need = cfg["buffer_size"] - count
            if wm.stock["coal"] < cfg["buffer_low"]:
                if step := collect(wm, "coal", pid, need, min(cfg["plate_batch"], need)):
                    return step
            if not box:
                return walk(wm, p["chest"], "运送锅炉燃料", project=pid)
            if wm.stock["coal"] and wm.registry.owns(wm.surface, box):
                return transfer(wm, "insert", box, "coal", min(need, wm.stock["coal"]), pid, "储备锅炉燃料")
            continue
        arm = wm.at(p["arm"])
        if not wm.registry.owns(wm.surface, arm):
            continue
        if arm.get("status") == "no_fuel":
            if wm.stock["coal"]:
                return transfer(wm, "fuel", arm, "coal", 1, pid, "启动自动上煤")
            return collect(wm, "coal", pid, 10, 1)
        p.update(status="running", started=p.get("started", wm.tick))
    return None
