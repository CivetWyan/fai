"""Ground rail plans for one-way, right-hand freight. All positions are tile coordinates.

The City Block straight pair, Smart Supply refuelling interrupt and mixed
factory yards in the local 2.x blueprint books inform the topology. The
geometry is regenerated from the installed 2.x rail planner's end table.
"""
from collections import Counter
from functools import cache
import json

import industry as I
from math import ceil, floor
from pathlib import Path

DIR={(0,-1):0,(1,0):4,(0,1):8,(-1,0):12}
NAMES={34:"straight-rail",36:"curved-rail-a",37:"curved-rail-b"}
ROOT=Path(__file__).resolve().parent
LEFT=("left",)*8


@cache
def table():
    return json.loads((ROOT.parent/"faiDo"/"client"/"rail_table.json").read_text())


@cache
def products():
    data=json.loads((ROOT/"data"/"gamedata.json").read_text())
    liquids={c["name"] for r in data["recipes"].values()
             for k in ("ingredients","results") for c in r.get(k,()) if c["type"]=="fluid"}
    return data["items"],liquids


def expand(start,heading,steps):
    """Turn a sequence of normal rail planner choices into independently resumable pieces."""
    x,y=start
    result=[]
    for step in steps:
        spec=table()[str(heading)+",0"]
        if [x%2,y%2]!=spec["par"]:
            raise ValueError("轨端坐标不在当前方向的轨道网格上")
        turn={"straight":0,"left":-1,"right":1}.get(step)
        if turn is None:
            raise ValueError("轨道只支持直行和左右转弯")
        after=(heading+turn)%16
        candidate=next((q for q in spec["c"] if q[0] in NAMES and q[6]==after and q[7]==0),None)
        if not candidate:
            raise ValueError("该轨端不能这样接轨")
        item,d,dx,dy,ox,oy,_,_=candidate
        a,b=x-dx,y-dy
        end=[a+ox,b+oy]
        result.append(dict(item=NAMES[item],x=a,y=b,direction=d,start=[x,y],heading=heading,
                           step=step,end=end,after=after,cost=1 if item==34 else 3))
        x,y=end
        heading=after
    return result,[x,y],heading


