"""Search dry rail terminals and the full bridge together, on an odd world grid."""
from functools import lru_cache
import heapq

import industry as I
import rail
import terrain


FACES={"standard":(False,False),"load":(True,False),"drop":(False,True),"both":(True,True)}


def footprint(world,direction,loading,wagons,mirror,fuel_station="load"):
    import shuttle
    # The real terminal generator fixes the stop on the correct side of
    # the line, so the other side cannot be inferred by just negating y.
    rows,ports,_=shuttle._terminal(direction,(1,1),loading,"station",world,"ore",wagons,
                                  "transport-belt","bulk-inserter","coal",mirror,loading==(fuel_station=="load"))
    pads={t for e in rows for t in shuttle._tiles(e)}
    pads.update(t for p in ports for t in shuttle._access(p))
    return frozenset((x-1,y-1)for x,y in pads)


def _pads(rows,origin,mask):
    """Erode the dry mask by a station shape, keeping odd world centres."""
    x0,y0=origin
    height=len(rows)
    for y in range(y0+(1-y0%2),y0+height,2):
        available=rows[y-y0]
        for dx,dy in mask:
            j=y-y0+dy
            if not 0<=j<height:available=0
            elif dx>=0:available&=rows[j]>>dx
            else:available&=rows[j]<<(-dx)
            if not available:break
        while available:
            bit=available&-available
            x=x0+bit.bit_length()-1
            if x%2:yield x,y
            available^=bit


def _distance(land,cells):
    """A navigable lower bound from local ore to each potential loading belt."""
    from collections import deque
    dist={p:0 for p in cells if p in land}
    for x,y in cells:
        if (x,y)in land:continue
        for t in ((x,y+1),(x,y-1),(x-1,y),(x+1,y)):
            if t in land:dist.setdefault(t,1)
    queue=deque(dist)
    while queue:
        p=queue.popleft()
        x,y=p
        for t in ((x,y+1),(x,y-1),(x-1,y),(x+1,y)):
            if t in land and t not in dist:
                dist[t]=dist[p]+1
                queue.append(t)
    return dist


def _ramp(d):
    dx,dy=d
    # Two rows on either side of a centreline, oriented along the rail.
    for a in range(1,17):
        for b in (-2,-1,0,1):
            yield (a if dx>0 else -a-1,b)if dx else (b,a if dy>0 else -a-1),a<=4


def _ramp_ok(p,tiles,area,protected,wet):
    x,y=p
    for (dx,dy),dry in tiles:
        k=x+dx,y+dy
        if k in protected or terrain.zone(area,k)not in (terrain.BUILD if dry else wet):return False
    return True


