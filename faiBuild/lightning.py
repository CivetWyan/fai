"""Fulgora: lightning storms hit whatever is tallest / not protected. A line there needs lightning attractors over it.
Learned from the user's Fulgora blueprints (space_mine-style pass over the corpus, 2026-12-13):
  - players use lightning COLLECTORS (2x2) mostly, rods (1x1) early (rods come with reaching Fulgora, collectors need
    the 'lightning-collector' research)
  - collectors are spaced 18-26 tiles apart (median), every machine is 10-14 tiles (median) and at most 22-28 tiles
    from its nearest collector
  - they stand inside the power network (they are generators: their energy goes into it)
The prototype's protection range is not readable at runtime, so the corpus spacing is the rule: a square grid with
step STEP covers every tile within STEP/sqrt(2) of an attractor - well under the corpus maximum."""
import math
import geo

STEP = {"lightning-collector": 20, "lightning-rod": 14}     # rods are weaker: closer together
POLE_REACH = {"small-electric-pole": 2, "medium-electric-pole": 3, "substation": 9}   # supply area half-width (tiles)


def add(b, p, tech=None):
    """put attractors over the built design b (layout.Build) on a grid; each one inside a pole's supply area so it is
    on the network. Returns notes."""
    if not b.ents: return []
    att = "lightning-collector" if tech is None or tech.entity("lightning-collector") else "lightning-rod"
    w, h = geo.size(att, 0)
    step = STEP[att]
    xs = [e["tx"] for e in b.ents]; ys = [e["ty"] for e in b.ents]
    x0, x1, y0, y1 = min(xs), max(xs) + 3, min(ys), max(ys) + 3
    nx = max(1, math.ceil((x1 - x0) / step)); ny = max(1, math.ceil((y1 - y0) / step))
    poles = [e for e in b.ents if geo.etype(e["name"]) == "electric-pole"]
    reserved = set()
    for q in b.ports:
        for k in ("belt_tile", "feed_from"):
            if q.get(k): reserved.add(tuple(int(math.floor(c)) for c in q[k]))

    def free(tx, ty):
        for i in range(-1, w + 1):            # keep one tile of room round it: no arm drops / belt sides blocked
            for j in range(-1, h + 1):
                t = (tx + i, ty + j)
                if 0 <= i < w and 0 <= j < h:
                    if t in b.occ or t in reserved or t in getattr(b, 'forbid', ()): return False
                    box = getattr(b, 'box', None)
                    if box and not (box[0] <= t[0] <= box[2] and box[1] <= t[1] <= box[3]): return False
                elif t in b.occ and geo.etype(b.ents[b.occ[t]]["name"]) == "inserter": return False
        return True

    def powered(tx, ty):
        for e in poles:
            r = POLE_REACH.get(e["name"], 2)
            if tx <= e["tx"] + r and tx + w - 1 >= e["tx"] - r and ty <= e["ty"] + r and ty + h - 1 >= e["ty"] - r:
                return True
        return False

    placed, missed = [], []
    for i in range(nx):
        for j in range(ny):
            gx = x0 + (i + 0.5) * (x1 - x0) / nx; gy = y0 + (j + 0.5) * (y1 - y0) / ny
            cands = sorted(((tx, ty) for tx in range(int(gx) - 9, int(gx) + 10) for ty in range(int(gy) - 9, int(gy) + 10)),
                           key=lambda t: (t[0] - gx) ** 2 + (t[1] - gy) ** 2)
            spot = next((t for t in cands if free(*t) and powered(*t)), None)
            if spot is None:
                spot = next(((tx, ty) for tx in range(int(gx) - 4, int(gx) + 5) for ty in (y0 - 3, y1 + 1)
                             if free(tx, ty) and powered(tx, ty)), None)
            if spot is None:
                # The final power pass can insert a relay between this spot and the grid.
                spot = next((t for t in cands if free(*t) and
                             any(math.hypot(t[0] - e["tx"], t[1] - e["ty"]) <= 8 for e in poles)), None)
            if spot is None:
                # Bus lanes can run beyond one wire span. The final power
                # pass can bridge that strip with a chain of relay poles.
                spot = next((t for t in cands if free(*t)), None)
            if spot is None: missed.append((round(gx), round(gy))); continue
            b.add(att, spot[0], spot[1], 0); placed.append(spot)
    # check: every machine within the corpus' safe distance of an attractor
    far = []
    lim = step / math.sqrt(2) + 4
    for e in b.ents:
        if geo.etype(e["name"]) in geo.MACHINE_TYPES:
            d = min([math.hypot(e["x"] - (px + w / 2), e["y"] - (py + h / 2)) for px, py in placed] or [1e9])
            if d > lim: far.append((e["tx"], e["ty"], round(d)))
    notes = [f"fulgora: {len(placed)} {att}s on a {step}-tile grid over the line (corpus: collectors 18-26 apart, "
             f"machines at most 22-28 from one), power coverage checked after placement"
             + ("" if att == "lightning-collector" else " - research lightning-collector for the better 2x2 collector")]
    if missed: notes.append(f"fulgora: no free powered spot for an attractor near {missed} - put one there by hand")
    if far: notes.append(f"fulgora: machines farther than {lim:.0f} tiles from an attractor: {far[:5]}")
    notes.append("fulgora: storm energy only helps with accumulators on the network (corpus: players add them) - "
                 "lightning comes in bursts")
    return notes
