"""Fulgora recycling and physical separation of all normal-quality outputs."""
import math

import industry as I
import plan
import planet_resources as R
import tech
from yard import Yard


YELLOW="transport-belt"
PER_MACHINE=60*plan.ENT["recycler"]["crafting_speed"]/plan.R["scrap-recycling"]["energy"]
NORTH,EAST,SOUTH,WEST=0,4,8,12


def build(n, *, compact=False,overflow=()):
    """Single U feed, two ejection lanes. Extract each item onto a distinct belt."""
    if not 1<=n<=6:
        raise ValueError("单组使用 1 到 6 台回收机")
    b=Yard()
    top=math.ceil(n/2)
    bottom=n-top
    width=2*top
    x0=0 if bottom else 1
    for x in range(x0,width+2):
        b.add(YELLOW,x,0,WEST if x else SOUTH)
    if bottom:
        for y in range(1,12):
            b.add(YELLOW,0,y,SOUTH)
        for x in range(2*bottom+1):
            b.add(YELLOW,x,12,EAST)
    b.port("input","scrap",(width+1,0),step=(1,0),flow=WEST,note="只接普通品质废料")
    for i in range(top):
        x=1+i*2
        b.add("recycler",x,2,SOUTH)
        b.add("fast-inserter",x,1,NORTH)
        if i<bottom:
            b.add("recycler",x,7,NORTH)
            b.add("fast-inserter",x,11,SOUTH)
    for x in range(1,width+2):
        b.add(YELLOW,x,6,EAST)
    x=width+2
    names=list(R.SCRAP)
    # Output on the right is the filtered lane. The final remainder also
    # gets an outlet and cannot disappear into a nominal material credit.
    for i,item in enumerate(names[:-1]):
        side=-1 if compact and i%2 else 1
        b.add("splitter",x,6+min(0,side),EAST,filter=item,output_priority="right" if side==1 else "left")
        if not compact:
            b.add(YELLOW,x+1,6,EAST)
        for j in range(1,3):
            b.add(YELLOW,x+1,6+j*side,SOUTH if side==1 else NORTH)
        b.port("output",item,(x+1,6+side*2),flow=SOUTH if side==1 else NORTH,
               note="保持出口畅通，接常用仓和溢流处理。")
        # Alternating sides leave the centre free to feed the next
        # splitter directly. Consecutive outlets on one side stay apart.
        x+=1 if compact else 2
    for j in range(2):
        b.add(YELLOW,x+j,6,EAST)
    b.port("output",names[-1],(x+1,6),flow=EAST,note="余下的钬矿送往钬溶液线。")
    for p in list(b.ports):
        if p["kind"]!="output" or p["item"]not in overflow:continue
        u,v=p["belt_tile"]
        d=p['flow']
        dx,dy=I.geo.VEC[d]
        # The original lane is always the preferred one. The second
        # outlet stays accessible even after the primary output joins a line.
        sx,sy=(0,1)if d==EAST else (1,0)
        b.add("splitter",u+dx+min(0,sx),v+dy+min(0,sy),d,output_priority="right"if d==SOUTH else "left")
        a,c=u+2*dx,v+2*dy
        b.add(YELLOW,a,c,d)
        b.add(YELLOW,a+sx,c+sy,d)
        p.update(belt_tile=[a,c],note="优先向下游供料。")
        b.port("surplus",p["item"],(a+sx,c+sy),flow=d,note="主线堵塞时分出余量，持续接入消耗或回收。")
    b.forbid=set()
    for q in b.ports:
        sign=-1 if q["kind"]=="input" else 1
        dx,dy=I.geo.VEC[q["flow"]]
        u,v=q["belt_tile"]
        b.forbid.update((u+sign*k*dx,v+sign*k*dy) for k in (1,2))
    return b


