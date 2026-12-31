"""Geometry shared by the miner and the generator: entity footprints, inserter pickup/drop tiles, belt flow."""
import json, math, os
from functools import lru_cache
HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "data", "gamedata.json"), encoding="utf-8") as data_file:
    GD = json.load(data_file)
ENT = GD["entities"]
VEC = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}
MACHINE_TYPES = ("assembling-machine", "furnace", "rocket-silo")
BELT_TYPES = ("transport-belt", "underground-belt", "splitter", "loader", "loader-1x1", "linked-belt")


def etype(name):
    return (ENT.get(name) or {}).get("type")


@lru_cache(maxsize=4096)
def size(name, d=0):
    # The land anchor occupies one tile. Its fluid intake overhangs the shore.
    if name=="offshore-pump":return 1,1
    e = ENT.get(name)
    if not e or not e.get("collision_box"):
        return 1, 1
    # Cliff prototypes can include an orientation after the two corners.
    # Their placed footprint comes from the live box in survey.footprint.
    (x1, y1), (x2, y2) = e["collision_box"][:2]
    w, h = max(1, math.ceil(x2 - x1 - 0.01)), max(1, math.ceil(y2 - y1 - 0.01))
    if d in (4, 12):
        w, h = h, w
    return w, h


def tiles(e):
    w, h = size(e["n"], e.get("d", 0))
    x0, y0 = math.floor(e["x"] - w / 2 + 0.001), math.floor(e["y"] - h / 2 + 0.001)
    return [(x0 + i, y0 + j) for i in range(w) for j in range(h)]


def grid(ents):
    g = {}
    for i, e in enumerate(ents):
        for t in tiles(e):
            g[t] = i
    return g


# The direction of an inserter in a blueprint: PICK_SIGN = +1 means the direction vector points to the pickup tile.
# Determined from the corpus (probe_inserter_sign), not from memory.
PICK_SIGN = 1   # corpus: 4881 producer->consumer direct insertions agree, 20 disagree


def inserter_ends(e, sign=None):
    sign = PICK_SIGN if sign is None else sign
    vx, vy = VEC.get(e["d"] - e["d"] % 4, (0, -1))
    k = 2 if e["n"] == "long-handed-inserter" else 1
    tx, ty = math.floor(e["x"]), math.floor(e["y"])
    pick = (tx + sign * k * vx, ty + sign * k * vy)
    drop = (tx - sign * k * vx, ty - sign * k * vy)
    return pick, drop


# Fluid connections of machines, from the prototypes (data/fluidboxes.json, read on the test server):
# per fluidbox: positions[] indexed by entity direction N,E,S,W (offset from the machine centre),
# connection direction given for north orientation and rotated with the entity.
with open(os.path.join(HERE, "data", "fluidboxes.json"), encoding="utf-8") as fluid_file:
    FB = json.load(fluid_file)


# The trimmed gamedata export drops fluidbox_index. Read nonzero pins from
# the 2.1.26 runtime (prototypes.recipe ingredients / products). Indices
# are one-based *within each role*, before any rotation or reflection.
FLUID_PINS = {
    "basic-oil-processing": {"input": {"crude-oil": 2}, "output": {"petroleum-gas": 3}},
    "simple-coal-liquefaction": {"output": {"heavy-oil": 1}},
}


def fluid_groups(boxes, default, recipe, role):
    """Map a recipe's explicit fluidbox_index to the machine's absolute box ID."""
    rows = GD["recipes"][recipe]["ingredients" if role == "input" else "results"]
    fluids = [r for r in rows if r["type"] == "fluid"]
    pinned = FLUID_PINS.get(recipe, {}).get(role, {})
    ordered = sorted(boxes)
    groups = list(default)
    for j, rec in enumerate(fluids):
        index = rec.get("fluidbox_index") or pinned.get(rec["name"])
        if index:
            if not 1 <= index <= len(ordered):
                raise ValueError(f"{recipe} requires {role} fluid box {index}")
            groups[j] = [ordered[index - 1]]
    return groups


def fluid_conns(name, d=0):
    """[{index, ptype, side (0 N/4 E/8 S/12 W), col (tile x from the machine's left), row (tile y from its top)}]"""
    out = []
    w, h = size(name, d)
    for fb in FB.get(name, []):
        for c in fb["conns"]:
            if c.get("type", "normal") != "normal": continue
            p = c["pos"][d // 4]
            out.append({"index": fb["index"], "ptype": fb["ptype"], "side": (c["dir"] + d) % 16,
                        "col": int(p["x"] + (w - 1) / 2), "row": int(p["y"] + (h - 1) / 2)})
    return out
