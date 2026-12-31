"""Technology prerequisites, triggered unlocks and actual pack requirements."""
from collections import Counter

from faiThink.config import prototypes
from faiThink.skills.base import research
from faiThink.social.ownership import can_research


def order_for(goals, done):
    tree = prototypes()["technologies"]
    ordered, seen = [], set(done)

    def add(name):
        if name in seen:
            return
        seen.add(name)
        for pre in tree[name]["prerequisites"]:
            add(pre)
        ordered.append(name)

    for goal in goals:
        add(goal)
    return ordered


def choices(wm, goals, packs):
    techs = prototypes()["technologies"]
    r = wm.research
    queue = set(r.get("queue") or [])
    if r.get("current"):
        queue.add(r["current"])
    result = []
    for t in order_for(goals, wm.done):
        v = techs[t]
        if t in queue or not set(v["prerequisites"]) <= wm.done:
            continue
        unit = v.get("unit")
        if not unit:
            result.append(dict(tech=t, trigger=v["trigger"], packs={}))
            continue
        needed = {item: count*(unit.get("count") or 1) for item, count in unit["ingredients"]}
        if set(needed) <= set(packs):
            result.append(dict(tech=t, packs=needed, seconds=unit["time"]*(unit.get("count") or 1),
                               unlocks=v.get("unlocks", [])[:10]))
    return result


def next_research(wm, goals, packs, preference=None):
    if not can_research(wm) or "researched" not in wm.research:
        return None
    if len(wm.research.get("queue") or []) >= wm.cfg["factory"]["research_queue"]:
        return None
    options = [q for q in choices(wm, goals, packs) if not q.get("trigger")]
    if not options:
        return None
    selected = next((q for q in options if q["tech"] == preference), options[0])
    wm.mem["research_default"] = options[0]["tech"]
    return research(selected["tech"])


def pack_demand(wm):
    tree = prototypes()["technologies"]
    need = Counter()
    names = list(wm.research.get("queue") or [])
    current = wm.research.get("current")
    if current and current not in names:
        names.insert(0, current)
    for name in names:
        unit = tree.get(name, {}).get("unit")
        if unit:
            for pack, n in unit["ingredients"]:
                need[pack] += n * (unit.get("count") or 1)
    return need
