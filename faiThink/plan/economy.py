"""Recipe accounting. Reserve existing finals before spending any of them as ingredients."""
import math
from collections import Counter
from dataclasses import dataclass

from faiThink.config import prototypes


@dataclass
class Bill:
    missing: Counter
    crafts: Counter
    seconds: float
    locked: set


def unlocks(done):
    tech = prototypes()["technologies"]
    return {r for name in done for r in tech.get(name, {}).get("unlocks", [])}


def yield_per(recipe, product):
    return sum(r.get("probability", 1) * r.get("amount", 0)
               for r in recipe["results"] if r["name"] == product)


def by_hand(recipe):
    if not recipe:
        return False
    categories = {recipe["category"],*recipe.get("additional_categories",[])}
    return bool(categories & {"hand-crafting","crafting"}) and not any(
        part["type"]=="fluid" for part in recipe["ingredients"]+recipe["results"])


def hand_bill(targets, stock, done, *, factory=()):
    book = prototypes()["recipes"]
    available = unlocks(done)
    remaining = Counter(stock)
    missing, jobs, locked = Counter(), Counter(), set()
    seconds = 0

    def need(item, n, path):
        nonlocal seconds
        taken = min(remaining[item], n)
        remaining[item] -= taken
        n -= taken
        if n <= 0:
            return
        # Pick up the finished component from the registered factory. Expanding
        # it by hand can otherwise demand inaccessible fluids or loose plastic.
        if item in factory:
            missing[item] += n
            return
        recipe = book.get(item)
        if (item in path or not by_hand(recipe) or not yield_per(recipe, item)
                or not (recipe.get("enabled") or item in available)):
            if recipe and not (recipe.get("enabled") or item in available):
                locked.add(item)
            missing[item] += n
            return
        count = math.ceil(n / yield_per(recipe, item))
        for ing in recipe["ingredients"]:
            need(ing["name"], ing["amount"] * count, path + (item,))
        remaining[item] += yield_per(recipe, item) * count - n
        seconds += recipe["energy"] * count
        if not path:
            jobs[item] += count

    deficits = Counter(targets) - remaining
    remaining.subtract(Counter(targets) & remaining)
    for key, n in deficits.items():
        need(key, n, ())
    return Bill(missing, jobs, seconds, locked)


def demand(targets, done, rates=None, recipes=None):
    """Net requirements per minute, subtracting each running source at most once."""
    book = prototypes()["recipes"]
    available = unlocks(done)
    supply, net = Counter(rates or {}), Counter()

    def expand(item, qty, path):
        used = min(supply[item], qty)
        supply[item] -= used
        qty -= used
        if qty <= 1e-8:
            return
        net[item] += qty
        recipe = book.get((recipes or {}).get(item, item))
        if not recipe or item in path or not yield_per(recipe, item):
            return
        if not (recipe["enabled"] or (recipes or {}).get(item, item) in available):
            return
        for ingredient in recipe["ingredients"]:
            expand(ingredient["name"], qty * ingredient["amount"] / yield_per(recipe, item), path + (item,))

    for product, per_minute in targets.items():
        expand(product, per_minute, ())
    return net
