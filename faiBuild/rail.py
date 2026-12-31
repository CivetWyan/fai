"""World-aligned elevated rail spans. The two ends are ground rail centres."""
from collections import Counter
import math

import industry as I
import survey
import terrain
import yard

SOURCES=["90c327bd","3613b617","d66429ee","ea4fb771"]
TECH="rail-support-foundations"


class NoSpan(ValueError):
    pass


def _line(start,end,area,planet,deep,offset=0):
    vertical=start[0]==end[0]
    if not vertical and start[1]!=end[1]:
        raise NoSpan("高架直线需要两个端点共线。")
    a,b=sorted((start[vertical],end[vertical]))
    cross=start[not vertical]+offset
    if cross%2!=1 or a%2!=1 or b%2!=1:
        raise NoSpan("地面直轨的中心须落在奇数坐标。")
    if b-a<36 or b-a>4096:
        raise NoSpan("两端直轨中心间距须在 36 到 4096 格内。")
    direction=0 if vertical else 4
    forward=8 if vertical else 4
    pos=lambda x,y:(y,x) if vertical else (x,y)
    cells=[]
    used=set()
    low=set()
    def flags(x0,x1,half=2):
        v={pos(x,y) for x in range(x0,x1) for y in range(cross-half,cross+half)}
        return v,{terrain.zone(area,t) for t in v}
    def check(x0,x1,allowed,half=2,base=True):
        footprint,mask=flags(x0,x1,half)
        if mask-allowed:
            at=next(t for t in sorted(footprint) if terrain.zone(area,t) not in allowed)
            raise NoSpan(f"{at} 没有可用的落脚点或净空。")
        used.update(footprint)
        if base:
            low.update(footprint)
    def add(name,u,d=direction):
        x,y=pos(u,cross)
        cells.append(dict(item=name,x=x,y=y,direction=I.DIRNAME[d]))
    dry=set(terrain.BUILD)
    wet=set(dry)
    if planet=="fulgora":
        wet.add("o")
        if deep:
            wet.update("D~")
    elif planet in ("aquilo","nauvis","gleba"):
        wet.add("~")
    high=dry|set("~oD^")
    # Ramps are 4x16. Their first four cells need dry ground.
    for x,side in ((a,1),(b,-1)):
        check(x-1,x+1,dry,1)
        add("straight-rail",x)
        u=x+9*side
        check(u-8,u+8,wet)
        check(u-8 if side>0 else u+4,u-4 if side>0 else u+8,dry)
        add("rail-ramp",u,forward if side>0 else (forward+8)%16)
    left,right=a+17,b-17
    check(left,right,high,2,False)
    # Conservative spans. Each pillar bridges ten cells per side at most.
    # Find a shortest legal chain, including across breaks in the shoreline.
    maxspan=2*(I.EQUIPMENT["rail-support"]["support_range"]-1)
    maxend=I.EQUIPMENT["rail-ramp"]["support_range"]-1
    legal=[u for u in range(left+2,right,2) if u+2<=right and flags(u-2,u+2)[1]<=wet]
    cost={left:(0,0)}
    prev={}
    for u in [*legal,right]:
        options=[]
        for t in range(max(left,u-maxspan),u,2):
            if t not in cost or (t!=left and u!=right and u-t<4):
                continue
            reach=(maxend if t==left else maxspan//2)+(maxend if u==right else maxspan//2)
            if u-t<=reach:
                options.append(((cost[t][0]+1,cost[t][1]+(u-t)**2),t))
        if options:
            cost[u],prev[u]=min(options)
    if right not in prev:
        if planet=="fulgora" and not deep:
            raise NoSpan("找不到足够的浅油海或陆地支点。标明浅海 o 或解锁深海桥基后重试。")
        raise NoSpan("无法在允许的支距内越过禁建区。")
    chain=[right]
    while chain[-1]!=left:
        chain.append(prev[chain[-1]])
    chain.reverse()
    for u in chain[1:-1]:
        check(u-2,u+2,wet)
        add("rail-support",u)
    for u in range(left+1,right,2):
        add("elevated-straight-rail",u)
    return cells,used,low,[b-a for a,b in zip(chain,chain[1:])]


def delivery(item,per_min,cycle_seconds,wagons,buffer_min):
    k=I.plan.ref.resolve(item)
    if k not in I.ITEMS or I.ITEMS[k]["grams"]<=0:
        raise ValueError("当前桥面运量模型需要货运车厢可装的物品")
    v=I.required(per_min,"per_min")
    cycle_seconds=I.required(cycle_seconds,"cycle_seconds")
    count=I.required(wagons,"wagons",integer=True,hi=64)
    t=I.required(buffer_min,"buffer_min",hi=1440,allow_zero=True)
    stack=I.ITEMS[k]["stack"]
    slots=I.EQUIPMENT['cargo-wagon']['inventory_size']
    q=slots*count*stack
    runs=math.ceil(v*cycle_seconds/60/q-1e-9)
    minimum=math.ceil(v*(cycle_seconds/60/runs+t))
    return dict(item=k,requested_per_min=v,cycle_seconds=cycle_seconds,wagons=count,per_train=q,
                trains=runs,capacity_per_min=round(q*runs*60/cycle_seconds,5),
                max_departure_interval_s=round(q/v*60,4),minimum_buffer=minimum,buffer_slots=math.ceil(minimum/stack))


def design(start,end,*,area=None,planet="fulgora",tracks=1,spacing=6,researched=None,
           search=0,item=None,per_min=None,cycle_seconds=180,wagons=2,buffer_min=1):
    planet=I.world(planet)
    if planet=="space-platform":
        raise ValueError("太空平台不支持铁路")
    start,end=I.coord(start,"start"),I.coord(end,"end")
    tracks=I.required(tracks,"tracks",integer=True,hi=2)
    spacing=I.required(spacing,"spacing",integer=True,lo=4,hi=32)
    search=I.required(search,"search",integer=True,hi=80,allow_zero=True)
    if spacing%2: raise ValueError("平行轨距必须为偶数")
    area=survey.normalize(area) if area is not None else None
    techs=I.research(researched)
    unlock=I.tech.Tech(techs)
    deep=(techs is None or TECH in unlock.researched)
    issues=[]
    if not unlock.recipe("rail-ramp") or not unlock.recipe("rail-support"):
        issues.append(I.issue("research","需要解锁高架铁路。",required=["elevated-rail"]))
    if not area:
        issues.append(I.issue("unsurveyed","未提供地形，须先核对两岸落脚点、支柱与高处净空。","warning"))
    elif area.get('truncated') or (area.get('surface') in I.resources.LOCAL and area['surface']!=planet):
        issues.append(I.issue("site","地形观测不完整或地表与星球不符。"))
    def snap(v):
        return v if v%2 else v+1
    vertical=abs(end[1]-start[1])>abs(end[0]-start[0])
    axis=not vertical
    candidates=[]
    if search:
        for u in range(start[axis]-search,start[axis]+search+1):
            if not u%2 or abs(u-end[axis])>search:
                continue
            s,e=list(start),list(end)
            s[axis]=e[axis]=u
            s[vertical]=snap(s[vertical])
            e[vertical]=snap(e[vertical])
            candidates.append((abs(u-start[axis])+abs(u-end[axis]),tuple(s),tuple(e)))
    else:
        candidates=[(0,start,end)]
    fail="没有落在两端搜索范围内的共线轨道。"
    answer=None
    for _,s,e in sorted(candidates):
        try:
            lanes=[_line(s,e,area,planet,deep,i*spacing)for i in range(tracks)]
        except NoSpan as error:
            fail=str(error)
            continue
        answer=(s,e,lanes)
        break
    if answer is None:
        issues.append(I.issue("bridge",fail))
        return dict(kind="rail",planet=planet,validation=I.validation(issues),design=None)
    s,e,lanes=answer
    used=set().union(*(q[1] for q in lanes))
    ground=set().union(*(q[2] for q in lanes))
    if planet=="fulgora" and area and any(terrain.zone(area,t)in "~D" for t in ground):
        issues.append(I.issue("deep","油海深度未确认或经过深油海，桥基按已解锁深油海技术处理。","warning",required=[TECH]))
    clear=sorted(t for t in ground if terrain.zone(area,t)=="C")
    cells=[c for row,_,_,_ in lanes for c in row]
    x0,y0,x1,y1=yard.bounds(used)
    # Keep the 2x2 rail grid anchored to world parity when translating the blueprint.
    ox,oy=x0-x0%2,y0-y0%2
    entities=[dict(entity_number=i+1,name=c["item"],direction=I.DIR[c["direction"]],
                   position=dict(x=c["x"]-ox,y=c["y"]-oy))for i,c in enumerate(cells)]
    bp=dict(item="blueprint",label="faiBuild · 高架跨岛桥",version=(2<<48)+(1<<32)+(26<<16),
            entities=entities)
    mat=Counter("rail" if "straight-rail" in c["item"] else c["item"] for c in cells)
    checks=I.validation(issues)
    d=dict(place=cells if checks["ok"] else [],blueprint=yard.encode(bp) if checks["ok"] else "",
           origin=[ox,oy],clear=clear,footprint=[x0,y0,x1,y1],size=[x1-x0,y1-y0],materials=dict(mat),
           ports=[dict(kind="rail",centre=[c["x"],c["y"]],axis="vertical" if vertical else "horizontal")
                  for c in cells if c["item"]=="straight-rail"],validation=checks)
    return dict(kind="rail",planet=planet,tracks=tracks,start=list(s),end=list(e),materials=dict(mat),
                source_ids=SOURCES,spans=[q[3]for q in lanes],span_tiles=max(abs(s[0]-e[0]),abs(s[1]-e[1])),
                validation=checks,design=d,
                delivery=delivery(item,per_min,cycle_seconds,wagons,buffer_min) if item is not None else None,
                notes=["端点是地面直轨中心。先建桥墩与坡道，再铺高架直轨，最后接两端地面轨道。",
                       "交付范围为桥面。车站、信号、列车和岸上接线需另建，运能按调用方给定的完整往返周期估算。"])