def design(per_min=None, *, demand=None, reserve_pct=0, buffer_min=5, researched=None,
           area=None, origin=(0,0), flow="south", compact=False, planet="fulgora", overflow=()):
    if I.world(planet)!="fulgora":
        raise ValueError("废料本地采集方案需要雷神星地表")
    researched=I.research(researched)
    demand={plan.ref.resolve(k):I.required(v,k,allow_zero=True) for k,v in (demand or {}).items()}
    if set(demand)-R.SCRAP.keys():
        raise ValueError("只接受一次拆解的十二种物料需求，请先将其他物资换算为上游需求。")
    reserve=I.required(reserve_pct,"reserve_pct",hi=200,allow_zero=True)
    duration=I.required(buffer_min,"buffer_min",hi=1440,allow_zero=True)
    floor=max((rate/R.SCRAP[item] for item,rate in demand.items()),default=0)
    rate=I.required(per_min if per_min is not None else (floor if demand else 900),"per_min",hi=900000)
    feed=rate*(1+reserve/100)
    # Size uniform copies to make imperfect distribution manageable.
    copies=max(1,math.ceil(feed/(PER_MACHINE*6)-1e-10))
    n=max(1,math.ceil(feed/(PER_MACHINE*copies)-1e-10))
    if not isinstance(overflow,(list,tuple))or len(overflow)>12:raise ValueError("overflow 需要列出单独保留溢流口的物料。")
    spill=[plan.ref.resolve(k)for k in overflow]
    if len(set(spill))!=len(spill)or not set(spill)<=set(R.SCRAP):raise ValueError("溢流品种重复或不属于一次拆解。")
    b=build(n,compact=compact,overflow=spill)
    d=b.finish("雷神星废料分拣","fulgora",researched,origin,area,flow=flow)
    if area is not None and not compact and any(v['code']=='area'for v in d["validation"]["issues"]):
        compact=True
        b=build(n,compact=True,overflow=spill)
        d=b.finish("雷神星废料分拣","fulgora",researched,origin,area,flow=flow)
    issues=list(d["validation"]["issues"])
    if not tech.Tech(researched).recipe("scrap-recycling"):
        issues.append(I.issue("research","尚未解锁废料回收。",required=tech.techs_unlocking("scrap-recycling")))
    if feed+1e-6<floor:
        issues.append(I.issue("supply","指定废料供应低于分拣物资需求。",minimum_per_min=round(floor,6)))
    streams=[]
    for item,chance in R.SCRAP.items():
        incoming=feed*chance
        use=demand.get(item,0)
        storage=math.ceil(incoming*duration)
        streams.append(dict(item=item,chance=chance,mean_per_min=round(incoming,6),
                            use_per_min=use,surplus_per_min=round(max(0,incoming-use),6),
                            shortage_per_min=round(max(0,use-incoming),6),
                            buffer_items=storage,buffer_slots=math.ceil(storage/I.ITEMS[item]['stack'])))
    d["validation"]=I.validation(issues)
    if not d["validation"]["ok"]:
        d.update(place=[],ports=[],blueprint="")
    power=I.power_draw(d["place"])
    return dict(kind="scrap",planet="fulgora",copies=copies,recyclers=n*copies,compact=compact,
                rated_per_min=round(n*copies*PER_MACHINE,5),feed_per_min=round(feed,6),
                feed_per_block=round(feed/copies,6),buffer_min=duration,streams=streams,
                limiting_items=[k for k,v in demand.items() if floor and abs(v/R.SCRAP[k]-floor)<1e-6],
                native_per_min={"scrap":round(feed,6)},peak_mw=round(copies*power['peak_mw'],6),
                materials={k:v*copies for k,v in d["materials"].items()},design=d,
                validation=d["validation"],notes=[
                    "蓝图为单组。多组需并联，各接一条独立进料带，按组均分废料。",
                    "表内为无模组、未计回收增产的长期均值。稀有产出会波动，缓冲按平均流入量计算。",
                    "十二路出口均需持续排空。将过剩物资优先送给其他产线，再转入独立的溢流回收线，缓冲仓不能消除长期剩余。"])
