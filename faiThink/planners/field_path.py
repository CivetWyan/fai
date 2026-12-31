"""Waypoints through previously observed chunks for long trips and utility lines."""
from functools import lru_cache
import heapq
from math import dist, floor, hypot


def clearance(start, end, pt):
    x,y=start
    u,v=end[0]-x,end[1]-y
    a,b=pt[0]-x,pt[1]-y
    t=min(1,max(0,(a*u+b*v)/max(1,u*u+v*v)))
    return hypot(a-u*t,b-v*t)


def hazards(wm):
    points={tuple(q["pos"]) for q in wm.local.get("nests",{}).values()}
    points.update(tuple(q["pos"]) for q in wm.local.get("dangers",())
                  if 0<=wm.tick-q["tick"]<wm.cfg["reflex"]["danger_ticks"])
    return tuple(sorted(points))


def observe_shore(local,view):
    """Record water on the same 16-tile cells as the field router, only on seen land."""
    grid=view.get("grid")
    if not grid or not view.get("chunks"):
        return
    cells=set(map(tuple,local.get("lake_cells",())))
    left,top=view["origin"]
    for i,j in view["chunks"]:
        for x in (2*i,2*i+1):
            a=16*x-left
            if a<0 or a+16>len(grid[0]):
                continue
            for y in (2*j,2*j+1):
                b=16*y-top
                if b<0 or b+16>len(grid):
                    continue
                # Boundary cells may be passable. Do not permanently close a
                # shoreline, a narrow land bridge, or a newly landfilled crossing.
                water=sum(row.count("w",a,a+16) for row in grid[b:b+16])
                if water>=144:
                    cells.add((x,y))
                else:
                    cells.discard((x,y))
    if cells or local.get("lake_cells"):
        local["lake_cells"]=[list(p) for p in sorted(cells)]


def crosses_water(a,b,lakes):
    if not lakes:
        return False
    initial=(floor(a[0]/16),floor(a[1]/16))
    last=(floor(b[0]/16),floor(b[1]/16))
    n=max(1,int(dist(a,b)/6)+1)
    for k in range(1,n):
        p=(floor((a[0]+(b[0]-a[0])*k/n)/16),floor((a[1]+(b[1]-a[1])*k/n)/16))
        if p not in (initial,last) and p in lakes:
            return True
    return False


def corridor(wm, start, target, stride):
    """Return a direction change only. Walk and construction still check live land."""
    threats=hazards(wm)
    # A massed wave can extend well beyond the nest's own exclusion radius.
    # Only use live positions for this leg. Never mark units as permanent nests.
    if not wm.local.get("sortie"):
        enemies=[e[2:4] for e in wm.view.get("enemies",()) if e[1]=="unit"]
        if len(enemies)>=8:
            groups={}
            for x,y in enemies:
                groups.setdefault((floor(x/16),floor(y/16)),[]).append((x,y))
            threats+=tuple((sum(x for x,y in g)/len(g),sum(y for x,y in g)/len(g))
                           for g in groups.values() if len(g)>=5)
    start,target=tuple(start),tuple(target)
    if dist(start,target)<stride:
        return
    lakes=frozenset(map(tuple,wm.local.get("lake_cells",())))
    if all(clearance(start,target,pt)>=58 for pt in threats) and not crosses_water(start,target,lakes):
        return
    # Reuse a pole route while the character approaches the proposed span.
    known=frozenset(map(tuple,wm.local.get("explored",())))
    if not known:
        return
    path=route(start,target,known,threats,lakes)
    if not path:
        return
    return path[0] if path[0]!=target else None


@lru_cache(maxsize=8)
def route(start,target,known,threats,lakes=frozenset()):
    """A* on 16-tile centres. A diagonal cannot cut a nest's exclusion disk."""
    def chunk(p):
        return floor(p[0]/32),floor(p[1]/32)

    # Endpoints can already lie near danger. Do not move closer than the
    # nearer endpoint. Drop the outer margin only when no wider route exists.
    wide=None
    for radius in (64,58,50,36):
        # A view boundary can hide a group of biters on every second
        # step. Do not reverse course for a map-wide loop if a corridor
        # satisfying the same clearance as direct walks is much shorter.
        if wide and radius<58:
            return wide
        limits=[(q,min(radius,dist(start,q),dist(target,q))) for q in threats]
        @lru_cache(maxsize=1024)
        def adjacent(x,y):
            # Short edges start within 23 tiles of the centre of this chunk.
            return [(q,r) for q,r in limits if dist(q,(32*x+16,32*y+16))<r+56]
        def safe(a,b):
            risks=adjacent(*chunk(a)) if dist(a,b)<=32 else limits
            return (not crosses_water(a,b,lakes)
                    and all(clearance(a,b,q)>=r-.01 for q,r in risks))
        if safe(start,target):
            return (target,)
        def neighbors(a):
            if dist(a,target)<32 and safe(a,target):
                yield target
            x,y=[16*floor(v/16)+8 for v in a]
            for i in (-16,0,16):
                for j in (-16,0,16):
                    b=x+i,y+j
                    if b==a or chunk(b) not in known or (floor(b[0]/16),floor(b[1]/16)) in lakes:
                        continue
                    if safe(a,b):
                        yield b

        todo=[(0,0,start)]
        best={start:0}
        parent={}
        while todo:
            _,cost,a=heapq.heappop(todo)
            if cost>best[a]:
                continue
            if a==target:
                path=[]
                while a!=start:
                    path.append(a)
                    a=parent[a]
                # Skip redundant bends within the first few steps only.
                path.reverse()
                while len(path)>1 and dist(start,path[0])<36 and safe(start,path[1]):
                    path.pop(0)
                length=sum(dist(x,y) for x,y in zip([start]+path,path))
                if radius==64 and length>max(dist(start,target)*1.8,dist(start,target)+80):
                    wide=tuple(path)
                    break
                if wide and length>=.8*sum(dist(x,y) for x,y in zip((start,)+wide,wide)):
                    return wide
                return tuple(path)
            for b in neighbors(a):
                d=cost+dist(a,b)
                if best.get(b,float("inf"))<=d:
                    continue
                best[b]=d
                parent[b]=a
                heapq.heappush(todo,(d+dist(b,target),d,b))
    return ()
