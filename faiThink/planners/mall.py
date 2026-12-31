"""An early mall on two plate belts and a gear belt. All coordinates are local tile indices."""
from faiThink.core.registry import position
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import part


def template():
    parts, feeds, bins = [], [], {}

    def add(name, x, y, face="north", **kw):
        d = part(name, x+0.5, y+0.5, face, **kw)
        parts.append(d)
        return len(parts)-1

    def machine(x, y, recipe):
        add("assembling-machine-1", x, y, recipe=recipe)

    def input_bin(x, y, item, n, low=1, product=None):
        i = add("wooden-chest", x, y)
        feeds.append(dict(index=i, item=item, batch=n, low=low, product=product))

    def output(x, y, item, limit, face="north", quick=False):
        dx, dy = {"north": (0, 1), "south": (0, -1), "west": (1, 0)}[face]
        arm = add("fast-inserter" if quick else "inserter", x-dx, y-dy, face)
        i = add("wooden-chest", x, y)
        bins[item] = dict(index=i, arm=arm, limit=limit)

    # Opposite side loading uses both lanes of the iron belt. The gear belt starts
    # under a long-handed inserter. Iron passes under that arm without mixing.
    for x in range(1, 26):
        add("transport-belt", x, 7, "east")
    for x in range(4, 27):
        add("transport-belt", x, 8, "east")
    for x in range(10, 15):
        add("transport-belt", x, 1, "east")
    for x, y, face, delta in [(1, 5, "north", 1), (2, 9, "south", -1),
                               (10, 5, "north", 1), (15, 5, "north", 1)]:
        input_bin(x, y, "iron-plate", 200, 40)
        add("fast-inserter", x, y+delta, face)
    input_bin(8, 1, "copper-plate", 200, 40)
    add("fast-inserter", 9, 1, "west")
    for x in (4, 8):
        machine(x, 4, "iron-gear-wheel")
        add("fast-inserter", x-1, 6, "south")
        add("long-handed-inserter", x, 6, "north")
    output(28, 8, "iron-gear-wheel", 180, "west")
    machine(13, 4, "copper-cable")
    add("fast-inserter", 13, 2, "north")
    add("fast-inserter", 15, 4, "west")
    machine(17, 4, "electronic-circuit")
    add("fast-inserter", 17, 6, "south")
    output(17, 1, "electronic-circuit", 300, "south", True)
    # Keep consumables from emptying the whole trunk when construction stops.
    for x, item, amount, limit in [(21, "pipe", 70, 80), (25, "firearm-magazine", 120, 100)]:
        machine(x, 4, item)
        input_bin(x-1, 1, "iron-plate", amount, product=item)
        add("inserter", x-1, 2, "north")
        output(x+1, 1, item, limit, "south")
    machine(4, 11, "stone-furnace")
    input_bin(3, 14, "stone", 60, product="stone-furnace")
    add("inserter", 3, 13, "south")
    output(5, 14, "stone-furnace", 20)
    machine(8, 11, "small-electric-pole")
    for x, item, amount in [(7, "wood", 16), (8, "copper-cable", 32)]:
        input_bin(x, 14, item, amount, product="small-electric-pole")
        add("inserter", x, 13, "south")
    output(9, 14, "small-electric-pole", 50)
    for x, item, amount, limit in [(12, "inserter", 120, 450), (16, "transport-belt", 0, 600),
                                   (20, "assembling-machine-1", 12, 8), (24, "electric-mining-drill", 9, 6)]:
        machine(x, 11, item)
        add("long-handed-inserter", x-1, 9, "north")
        add("inserter", x, 9, "north")
        if amount:
            input_bin(x-1, 14, "electronic-circuit", amount, 10 if item == "inserter" else 1, item)
            add("inserter", x-1, 13, "south")
        output(x+1, 14, item, limit, quick=item == "transport-belt")
    return parts, feeds, bins


def layout(wm, near, source):
    template_parts, feeds, bins = template()
    parts = Site(wm).locate(template_parts, near, radius=65, margin=1)
    if not parts:
        raise ValueError("建材区需要约 31×16 格平地")
    supply = [r for r in parts if "inserter" in r["item"] or r.get("recipe")]
    electrify(wm, parts, supply, source)
    inputs = [dict(r, pos=position(parts[r["index"]])) for r in feeds]
    bins = {k: dict(b, pos=position(parts[b["index"]])) for k, b in bins.items()}
    return parts, inputs, bins
