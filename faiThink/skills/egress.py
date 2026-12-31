"""Reopen a temporary construction passage without touching an operating line."""
import math
from collections import deque

from faiThink.core.registry import slot_key
from faiThink.skills.base import DELTAS, Step, walk


def neighbours(cell):
    x,y=cell
    for dx,dy in DELTAS.values():
        yield x+dx,y+dy


def component(wm,start,limit=48,*,blocked=()):
    distance={start:0}
    todo=deque([start])
    while todo and len(distance)<limit:
        here=todo.popleft()
        for cell in neighbours(here):
            if cell not in distance and cell not in blocked and wm.tile(cell)==".":
                distance[cell]=distance[here]+1
                todo.append(cell)
    return distance


def staging_access(wm,point):
    """Exclude small pockets disconnected from the character before issuing a walk."""
    cell=tuple(map(math.floor,point))
    region=component(wm,cell,180)
    return len(region)>=180 or tuple(map(math.floor,wm.pos)) in region


def outside_before_build(wm,step):
    """Step to the open side before a machine or a whole row seals the worker in."""
    from faiThink.config import prototypes
    from faiThink.skills.base import footprint
    if (step.name not in ("place","place_series") or not wm.complete or wm.players
            or wm.mem.get("shared") or wm.me.get("remote_view") or wm.mem.get("egress")
            or step.expect.get("replaces") or not wm.fresh("self","view")):
        return
    item=step.args.get("item")
    kind=prototypes()["entities"].get(item,{}).get("type")
    if not kind or kind in ("transport-belt","underground-belt","splitter","straight-rail",
                             "heat-pipe","gate","solar-panel-equipment","land-mine"):
        return
    if step.name=="place":
        marks=[(step.args["x"],step.args["y"],step.args.get("direction",0))]
    else:
        marks=step.args["marks"]
    blocked=set()
    for x,y,facing in marks:
        blocked.update(footprint(dict(item=item,x=x,y=y,direction=facing)))
    start=tuple(map(math.floor,wm.pos))
    if wm.tile(start)!=".":
        return
    pocket=component(wm,start,180,blocked=blocked)
    if len(pocket)>=180:
        return
    # Only intervene when the current plan closes a previously usable way out.
    free=component(wm,start,len(pocket)+280)
    if len(free)<len(pocket)+90:
        return
    options=[]
    for x,y in free.keys()-pocket.keys()-blocked:
        q=(x+.5,y+.5)
        distance=math.dist(wm.pos,q)
        if distance<1.6 or distance>15 or free[x,y]>22:
            continue
        far=max(math.dist(q,m[:2]) for m in marks)
        if far>max(8,wm.me.get("build_distance",0)+1):
            continue
        if any(math.dist(q,h["pos"])<wm.cfg["reflex"]["avoid_radius"]
               for h in wm.local.get("nests",{}).values()):
            continue
        # Prefer a stationary, generous workspace within actual click reach.
        room=sum(c not in blocked and wm.tile(c)=="." for c in neighbours((x,y)))
        rank=(far>7.6, bool(wm.at(q)),room<3, free[x,y]+.3*far)
        options.append((rank,q))
    tested=set()
    for _,q in sorted(options):
        cell=tuple(map(math.floor,q))
        if cell in tested:
            continue
        outside=component(wm,cell,180,blocked=blocked)
        if len(outside)<180:
            tested.update(outside)
            continue
        move=walk(wm,q,"先走到工位外侧，保留施工出口",.55,step.project)
        if wm.tick-wm.mem["failures"].get(move.key,{}).get("tick",-3600)>1800:
            return move


def leave(wm):
    if (not wm.complete or wm.mem.get("egress") or wm.mem.get("shared") or wm.players or wm.me.get("remote_view")
            or not wm.fresh("self","view","inv")):
        return
    route=wm.mem.get("construction_exit")
    if route:
        dest=route["dest"]
        if (route["surface"]==wm.surface and wm.tick-route["tick"]<1800 and
                wm.tile(dest)=="." and math.dist(dest,wm.pos)>1):
            return walk(wm,dest,"走出临时施工通道",.65,route["project"])
        wm.mem.pop("construction_exit",None)
    # Near a tile edge the character centre can lie just inside the tile
    # of a pipe. Use the nearest actual floor in that case.
    start=tuple(map(math.floor,wm.pos))
    if wm.tile(start)!=".":
        x,y=start
        options=[(u,v) for u in range(x-1,x+2) for v in range(y-1,y+2) if wm.tile((u,v))=="."]
        if not options:
            return
        start=min(options,key=lambda c:math.dist(wm.pos,(c[0]+.5,c[1]+.5)))
    room=component(wm,start)
    if len(room)>12:
        return
    exits=[]
    for x,y in sorted({c for r in room for c in neighbours(r)}-room.keys()):
        pos=[x+.5,y+.5]
        if math.dist(pos,wm.pos)>6:
            continue
        row=wm.at(pos,"pipe")
        if not row or not wm.registry.owns(wm.surface,row) or row.get("fluid") or row.get("summary"):
            continue
        pid=wm.registry.owned[slot_key(wm.surface,pos)]["project"]
        p=wm.registry.projects.get(pid,{})
        if (p.get("status")!="building" or p.get("delivered") or p.get("started")
                or p.get("owner")!="self" or p.get("surface")!=wm.surface):
            continue
        if not any(d["item"]=="pipe" and [d["x"],d["y"]]==pos for d in p["parts"]):
            continue
        for t in neighbours((x,y)):
            if t in room or wm.tile(t)!=".":
                continue
            outside=component(wm,t)
            if len(outside)<24:
                continue
            for (u,v),steps in outside.items():
                dest=[u+.5,v+.5]
                if 2<=steps<=6 and math.dist(pos,dest)>=3:
                    exits.append((steps+math.dist(pos,wm.pos),row["unit"],pos,dest,pid))
    if not exits:
        return
    _,unit,pos,dest,pid=min(exits)
    # Do not change the bill of materials. Once outside, build_list will
    # find the missing piece and put the very same pipe back.
    route=dict(surface=wm.surface,project=pid,dest=dest,tick=wm.tick)
    return Step("pickup",dict(entity=unit),dict(kind="absent",pos=pos,name="pipe"),
                pid,"临时收回施工中的空管，给角色留出通道",effects={"construction_exit":route})
