"""A closed-loop rate limit on the first belt of a dedicated solid bus takeoff.

The splitter prefers the branch. A disabled belt backs up, so further items
continue down the old bus. Pulse counts come from the gate itself. Power
loss stops earning credits. Feedback is local to one item on one takeoff.
"""
import math

import geo
import integrity
import meter


def _sites(b,gate):
    """Find a compact group within copper reach of the gate and of each other."""
    x,y=gate["tx"],gate["ty"]
    keep=set(b.occ)
    for p in b.ports:
        if "feed_from" in p:keep.add(tuple(p["feed_from"]))
        if p.get("flow") in geo.VEC:
            dx,dy=geo.VEC[p["flow"]]
            u,v=p["belt_tile"]
            keep.add((u+dx,v+dy))
    for e in b.ents:
        if geo.etype(e["name"])=="inserter":
            keep.update(geo.inserter_ends(dict(n=e["name"],x=e["x"],y=e["y"],d=e["d"])))
    offsets=sorted(((i,j)for i in range(-5,6)for j in range(-5,6)),key=lambda t:(t[0]**2+t[1]**2,-t[0],t[1]))
    for i,j in offsets:
        for w,h,d in ((3,2,0),(2,3,4)):
            cells=[(x+i+u,y+j+v)for u in range(w)for v in range(h)]
            if any(t in keep or (t[0]-x)**2+(t[1]-y)**2>5.5**2 for t in cells):continue
            return [(x+i+(k if not d else 0),y+j+(k if d else 0),d)for k in range(3)]


def add(b,plan,items,tech):
    if not tech.entity("arithmetic-combinator"):return {}
    info={}
    for item in sorted(items):
        # Don't claim to balance multiple branches from the same old lane.
        taps=[e for e in b.ents if e.get("replaces") and e.get("lane")==item]
        rate=plan.get("input_budget",{}).get(item,{}).get("recommended",0)
        if len(taps)!=1 or not 0<rate<=3600:continue
        e=taps[0]
        index=b.occ.get((e["tx"]+1,e["ty"]+1))
        if index is None:continue
        gate=b.ents[index]
        if geo.etype(gate["name"])!="transport-belt" or gate.get("branch_meter"):continue
        loc=_sites(b,gate)
        if not loc:continue
        # Remain below signed 32-bit limits even at a full turbo belt.
        cap=max(4,min(360,math.ceil(rate/6)))
        roles=[
            ("spent",dict(first_signal={"type":"item","name":item},operation="*",second_constant=-meter.COST)),
            ("earn",dict(first_constant=max(1,round(rate*1000)),operation="+",second_constant=0)),
            ("balance",dict(first_signal=meter.CREDIT,operation="%",second_constant=meter.COST*cap))]
        for (role,spec),(x,y,d) in zip(roles,loc):
            b.add("arithmetic-combinator",x,y,d,branch_meter=dict(item=item,role=role),
                  arithmetic=dict(spec,output_signal=meter.CREDIT))
        gate.pop("circuit",None)
        gate["branch_meter"]=dict(item=item,role="gate")
        # In the canonical frame flow is south and the takeoff is on the east.
        e["output_priority"]="left"
        info[item]=dict(per_min=rate,burst=cap,signal=meter.CREDIT["name"])
    if info:
        integrity.repair_power(b)
        b.notes.append("总线支路按脉冲计数限流。先通电、检查运算器和双线反馈，再启用支路优先的分流器。")
    return info


def blueprint(src,entities,wires):
    groups={}
    for e,d in zip(src,entities):
        piece=e.get("branch_meter")
        if not piece:continue
        ids=groups.setdefault(piece["item"],{})
        role=piece["role"]
        ids[role]=d["entity_number"]
        if role=="gate":
            d["control_behavior"]=dict(circuit_enabled=True,circuit_read_hand_contents=True,circuit_contents_read_mode=0,
                circuit_condition=dict(first_signal=meter.CREDIT,comparator=">",constant=0))
        else:
            d["control_behavior"]=dict(arithmetic_conditions=e["arithmetic"])
    for ids in groups.values():
        ids['arm']=ids['gate']
        wires.extend([ids[a],i,ids[b],j]for a,i,b,j in meter.WIRES)
