"""Shared rail coordinates. Legacy terminal offsets are used only to read old receipts."""
from functools import lru_cache

from faiThink.io.faibuild import FaiBuild
from faiThink.skills.base import DELTAS,part


def face(dx, dy):
    return next(k for k, v in DELTAS.items() if (dx, dy) == v)


@lru_cache(maxsize=4)
def geometry(dx, dy):
    # The elevated bridge in shuttle.design is not needed on flat land. Use its
    # two terminal orientations, loading offsets and 1-1-1 rolling-stock spacing.
    fb = FaiBuild()
    out = []
    for i, j, loading in ((dx, dy, True), (-dx, -dy, False)):
        rows, _, cars = fb._call("shuttle", "_terminal", (i, j), [24*i,24*j],
                                 loading, "faiThink", "nauvis", "iron-ore", 1,
                                 "transport-belt", "fast-inserter", "coal")
        stop = next(d for d in rows if d["item"] == "train-stop")
        out.append(part("train-stop", stop["x"], stop["y"], stop["direction"]))
        if loading:
            rolling = cars
    return out, rolling


def point(origin, heading, u, v=0):
    x, y = origin
    dx, dy = heading
    return [x+u*dx-v*dy, y+u*dy+v*dx]


def design(wm, source=None, ores=("iron-ore","coal","copper-ore","stone")):
    from faiThink.planners.rail_haul import trial
    return trial(wm,source,ores)
