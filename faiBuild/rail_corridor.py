"""Fit a traffic-rated crossing to two verified standard right-hand corridors."""
from collections import Counter

import industry as I
from rail_junction import SIDES,VECTOR,design as junction,number
from rail_network import checked


def services(network,observations,used):
    """One trip per direction per cycle, including the empty return leg."""
    dest=VECTOR.index(tuple(network["heading"]))
    for order in network["services"]:
        key=order["load"]
        sample=observations.get(key,{})
        if (not isinstance(sample,dict) or
                set(sample)-{"cycle_s","queue","seconds","speed_kmh"}):
            raise ValueError("请按装车站给出往返秒数、排队列数和路口清空时间或速度")
        used.add(key)
        cycle=number(sample.get("cycle_s",60+(2*network["length"]+160)/22),"往返秒数",1,60000)
        spec={k:v for k,v in sample.items() if k!="cycle_s"}
        spec.update(vehicles=len(order["rolling"]),trains_per_min=60/cycle)
        for arm in (dest,(dest+2)%4):
            yield {"from":SIDES[(arm+2)%4],"to":SIDES[arm],**spec}


def midpoint(a,b):
    coords=[None,None]
    for row in (a,b):
        x,y=row["origin"]
        u,v=row["heading"]
        if row["spacing"]!=6:
            raise ValueError("接入段应先转为中心线距 6 格的右行双线")
        if u:
            coords[1]=y+3*u
        else:
            coords[0]=x-3*v
    if None in coords:
        raise ValueError("同向线路应优先共线或接岔，无垂直交叉")
    return coords


def key(row):
    item=row["item"]
    return (item,row["x"],row["y"],row["direction"]%(8 if item=="straight-rail" else 16))


def clearance(net,center):
    """The free length ends at the first switch, platform, or end of either straight."""
    x,y=center
    dx,dy=net["heading"]
    def position(r):
        a,b=r["x"]-x,r["y"]-y
        return a*dx+b*dy,b*dx-a*dy
    tracks=set()
    branch=set()
    for section in net["sections"]:
        i=section["first"]
        own=section["section"] in ("inbound","outbound")
        for r in net["rail"][i:i+section["count"]]:
            along,across=position(r)
            if own and r["item"]=="straight-rail":
                tracks.add((along,across))
            elif abs(across)<=52:
                branch.add(abs(along))
    for r in net["equipment"]+net["stops"]:
        branch.add(abs(position(r)[0]))
    for signal in net["signals"]:
        if signal["item"]=="rail-chain-signal" or abs(position(signal)[1])!=4.5:
            branch.add(abs(position(signal)[0]))
    room=0
    while all((a,b) in tracks for a in (-room-1,room+1) for b in (-3,3)):
        room+=2
    # Also keep the platform clearance and its own throat signals.
    return min(room,max(0,int(min(branch,default=room+4)-4)))


def design(first,second,*,observations=None,turns=None,researched=None,available=None):
    """Validate actual alignments and compute the delta relative to both line plans."""
    left=checked(first)[0]
    right=checked(second)[0]
    center=midpoint(left,right)
    labels=[s["title"] for q in (left,right) for s in q["stops"]]
    if len(set(labels))!=len(labels):
        raise ValueError("接网前须为各站分配独立名称")
    if observations is None:
        observations={}
    if not isinstance(observations,dict) or turns is not None and not isinstance(turns,list):
        raise ValueError("需要按车次记录和转弯方向填报流量")
    used=set()
    flows=[flow for q in (left,right) for flow in services(q,observations,used)]
    if set(observations)-used:
        raise ValueError("流量记录中含未接入的装车站")
    room=min(clearance(net,center) for net in (left,right))
    if available is not None:
        room=min(room,number(available,"路口实测净空",1,4096))
    if room<1:
        raise ValueError("两条正线没有足够的连续直线段")
    node=junction(center,flows+(turns or []),researched=researched,available=room)
    if room<node["radius"]:
        raise ValueError("正线过近车站、信号分岔或掉头环，出口无法容纳整列车")
    return delta(left,right,node,room,used,observations,researched)

def delta(left,right,node,room,used,observations,researched):
    cx,cy=node["center"]
    radius=node["radius"]
    def inside(r):
        return max(abs(r["x"]-cx),abs(r["y"]-cy))<radius
    old={key(row):row for net in (left,right) for row in net["rail"] if inside(row)}
    planned={key(row):row for row in node["rails"]}
    if len(old)!=4*radius or any(d["item"]!="straight-rail" for d in old.values()):
        raise ValueError("交叉区内含其他岔道或不完整轨道")
    remove=[r for k,r in old.items() if k not in planned]
    add=[r for k,r in planned.items() if k not in old]
    before=[r for q in (left,right) for r in q["signals"] if inside(r)]
    def signal(r):
        return key(r)+(r.get("layer",0),)
    sig={signal(r):r for r in before}
    after={signal(r):r for r in node["signals"]}
    added=[r for k,r in after.items() if k not in sig]
    removed=[r for k,r in sig.items() if k not in after]
    materials=Counter(node["materials"])
    materials["rail"]-=len(old.keys()&planned.keys())
    for item in ("rail-chain-signal","rail-signal"):
        materials[item]=sum(r["item"]==item for r in added)
    issues=list(node["validation"].get("issues",()))
    if researched is not None:
        for net in (left,right):
            if net["materials"].get("fluid-wagon") and not {"fluid-handling","fluid-wagon"}<=set(I.research(researched)):
                issues.append(I.issue("research","共网液罐车仍需完成流体运输科技"))
                break
    return dict(kind="rail_join",traffic="right",center=node["center"],junction=node,available=room,
                estimated=sorted(used-set(k for k,v in observations.items() if v.get("cycle_s"))),
                kept_rail=sum(len(q["rail"]) for q in (left,right))-len(remove),
                add_rail=add,remove_rail=remove,add_signals=added,remove_signals=removed,
                add_supports=node["supports"],materials=dict(+materials),
                services=[s for net in (left,right) for s in net["services"]],
                validation=I.validation(issues),steps=[
                    "复核两条干线、站台和出口净空，记录实际往返周期及排队。",
                    "两侧均停运并核实交叉区无车后按增量表施工。保留未变的轨道、站台和时刻表。",
                    "逐个检查信号方向及高度。分方向试车，确认车尾能离开路口，再恢复正常发车。"])
