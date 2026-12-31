"""Traffic-sensitive intersections in the local 2.x six-tile right-hand grid.

Movement strings are rail-planner choices, not entity IDs or absolute blueprint coordinates.
The T geometry and the elevated left turns are derived from the supplied City Block
T-Intersection and 4-Way: Throughput. No legacy curved or straight rail is used.
"""
from collections import Counter, defaultdict
from math import ceil, isfinite
import industry as I
from rail_network import table

SIDES=("north","east","south","west")
VECTOR=((0,-1),(1,0),(0,1),(-1,0))
TYPES={34:"straight-rail",35:"half-diagonal-rail",36:"curved-rail-a",37:"curved-rail-b",
       38:"elevated-straight-rail",39:"elevated-half-diagonal-rail",40:"elevated-curved-rail-a",
       41:"elevated-curved-rail-b",44:"rail-ramp"}
# Outgoing arm relative to incoming arm. +1 is a left turn, +3 a right turn.
FLY={1:"sssrl^llssssll^lrsss",2:"sssssslrssssrssllssrssssrlssssss",3:"sssssslrsssrrsssrrsssrlssssss"}
# Chain entry, chain within conflict zones, normal exit. Preserve the
# relative rail layer when ground and elevated paths pass above each other.
HIGH_CHAIN=((-15.5,-6.5,4,1),(-8.5,-5.5,3,0),(-8.5,-.5,0,0),(-5.5,-12.5,2,0),
            (-5.5,-8.5,1,0),(-4.5,-41.5,0,0),(-3.5,-.5,10,1),(-2.5,-29.5,15,0))
HIGH_SPLITS=((-32.5,-6.5,4,0),(-29.5,-2.5,5,0),(-19.5,-2.5,4,0),(-12.5,-5.5,2,0),
             (-6.5,-32.5,0,0),(-6.5,-2.5,6,1),(-2.5,-19.5,0,0),(-2.5,-6.5,14,1))
T_SPLITS=((-3.5,-5.5,15,0),(5.5,-4.5,4,0),(-2.5,1.5,11,0),
          (-7.5,-8.5,2,0),(7.5,-8.5,6,0),(-5.5,-4.5,4,0),
          (3.5,-5.5,9,0),(2.5,1.5,13,0),(-.5,4.5,12,0))


def rotate(x,y,d,h,k):
    for _ in range(k):
        x,y=-y,x
    return (x,y,(d+4*k)%16,h)


def end(arm,r,incoming):
    dx,dy=VECTOR[arm]
    sign=1 if incoming else -1
    return (dx*r+sign*dy*3,dy*r-sign*dx*3,(4*arm+8*incoming)%16,0)


def trace(start,choices):
    """Check each step, including ramp descent and all rail-end parities."""
    x,y,d,h=start
    for turn in choices:
        spec=table()[f"{d},{h}"]
        if [x%2,y%2]!=spec["par"]:
            raise ValueError("路口与轨端网格不对齐")
        goal=(d+dict(l=-1,s=0,r=1).get(turn,0))%16
        c=next((r for r in spec["c"] if r[6]==goal and (r[7]!=h)==(turn=="^")),None)
        if c is None:
            raise ValueError("当前轨端不支持这条路口路径")
        rid,face,dx,dy,ox,oy,after,layer=c
        x0,y0=x-dx,y-dy
        x,y,d,h=x0+ox,y0+oy,after,layer
        yield (rid,x0,y0,face),(x,y,d,h)


def number(v,key,lo,hi):
    if type(v) not in (float,int) or not isfinite(v) or not lo<=v<=hi:
        raise ValueError(key+"超出范围")
    return v


def demand(flows):
    if not isinstance(flows,list) or not 1<=len(flows)<=128:
        raise ValueError("需要逐方向的每分钟列车流量")
    ways=set()
    load=Counter()
    longest=2
    queue=0
    pressure=0
    for r in flows:
        if not isinstance(r,dict) or set(r)-{"from","to","trains_per_min","vehicles","speed_kmh","queue","seconds"}:
            raise ValueError("请按来向、去向、车次和编组填报")
        a,b=r.get("from"),r.get("to")
        if a not in SIDES or b not in SIDES or a==b:
            raise ValueError("路口只允许跨方向通行，掉头请走站端回环")
        vehicles=r.get("vehicles")
        if type(vehicles)!=int or not 2<=vehicles<=9:
            raise ValueError("填写机车和车厢总数")
        longest=max(vehicles,longest)
        speed=number(r.get("speed_kmh",80),"路口车速",1,300)/3.6
        rate=number(r.get("trains_per_min"),"车次",.001,120)
        # Time spent from the entrance signal to the LAST vehicle exiting.
        # The estimate is only a planning input. Observed clearance takes precedence.
        duration=number(r.get("seconds",(38+7*vehicles)/speed+1.25),"清空时间",.1,3600)
        q=number(r.get("queue",0),"排队列数",0,100)
        pressure+=rate*duration/60
        queue=max(queue,q)
        ways.update((SIDES.index(a),SIDES.index(b)))
        load[a+"-"+b]+=rate
    return sorted(ways),dict(load),longest,queue,pressure


