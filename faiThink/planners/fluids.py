"""Isolated fluid runs on observed tiles, with reciprocal pipe-to-ground pairs."""
import heapq
import math

from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, footprint, part
from faiThink.skills.power import rotate


FACES = tuple(DELTAS)


def tile(pos):
    return tuple(map(math.floor, pos))


def pipe_at(cell, fluid, face=None):
    return part("pipe-to-ground" if face else "pipe", cell[0]+0.5, cell[1]+0.5,
                face or "north", fluid=fluid)


def near(cell):
    x, y = cell
    return {(x+dx, y+dy) for dx, dy in DELTAS.values()}


def avoid_mixing(site, extra, allow=()):
    """Reserve the neighbours of every existing pipe except requested taps."""
    forbidden, tunnels = set(), set()
    for e in site.wm.view["entities"]:
        if e.get("type") in ("pipe", "pipe-to-ground", "storage-tank", "pump", "boiler", "offshore-pump"):
            pt = tile(e["pos"])
            if pt in allow:
                continue
            forbidden.update(near(pt))
            if e["type"] == "pipe-to-ground":
                tunnels.add(pt)
    for e in extra:
        site.busy.update(footprint(e))
        if e["item"] in ("pipe", "pipe-to-ground") and tile((e["x"], e["y"])) not in allow:
            forbidden.update(near(tile((e["x"], e["y"]))))
    return forbidden, tunnels


def link(site, start, end, fluid, forbidden=(), tunnels=(), buried=True, *, attached=False, exits=None, limit=None):
    """Connect two pipes, or choose a reachable exit near the desired endpoint.

    In exit mode only the start is an existing pipe. Non-negative exit penalties
    are added to the distance lower bound so A* can stop at a proven best route.
    """
    start, end = tuple(start), tuple(end)
    def dist(p):
        return abs(p[0]-end[0]) + abs(p[1]-end[1])
    cache = {start:True} if attached else {}
    if attached and exits is None:
        cache[end] = True
    def mouth(p):
        # A buried pipe mouth connects only to the pipe it faces. It can sit
        # beside an unrelated header without connecting to its side.
        if attached and exits is None and p == end:
            return True
        return site.free(p) if attached else open_tile(p)
    def open_tile(p):
        if p not in cache:
            cache[p] = p not in forbidden and site.free(p)
        return cache[p]
    if not open_tile(start) or (exits is None and not open_tile(end)) or max(abs(a-b) for a, b in zip(start, end)) >= 320:
        return []
    best, parents = {start: 0}, {}
    # A combat survey can have dozens of competing positions. A bounded
    # search may prefer a slightly longer pipe to blocking the next reflex.
    scale=0.44 if limit is not None and exits is None else 0.4
    todo = [(dist(start)*scale, 0, start)]
    pick = None
    while todo:
        estimate, cost, pt = heapq.heappop(todo)
        if best[pt] != cost:
            continue
        if exits is not None:
            if pick and estimate > pick[0]:
                break
            if pt in exits:
                option = estimate+exits[pt], pt
                if not pick or option < pick:
                    pick = option
        elif pt == end:
            break
        if limit is not None and len(parents)>=limit:
            return []
        for k, (dx, dy) in enumerate(DELTAS.values()):
            first = pt[0]+dx, pt[1]+dy
            if not mouth(first):
                continue
            for length in ([1, 12, 11, 10, 9, 8, 7, 6, 5, 4] if buried else [1]):
                dest = pt[0]+dx*length, pt[1]+dy*length
                n = cost + (1 if length == 1 else 4.8)
                if best.get(dest, math.inf) <= n or not open_tile(dest):
                    continue
                if length > 1:
                    if (first == end and exits is None) or (not mouth((dest[0]-dx, dest[1]-dy)) or
                            any((pt[0]+dx*i, pt[1]+dy*i) in tunnels for i in range(2, length-1))):
                        continue
                parents[dest] = pt, k, length
                best[dest] = n
                heapq.heappush(todo, (n+dist(dest)*scale, n, dest))
    if exits is not None:
        if not pick:
            return []
        end = pick[1]
    if end not in best:
        return []
    result = [pipe_at(end, fluid)]
    seen, buried_cells = {end}, set()
    pt = end
    while pt != start:
        prev, k, length = parents[pt]
        dx, dy = DELTAS[FACES[k]]
        if length > 1:
            a, b = (pt[0]-dx, pt[1]-dy), (prev[0]+dx, prev[1]+dy)
            if a in seen or b in seen or a in buried_cells or b in buried_cells:
                return []
            span = {(prev[0]+dx*i, prev[1]+dy*i) for i in range(2, length-1)}
            if span & seen:
                return []
            buried_cells.update(span)
            result.extend([pipe_at(a, fluid, FACES[k]), pipe_at(b, fluid, FACES[(k+2)%4])])
            seen.update((a, b))
        if prev in seen:
            return []
        seen.add(prev)
        result.append(pipe_at(prev, fluid))
        pt = prev
    return list(reversed(result))


def shore(site, target, fluid="water"):
    wm = site.wm
    x0, y0 = wm.view["origin"]
    water = {(x0+i, y0+j) for j, row in enumerate(wm.view.get("fluid_grid", []))
             for i, c in enumerate(row) if wm.view.get("fluid_legend", {}).get(c) == fluid}
    choices = []
    for x, y in sorted(water):
        for k in range(4):
            dx, dy = rotate((1, 0), k)
            if (x+dy, y-dx) not in water or (x-dy, y+dx) not in water:
                continue
            a, b = x+dx, y+dy
            port = a+dx, b+dy
            if (not all(site.free((a+dy*i, b-dx*i)) for i in (-1, 0, 1)) or
                    not site.free(port)):
                continue
            pump = part("offshore-pump", a+0.5, b+0.5, FACES[(k+3)%4])
            choices.append((math.dist(target, port), pump, port))
    return sorted(choices, key=lambda row: row[0])


def intake(wm, target, extra, fluid="water", buried=True, *, allow=()):
    site = Site(wm)
    forbidden, tunnels = avoid_mixing(site, extra, allow=allow)
    for _, pump, port in shore(site, target, fluid)[:12]:
        spot = tile((pump["x"], pump["y"]))
        if port in forbidden:
            continue
        site.busy.add(spot)
        try:
            route = link(site, port, target, fluid, forbidden, tunnels, buried)
        finally:
            site.busy.remove(spot)
        if route:
            return [pump, *route]
    return []
