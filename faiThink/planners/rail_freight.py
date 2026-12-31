"""Read pre-dual-track ore projects and audit their receipts during migration."""
from math import dist

from faiThink.core.registry import position
from faiThink.planners.bus_blocks import Block,BELT,tile
from faiThink.planners.railway import geometry,point,face
from faiThink.skills.base import DELTAS,part,direction,footprint

POLE="small-electric-pole"
TRACK="straight-rail"
ARM="fast-inserter"
SIGNAL="rail-signal"
STOP="train-stop"


def terminal_pair(fb,origin,heading,length,side,ore,key):
    """Home is at zero. One locomotive at each end and just one wagon in between."""
    if (tuple(heading) not in DELTAS.values() or not all(v%2==1 for v in origin)
            or not isinstance(length,int) or length%2 or length<56 or side not in (-1,1)):
        raise ValueError("直线货运需要奇数中心、偶数轨距和两个独立站台")
    dx,dy=heading
    front,back=face(dx,dy),face(-dx,-dy)
    outer,inner=face(-dy*side,dx*side),face(dy*side,-dx*side)
    def at(u,v=0):
        return point(origin,heading,u,v)
    def rail(u):
        return part(TRACK,*at(u),front,rail_line=key)
    rails=[rail(u) for u in range(0,length+1,2)]
    track=dict(start=at(-1),direction=direction(front),count=len(rails))
    # faiBuild owns stop offsets and coupler spacing. It gives the same
    # geometry for either commodity. The dry terminal apron below feeds
    # the wagon directly, with no manual or chest-mediated transshipment.
    stops,cars=geometry(dx,dy)
    train=[dict(item=c["item"],direction=c["direction"],
                pos=[a+b for a,b in zip(origin,c["position"])]) for c in cars]
    blocks=[]
    positions=[]
    for i,stop in enumerate(stops):
        pos=[x+y for x,y in zip(at(i*length),position(stop))]
        positions.append(pos)
        b=Block(key+("-load" if i else "-drop"))
        blocks.append(b)
        b.rows.append(part(STOP,*pos,stop["direction"],rail_line=key))
        b.rows.append(part(POLE,*at(length-1.5,1.5) if i else at(1.5,-1.5)))
        first=length-12.5 if i else 7.5
        for j in range(6):
            u=first+j
            b.rows.append(part(ARM,*at(u,1.5*side),outer if i else inner,
                               rail_line=key,wagon="load" if i else "unload",material=ore))
            b.rows.append(part(BELT,*at(u,2.5*side),front if i or j<5 else outer,material=ore))
        for j in (1,4):
            b.rows.append(part(POLE,*at(first+j,3.5*side)))
        end=at(first if i else first+5,3.5*side)
        flow=inner if i else outer
        b.rows.append(part(BELT,*end,flow,material=ore))
        b.port("input" if i else "output",ore,*tile(end),flow,450)
    # Coal comes from an existing industrial belt at home, never the
    # protected steam supply. One line services both locomotive positions.
    fuel=Block(key+"-fuel")
    blocks.append(fuel)
    for u in (3.5,16.5):
        fuel.rows.append(part(ARM,*at(u,-1.5*side),inner,rail_line=key,wagon="fuel",material="coal"))
    for j in range(14):
        fuel.rows.append(part(BELT,*at(16.5-j,-2.5*side),back,material="coal"))
    inlet=at(16.5,-3.5*side)
    fuel.rows.append(part(BELT,*inlet,outer,material="coal"))
    fuel.port("input","coal",*tile(inlet),outer,12)
    for u in (4.5,10.5,15.5):
        fuel.rows.append(part(POLE,*at(u,-3.5*side)))
    fuel.rows.append(part(POLE,*at(10.5,3.5*side)))
    # A paired signal at the same cross-section permits both directions.
    # Keep the entire single track exclusive to this train.
    cross=length//2+.5
    signals=[]
    for v,f in ((-1.5,front),(1.5,back)):
        signals.append(part(SIGNAL,*at(cross,v),f,rail_line=key))
    grid=[part(POLE,*at(length-4.5,3.5*side))]
    # Bridge the gap between the local substations with small poles.
    u=11.5
    while length-11.5-u>7:
        u+=7
        grid.append(part(POLE,*at(u,3.5*side)))
    blocks.append(Block(key+"-line",rails+signals+grid))
    cycle=60+2*(12+length/24)
    model=fb._call("rail","delivery",ore,450,cycle,1,0)
    if model["trains"]!=1:
        raise ValueError("单线摆渡车无法满足本次运量")
    spec=dict(origin=list(origin),heading=list(heading),length=length,side=side,
              stops=positions,rolling=train,track=track,rail_line=key,product=ore,
              signals=[position(d) for d in signals],delivery=model,
              inlet=blocks[1].ports[0]["belt"],outlet=blocks[0].ports[0]["belt"],
              fuel_belt=inlet)
    return blocks,spec


