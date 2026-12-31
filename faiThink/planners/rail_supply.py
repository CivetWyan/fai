"""Re-use verified station output for extra furnaces before laying another main line."""
from collections import Counter
from math import dist

from faiThink.core.registry import contents,position,slot_key
from faiThink.planners.bus_blocks import tile
from faiThink.skills.base import direction


def offers(wm,item,contacts):
    """Reserve capacity for the original furnace bank on the single occupied side."""
    if item not in ("iron-plate","copper-plate") or not contacts:
        return
    from faiThink.plan.regional import furnace_capacity
    from faiThink.planners.rail_dispatch import verified
    ore=item.replace("-plate","-ore")
    for p in wm.registry.projects.values():
        if (p.get("kind")!="rail-network" or p.get("product")!=ore or not p.get("outlet")
                or any(d.get("supply_train")==p["id"] for d in wm.registry.projects.values())):
            continue
        mine=wm.registry.projects.get(p.get("previous") or p.get("mine"),{})
        index=mine.get("exhausted")
        if (index not in (0,1) or mine.get("reserve_ore")!=ore or
                (mine.get("replaced_by") or mine.get("rail_project"))!=p["id"]):
            continue
        existing=wm.registry.projects.get(("bus-","bus-second-")[index]+item,{})
        if (existing.get("owner")!="self" or existing.get("product")!=item or
                existing.get("kind")!="belt-smelt" or existing.get("surface")!=wm.surface):
            continue
        reserve=furnace_capacity(existing,item)
        # One lane is at most 450/min. Never treat splitters, spare mine
        # mouths, full storage or the locomotive's capacity as spare flow.
        flow=min(300,450-reserve)
        if reserve<=0 or flow<150 or len(p["service"]["manifest"])!=1:
            continue
        try:
            verified(wm,p)
        except ValueError:
            continue
        source=min(contacts,key=lambda q:dist(q,p["outlet"]))
        if dist(source,p["outlet"])<140:
            yield p,source,flow


def opening(wm,p,ore,frames):
    """Re-read the actual station, not an old stock count in the project."""
    service=p["service"]
    home=service["drop"]
    rows=[d for d in p["parts"] if d.get("platform")==home and d["item"]=="iron-chest"]
    if len(rows)!=6 or service["manifest"][0]["item"]!=ore:
        return []
    wanted={tuple(position(d)):d for d in rows}
    wanted.update({tuple(position(d)):d for d in p["parts"] if d["item"]=="transport-belt"
                   and d.get("material")==ore and dist(position(d),p["outlet"])<45})
    seen={}
    for frame in frames:
        x,y=frame["origin"]
        for pos in wanted:
            if x<=pos[0]<x+len(frame["grid"][0]) and y<=pos[1]<y+len(frame["grid"]):
                seen.pop(pos,None)
        for e in frame.get("entities",()):
            pos=tuple(e["pos"])
            if (pos in wanted and e["name"]==wanted[pos]["item"] and wm.registry.owns(wm.surface,e)
                    and wm.registry.owned[slot_key(wm.surface,pos)]["project"]==p["id"]
                    and not e.get("force") and not e.get("summary") and not e.get("deconstruct")):
                seen[pos]=e
    boxes=[contents(seen.get(tuple(position(d)),{})) for d in rows]
    if any(not box or set(box)!={ore} for box in boxes) or sum(box[ore] for box in boxes)<1800:
        return []
    ready=[]
    for pos,e in seen.items():
        if e["name"]!="transport-belt" or direction(wanted[pos]["direction"])!=e.get("dir"):
            continue
        stock=Counter()
        for lane in e.get("belt",{}).values():
            for name,count in lane:
                stock[name]+=count
        if set(stock)-{ore}:
            return []
        if stock[ore]>=3:
            ready.append(tile(pos))
    return sorted(ready) if len(ready)>=8 else []


def taps(wm,frames,land,ore,target,source,key):
    from faiThink.planners.industry_bus import side_tap
    item=ore.replace("-ore","-plate")
    for p,_,flow in offers(wm,item,[source]):
        if dist(target,p["outlet"])>5:
            continue
        points=opening(wm,p,ore,frames)
        if not points:
            continue
        poles=[e["pos"] for e in wm.registry.local(wm.surface,"small-electric-pole")]
        tested=set()
        for i in (0,1,3,6,10):
            try:
                tap=side_tap("rail-"+key,ore,points,source,land,poles,i,demand=flow)
            except ValueError:
                continue
            coord=tuple(tap.ports[0]["belt"])
            if coord in tested:
                continue
            tested.add(coord)
            tap.ports[0]["feed_per_min"]=flow
            tap.rows[0].update(supply_train=p["id"],supply_limit=flow)
            yield tap,land
