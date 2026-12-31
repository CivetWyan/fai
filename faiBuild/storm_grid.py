"""Final Fulgora coverage check after placement, routing and pole additions."""
import math

import geo
import tech
import yard

# 2.1.26 lightning-attractor.range_elongation. search_radius=10 concerns
# strike origins. Do not count it towards guaranteed coverage of a building.
RANGE={"lightning-rod":15,"lightning-collector":25}
SUPPLY={"small-electric-pole":2.5,"medium-electric-pole":3.5,"big-electric-pole":2,"substation":9}


def _network(rows):
    cells=set()
    for e in rows:
        reach=SUPPLY.get(e["item"])
        if not reach:continue
        x,y=e["x"],e["y"]
        for i in range(math.ceil(x-reach),math.floor(x+reach)):
            for j in range(math.ceil(y-reach),math.floor(y+reach)):
                cells.add((i,j))
    return cells


def _distance2(a,b):
    return (a[0]-b[0])**2+(a[1]-b[1])**2


def _covers(point,rod):
    return _distance2(point,rod)<=rod[2]**2


def _targets(rows,access):
    goals={(e["x"],e["y"])for e in rows if e["item"]not in RANGE}
    goals.update((x+.5,y+.5) for x,y in access)
    rods=[(e["x"],e["y"],RANGE[e["item"]])for e in rows if e["item"]in RANGE]
    return goals,rods


def inspect(rows,access=()):
    goals,rods=_targets(rows,access)
    missed={p for p in goals if not any(_covers(p,r)for r in rods)}
    return dict(centres=len(goals),attractors=len(rods),uncovered=len(missed),
                first_uncovered=[list(t)for t in sorted(missed)[:16]],radius=RANGE.copy())


def cover(rows,ports,mask,researched):
    """Prefer supplied locations that protect the entire remaining line.
    A detached rod may provide shelter, but never receives power credit.
    """
    from district import _access
    access={t for p in ports for t in _access(p)}
    goals,rods=_targets(rows,access)
    missed={p for p in goals if not any(_covers(p,r)for r in rods)}
    before=len(missed)
    added=[]
    off_grid=0
    if missed:
        valid=tech.Tech(researched)
        available=mask-access-{t for e in rows for t in yard.tiles(e)}
        powered=_network(rows)
        options=[k for k in ("lightning-collector","lightning-rod")if valid.entity(k)]
    while missed and len(added)<256:
        def risk(t):
            return min((_distance2(t,r)-r[2]**2 for r in rods),default=0),t
        # A stable starting cell and a preference for in-grid locations
        # keep the result reproducible across Python hash seeds.
        p=max(sorted(missed),key=risk)
        near=[q for q in sorted(missed)if _distance2(p,q)<=50**2]
        if len(near)>256:near=near[::math.ceil(len(near)/256)]
        best=None
        for name in options:
            w,h=geo.size(name,0)
            r=RANGE[name]
            for a in range(math.floor(p[0]-w/2-r),math.ceil(p[0]-w/2+r)+1):
                for b in range(math.floor(p[1]-h/2-r),math.ceil(p[1]-h/2+r)+1):
                    if (a,b) not in available:continue
                    rod=(a+w/2,b+h/2,r)
                    if not _covers(p,rod):continue
                    cells={(a+i,b+j)for i in range(w)for j in range(h)}
                    if not cells<=available:continue
                    connected=bool(cells&powered)
                    covered=[q for q in near if _covers(q,rod)]
                    rank=(not connected,-len(covered),max((_distance2(rod,q)for q in covered),default=0),
                          _distance2(rod,p),w*h,a,b)
                    if best is None or rank<best[0]:best=rank,name,rod,cells,connected
        if best is None:break
        _,name,rod,cells,connected=best
        x,y,_=rod
        available-=cells
        missed={t for t in missed if not _covers(t,rod)}
        rods.append(rod)
        if not connected:off_grid+=1
        added.append(dict(item=name,x=x,y=y,direction="north",block="storm",duty="storm_cover"))
    report=inspect(rows+added,access)
    report.update(added=len(added),before=before,off_grid_added=off_grid,
                  criteria="按普通品质单座保护半径逐点核对设备中心与预留接口。未计多个半径之间额外覆盖。")
    return added,report



def energize(rows,ports,mask,devices,researched):
    """Wire added collectors to existing poles over protected, surveyed land."""
    from collections import Counter
    from district import _access,relay_path
    if not devices or not tech.Tech(researched).entity("small-electric-pole"):return [],[]
    gear=rows+devices
    _,rods=_targets(gear,())
    access={t for p in ports for t in _access(p)}
    free=mask-access-{t for e in gear for t in yard.tiles(e)}
    # Only add poles that are themselves protected.
    free={(x,y)for x,y in free if any(_covers((x+.5,y+.5),r)for r in rods)}
    poles={(e["x"],e["y"]):e for e in rows if geo.etype(e["item"])=="electric-pole"}
    count=Counter()
    for p,e in poles.items():
        for t in e.get("copper_to",[]):
            count[p]+=1
            count[tuple(t)]+=1
    new=[]
    wires=[]
    for dev in devices:
        if set(yard.tiles(dev))&_network([*rows,*new]):continue
        target=dev["x"],dev["y"]
        choices=sorted((math.dist(p,target),p) for p in poles if count[p]<5)
        best=None
        for limit,p in choices[:12]:
            if best and limit>7.5*best[0][0]+4:break
            x,y=target
            terminals=[(a+.5,b+.5)for a in range(math.floor(x)-2,math.floor(x)+3)
                       for b in range(math.floor(y)-2,math.floor(y)+3)if (a,b)in free]
            for t in sorted(terminals,key=lambda t:(math.dist(t,p),t)):
                if best and math.dist(t,p)>best[0][0]*7.5:continue
                mids=relay_path(p,t,free-{(math.floor(t[0]),math.floor(t[1]))})
                if mids is None:continue
                path=mids+[t]
                score=(len(path),math.dist(t,p),p,t)
                if best is None or score<best[0]:best=score,p,path
        if not best:continue
        _,p,path=best
        for t in path:
            x,y=t
            pole=dict(item="small-electric-pole",x=x,y=y,direction="north",block="storm")
            free.remove((math.floor(x),math.floor(y)))
            poles[t]=pole
            new.append(pole)
            poles[p].setdefault("copper_to",[]).append(list(t))
            wires.append((p,t))
            count[p]+=1
            count[t]+=1
            p=t
    return new,wires