def freight_links(rows,graph,issues):
    """Only bridge wagon cells when a complete ground line joins both arms."""
    from collections import defaultdict
    groups=defaultdict(list)
    for i,d in enumerate(rows):
        if d.get("rail_line"):
            groups[d["rail_line"]].append(i)
    for key,indexes in groups.items():
        tracks={tuple(position(rows[i])):i for i in indexes if rows[i]["item"]==TRACK}
        signals={tuple(position(rows[i])):rows[i]["direction"] for i in indexes if rows[i]["item"]==SIGNAL}
        stops={tuple(position(rows[i])):rows[i]["direction"] for i in indexes if rows[i]["item"]==STOP}
        arms={kind:[i for i in indexes if rows[i].get("wagon")==kind] for kind in ("load","unload","fuel")}
        if (len(tracks)<29 or len(stops)!=2 or len(signals)!=2
                or [len(v) for v in arms.values()]!=[6,6,2]):
            issues.append(f"货运站缺少双向站台、信号或装卸臂 {key}")
            continue
        start=next(iter(tracks))
        heading=DELTAS[rows[tracks[start]]["direction"]]
        start=min(tracks,key=lambda p:p[0]*heading[0]+p[1]*heading[1])
        length=2*(len(tracks)-1)
        def coord(u,v=0):
            return tuple(point(start,heading,u,v))
        front=face(*heading)
        back=face(-heading[0],-heading[1])
        if (set(tracks)!={coord(u) for u in range(0,length+1,2)}
                or any(rows[i]["direction"]!=front for i in tracks.values())
                or stops!={coord(0,-2):back,coord(length,2):front}
                or signals!={coord(length//2+.5,-1.5):front,coord(length//2+.5,1.5):back}):
            issues.append(f"单线货运的轨段、站位或对向信号不匹配 {key}")
            continue
        source={tracks[coord(length-k)] for k in (8,10,12)}
        sink={tracks[coord(k)] for k in (8,10,12)}
        if (not all(graph[i] and graph[i]<=source for i in arms["load"])
                or not all(any(i in graph[t] for t in sink) for i in arms["unload"])
                or {j for i in arms["fuel"] for j in graph[i]}!={tracks[coord(4)],tracks[coord(16)]}):
            issues.append(f"装卸臂与车厢未对准 {key}")
            continue
        for i in source:
            graph[i].update(sink)

def track_sites(fb,free,source,target,ore,key):
    """Slide whole grounded alignments over surveyed terrain, keeping both station aprons clear."""
    from faiThink.planners.bus_layout import offsets,space
    distance=dist(source,target)
    if distance<210:
        return
    # The last mile can bend around the patch and plant. Only use a rail
    # segment that replaces a substantial part of the original belt.
    for heading in sorted(DELTAS.values(),key=lambda d:dist(point(source,d,1),target)):
        projection=int(sum((b-a)*u for a,b,u in zip(source,target,heading)))
        if projection<distance*.52:
            continue
        shortest=max(112,int(distance*.4))
        sites=[]
        for length in range(min(480,projection+16)//2*2,shortest-1,-24):
            for side in (-1,1):
                blocks,spec=terminal_pair(fb,[1,1],heading,length,side,ore,key)
                shape=set().union(*(space(b) for b in blocks))
                for a,b in offsets(free,shape):
                    if a%2 or b%2:
                        continue
                    def gap(port,q):
                        x,y=spec[port]
                        return dist((x+a,y+b),q)
                    local,remote=gap("outlet",source),gap("inlet",target)
                    if local+remote>distance*.83 or max(local,remote)>distance*.56:
                        continue
                    rank=local+remote+.25*max(local,remote)+.15*length
                    sites.append((rank,a,b,side,length))
        tried=[]
        for score,x,y,side,length in sorted(sites):
            if any(side==s and dist((x,y),mark)<14 and abs(n-length)<18 for s,mark,n in tried):
                continue
            tried.append((side,(x,y),length))
            yield terminal_pair(fb,[x+1,y+1],heading,length,side,ore,key)
            if len(tried)>=4:
                break
