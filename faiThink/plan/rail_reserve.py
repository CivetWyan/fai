"""Serve a depleted furnace bank from a commissioned parallel mine outlet."""
from math import ceil,dist

from faiThink.core.registry import position
from faiThink.planners.field_path import hazards, clearance


def hungry(wm,ore,index):
    """Only expand after depletion and a matching, working but starved, smelter."""
    if ore not in ("copper-ore","iron-ore") or index not in (0,1):
        return False
    from faiThink.plan.regional import furnace_capacity
    item=ore.replace("-ore","-plate")
    key=("bus-","bus-second-")[index]+item
    line=wm.registry.projects.get(key,{})
    if (line.get("status")!="running" or line.get("owner")!="self"
            or line.get("surface")!=wm.surface or furnace_capacity(line,item)<120):
        return False
    units=[e for e in wm.registry.local(wm.surface) if e["project"]==key
           and e["name"].endswith("-furnace") and 0<=wm.tick-e.get("last",-14400)<14400]
    return (len(units)>=5 and sum(e.get("status")=="no_ingredients" for e in units)*2>=len(units)
            and all(e.get("status") in ("working","no_ingredients","full_output") for e in units))


def demand(wm):
    """Find a second consumer whose local drills have almost mined out."""
    from faiThink.plan.feed_repair import deposits, links
    from faiThink.planners.fields import outlets
    bus=wm.mem["factory_bus"]
    if ("low-density-structure" not in bus.get("stages",{}) or "railway" not in wm.done
            or wm.tick<bus.get("share_retry",0)):
        return
    for ore in ("copper-ore","iron-ore"):
        if wm.tick<max(bus.get("remote_retry",{}).get(ore,0),bus.get("recheck",{}).get(ore,0)):
            continue
        choices=list(outlets(wm,ore,300))
        if not choices:
            continue
        for index,rows in enumerate(deposits(wm,ore)):
            left=[e for e in rows if e.get("status")!="no_minable_resources"]
            if (len(rows)<4 or len(left)>2 or any(e.get("status")!="working" for e in left)
                    or not hungry(wm,ore,index)):
                continue
            sinks=[position(r) for r in links(wm,ore,index)]
            if not sinks:
                continue
            for port,owners in sorted(choices,key=lambda pair:-pair[0]["feed_per_min"]):
                pt=port["feed_from"]
                dest=min(sinks,key=lambda q:dist(pt,q))
                if not 210<=dist(dest,pt)<=540:
                    continue
                for parent in wm.registry.projects.values():
                    if (parent.get("kind")!="rail-network" or parent.get("status")!="running"
                            or parent.get("surface")!=wm.surface or parent.get("owner")!="self"
                            or not parent.get("produced_tick") or not parent.get("inlet") or not parent.get("outlet")
                            or parent.get("shared_with") or parent.get("extension") or parent.get("switch_hold")
                            or any(p.get("shared_with")==parent["id"] and p.get("status")!="abandoned"
                                   for p in wm.registry.projects.values())):
                        continue
                    if (dist(pt,parent["inlet"])+dist(dest,parent["outlet"])>dist(pt,dest)*.84
                            or any(clearance(pt,dest,q)<46 for q in hazards(wm))):
                        continue
                    return dict(parent=parent["id"],outlet=port["block"],target=pt,source=dest,
                                ore=ore,index=index)


def waypoints(wm,shared,key):
    """Survey the projected stations even if a straight line to the mine would miss them."""
    from faiThink.plan.regional import centre
    from faiThink.planners.rail_dispatch import aprons,light_traffic
    parent=wm.registry.projects[shared["parent"]]
    _,spec,_=aprons(wm,parent,shared["ore"],key,load_siding_only=light_traffic(wm,parent))
    pts=[centre(q) for q in (shared["target"],spec["inlet"],spec["outlet"],shared["source"])]
    result=[pts[0]]
    for a,b in zip(pts,pts[1:]):
        count=max(1,ceil(max(abs(x-y) for x,y in zip(a,b))/96))
        for i in range(1,count+1):
            q=centre([x+(y-x)*i/count for x,y in zip(a,b)])
            if q!=result[-1]:
                result.append(q)
    return result


def prepare_track(wm,crew):
    """Remove only visible natural obstacles on a verified siding, before saving its survey."""
    from faiThink.planners.rail_dispatch import aprons,light_traffic
    from faiThink.skills.gather import clear
    from faiThink.skills.base import walk
    shared=crew["shared"]
    parent=wm.registry.projects.get(shared["parent"])
    if not parent or parent.get("status")!="running" or wm.players or wm.mem.get("shared"):
        return
    # Do not cross the whole map for a rock. We pass the station on the
    # way to the field, and again when surveying the actual switch.
    if not any(dist(wm.pos,q)<75 for q in crew["route"][1:-1]):
        return
    if not (wm.view.get("rocks") or wm.view.get("trees")):
        return
    key=crew["pid"][4:]
    single=light_traffic(wm,parent)
    cache=(key,parent["id"],parent.get("train_id"),single)
    if getattr(wm,"siding_key",None)!=cache:
        ends,_,reserved=aprons(wm,parent,shared["ore"],key,load_siding_only=single)
        wm.siding_cells=reserved.union(*(b.cells(False) for b in ends))
        wm.siding_key=cache
    action=clear(wm,wm.siding_cells,crew["pid"])
    if not action:
        return
    pos=action.expect["pos"]
    if (dist(wm.pos,pos)>68 or any(dist(pos,enemy[2:4])<32 for enemy in wm.view.get("enemies",()))
            or any(dist(pos,q)<4 for q in (position(r) for r in parent["rails"]))):
        return
    if dist(wm.pos,pos)>9:
        action=walk(wm,pos,"接近共线车站的天然障碍",4,crew["pid"])
    if 0<=wm.tick-wm.mem.get("failures",{}).get(action.key,{}).get("tick",-1800)<1800:
        return
    return action


def duty(wm,bus):
    from faiThink.plan.progress import (safe_shift,expansion_shift,workshop_shift,survey_in_progress)
    if (wm.mem.get("goal")!="auto" or not bus or not safe_shift(wm,bus)
            or survey_in_progress(bus) or bus.get("mine_crew")
            or wm.tick<bus.get("share_retry",0)):
        return
    for pid in bus.get("jobs",()):
        p=wm.registry.projects[pid]
        if (p.get("rail_project") and not p.get("installed") and p.get("status") in ("building","planned")
                and p.get("surface")==wm.surface and p.get("owner")=="self"
                and wm.registry.projects.get(p["rail_project"],{}).get("shared_with")):
            # A finite construction turn. An interruption cannot reset the clock.
            if (wm.tick-p["created_tick"])%10800<6600 or dist(wm.pos,wm.local["base"])>135:
                return dict(pid=pid,ore=p["reserve_ore"])
            return
    if (dist(wm.pos,wm.local["base"])<=115 and not workshop_shift(wm,bus)
            and not expansion_shift(wm,bus) and not wm.queued):
        return demand(wm)
