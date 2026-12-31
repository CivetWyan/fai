"""Trace passive pipe segments. Machines and pumps are segment boundaries."""
import geo
from router import PTG_MAX,add,opp

# utility-constants.default.default_pipeline_extent in Factorio 2.1.26
MAX_EXTENT=320
PASSIVE={"pipe","pipe-to-ground","storage-tank","flamethrower-turret"}


def openings(e):
    x,y=e["tx"],e["ty"]
    d=e["d"]
    if e["name"]=="pipe":
        yield from (((x,y),v) for v in geo.VEC)
    elif e["name"]=="pipe-to-ground":
        yield (x,y),d
    elif e["name"]=="flamethrower-turret" and d in geo.VEC:
        # The through connections are on the two sides of the rear row.
        if d in (0,8):
            rear=y+(2 if d==0 else 0)
            yield (x,rear),12
            yield (x+1,rear),4
        else:
            rear=x+(2 if d==12 else 0)
            yield (rear,y),0
            yield (rear,y+1),8
    elif e["name"]=="storage-tank":
        # North-facing connections are west/north at the NW corner,
        # east/south at the SE corner. East-facing flips the diagonal.
        for v in geo.VEC:
            i=0 if v in (0,12) else 2
            if d%8==4:
                yield (x+2-i,y+i),(-v)%16
            else:
                yield (x+i,y+i),v


def buried_partner(b,index):
    e=b.ents[index]
    t,d=(e["tx"],e["ty"]),opp(e["d"])
    for k in range(1,PTG_MAX+1):
        other=b.occ.get(add(t,d,k))
        if other is not None:
            p=b.ents[other]
            if p["name"]=="pipe-to-ground" and p["d"]%8==d%8:
                return other if p["d"]==d else None


def component(b,start):
    """Walk both visible matching openings and verified buried pairs."""
    todo=[start]
    seen=set()
    while todo:
        i=todo.pop()
        if i is None or i in seen:continue
        e=b.ents[i]
        if e["name"] not in PASSIVE:continue
        seen.add(i)
        if e["name"]=="pipe-to-ground":
            j=buried_partner(b,i)
            if j is not None and buried_partner(b,j)==i:todo.append(j)
        for tile,d in openings(e):
            other=add(tile,d)
            j=b.occ.get(other)
            if j is not None and j not in seen and (other,opp(d)) in openings(b.ents[j]):
                todo.append(j)
    return seen


def extent(b,ids):
    # Through turrets expose both sockets on their rear row. The engine
    # counts the whole collision box, including the two rows past the
    # sockets. Tile bounds round outward at the 320-tile limit.
    def bounds(e):
        if e["name"]=="flamethrower-turret":
            x,y=e["tx"],e["ty"]
            yield x,y
            yield (x+1,y+2) if e["d"] in (0,8) else (x+2,y+1)
        else:
            for t,_ in openings(e):
                yield t
    x,y=zip(*(t for i in ids for t in bounds(b.ents[i])))
    return [max(x)-min(x)+1,max(y)-min(y)+1]


def route(r,begin,end,reserved,other,techs):
    """Connect exact outside taps, then verify that only the requested
    two segments have merged and every new underground pair is reciprocal.
    """
    b=r.b
    r.refresh()
    r.reserved.update(reserved|r.fed|r.arm)
    r.fluid_feed.update(other)
    src,dst=b.occ.get(begin[0]),b.occ.get(end[0])
    start,finish=begin[1],end[1]
    if not techs.entity("pipe") or any(i is None or b.ents[i]["name"]!="pipe" for i in (src,dst)):
        return None,"端点缺少地面管道或尚未解锁管道。"
    if any(abs(a[0]-t[0])+abs(a[1]-t[1])!=1 for a,t in (begin,end)):
        return None,"管口外接点必须紧邻管道。"
    left,right=component(b,src),component(b,dst)
    if left&right:return None,"两个接驳口已经相通。"
    if max(extent(b,left|right))>MAX_EXTENT:
        return None,"连续管网跨度超过 320 格，需要分段加泵。"
    if not all(r.pipe_ok(t,left|right) for t in (start,finish)):
        return None,"管口旁存在占用或其他管路，无法隔离。"
    path=None
    for _ in range(5):
        path=r.astar_pipe(left,right,end_tile=finish,start_tile=start,underground=techs.entity("pipe-to-ground"))
        if not path:break
        bad=r.self_cross(path)
        if not bad:break
        r.reserved.update(bad)
        path=None
    if not path:return None,"找不到不接触其他管路的可用通道。"
    offset=len(b.ents)
    ids=r.lay_pipe(path)
    expected=left|right|ids
    got=component(b,src)
    spans=extent(b,got)
    invalid=got!=expected
    pairs=0
    for i in ids:
        if b.ents[i]["name"]!="pipe-to-ground":continue
        j=buried_partner(b,i)
        if j not in ids or buried_partner(b,j)!=i:invalid=True
        else:pairs+=1
    if invalid or max(spans)>MAX_EXTENT:
        for e in b.ents[offset:]:del b.occ[e["tx"],e["ty"]]
        del b.ents[offset:]
        msg="地下管道错接或流体管网未被完整隔离。"if invalid else "绕行后管网跨度超过 320 格，需要分段加泵。"
        return None,msg
    r.refresh()
    return dict(extent=spans,underground_pairs=pairs//2,segment_entities=len(got)),None
