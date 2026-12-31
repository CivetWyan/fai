"""What the factory can build right now: researched technologies -> unlocked recipes -> usable buildings.

researched = None means "everything" (the old behaviour). The AI gets the real list from faiDo
(`state research` -> completed technologies). `minimal(item)` is the smallest research that unlocks the
item's own recipe and every recipe on its chain: the factory the moment the item first becomes possible
(e.g. chemical-science-pack: assembling-machine-2, long-handed-inserter, steel, oil; NO logistics, so no
underground belts / splitters, NO fast-inserter)."""
import geo

R, T = geo.GD["recipes"], geo.GD["technologies"]


def closure(techs):
    out, todo = set(), list(techs)
    while todo:
        t = todo.pop()
        if t in out or t not in T: continue
        out.add(t); todo += T[t]["prerequisites"]
    return out


def unlocked(researched):
    """recipe names usable with this research (None = all)"""
    if researched is None: return None
    rs = {n for n, r in R.items() if r.get("enabled")}
    for t in closure(researched):
        rs |= set(T[t]["unlocks"])
    return rs


def techs_unlocking(recipe):
    return [t for t, v in T.items() if recipe in v["unlocks"]]


def minimal(recipes):
    """smallest research (with prerequisites) that unlocks all these recipes"""
    need = set()
    for rn in recipes:
        if R.get(rn, {}).get("enabled"): continue
        ts = techs_unlocking(rn)
        if ts:   # the cheapest technology that unlocks it
            need.add(min(ts, key=lambda t: len(closure([t]))))
    return closure(need)


class Tech:
    """answers 'can I use this?' for recipes and buildings"""
    def __init__(s, researched=None):
        s.researched = None if researched is None else closure(researched)
        s.recipes = unlocked(researched)

    def recipe(s, rn):
        return s.recipes is None or rn in s.recipes

    def entity(s, name):            # a building is usable when its item can be crafted
        return s.recipes is None or name in s.recipes

    def first(s, names):
        """the best usable of names (ordered best first), or None"""
        return next((n for n in names if s.entity(n)), None)

    def summary(s):
        if s.recipes is None: return "research: assume everything"
        keys = ["assembling-machine-1", "assembling-machine-2", "assembling-machine-3", "inserter", "long-handed-inserter",
                "fast-inserter", "bulk-inserter", "underground-belt", "splitter", "fast-transport-belt", "medium-electric-pole",
                "steel-furnace", "electric-furnace"]
        have = [k for k in keys if s.entity(k)]
        miss = [k for k in keys if not s.entity(k)]
        return f"research: {len(s.researched)} technologies; have {', '.join(have)}; not yet {', '.join(miss)}"


BASIC = ["assembling-machine-1", "inserter", "small-electric-pole", "long-handed-inserter"]


def for_item(item, planet="nauvis"):
    """the research a factory has the moment this item first becomes makeable (its chain + basic buildings)"""
    import plan as P
    p = P.plan(item, 60, planet=planet)
    # A recipe unlock may precede the building required by the selected
    # local route. Do not fall back to a fictitious input in this case.
    special = [s["machine"] for s in p["stages"] if s["machine"] in
               ("captive-biter-spawner", "electric-furnace", "recycler", "biochamber")]
    return sorted(minimal([s["recipe"] for s in p["stages"]] + special + BASIC))
