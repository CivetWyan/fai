"""Ground chemical blocks. Fluid outlets and inlets are in the 2.1.26 prototype frame."""
import math

from faiThink.core.registry import position
from faiThink.planners.fluids import intake, tile
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site, spiral
from faiThink.skills.base import DELTAS, footprint, part
from faiThink.skills.batch import available
from faiThink.skills.electric import nearest_pole
from faiThink.skills.oil import feed_oil


class Block:
    def __init__(self):
        self.parts = []
        self.feeds, self.bins = [], {}
        self.machines = {}

    def add(self, item, x, y, face="north", **kw):
        self.parts.append(part(item, x+0.5, y+0.5, face, **kw))
        return len(self.parts)-1

    def machine(self, recipe, item, x, y, face="north"):
        self.machines[recipe] = self.add(item, x, y, face, recipe=recipe)

    def pipes(self, fluid, coords):
        for x, y in coords:
            self.add("pipe", x, y, fluid=fluid)

    def feed(self, item, amount, x, y, side, low=1):
        dx, dy = DELTAS[side]
        i = self.add("wooden-chest", x, y)
        self.add("fast-inserter", x-dx, y-dy, side)
        self.feeds.append(dict(index=i, item=item, batch=amount, low=low))

    def output(self, item, x, y, side, recipe=None):
        dx, dy = DELTAS[side]
        i = self.add("wooden-chest", x, y)
        self.add("inserter", x+dx, y+dy, side)
        self.bins[item] = dict(index=i, producer=self.machines[recipe or item])

    def translate(self, x, y):
        return [dict(d, x=d["x"]+x, y=d["y"]+y) for d in self.parts]


def acid():
    b = Block()
    b.machine("sulfuric-acid", "chemical-plant", 0, 0)
    b.feed("sulfur", 150, -3, 0, "west", 5)
    b.feed("iron-plate", 50, -3, 1, "west")
    b.pipes("sulfuric-acid", [(-1,2)] + [(x,3) for x in range(-5,5)])
    b.machine("battery", "chemical-plant", -4, 5)
    b.feed("iron-plate", 100, -7, 4, "west")
    b.feed("copper-plate", 100, -7, 5, "west")
    b.output("battery", -4, 8, "north")
    b.machine("processing-unit", "assembling-machine-2", 4, 5)
    b.feed("electronic-circuit", 240, 7, 4, "east", 20)
    b.feed("advanced-circuit", 28, 7, 5, "east", 2)
    b.output("processing-unit", 4, 8, "north")
    return b, (-1,-2), None


def concrete():
    b = Block()
    b.machine("concrete", "assembling-machine-2", 0, 0)
    b.feed("stone-brick", 150, -3, 0, "west", 5)
    b.feed("iron-ore", 40, -3, 1, "west")
    b.output("concrete", 3, 0, "west")
    return b, (0,-2), None


def refining():
    b = Block()
    b.machine("advanced-oil-processing", "oil-refinery", 0, 0)
    b.pipes("heavy-oil", [(-2,y) for y in (-3,-4,-5)])
    b.machine("lubricant", "chemical-plant", -3, -7, "south")
    b.pipes("lubricant", [(-2,-9), (-2,-10), (-3,-10)])
    b.machine("electric-engine-unit", "assembling-machine-2", -3, -12, "south")
    b.feed("engine-unit", 40, -6, -12, "west")
    b.feed("electronic-circuit", 100, -6, -13, "west", 2)
    b.output("electric-engine-unit", 0, -12, "west")
    b.pipes("light-oil", [(0,-3), (0,-4)] + [(x,-5) for x in range(6)] + [(5,-6),(5,-7)])
    b.machine("solid-fuel-from-light-oil", "chemical-plant", 1, -7, "south")
    b.add("inserter", 3, -8, "west")
    b.machine("rocket-fuel", "assembling-machine-2", 5, -9, "south")
    b.output("rocket-fuel", 8, -9, "west")
    b.pipes("petroleum-gas", [(x,-3) for x in range(2,12)])
    b.machine("solid-fuel-from-petroleum-gas", "chemical-plant", 10, -5, "south")
    b.output("solid-fuel", 13, -5, "west", "solid-fuel-from-petroleum-gas")
    return b, (-1,3), (1,3)


PLANTS = {"acid": acid, "advanced": refining, "concrete": concrete}


def locate(wm, kind, anchor, source=None, tap=None):
    block, water, crude = PLANTS[kind]()
    if not all(available(wm, recipe) for recipe in block.machines):
        return None
    site = Site(wm)
    ax, ay = tile(anchor)
    if not wm.view.get("fluid_legend"):
        return None
    footprint_tiles = {t for d in block.parts for t in footprint(d)}
    if len(footprint_tiles) != sum(len(footprint(d)) for d in block.parts):
        raise ValueError("化工设备占地重叠")
    options = 0
    for dx, dy in spiral(52):
        x, y = ax+dx, ay+dy
        goal = x+water[0], y+water[1]
        if not site.free(goal) or not all(site.free((x+i,y+j)) for i,j in footprint_tiles):
            continue
        rows = block.translate(x,y)
        options += 1
        if options > 18:
            break
        power = source or nearest_pole(wm, [x,y])
        if not power or not wm.visible(power):
            continue
        if crude:
            if not tap:
                return None
            route = feed_oil(wm, rows, tap, (x+crude[0],y+crude[1]))
            if route is None:
                continue
            rows.extend(route)
        line = intake(wm, goal, rows, buried=available(wm, "pipe-to-ground"))
        if not line:
            continue
        rows.extend(line)
        powered = [d for d in rows if d.get("recipe") or "inserter" in d["item"]]
        electrify(wm, rows, powered, power)
        if not site.fits(rows):
            continue
        inputs = [dict(a, pos=position(rows[a["index"]])) for a in block.feeds]
        bins = {name: dict(v, pos=position(rows[v["index"]]), machine=position(rows[v["producer"]]))
                for name,v in block.bins.items()}
        return rows, inputs, bins
    raise ValueError(f"{kind} 工地缺少电力、独立管道或岸线")