def shift(width,side):
    """Two 45-degree bends and optional diagonal straights, all on the ground."""
    if width<8 or width%2:
        raise ValueError("换线位移必须是至少 8 格的偶数")
    other="left" if side=="right" else "right"
    return (side,side)+("straight",)*((width-8)//2)+(other,other)


def clearance(row):
    """Conservative construction envelope, including bends and diagonal rails."""
    x,y=row["start"]
    a,b=row["end"]
    if row["item"]=="straight-rail" and row["direction"]%4==0:
        return {(int(row["x"])+i,int(row["y"])+j) for i in (-1,0) for j in (-1,0)}
    # A bounding box for the chord alone misses the outside of a curve.
    return {(i,j) for i in range(floor(min(x,a))-2,ceil(max(x,a))+2)
            for j in range(floor(min(y,b))-2,ceil(max(y,b))+2)}


def manifests(trains):
    if not isinstance(trains,list) or not 1<=len(trains)<=8:
        raise ValueError("需要 1 至 8 份独立列车清单")
    items,liquids=products()
    orders={}
    for train in trains:
        if not isinstance(train,dict) or set(train)!={"id","wagons"}:
            raise ValueError("每列车只指定编号和有序车厢清单")
        name,slots=train["id"],train["wagons"]
        if not isinstance(name,str) or not name.strip() or len(name)>48 or name in orders:
            raise ValueError("列车编号必须唯一")
        if not isinstance(slots,list) or not 1<=len(slots)<=8:
            raise ValueError("一台前置机车牵引 1 至 8 节车厢")
        cars=[]
        for i,item in enumerate(slots,1):
            if not isinstance(item,str) or item not in items and item not in liquids:
                raise ValueError("每节车厢必须指定且只能指定一种已知物资")
            fluid=item in liquids
            cars.append(dict(slot=i,item=item,wagon="fluid-wagon" if fluid else "cargo-wagon",
                             capacity=50000 if fluid else 40*items[item]["stack_size"]))
        orders[name]=cars
    return orders


def check_cargo(order,observed):
    """Never validate by aggregate train contents. An empty car stays assigned to its slot."""
    if not isinstance(observed,list) or len(observed)!=len(order):
        raise ValueError("整列车必须逐厢回读")
    for i,(slot,row) in enumerate(zip(order,observed),1):
        if (row.get("slot")!=i or row.get("wagon")!=slot["wagon"]
                or not isinstance(row.get("contents"),dict)
                or any(item!=slot["item"] or type(n) not in (int,float) or not 0<=n<=slot["capacity"]
                       for item,n in row["contents"].items())):
            raise ValueError(f"第 {i} 节车厢车型或货物与计划不符")
    return True


def fuel_interrupt(station,name,threshold=30):
    if type(threshold)!=int or not 1<=threshold<=100:
        raise ValueError("燃料阈值应为 1 至 100")
    return dict(name=name,conditions=[dict(type="fuel_item_count_any",compare_type="and",
                condition=dict(first_signal=dict(type="virtual",name="signal-fuel-parameter"),
                               comparator="<",constant=threshold))],
                targets=[dict(station=station,allows_unloading=False,
                              wait_conditions=[dict(type="fuel_full",compare_type="and"),
                                               dict(type="time",compare_type="or",ticks=3600)])],
                inside_interrupt=False)


def schedule(name,load,drop,fuel,threshold=30):
    """Each train owns its schedule. A starved input or a full belt must not pin an entire line."""
    def record(stop,kind,unload):
        return dict(station=stop,allows_unloading=unload,
                    wait_conditions=[dict(type=kind,compare_type="or"),
                                     dict(type="time",compare_type="or",ticks=1800)])
    return dict(records=[record(load,"full",False),record(drop,"empty",True)],
                interrupts=[fuel_interrupt(fuel,name+"-refuel",threshold)])


def station_equipment(stops):
    """Two arm rows with one independent buffer per position, or a pump and its pipe."""
    rows=[]
    for stop in stops:
        dx,dy=next(v for v,d in DIR.items() if d==stop["direction"])
        for port in stop["ports"]:
            facing=port["direction"]
            label=dict(material=port["item"],wagon_slot=port["slot"],platform=stop["title"])
            def add(item,x,y,d="north"):
                rows.append(dict(item=item,x=x,y=y,direction=d,**label))
            for x,y in port["marks"]:
                if port["kind"]=="pump":
                    add("pump",x,y,facing)
                    add("pipe",x-dy*1.5,y+dx*1.5)
                else:
                    add("fast-inserter",x,y,facing)
                    add("iron-chest",x-dy,y+dx)
                    add("fast-inserter",x-2*dy,y+2*dx,facing)
    return rows


def design(origin,heading,length,trains,*,spacing=6,name="FAI",threshold=30,researched=None,bypass=None,through=False,load_siding_only=False,exit_length=0):
    """origin is the WESTBOUND rail end at the home loop, in a local eastward frame."""
    if (not isinstance(heading,(list,tuple)) or len(heading)!=2 or any(type(v)!=int for v in heading)
            or not isinstance(origin,(list,tuple)) or len(origin)!=2 or any(type(v)!=int for v in origin)
            or tuple(heading) not in DIR or type(length)!=int or length%2 or not 80<=length<=2048
            or type(spacing)!=int or spacing%2 or not 6<=spacing<=16
            or not isinstance(name,str) or not name.strip() or len(name)>48):
        raise ValueError("需要轴对齐的双线、偶数长度和 6 至 16 格的偶数线距")
    orders=manifests(trains)
    if bypass is None:
        bypass=len(orders)>1
    if type(bypass)!=bool or type(through)!=bool or len(orders)>1 and not bypass:
        raise ValueError("多列车站场需要独立停靠线")
    if through and (not bypass or len(orders)<2):
        raise ValueError("保留正线站台需要已有服务和新增避让线")
    if type(load_siding_only)!=bool or load_siding_only and (not through or len(orders)!=2):
        raise ValueError("单侧接岔仅用于保留原有双线的第二车次")
    dx,dy=heading
    front=DIR[tuple(heading)]
    back=(front+8)%16
    def at(u,v):
        return [origin[0]+dx*u-dy*v,origin[1]+dy*u+dx*v]
    rail=[]
    paths=[]
    signals=[]
    stops=[]
    services=[]
    def run(start,d,steps,section):
        rows,end,out=expand(start,d,steps)
        paths.append(dict(section=section,first=len(rail),count=len(rows)))
        rail.extend(rows)
        return end,out
    def signal(u,v,sign,chain=False):
        x,y=at(u,v+sign*1.5)
        signals.append(dict(item="rail-chain-signal" if chain else "rail-signal",x=x,y=y,
                            direction=back if sign==1 else front,traffic=front if sign==1 else back))
    def stop(u,v,sign,role,title,cars):
        track=at(u,v)
        x,y=at(u,v+sign*2)
        facing=front if sign==1 else back
        ports=[]
        for j,slot in enumerate(cars,1):
            center=u-sign*(3+7*j)
            fluid=slot["wagon"]=="fluid-wagon"
            offsets=(-2.5,2.5) if fluid else (-2.5,-1.5,-.5,.5,1.5,2.5)
            # The train stops with each carriage centred over straight track.
            ports.append(dict(**slot,center=at(center,v),kind="pump" if fluid else "inserter",
                              marks=[at(center+n,v+(2 if fluid else 1.5)*sign) for n in offsets],
                              direction=(facing+(12 if role=="load" else 4))%16 if fluid
                                    else (facing+(4 if role=="load" else 12))%16))
        stops.append(dict(item="train-stop",x=x,y=y,direction=facing,track=track,role=role,title=title,
                          train_limit=1,engine=at(u-sign*3,v),ports=ports))
        return stops[-1]
    def straight(n):
        if n<0 or n%2:
            raise ValueError("站场长度或位置不合轨道网格")
        return ("straight",)*(n//2)
    longest=max(1+len(cars) for cars in orders.values())
    pocket=2*ceil((7*longest+8)/2)
    width=12
    throat=width+10
    bay=pocket+12
    siding=2*throat+bay
    fuel_length=siding+16 if bypass else max(26,pocket+4)
    if through:
        first=1+len(next(iter(orders.values())))
        fuel_length=max(26,2*ceil((7*first+8)/2)+4)
        if 7*longest+3>fuel_length:
            raise ValueError("既有加油站容不下新增列车")
    # A wall gate must cross a straight section outside the platform.
    # Leave the stop and the parked train fixed while moving the S bend.
    if type(exit_length)!=int or exit_length%2 or not 0<=exit_length<=256:
        raise ValueError("站外直轨延长量必须为 0 至 256 之间的偶数")
    fuel_stop=fuel_length-3
    fuel_length+=exit_length
    bend=26-spacing+10
    start=fuel_length+bend
    end=length+bend
    compact=not bypass and len(orders)==1 and length-start<2*pocket+5
    if length-start<(pocket+4 if compact else pocket*2):
        raise ValueError("双线正线过短，不能容纳整列车和站间信号")
    def section(u,v,d,steps,label,goal):
        actual=run(at(u,v),d,steps,label)
        if actual!=goal:
            raise ValueError("弯轨没有闭合 "+label)
    section(0,0,back,LEFT,"home-turn",(at(0,26),front))
    section(0,26,front,straight(fuel_length),"fuel",(at(fuel_length,26),front))
    section(fuel_length,26,front,shift(26-spacing,"left"),"outbound-neck",(at(start,spacing),front))
    section(start,spacing,front,straight(length-start),"outbound",(at(length,spacing),front))
    section(length,spacing,front,shift(26-spacing,"right"),"field-neck",(at(end,26),front))
    section(end,26,front,LEFT,"field-turn",(at(end,0),back))
    section(end,0,back,straight(end),"inbound",(at(0,0),back))
    stride=max(46,pocket+6)
    def blocks(a,b,v,sign):
        if b-a<pocket:
            raise ValueError("信号间距不足以容纳最长列车")
        n=max(1,(b-a)//stride)
        for i in range(n+1):
            signal(a+.5+(b-a)*i//n,v,sign)
    def branch(a,v,sign,role,title,cars):
        # Keep both the main line and the station route signalled. A train
        # may wait only after clearing the points or before entering them.
        d=front if sign>0 else back
        b=a+sign*siding
        outer=v+sign*width
        steps=shift(width,"right")+straight(bay)+shift(width,"left")
        section(a,v,d,steps,title,(at(b,v),d))
        signal(a-sign*2.5,v,sign,True)
        signal(a+sign*(throat+1.5),outer,sign)
        signal(a+sign*12.5,v,sign)
        signal(b-sign*12.5,v,sign,True)
        signal(b-sign*(throat+1.5),outer,sign,True)
        signal(b+sign*2.5,v,sign)
        return stop(b-sign*(throat+5),outer,sign,role,title,cars)
    if through:
        fuel=stop(fuel_stop,26,1,"fuel",name+"-fuel",[])
        signal(1.5,26,1)
        pitch=siding+pocket+8
        nearest=pocket+10
        farthest=nearest+siding+(len(orders)-2)*pitch
        if length-farthest-start<pocket+6:
            raise ValueError("共线段不足以接入新站，请另选支线接入点")
        # Leave one complete train before each split. The two original
        # stations and their approaches stay clear of the new switch legs.
        for u,v,sign,space in ((start+2,spacing,1,length-farthest-start-6),
                              (end-4,0,-1,end-farthest-8)):
            if sign==-1 and load_siding_only:
                # Keep the returning line intact. Put the new stop in the
                # second block, with the entire train behind the first one.
                blocks(pocket+2,end-4,0,-1)
                continue
            for i in range(max(1,space//stride)):
                signal(u+.5+i*stride*sign,v,sign)
    elif bypass:
        fuel=branch(8,26,1,"fuel",name+"-fuel",[])
        pitch=siding+pocket+8
        zone=len(orders)*pitch
        # Load on the outbound side of the field. Discharge on the
        # inbound side of the base. The two yards can overlap in u.
        if length-start<zone+pocket+8:
            raise ValueError(f"双线站场需要至少 {start+zone+pocket+8} 格长度")
        blocks(start+2,length-zone-5,spacing,1)
        blocks(zone+6,end-4,0,-1)
    else:
        fuel=stop(fuel_stop,26,1,"fuel",name+"-fuel",[])
        signal(1.5,26,1)
        if compact:
            signal(start+1.5,spacing,1)
        else:
            blocks(start+2,length-pocket-3,spacing,1)
        blocks(pocket+2,end-4,0,-1)
    for i,(train,cars) in enumerate(orders.items()):
        tag=name+"-"+train
        if bypass and (not through or i):
            anchor=(nearest+(i-1)*pitch if through else 8+i*pitch)+siding
            drop=(stop(pocket+11,0,-1,"drop",tag+"-in",cars) if load_siding_only
                  else branch(anchor,0,-1,"drop",tag+"-in",cars))
            load=branch(length-anchor,spacing,1,"load",tag+"-out",cars)
        else:
            drop=stop(1,0,-1,"drop",tag+"-in",cars)
            load=stop(length-1,spacing,1,"load",tag+"-out",cars)
        depot=(load if load_siding_only and i else
               drop if bypass and (not through or i) else fuel)
        face=depot["direction"]
        engine=depot["engine"]
        sign=1 if face==front else -1
        rolling=[dict(item="locomotive",direction=face,pos=engine)]
        for slot in cars:
            z=7*slot["slot"]*sign
            rolling.append(dict(item=slot["wagon"],direction=face,pos=[engine[0]-z*dx,engine[1]-z*dy],
                                material=slot["item"]))
        services.append(dict(id=train,manifest=cars,rolling=rolling,load=load["title"],drop=drop["title"],
                     fuel=fuel["title"],schedule=schedule(tag,load["title"],drop["title"],fuel["title"],threshold)))
    equipment=station_equipment(stops)
    materials=Counter(r["item"] for r in signals+stops+equipment)
    materials["rail"]=sum(r["cost"] for r in rail)
    for service in services:
        materials.update(c["item"] for c in service["rolling"])
    required={"railway","automated-rail-transportation"}
    if materials["fluid-wagon"]:
        required.update(("fluid-wagon","fluid-handling"))
    issues=[]
    if researched is not None and (missing:=required-set(I.research(researched))):
        issues.append(I.issue("research","需要已完成的铁路和运输科技",missing=sorted(missing)))
    return dict(kind="rail_network",origin=list(origin),heading=list(heading),length=length,
                name=name,threshold=threshold,through=through,load_siding_only=load_siding_only,
                exit_length=exit_length,
                spacing=spacing,traffic="right",tracks=2,bypass=bypass,rail=rail,sections=paths,
                stops=stops,signals=signals,equipment=equipment,services=services,materials=dict(materials),
                validation=I.validation(issues),steps=[
                    "现场核验双线、两端回环和独立站场净空，复核每段轨端。",
                    "按右行方向安装信号，进岔用链式信号，出岔后留整车长度。",
                    "逐车厢接独立装卸带或泵管，核实燃料供给和车站名，再按编组设置时刻表与补给中断。",
                    "实测每节车厢、卸货口和返程，未见实物前不计入送达。"])


def checked(existing):
    """Regenerate the railway before deriving any crossing or extension."""
    if (not isinstance(existing,dict) or existing.get("kind")!="rail_network"
            or existing.get("traffic")!="right" or existing.get("tracks")!=2
            or not existing.get("validation",{}).get("ok") or not existing.get("services")):
        raise ValueError("只能复用核验过的右行双线")
    try:
        orders=[dict(id=q["id"],wagons=[r["item"] for r in q["manifest"]]) for q in existing["services"]]
        options={k:existing[k] for k in ("origin","heading","length","spacing","name","threshold")}
        options["bypass"]=existing["bypass"]
        options["exit_length"]=existing.get("exit_length",0)
    except (TypeError,KeyError) as exc:
        raise ValueError("复用方案缺少线路或编组记录") from exc
    before=design(**options,trains=orders,through=existing.get("through",False),
                  load_siding_only=existing.get("load_siding_only",False))
    for key in ("rail","signals","services","stops","sections","equipment"):
        if existing.get(key)!=before[key]:
            raise ValueError("实测轨道、信号、站台或编组与原计划不符，需复勘 "+key)
    options.pop("bypass")
    return before,options,orders


def extend(existing,trains,*,researched=None,load_siding_only=False):
    """Bill only the delta. Re-signalling needs a separate, protected construction stage."""
    before,options,orders=checked(existing)
    manifests(trains)
    after=design(**options,trains=orders+trains,researched=researched,bypass=True,
                 load_siding_only=load_siding_only,
                 through=not before["bypass"] or before["through"])
    if (before["rail"]!=after["rail"][:len(before["rail"])]
            or before["stops"]!=after["stops"][:len(before["stops"])]
            or before["services"]!=after["services"][:len(orders)]):
        raise ValueError("新站侵入既有正线或站台，改从其他区段接入")
    removed=[e for e in before["signals"] if e not in after["signals"]]
    added=[e for e in after["signals"] if e not in before["signals"]]
    needed=Counter(after["materials"])-Counter(before["materials"])
    # Provision new signals before dismantling any old block.
    for k in ("rail-signal","rail-chain-signal"):
        needed[k]=sum(1 for r in added if r["item"]==k)
    return dict(kind="rail_share",network=after,kept_rail=len(before["rail"]),
                added_rail=after["rail"][len(before["rail"]):],kept_stops=len(before["stops"]),
                add_signals=added,remove_signals=removed,materials=dict(+needed),
                add_equipment=after["equipment"][len(before["equipment"]):],
                validation=after["validation"],steps=[
                    "按既有回读复核正线、车站、信号与时刻表，预留新站独立装卸区。",
                    "等原车停稳并封锁接入区后接岔，先核验新信号，再拆除受影响的旧信号。",
                    "逐列核对进路、车厢分配和补给中断后放行，共线车辆不得改变原车货物。"])

