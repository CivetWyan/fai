"""Navigate an observed floe and cross only as much ocean as the project needs."""
import heapq
import math

from faiThink.planners.aquilo import ICEBERGS
from faiThink.planners.cryogenics import choose, vents
from faiThink.skills.base import DELTAS, Step, walk
from faiThink.skills.frontier import harvest, reachable, samples
from faiThink.skills.paving import OCEAN, coverage, ground


def shore_walk(wm,dist,goal,reason,pid):
    x,y=goal
    while dist[x,y]>wm.cfg["executor"]["walk_segment"]-2:
        x,y=next((x+u,y+v) for u,v in DELTAS.values()
                 if dist.get((x+u,y+v))==dist[x,y]-1)
    return walk(wm,[x+.5,y+.5],reason,.8,pid)


def discover(wm):
    if list(vents(wm)) and (plan:=choose(wm)):
        return plan,None
    dist=reachable(wm)
    sight=wm.local.setdefault("ice_search",{})
    visited=set(map(tuple,wm.local.get("explored",[])))
    visited.update(map(tuple,wm.view["chunks"]))
    targets={}
    for (x,y),d in dist.items():
        if d<6:
            continue
        k=(x//32,y//32)
        if wm.tick-sight.get(str(k),-100000)<18000:
            continue
        if k not in targets or targets[k][0]>d:
            targets[k]=d,(x,y)
    candidates=[]
    for (a,b),(dist_to,t) in targets.items():
        new=sum((a+i,b+j) not in visited for i in range(-2,3) for j in range(-2,3))
        candidates.append((dist_to-20*new,t))
    if not candidates:
        raise ValueError("当前浮冰的可达视野内没有合适的氟气喷口")
    _,goal=min(candidates)
    if dist[goal]<wm.cfg["executor"]["walk_segment"]-1:
        sight[str((goal[0]//32,goal[1]//32))]=wm.tick
    return None,shore_walk(wm,dist,goal,"沿浮冰边缘勘察氟气喷口","aquilo-vent")


def passage(wm,target,dist):
    """Find a walk to the site minimizing ice platforms before walking distance."""
    tx,ty=target
    # Enter the water only at a known coastline. Natural obstacles and
    # buildings are never treated as traversable in a floor plan.
    previous={}
    best={}
    todo=[]
    def push(cell,cost,prev):
        if cell not in best or cost<best[cell]:
            best[cell]=cost
            previous[cell]=prev
            heapq.heappush(todo,(*cost,cell))
    for c,n in dist.items():
        x,y=c
        if any(wm.tile((x+a,y+b))=="w" for a,b in DELTAS.values()):
            push(c,(0,n),None)
    while todo:
        ice,length,c=heapq.heappop(todo)
        if best[c]!=(ice,length):
            continue
        x,y=c
        if math.hypot(x+.5-tx,y+.5-ty)<4.5:
            route=[]
            while c is not None:
                if wm.tile(c)=="w":
                    route.append(c)
                c=previous[c]
            return route[::-1]
        for dx,dy in DELTAS.values():
            q=x+dx,y+dy
            if q in dist:
                continue
            what=wm.tile(q)
            if what not in (".","w") or (what=="w" and ground(wm,q) not in OCEAN):
                continue
            push(q,(ice+(what=="w"),length+1),c)
    return []


def prepare(wm,p,step):
    """If necessary build a path to a planned floor tile, one confirmed tile at a time."""
    if not step or step.name!="place_tile":
        return step
    pid=p["id"]
    target=step.expect["pos"]
    if math.dist(target,wm.pos)<=6:
        return step
    dist=reachable(wm)
    edges=[(d,c) for c,d in dist.items() if math.hypot(c[0]+.5-target[0],c[1]+.5-target[1])<5]
    if edges:
        return shore_walk(wm,dist,min(edges)[1],"靠近冰面施工点",pid)
    path=passage(wm,target,dist)
    if not path:
        raise ValueError("施工点和可达海岸之间的地形尚未打通")
    if wm.stock["ice-platform"]<len(path):
        return harvest(wm,ICEBERGS,pid,"采集用于跨海的冰平台")
    x,y=path[0]
    if (x,y) not in coverage(p):
        p.setdefault("paving",[]).append([x,y])
        p.setdefault("access",[]).append([x,y])
    target=[x+.5,y+.5]
    if math.dist(wm.pos,target)>6:
        point=min((d,c) for c,d in dist.items() if math.dist(c,(x,y))<=2)[1]
        return shore_walk(wm,dist,point,"到达冰桥施工端",pid)
    return Step("place_tile",dict(item="ice-platform",x=x+.5,y=y+.5,size=1),
                dict(kind="floor",pos=target),pid,"从近岸延伸冰平台")


def clear_site(wm,p):
    if p.get("cleared"):
        return
    cells=coverage(p)
    if not all(wm.visible(c) for c in cells):
        return walk(wm,p["well"],"勘查低温工地",project=p["id"])
    obstacles=[]
    for name,pos in samples(wm,ICEBERGS):
        dx,dy=(2.35,1.75) if name.endswith("-huge") else (1.5,1.25)
        if any(abs(x+.5-pos[0])<dx and abs(y+.5-pos[1])<dy for x,y in cells):
            obstacles.append((math.dist(wm.pos,pos),name,pos))
    if not obstacles:
        p["cleared"]=wm.tick
        return
    distance,name,pos=min(obstacles)
    if distance>5.5:
        proxy=Step("place_tile",{},dict(pos=pos))
        step=prepare(wm,p,proxy)
        if step is not proxy:
            return step
    return Step("mine",dict(target=pos,count=1,timeout=60,exact_natural=name),
                dict(kind="clear",pos=pos,natural=name),p["id"],"清理低温车间占地上的浮冰")