def design(center,flows,*,researched=None,available=None,exit_space=None,arms=None):
    cx,cy=I.coord(center)
    if cx%2 or cy%2:
        raise ValueError("路口中心须在偶数网格上")
    ways,load,longest,queue,pressure=demand(flows)
    if arms is not None:
        if (not isinstance(arms,list) or any(t not in SIDES for t in arms) or len(set(arms))!=len(arms)
                or not set(ways)<={SIDES.index(t) for t in arms}):
            raise ValueError("通行方向必须全部接入现有铁路线")
        ways=sorted(SIDES.index(t) for t in arms)
    if len(ways)<3:
        raise ValueError("没有三向交叉，复用现有双线或用双线弯道")
    tech=I.research(researched)
    issues=[]
    if tech is not None and not {"railway","automated-rail-transportation"}<=set(tech):
        issues.append(I.issue("rail","先完成自动铁路运输和信号科技"))
    available=number(available if available is not None else 4096,"路口可用半径",1,4096)
    pocket=2*ceil((7*longest+5)/2)
    congested=pressure>=.70 or queue>=2
    busy=congested or pressure>=.30 or queue>=1
    allow_high=tech is None or "elevated-rail" in tech
    turns=any((SIDES.index(a)-SIDES.index(b))%2 for a,b in (k.split("-") for k in load))
    complete=len(ways)==4
    grade=complete and congested and allow_high and available>=48+pocket
    if grade:
        style="elevated-left" if turns else "overpass"
    elif complete:
        style="flat-four" if turns else "crossing"
    else:
        style="split-t" if busy else "flat-t"
    span=48 if grade else 22 if turns or not complete else 10
    radius=span+pocket
    if available<radius:
        issues.append(I.issue("space","路口净空不足，不能缩短出口闭塞区",required=radius))
    if exit_space is not None and (not isinstance(exit_space,dict) or set(exit_space)!={SIDES[a] for a in ways}):
        raise ValueError("每个出口都需要实际可停车长度")
    for a in ways:
        if exit_space is not None and number(exit_space[SIDES[a]],"出口长度",0,8192)<pocket:
            issues.append(I.issue("short_exit","车尾会占用交叉区",arm=SIDES[a],minimum=pocket))
    if congested and complete and not grade:
        issues.append(I.issue("capacity","立交净空或科技不足，保留平交并限制同时派车",level="warning"))
    if pressure>=1 or queue>=2:
        issues.append(I.issue("backlog","按方向复测通行时间和排队长度，饱和时分批放行或另择接入点",level="warning"))
    routes=[]
    rails={}
    signals=[]
    supports=[]
    def add(x,y,d,h=0,chain=True):
        signals.append(dict(item="rail-chain-signal" if chain else "rail-signal",x=cx+x,y=cy+y,
                            direction=d,layer=h))
    for a in ways:
        dx,dy=VECTOR[a]
        for b in ways:
            delta=(b-a)%4
            if not delta or not turns and complete and delta!=2:
                continue
            if style=="elevated-left":
                path=FLY[delta]
            elif style=="overpass" and a%2==0:
                # Straight ramp over both lines, 16 tiles between ramp ends.
                path="s"*12+"^"+"s"*8+"^"+"s"*12
            elif delta==2:
                path="s"*span
            else:
                offset=10 if delta==1 else 16
                side="l" if delta==1 else "r"
                pad="s"*((span-offset)//2)
                path=pad+side*4+pad
            start=end(a,radius,True)
            extra="s"*(pocket//2)
            choices=extra+path+extra
            indices=[]
            for piece,last in trace(start,choices):
                indices.append(rails.setdefault(piece,len(rails)))
            if last!=end(b,radius,False):
                raise ValueError("路口路径未在正确车道闭合")
            routes.append(dict(entry=SIDES[a],exit=SIDES[b],pieces=indices,choices=choices))
        # The entry signal is upstream of every split, the exit signal beyond
        # every merge. No ordinary signal in the conflict box can admit a tail.
        z=span-.5
        add(dx*z+dy*4.5,dy*z-dx*4.5,a*4)
        add(dx*z-dy*4.5,dy*z+dx*4.5,(a*4+8)%16,chain=False)
    if style=="split-t":
        off=(next(k for k in range(4) if k not in ways)-2)%4
        for args in T_SPLITS:
            add(*rotate(*args,off))
    if style=="elevated-left":
        for k in range(4):
            for args in HIGH_CHAIN+HIGH_SPLITS:
                x,y,d,h=rotate(*args,k)
                if (x,y,d)==(8.5,.5,8):
                    y=-.5
                add(x,y,d,h)
            x,y,d,_=rotate(-3,-3,2,0,k)
            supports.append(dict(item="rail-support",x=cx+x,y=cy+y,direction=d%8))
    pieces=[dict(item=TYPES[rid],x=cx+x,y=cy+y,direction=d) for rid,x,y,d in rails]
    costs=Counter(r["item"] for r in signals+supports)
    for k,x,y,d in rails:
        costs["rail-ramp" if k==44 else "rail"]+=3 if k in (36,37,40,41) else 1
    ports={}
    for a in ways:
        ports[SIDES[a]]={}
        for key,inbound in (("enter",True),("leave",False)):
            x,y,d,_=end(a,radius,inbound)
            ports[SIDES[a]][key]=dict(pos=[cx+x,cy+y],direction=d)
    return dict(kind="rail_junction",center=[cx,cy],traffic="right",style=style,
                span=span,radius=radius,trains_per_min=load,flat_occupation=round(pressure,4),
                queue=queue,vehicles=longest,clear_exit=pocket,ports=ports,
                rails=pieces,supports=supports,signals=signals,routes=routes,materials=dict(costs),
                validation=I.validation(issues),steps=["复核双线行车方向、流量与出口长度。",
                "先保护既有进路，再接支线。核对桥墩、坡道及每个信号所在层。",
                "逐方向试车，车尾通过出站信号后才可放行冲突方向。"])
