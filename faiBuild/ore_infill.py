"""Extend a reserved solid-mineral row over an observed seam without moving its trunk.

Tile inputs are integer cell coordinates. The returned parts are centred on
tiles like the rest of a district. Callers still have to wire and audit them.
"""
from math import floor

V={"north":(0,-1),"east":(1,0),"south":(0,1),"west":(-1,0)}
FACE={xy:k for k,xy in V.items()}
DRILL="electric-mining-drill"
BELT="transport-belt"


def square(pt,r):
    x,y=pt
    return {(i,j) for i in range(x-r,x+r+1) for j in range(y-r,y+r+1)}


def extend(rows,ore,tiles,free,excluded=(),*,max_drills=15):
    """Fill the other face and a parallel row, keeping a pole aisle.

    Only a single straight, one-material outlet is eligible. Each new
    drill needs additional deposits and a verified 3x3 footprint. Feed
    the end of the second belt into a straight side of the original belt.
    """
    def tile(row):
        return floor(row["x"]),floor(row["y"])
    drills=[r for r in rows if r["item"]==DRILL]
    if not drills or len(drills)>=max_drills or ore not in ("iron-ore","copper-ore","stone","coal"):
        return []
    name=drills[0].get("ore_outlet")
    direction=drills[0].get("direction")
    if not name or direction not in V or any(
            r.get("section")!=ore or r.get("ore_outlet")!=name or r.get("direction")!=direction
            for r in drills):
        return []
    u,v=V[direction]
    x,y=tile(drills[0])
    x+=2*u
    y+=2*v
    lane={tile(r):r.get("direction") for r in rows if r["item"]==BELT
          and r.get("ore_outlet")==name and r.get("section")==ore}
    belt=lane.get((x,y))
    if belt not in V:
        return []
    a,b=V[belt]
    if u*a+v*b:
        return []
    def at(i,j):
        return x+i*a+j*u,y+i*b+j*v
    fingers=[]
    free=set(free)-set(lane)
    available=set(tiles)
    for r in drills:
        rx,ry=tile(r)
        index=(rx-x)*a+(ry-y)*b
        if at(index,-2)!=(rx,ry):
            return []
        fingers.append(index)
        free-=square((rx,ry),1)
        available-=square((rx,ry),2)
    if not available:
        return []
    lo,hi=min(fingers),max(fingers)
    if any(lane.get(at(i,0))!=belt for i in range(lo,hi+1)):
        return []
    forbidden=set(excluded)
    added=[]
    def part(item,pos,face):
        return dict(item=item,x=pos[0]+.5,y=pos[1]+.5,direction=face,
                    section=ore,ore_outlet=name)
    def grow(depth,face):
        nonlocal free,available
        result=[]
        for i in sorted(fingers):
            if len(drills)+len(added)+len(result)>=max_drills:
                break
            q=at(i,depth)
            reach=square(q,2)
            if (not reach&available or reach&forbidden or not square(q,1)<=free):
                continue
            result.append((i,part(DRILL,q,face)))
            free-=square(q,1)
            available-=reach
        return result
    back=FACE[-u,-v]
    added.extend(r for _,r in grow(2,back))
    if not available:
        return added
    extra=grow(6,direction)
    if extra:
        start=extra[0][0]
        for k in range(hi+2,hi+6):
            # Do not take a corner or the bare end of a pre-existing line.
            if any(lane.get(at(i,0))!=belt for i in range(hi,k+1)):
                break
            trunk=[part(BELT,at(k,j),back) for j in range(1,9)]
            trunk.extend(part(BELT,at(i,8),belt) for i in range(start,k))
            if all(tile(r) in free for r in trunk):
                for r in trunk:
                    r["material"]=ore
                return added+trunk+[r for _,r in extra]
    return added
