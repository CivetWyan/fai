"""Any direction: designs are made in one canonical frame (bus flows SOUTH, units EAST of it) and then turned /
mirrored onto the world. M maps a canonical vector to a world vector: M*(1,0) = side (where the units are),
M*(0,1) = flow (where the bus goes). 4 flows x 2 sides = 8 frames; det(M) = -1 means mirrored.
Mirroring is fine for belts, arms, splitters, undergrounds and assemblers; fluid machines are handled by
layout.MIRROR (their pipes are laid on the columns that land on the real connections after the flip)."""
import math, json, zlib, base64

VEC = {"north": (0, -1), "east": (1, 0), "south": (0, 1), "west": (-1, 0)}
DIR = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}
NAME = {v: k for k, v in VEC.items()}
CODE = {v: k for k, v in DIR.items()}


class Frame:
    def __init__(s, flow="south", side="east", origin=(0, 0)):
        f, d = VEC[flow], VEC[side]
        if f[0] * d[0] + f[1] * d[1] != 0:
            raise ValueError(f"the units must be beside the bus: side {side} is along its flow {flow}")
        s.flow, s.side = flow, side
        s.m = ((d[0], f[0]), (d[1], f[1]))
        s.det = d[0] * f[1] - f[0] * d[1]
        s.o = (int(math.floor(origin[0])), int(math.floor(origin[1])))

    @property
    def mirrored(s): return s.det < 0

    def vec(s, v):                       # canonical vector -> world
        (a, b), (c, d) = s.m
        return (a * v[0] + b * v[1], c * v[0] + d * v[1])

    def inv(s, v):                       # world vector -> canonical (M is orthogonal: inverse = transpose)
        (a, b), (c, d) = s.m
        return (a * v[0] + c * v[1], b * v[0] + d * v[1])

    def point(s, x, y):                  # canonical point (entity centre) -> world
        X, Y = s.vec((x, y)); return (X + s.o[0], Y + s.o[1])

    def tile(s, t):                      # canonical tile -> world tile
        X, Y = s.point(t[0] + .5, t[1] + .5); return [int(math.floor(X)), int(math.floor(Y))]

    def tile_in(s, t):                   # world tile -> canonical tile
        x, y = s.inv((t[0] + .5 - s.o[0], t[1] + .5 - s.o[1])); return [int(math.floor(x)), int(math.floor(y))]

    def dir(s, d):                       # 16-way direction code (0/4/8/12) -> world code
        if d not in DIR: return d
        return CODE[s.vec(DIR[d])]

    def name(s, n):                      # 'north'/'east'... lane or flow names
        return NAME[s.vec(VEC[n])] if n in VEC else n


def frame_for_bus(bus, origin):
    """the frame of an existing bus given in world tiles: lanes {"item", "flow", "x" (north/south) or "y" (east/west),
    "from", "to"}; old form {"item", "x", "y_from", "y_to"} = flows south. The units go on the side of the origin."""
    lanes = [dict(l) for l in bus.get("lanes", [])]
    for l in lanes:
        if "flow" not in l: l.update(flow="south", **({"from": l["y_from"], "to": l["y_to"]} if "y_from" in l else {}))
    flows = {l["flow"] for l in lanes}
    if len(flows) != 1:
        raise ValueError(f"bus lanes flow different ways {sorted(flows)}: give only the lanes of the stretch the units sit beside")
    flow = flows.pop()
    vertical = flow in ("north", "south")
    k = "x" if vertical else "y"
    lines = [l[k] for l in lanes]
    oc = origin[0] if vertical else origin[1]
    if oc > max(lines): side = "east" if vertical else "south"
    elif oc < min(lines): side = "west" if vertical else "north"
    else: raise ValueError("the origin must be beside the bus (not between its lanes)")
    fr = Frame(flow, side, origin)
    canon = []
    for l in lanes:
        a = (l[k], l["from"]) if vertical else (l["from"], l[k])
        c = (l[k], l["to"]) if vertical else (l["to"], l[k])
        ta, tc = fr.tile_in(a), fr.tile_in(c)
        canon.append({"item": l["item"], "x": ta[0], "y_from": min(ta[1], tc[1]), "y_to": max(ta[1], tc[1]),
                      "fluid": bool(l.get("fluid")), "pipes": [fr.tile_in(t) for t in l.get("pipes", [])]})
    return fr, {"lanes": canon, "blocked": [fr.tile_in(t) for t in bus.get("blocked", [])],
                "metered_items": list(bus.get("metered_items", []))}


