"""Keep a row of ordinary yellow belts bounded by current reach and the frozen plan."""
from math import dist, floor

from faiThink.core.registry import position
from faiThink.skills.base import DELTAS, Step, direction, walk
from faiThink.skills.egress import staging_access
from faiThink.social.ownership import may_build


def staging(wm,project,missing,head):
    """Walk alongside the middle of the next belt run when it is out of reach."""
    x,y=position(head)
    if (wm.players or wm.mem.get("shared") or wm.stock["transport-belt"]<5 or
            dist(wm.pos,(x,y))<=min(8.75,(wm.me.get("build_distance") or 7)-.5)):
        return
    dx,dy=DELTAS[head["direction"]]
    segment={(r["x"],r["y"]) for r in missing if r["item"]=="transport-belt"
             and r["direction"]==head["direction"]}
    for sign in (1,-1):
        length=1
        while length<min(wm.stock["transport-belt"],10):
            if (x+sign*length*dx,y+sign*length*dy) not in segment:
                break
            length+=1
        if length<5:
            continue
        a,b=x+sign*(length//2)*dx,y+sign*(length//2)*dy
        for off in (1,-1,2,-2):
            p=[a+dy*off,b-dx*off]
            if wm.tile(p)!="." or wm.at(p,ghosts=True) or not staging_access(wm,p):
                continue
            move=walk(wm,p,"前往下一段直线传送带",tol=.9,project=project["id"])
            if wm.tick-wm.mem["failures"].get(move.key,{}).get("tick",-100000)>3600:
                return move


def straight(wm, project, missing, head):
    if (head["item"]!="transport-belt" or wm.players or wm.mem.get("shared") or
            wm.mem.get("single_belt_until",0)>wm.tick or wm.stock["transport-belt"]<2):
        return
    x,y=position(head)
    from faiThink.skills.placement import click_reach
    reach=click_reach(wm)
    if dist(wm.pos,(x,y))>reach:
        return
    facing=head["direction"]
    dx,dy=DELTAS[facing]
    ready={(r["x"],r["y"]) for r in missing if r["item"]=="transport-belt" and
           r["direction"]==facing and dist(wm.pos,position(r))<=reach}
    limit=min(12,wm.stock["transport-belt"])
    start=0
    while -start<limit-1 and (x+(start-1)*dx,y+(start-1)*dy) in ready:
        start-=1
    targets=[]
    for i in range(start,start+limit):
        pos=[x+i*dx,y+i*dy]
        if (tuple(pos) not in ready or wm.at(pos,ghosts=True) or wm.tile(pos)!="."):
            break
        targets.append(pos)
    if len(targets)<2 or [x,y] not in targets:
        return
    return Step("place_belt_run",dict(x=targets[0][0],y=targets[0][1],count=len(targets),direction=facing),
                dict(kind="belt_run",pos=targets[0],targets=targets,dir=direction(facing)),
                project["id"],"连续铺设主线或支线")


def permission(wm, step):
    p=wm.registry.projects.get(step.project)
    if (not p or p.get("transport")!="belt" or p.get("surface")!=wm.surface or wm.players or
            wm.mem.get("shared") or not wm.fresh("world") or step.channel!="do"):
        return "requires current solo belt project"
    a=step.args
    if (set(a)!={"x","y","count","direction"} or a["direction"] not in DELTAS or
            type(a["count"]) is not int or not 2<=a["count"]<=12):
        return "invalid belt run"
    dx,dy=DELTAS[a["direction"]]
    points=[[a["x"]+i*dx,a["y"]+i*dy] for i in range(a["count"])]
    if (step.expect.get("kind")!="belt_run" or step.expect.get("targets")!=points
            or step.expect.get("dir")!=direction(a["direction"])):
        return "belt request differs from observation target"
    planned={(r["x"],r["y"]) for r in p["parts"]
             if r["item"]=="transport-belt" and r["direction"]==a["direction"]}
    if any(tuple(pos) not in planned or wm.at(pos,ghosts=True) or wm.tile(pos)!="." or
           dist(wm.pos,pos)>min(9,(wm.me.get("build_distance") or 7)-.25) for pos in points):
        return "out-of-reach, occupied or unplanned belt"
    if wm.stock["transport-belt"]<len(points) or not may_build(wm,{(floor(x),floor(y)) for x,y in points}):
        return "unavailable belt material or protected run"


def confirmed(wm,step):
    if not wm.complete or wm.mem.get("shared") or wm.players:
        return []
    seen=[]
    for pos in step.expect["targets"]:
        e=wm.at(pos,"transport-belt")
        if e and e.get("unit") and e.get("dir")==step.expect["dir"] and not e.get("force"):
            seen.append(e)
    return seen


def acknowledge(wm,step,success):
    # The cursor can run short part-way through a placement. Keep exactly the
    # verified tiles on the next pass and recover the rest as single clicks.
    for row in confirmed(wm,step):
        wm.registry.installed(wm.surface,row,step.project,wm.tick)
    if not success:
        wm.mem["single_belt_until"]=wm.tick+1800
