"""Reconnect robot-built poles through the player's copper wire tool."""
from math import dist,floor

from faiThink.core.registry import position,slot_key
from faiThink.planners.pole_wires import REACH
from faiThink.skills.base import Step,walk


def workshop(wm,p):
    return (p.get("surface")==wm.surface and p.get("owner")=="self" and p.get("use_robots")
            and p.get("installed") and p.get("robot_done") and p.get("transport")=="belt"
            and p.get("status")!="abandoned")


def assigned(wm,p,e):
    if (not e or not e.get("unit") or e.get("force") or e["name"] not in REACH
            or not wm.registry.owns(wm.surface,e)):
        return False
    return wm.registry.owned[slot_key(wm.surface,e["pos"])]["project"]==p["id"]


def session(wm):
    return (wm.surface=="nauvis" and wm.mem.get("goal")=="auto" and not wm.players
            and not wm.mem.get("shared") and not wm.me.get("remote_view") and wm.complete
            and not wm.me.get("cursor") and not wm.me.get("driving")
            and wm.fresh("view","world","self","inv") and wm.mem.get("power",{}).get("network"))


def free(wm,e):
    return ("wires" in e and len(e["wires"])<5 and e.get("wire_reach")
            and dist(wm.pos,e["pos"])<=min(wm.me.get("reach") or 0,9))


def proposal(wm,p,a,b):
    return Step("link_poles",dict(source=a["unit"],target=b["unit"]),
                dict(kind="copper_link",pos=b["pos"],units=[a["unit"],b["unit"]]),p["id"],
                "给已建成的机器人车间补接铜线")


def permission(wm,step):
    p=wm.registry.projects.get(step.project,{})
    main=session(wm)
    if (not main or not workshop(wm,p) or step.name!="link_poles" or step.channel!="do"
            or set(step.args)!={"source","target"} or any(type(i) is not int for i in step.args.values())):
        return "requires a commissioned private robot workshop"
    a,b=[wm.find(step.args[key]) for key in ("source","target")]
    if not all(assigned(wm,p,e) and free(wm,e) for e in (a,b)):
        return "two owned poles with visible free terminals are required"
    cold={n["id"] for n in wm.mem["power"].get("networks",()) if n.get("generation_kw")==0}
    if (a.get("electric_net")!=main or not b.get("electric_net") or b["electric_net"]==main
            or b["electric_net"] not in cold or dist(a["pos"],b["pos"])>min(a["wire_reach"],b["wire_reach"])
            or any(w.get("unit")==b["unit"] for w in a["wires"])
            or any(w.get("unit")==a["unit"] for w in b["wires"])
            or step.expect!=proposal(wm,p,a,b).expect):
        return "requires an unwired span to an isolated pole"


def observed(wm,step):
    p=wm.registry.projects.get(step.project,{})
    a,b=[wm.find(k) for k in step.expect["units"]]
    return bool(wm.complete and wm.fresh("view") and workshop(wm,p)
                and assigned(wm,p,a) and assigned(wm,p,b) and a.get("electric_net")
                and a["electric_net"]==b.get("electric_net")
                and any(link.get("unit")==b["unit"] for link in (a.get("wires") or ())))


def repair(wm,cold):
    main=session(wm)
    if not main:
        return
    for p in wm.registry.projects.values():
        if not workshop(wm,p):
            continue
        poles=[e for r in p["parts"] if r["item"] in REACH and (e:=wm.at(position(r),r["item"]))
               and assigned(wm,p,e) and dist(wm.pos,e["pos"])<=42]
        links=[]
        for a in poles:
            if a.get("electric_net")!=main or len(a.get("wires") or ())>=5:
                continue
            for b in poles:
                if b.get("electric_net") not in cold or len(b.get("wires") or ())>=5:
                    continue
                span=dist(a["pos"],b["pos"])
                if span>min(REACH[a["name"]],REACH[b["name"]]):
                    continue
                step=proposal(wm,p,a,b)
                if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-3600)<3600:
                    continue
                if not permission(wm,step):
                    return step
                if free(wm,a) and free(wm,b):
                    continue
                target=[(x+y)*.5 for x,y in zip(a["pos"],b["pos"])]
                if dist(wm.pos,target)>3:
                    x,y=map(floor,target)
                    candidates=([i+.5,j+.5] for i in range(x-5,x+6) for j in range(y-5,y+6))
                    # A geometric midpoint often lies in the assembler.
                    # Approach an unobstructed tile showing both terminals.
                    spots=[pt for pt in candidates if wm.tile(pt)=="." and not wm.at(pt,ghosts=True)
                           and max(dist(pt,pole["pos"]) for pole in (a,b))<=7.5]
                    if spots:
                        pt=min(spots,key=lambda q:dist(q,target)+.35*dist(q,wm.pos))
                        links.append((dist(wm.pos,pt)+span*.2,pt))
        for _,pt in sorted(links):
            action=walk(wm,pt,"核对车间电杆两端铜线",1.25,p["id"])
            if wm.tick-wm.mem["failures"].get(action.key,{}).get("tick",-1800)>=1800:
                return action
