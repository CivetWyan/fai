"""Cover powered equipment and bridge components via a route of buildable poles."""
import heapq
import math

from faiThink.core.registry import position
from faiThink.planners.site_select import Site
from faiThink.skills.base import footprint, part


def bridge(site, source, target, reach):
    """A* over tile centres. Each edge is within the smaller pole's wire reach."""
    start, goal = tuple(source), tuple(target)
    if math.dist(start, goal) <= reach:
        return []
    todo, parent, cost = [(0, start)], {start: None}, {start: 0}
    radius = math.floor(reach)
    offsets = [(dx, dy) for dx in range(-radius, radius+1)
               for dy in range(-radius, radius+1) if 0 < math.hypot(dx, dy) <= reach]
    while todo:
        _, pt = heapq.heappop(todo)
        if math.dist(pt, goal) <= reach:
            path = []
            while pt != start:
                path.append(part("small-electric-pole", *pt))
                pt = parent[pt]
            return list(reversed(path))
        for x, y in offsets:
            q = pt[0]+x, pt[1]+y
            d = cost[pt]+1
            if cost.get(q, math.inf) <= d or not site.free(tuple(map(math.floor, q))):
                continue
            cost[q] = d
            parent[q] = pt
            heapq.heappush(todo, (d+math.dist(q, goal)/reach, q))
    raise ValueError("电线杆路径超出已知地形")


class NoRelayPath(ValueError):
    """No reachable pole advances the line in the observed area."""


def relay_span(site, source, target, reach, trail=(), *, via=None):
    """Select a reachable terminal and its poles together on the observed grid.

    A clear tile on the opposite shore need not be reachable by wire. Search
    outward from the last powered pole and let the route follow the shore if
    no direct span fits. Do not select the previous terminal on a switchback.
    """
    start=tuple(source)
    length=math.dist(start,target)
    if length<=reach:
        return []
    aim=via or target
    step=min(35/max(1,math.dist(start,aim)),1)
    ideal=tuple(a+(b-a)*step for a,b in zip(start,aim))
    r=math.ceil(reach)
    steps=[(i,j) for i in range(-r,r+1) for j in range(-r,r+1)
           if 0<math.hypot(i,j)<=reach]
    # Source can be the integer-centred 2x2 substation. Successors are 1x1.
    def neighbors(q):
        x,y=q
        if x%1==y%1==.5:
            for i,j in steps:
                yield x+i,y+j
        else:
            for i in range(math.floor(x)-r,math.floor(x)+r+1):
                for j in range(math.floor(y)-r,math.floor(y)+r+1):
                    if math.dist((i+.5,j+.5),q)<=reach:
                        yield i+.5,j+.5
    cost={start:0}
    parent={}
    todo=[(0,0,start)]
    free={}
    best=None
    while todo:
        _,n,q=heapq.heappop(todo)
        if n>cost[q]:
            continue
        remaining=math.dist(q,target)
        radial=math.dist(q,start)
        delta=length-remaining if not via else math.dist(start,aim)-math.dist(q,aim)
        error=math.dist(q,ideal)
        if (radial>=12 and delta>=-12 and
                all(math.dist(q,old)>16 for old in trail)):
            # Appending a few ordinary poles is preferable to returning to
            # the same blocked waypoint. A short lateral span is a last resort.
            score=error+.7*n+max(0,20-delta)*1.1
            best=min(best or (score,q),(score,q))
            if error<=2:
                break
        if n>=9:
            continue
        for t in neighbors(q):
            if cost.get(t,99)<=n+1 or math.dist(t,start)>55:
                continue
            if t not in free:
                free[t]=site.free(tuple(map(math.floor,t)))
            if free[t]:
                cost[t]=n+1
                parent[t]=q
                heapq.heappush(todo,(n+1+math.dist(t,ideal)/reach,n+1,t))
    if not best:
        raise NoRelayPath("输电走廊受阻")
    path=[]
    q=best[1]
    while q!=start:
        path.append(part("small-electric-pole",*q))
        q=parent[q]
    return list(reversed(path))


def electrify(wm, parts, powered, source=None, *, forbidden=()):
    site = Site(wm)
    site.busy.update(forbidden)
    cfg = wm.cfg["factory"]
    poles = [position(p) for p in parts if p["item"] in ("small-electric-pole", "medium-electric-pole")]
    for p in parts:
        site.busy.update(footprint(p))
    for row in powered:
        cells = footprint(row)
        def covers(pos):
            return any(max(abs(x+0.5-pos[0]), abs(y+0.5-pos[1])) < cfg["pole_supply"] for x, y in cells)
        if any(covers(p) for p in poles):
            continue
        points = {(x+dx, y+dy) for x, y in cells for dx in range(-2, 3) for dy in range(-2, 3)}
        choices = [(x+0.5, y+0.5) for x, y in sorted(points) if site.free((x, y)) and covers((x+0.5, y+0.5))]
        if not choices:
            raise ValueError("没有空地可供电")
        anchor = (poles or [source or position(row)])[-1]
        p = min(choices, key=lambda a: math.dist(a, anchor))
        poles.append(p)
        site.busy.add(tuple(map(math.floor, p)))
        parts.append(part("small-electric-pole", *p))
    if not poles:
        return parts
    connected = [source] if source else [poles.pop(0)]
    while poles:
        _, a, b = min((math.dist(a, b), tuple(a), tuple(b)) for a in connected for b in poles)
        # New 1x1 poles must sit on half-tile centres even when the source is a 2x2 substation.
        path = list(reversed(bridge(site, b, a, cfg["pole_reach"])))
        for pole in path:
            parts.append(pole)
            site.busy.update(footprint(pole))
            connected.append(position(pole))
        connected.append(b)
        poles = [p for p in poles if tuple(p) != b]
    return parts
