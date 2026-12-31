"""Price ground crossings and active fires on the same observed grid the walker follows."""
from functools import lru_cache
from math import dist, floor, hypot, ceil

GROUND={"straight-rail":34,"half-diagonal-rail":35,"curved-rail-a":36,"curved-rail-b":37}


@lru_cache(None)
def offsets(name,direction):
    """Tile centres within train clearance of a ground segment in entity-local coordinates."""
    from actions_adv import rail_piece_ends
    ends=rail_piece_ends(GROUND[name],0,0,direction)
    if len(ends)!=2:
        return ()
    (x,y),(xx,yy)=(e[0] for e in ends)
    u,v=xx-x, yy-y
    radius=2.6 if name.startswith("curved") else 2.0
    cells=[]
    for i in range(floor(min(x,xx)-radius),ceil(max(x,xx)+radius)):
        for j in range(floor(min(y,yy)-radius),ceil(max(y,yy)+radius)):
            a,b=i+.5-x,j+.5-y
            k=max(0,min(1,(a*u+b*v)/(u*u+v*v)))
            if hypot(a-u*k,b-v*k)<radius:
                cells.append((i,j))
    return tuple(cells)


class GroundCosts(dict):
    """Keep moving walkways separate from the tiles that require yielding."""
    def __init__(self):
        super().__init__()
        self.belts={}


BELT_FLOW={0:(0,-1),4:(1,0),8:(0,1),12:(-1,0)}


def observe(view,surface):
    """Return a penalty map and moving train positions. Elevated decks are walkable below."""
    costs=GroundCosts()
    moving=[]
    if not view or view.get("surface")!=surface or view.get("surface_kind")=="space-platform":
        return costs,moving
    for e in view.get("entities",()):
        if e.get("ghost") or not e.get("pos"):
            continue
        name=e.get("name")
        x,y=e["pos"]
        if (name or "").endswith(("transport-belt","underground-belt")) and e.get("dir") in BELT_FLOW:
            costs.belts[floor(x),floor(y)]=BELT_FLOW[e["dir"]]
        elif name in GROUND:
            # The human walker's path should avoid following a rail even
            # if the engine isn't in vision at the start of the walk.
            for dx,dy in offsets(name,e.get("dir",0)):
                costs.setdefault((floor(x)+dx,floor(y)+dy),14)
        elif e.get("type")=="fire":
            for i in range(floor(x)-4,floor(x)+5):
                for j in range(floor(y)-4,floor(y)+5):
                    if hypot(i+.5-x,j+.5-y)<3.4:
                        costs[i,j]=300
    for row in view.get("trains",()):
        if row.get("pos") and row.get("speed"):
            # The exporter reports kilometres/hour. Include braking
            # margin for an accelerating train and the observation delay.
            moving.append((row["pos"],abs(row["speed"])/3.6,7*row.get("carriages",1)))
    return costs,moving


def hold(start,path,costs,moving):
    """Yield on the safe approach. Never order a pedestrian to stop on a crossing."""
    if not costs or (floor(start[0]),floor(start[1])) in costs:
        return False
    x,y=start
    travelled=0
    for a,b in path:
        length=hypot(a-x,b-y)
        steps=max(1,ceil(length*2))
        for j in range(1,steps+1):
            ahead=travelled+length*j/steps
            if ahead>11:
                return False
            pos=x+(a-x)*j/steps,y+(b-y)*j/steps
            cost=costs.get((floor(pos[0]),floor(pos[1])),0)
            if cost>=300:
                return True
            if cost and any(dist(pos,q)<cars+14+speed*(1.25+ahead/8)
                            for q,speed,cars in moving):
                return True
        travelled+=length
        x,y=a,b
    return False