def apply(fr, d):
    """turn a canonical design (fb.make output) into world coordinates"""
    for key in ("heat_inlets", "heat_blocked"):
        if d.get(key):
            d[key] = [fr.tile(t) for t in d[key]]
    d["place"] = [{**e, "x": fr.point(e["x"], e["y"])[0], "y": fr.point(e["x"], e["y"])[1], "direction": fr.dir(e["direction"])}
                  for e in d.get("place", [])]
    for e in d["place"]:
        if e.get("output_priority") and getattr(fr, "mirrored", False): e["output_priority"] = {"left": "right", "right": "left"}[e["output_priority"]]
        if e.get("circuit"): e["circuit"] = dict(e["circuit"], read_at=[list(fr.point(*q)) for q in e["circuit"]["read_at"]])
        if e.get("copper_to"):
            e["copper_to"] = [list(fr.point(*q)) for q in e["copper_to"]]
    for x in d.get("ports", []):
        bt = x.pop("belt_tile")
        x["pipe" if x.get("fluid") else "belt"] = [c + .5 for c in fr.tile(bt)]
        if "feed_from" in x: x["feed_from"] = [c + .5 for c in fr.tile(x["feed_from"])]
        if "flow" in x: x["flow"] = fr.dir(x["flow"]) if isinstance(x["flow"], int) else fr.name(x["flow"])
        if x.get("lane") in VEC: x["lane"] = fr.name(x["lane"])
    if d.get("bus"):
        out = []
        for l in d["bus"]["lanes"]:
            a, c = fr.tile([l["x"], l["y_from"]]), fr.tile([l["x"], l["y_to"]])
            vertical = fr.flow in ("north", "south")
            out.append({**{k: v for k, v in l.items() if k not in ("x", "y_from", "y_to")}, "flow": fr.flow,
                        ("x" if vertical else "y"): a[0] if vertical else a[1],
                        "from": min(a[1], c[1]) if vertical else min(a[0], c[0]), "to": max(a[1], c[1]) if vertical else max(a[0], c[0])})
        d["bus"] = {"flow": fr.flow, "units_side": fr.side, "lanes": out}
    if d.get("blueprint"):
        d["blueprint"] = _bp(fr, d["blueprint"])
    if d.get("place"):
        xs = [e["x"] for e in d["place"]]; ys = [e["y"] for e in d["place"]]
        d["footprint"] = [math.floor(min(xs)) - 1, math.floor(min(ys)) - 1, math.ceil(max(xs)) + 1, math.ceil(max(ys)) + 1]
    d["frame"] = {"bus_flow": fr.flow, "units_side": fr.side, "mirrored": fr.mirrored}
    return d


def _bp(fr, s):
    js = json.loads(zlib.decompress(base64.b64decode(s[1:])))
    for e in js["blueprint"]["entities"]:
        X, Y = fr.vec((e["position"]["x"], e["position"]["y"]))
        e["position"] = {"x": X, "y": Y}
        if e.get("output_priority") and getattr(fr, "mirrored", False): e["output_priority"] = {"left": "right", "right": "left"}[e["output_priority"]]
        d = fr.dir(e.get("direction", 0))
        if d: e["direction"] = d
        else: e.pop("direction", None)
    return "0" + base64.b64encode(zlib.compress(json.dumps(js, separators=(",", ":")).encode(), 9)).decode()
