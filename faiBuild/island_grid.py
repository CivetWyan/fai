"""On-shore storage for an independent Fulgora network. Strike rate is never guaranteed."""
from collections import Counter
import math

import district
import industry as I
import storm_grid
import tech
import yard


REACH={"small-electric-pole":7.5,"medium-electric-pole":9,"big-electric-pole":30,"substation":18}


def _free_centres(land):
    """A two-tile square has an integer centre on both axes."""
    return {(x+1,y+1) for x,y in land if (x+1,y)in land and (x,y+1)in land and (x+1,y+1)in land}


def _substation(bank,rows,access,free,want,anchor,device):
    centres=_free_centres(free)
    poles={(e["x"],e["y"]):e for e in rows+bank if e["item"]in REACH}
    degree=Counter()
    for p,e in poles.items():
        for q in e.get("copper_to",[]):
            degree[p]+=1
            degree[tuple(q)]+=1
    # Each bank connects directly to an existing pole on this shore.
    # Count both endpoints of every wire, including those in the base plan.
    parents={}
    for p,e in sorted(poles.items()):
        if degree[p]>=5:continue
        reach=min(REACH[e["item"]],REACH[anchor])
        x,y=p
        for a in range(math.ceil(x-reach),math.floor(x+reach)+1):
            for b in range(math.ceil(y-reach),math.floor(y+reach)+1):
                if anchor=="substation":
                    if (a,b)not in centres:continue
                    c=(a,b)
                else:
                    if (a,b)not in free:continue
                    c=(a+.5,b+.5)
                dist=math.dist(c,p)
                if dist>reach:continue
                rank=dist,degree[p],p
                if c not in parents or rank<parents[c]:parents[c]=rank
    if not parents:raise ValueError("没有可用于储能的接电位置，请增加近岸陆地或缩小续航目标。")
    # Pack adjacent 2x2 cells on the substation lattice. Try several
    # offsets on a 7x7 medium-pole square while leaving its centre empty.
    if anchor=="substation":
        patterns=[[(a,b)for a in range(-8,9,2)for b in range(-8,9,2)if a or b]]
    else:
        patterns=[[(a+.5,b+.5)for a in range(v-3,v+3,2)for b in range(w-3,w+3,2)
                   if abs(a+.5)>1 or abs(b+.5)>1]for v in (0,1)for w in (0,1)]
    best=None
    for c,(length,usage,p)in parents.items():
        x,y=c
        for pattern in patterns:
            spots=[(x+a,y+b)for a,b in pattern if (x+a,y+b)in centres]
            if len(spots)<2:continue
            rank=(-min(len(spots),want+1),length,usage,c,p)
            if best is None or rank<best[0]:best=(rank,c,p,spots)
    if not best:raise ValueError("站台附近缺少能同时摆放避雷设施和蓄电池的完整地块。")
    _,c,p,spots=best
    x,y=c
    name=device
    # Keep the shortest-radius rod close to the centre. A larger
    # collector can occupy an outer cell to widen the catchment.
    existing=[(e["x"],e["y"])for e in rows+bank if e["item"]in storm_grid.RANGE]
    def spread(t):return min((math.dist(t,u)for u in existing),default=0)
    if name=="lightning-collector":rod=min(spots,key=lambda t:(-spread(t),math.dist(t,c),t))
    else:rod=min(spots,key=lambda t:(math.dist(t,c),-spread(t),t))
    spots.remove(rod)
    chosen=sorted(spots,key=lambda t:(max(abs(t[0]-x),abs(t[1]-y)),math.dist(t,c),t))[:want]
    def add(item,where):
        e=dict(item=item,x=where[0],y=where[1],direction="north",block="storm_bank")
        tiles=set(yard.tiles(e))
        if not tiles<=free or not tiles.isdisjoint(access):raise ValueError("储能设备占用了受保护格。")
        free.difference_update(tiles)
        bank.append(e)
    add(anchor,c)
    add(name,rod if name=="lightning-collector"else (rod[0]-.5,rod[1]-.5))
    for t in chosen:add("accumulator",t)
    poles[p].setdefault("copper_to",[]).append(list(c))
    return len(chosen),(p,c)


def install(rows,ports,mask,quiet,researched):
    """Add one or more banks without spanning another island's grid."""
    quiet=I.required(quiet,"无雷时长",hi=7200)
    valid=tech.Tech(researched)
    pole=next((n for n in ("substation","medium-electric-pole")if valid.entity(n)),None)
    device=next((n for n in ("lightning-collector","lightning-rod")if valid.entity(n)),None)
    if not valid.entity("accumulator") or not pole or not device:
        raise ValueError("雷电供能需要蓄电池、避雷设施及配套电杆科技。")
    peak=I.power_draw(rows)["peak_mw"]
    desired=math.ceil(max(peak*quiet/5,peak/.3))
    if not 0<desired<=800:raise ValueError("储能规模超出单岸容量，请分区或调整无雷时长。")
    access=set().union(*(district._access(p) for p in ports))
    free=mask-access-{t for e in rows for t in yard.tiles(e)}
    bank=[]
    links=[]
    remaining=desired
    while remaining:
        n,wire=_substation(bank,rows,access,free,remaining,pole,device)
        remaining-=n
        links.append(wire)
    extra,coverage=storm_grid.cover(rows+bank,ports,mask,researched)
    if coverage["uncovered"]:raise ValueError("储能区、装卸设备或接口缺少避雷覆盖。")
    bank.extend(extra)
    # Count a collector as connected only if at least one of its occupied
    # cells is supplied. A disconnected rod can still protect equipment.
    field=storm_grid._network(rows+bank)
    if any(not set(yard.tiles(e))&field for e in bank if e["item"]=="accumulator"):
        raise ValueError("有蓄电池在本岸电网之外。")
    supplies=Counter(e["item"]for e in rows+bank if e["item"]in storm_grid.RANGE and set(yard.tiles(e))&field)
    if not supplies:raise ValueError("这一岸没有接入电网的避雷设施。")
    assert I.power_draw(rows+bank)["peak_mw"]==peak
    report=dict(peak_mw=peak,quiet_seconds=quiet,accumulators=desired,storage_mj=5*desired,
                charge_mw=round(.3*desired,5),discharge_mw=round(.3*desired,5),
                from_full_s=round(5*desired/peak,4),banks=len(links),connected=dict(supplies),
                coverage=coverage,capacity_guaranteed=False)
    return bank,links,report