def locate(area,world,*,ore,protected,wagons,researched,variants,start=None,end=None,fuel_station="load"):
    """Find both approaches from observed land. Hold an explicit endpoint fixed."""
    import collections
    import district
    import shuttle
    from bisect import bisect_left
    if not ore:raise ValueError("自动选站需要看见与工厂相符的本地矿床。")
    if any(s not in FACES for s in variants):raise ValueError("未知装卸侧。")
    start=None if start is None else I.coord(start,"start")
    end=None if end is None else I.coord(end,"end")
    if any(x%2==0 for p in (start,end)if p for x in p):raise ValueError("固定站位的两个坐标需为奇数。")
    wagons=I.required(wagons,"wagons",integer=True,hi=6)
    rs=I.research(researched)
    deep=rs is None or rail.TECH in I.tech.Tech(rs).researched
    wet=terrain.BUILD+("o"+("D~"if deep else "")if world=="fulgora"else "~"if world in ("nauvis","gleba")else "")
    land=terrain.parse(area)
    x0,y0=area["origin"]
    h,w=len(area["rows"]),len(area["rows"][0])
    if h*w>260000:raise ValueError("自动选站请将选区缩小到 26 万格以内。")
    labels=district._connected(land)
    sizes=collections.Counter(labels.values())
    distances=_distance(land,ore)
    dry=[0]*h
    for x,y in land-protected:dry[y-y0]|=1<<(x-x0)
    if not any(any(t in line for t in "oD~^")for line in area["rows"]):
        raise ValueError("没有看到需要跨越的海面、湖面或悬崖。平地可直接指定两端站位。")
    def terminals(delta,i,flips):
        gate=start if i==0 else end
        ramp=list(_ramp(delta))
        for mirror in flips:
            mask=sorted(footprint(world,delta,i==0,wagons,mirror,fuel_station))
            ports=shuttle._terminal(delta,(1,1),i==0,"stop",world,"ore",wagons,
                                   "transport-belt","bulk-inserter","coal",mirror,(i==0)==(fuel_station=="load"))[1]
            offsets=[tuple(int(v//1)-1 for v in p["feed_from"])for p in ports if p.get("wagon")]
            for p in _pads(dry,(x0,y0),mask):
                if gate and p!=gate:continue
                x,y=p
                toes=[(x+a,y+b)for a,b in offsets]
                island=labels.get(toes[0])
                if island is None or any(labels.get(t)!=island for t in toes):continue
                if i==0 and any(t not in distances for t in toes):continue
                if not _ramp_ok(p,ramp,area,protected,wet):continue
                distance=max(distances[t]for t in toes)if i==0 else 0
                yield p,mirror,island,distance
    def candidates_for(delta):
        axis=0 if delta[0]else 1
        flip=1-axis
        sign=delta[axis]
        by=collections.defaultdict(list)
        for p,mirror,component,_ in terminals(tuple(-v for v in delta),1,sorted({FACES[s][1]for s in variants})):
            by[p[flip]].append((p[axis]*sign,p,mirror,component))
        for values in by.values():values.sort()
        indices={k:[v[0]for v in values]for k,values in by.items()}
        @lru_cache(maxsize=512)
        def prefix(cross):
            base=x0 if axis==0 else y0
            row=area["rows"][cross-y0]if not axis else [line[cross-x0]for line in area["rows"]]
            total=[0]
            bad=[0]
            for char in row:
                total.append(total[-1]+int(char in "oD~^"))
                bad.append(bad[-1]+int(char not in terrain.BUILD+"oD~^"))
            return base,total,bad
        def ends(p,mirror,component,dist):
            cross=p[flip]
            lst=by[cross]
            at=bisect_left(indices[cross],p[axis]*sign+36)
            base,water,blocked=prefix(cross)
            for j in range(at,len(lst)):
                u,e,other,right=lst[j]
                span=u-p[axis]*sign
                if span>4096:break
                a,b=sorted((p[axis]-base,e[axis]-base))
                if blocked[b]!=blocked[a]:break
                over=water[b]-water[a]
                if not over:continue
                side=next((s for s in variants if FACES[s]==(mirror,other)),None)
                if not side:continue
                yield span+2*dist,dist,p,e,side,over,component,right
        starts=terminals(delta,0,sorted({FACES[s][0]for s in variants}))
        # Scores increase with span for a fixed loading station. Merge only
        # the next candidate from each station, keeping memory bounded.
        yield from heapq.merge(*(ends(p,m,g,d)for p,m,g,d in starts if p[flip]in indices))
    streams=[candidates_for(d)for d in ((1,0),(-1,0),(0,1),(0,-1))]
    seen=set()
    tests=0
    for score,distance,s,e,side,over,left,right in heapq.merge(*streams):
        # Alternatives sharing a pair of anchors are fitted together.
        if (s,e)in seen:continue
        seen.add((s,e))
        tests+=1
        if tests>2048:raise ValueError("自动选站已复核 2048 组桥跨，请缩小选区或固定一端站位。")
        try:_,_,low,_=rail._line(s,e,area,world,deep)
        except rail.NoSpan:continue
        if low&protected:continue
        meta=dict(mode="auto",requested=[list(start)if start else None,list(end)if end else None],
                  actual=[list(s),list(e)],checked=tests,score=score,ore_tiles=distance,
                  crossing_tiles=over,approach=side,different_land=left!=right,
                  land=[sizes[left],sizes[right]])
        yield s,e,variants,meta


def candidates(start,end,area,world,*,wagons,search,researched,variants,protected=(),fuel_station="load"):
    """Nearest candidates first. Distances are in tiles in the original world frame."""
    start,end=I.coord(start,"start"),I.coord(end,"end")
    r=I.required(search,"search",integer=True,hi=80)
    n=I.required(wagons,"wagons",integer=True,hi=6)
    if any(side not in FACES for side in variants):raise ValueError("未知装卸侧。")
    axis=int(abs(end[1]-start[1])>abs(end[0]-start[0]))
    cross=1-axis
    sign=1 if end[axis]>start[axis] else -1
    delta=(0,sign)if axis else (sign,0)
    forbidden=set(protected)
    dry=terrain.parse(area)-forbidden
    rs=I.research(researched)
    deep=rs is None or rail.TECH in I.tech.Tech(rs).researched
    masks={}
    for i,vec in enumerate((delta,tuple(-v for v in delta))):
        for flip in {FACES[side][i] for side in variants}:
            masks[i,flip]=footprint(world,vec,i==0,n,flip,fuel_station)
    def pos(a,u):return (u,a)if axis else (a,u)
    @lru_cache(maxsize=None)
    def faces(i,p):
        x,y=p
        if any((x+a,y+b)not in dry for a in (-1,0)for b in (-1,0)):return ()
        return tuple(flip for (k,flip),mask in masks.items() if i==k and
                     all((x+a,y+b)in dry for a,b in mask))
    def near(a):
        return sorted((abs(b-a),b)for b in range(a-r,a+r+1)if b%2)
    left,right=near(start[axis]),near(end[axis])
    def pairs(u):
        # Each stream emits in increasing total displacement. This avoids
        # materializing the Cartesian product of both search squares.
        d=abs(u-start[cross])+abs(u-end[cross])
        def row(da,a):
            s=pos(a,u)
            if not faces(0,s):return
            for db,b in right:
                if not 36<=sign*(b-a)<=4096:continue
                e=pos(b,u)
                if not faces(1,e):continue
                sides=tuple(side for side in variants if FACES[side][0]in faces(0,s)and FACES[side][1]in faces(1,e))
                if sides:yield d+da+db,d,s,e,sides
        yield from heapq.merge(*(row(da,a)for da,a in left))
    lines=[pairs(u)for u in range(start[cross]-r,start[cross]+r+1)if u%2 and abs(u-end[cross])<=r]
    for i,(distance,_,s,e,sides)in enumerate(heapq.merge(*lines)):
        if i>=1024:raise ValueError("已核对 1024 组站位仍没有合适桥跨，请缩小搜索范围或补扫两岸。")
        try:_,_,low,_=rail._line(s,e,area,world,deep)
        except rail.NoSpan:continue
        if low&forbidden:continue
        info=dict(requested=[list(start),list(end)],actual=[list(s),list(e)],radius=r,checked=i+1,
                  distance=distance,shift=[[a-b for a,b in zip(p,base)]for p,base in ((s,start),(e,end))])
        yield s,e,sides,info
