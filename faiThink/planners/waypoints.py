"""Handle repeated path failures even when a moving target changes the click."""
from math import floor,dist

from faiThink.skills.base import walk
from faiThink.skills.egress import component

EXEMPT={"reflex","recovery","start","chat","withdraw"}


def ordinary(wm,step):
    return (step.name=="walk_to" and step.project and step.expect.get("pos")
            and wm.mem.get("goal")=="auto" and not wm.players and not wm.mem.get("shared")
            and not wm.me.get("remote_view") and not wm.mem.get("paused")
            and step.project not in EXEMPT and not step.project.startswith("counterattack-")
            and "fire_at" not in step.args)


def confined(wm,step,trace):
    """Distinguish a belt pushing the walker in circles from a productive detour.

    Use character frames rather than elapsed wall time. An unchanged exporter
    must never count toward this limit. Each trace belongs to one action.
    """
    if (not ordinary(wm,step) or wm.mode=="blind" or not wm.alive or not wm.fresh("self")
            or wm.lag>=2*wm.cfg["reflex"]["lag_caution_ticks"]
            or wm.me.get("driving") or wm.me.get("in_combat")):
        trace.clear()
        return False
    tick=wm.me.get("t")
    if tick is None:
        return False
    if trace and not 0<=tick-trace[-1][0]<=90:
        trace.clear()
    if trace and tick-trace[-1][0]<10:
        return False
    gap=dist(wm.pos,step.expect["pos"])
    trace.append((tick,*wm.pos,gap))
    while trace and tick-trace[0][0]>510:
        trace.pop(0)
    # Short mirror delays used to wipe out a whole history every few
    # seconds. Keep fresh positions but act only after a normal frame.
    if wm.mode!="normal" or tick-trace[0][0]<420 or len(trace)<10 or gap<=step.args.get("tol",.6):
        return False
    # Walking around a building or following a real curve can briefly
    # increase the straight-line distance. Require confinement as well.
    extent=max(max(q[i] for q in trace)-min(q[i] for q in trace) for i in (1,2))
    if extent>6:
        # Two returns to the same narrow crossing after leaving it by
        # four tiles are stronger evidence than a single turn. Exclude
        # wider detours and a worker steadily gaining on the goal.
        if extent>12 or not step.expect.get("destination"):
            return False
        start=trace[0][1:3]
        away=False
        returns=0
        for q in trace[1:]:
            radius=dist(q[1:3],start)
            if radius>=4:
                away=True
            elif radius<=1.4 and away:
                returns+=1
                away=False
        if returns<2:
            return False
    first=min(q[3] for q in trace if q[0]-trace[0][0]<=150)
    middle=min(q[3] for q in trace if q[0]-trace[0][0]>150 and tick-q[0]>120)
    recent=min(q[3] for q in trace if tick-q[0]<=120)
    return min(middle,recent)>=first-.65 and recent>=middle-.65


def recent(wm,entry):
    # Different jobs can hit the exact same narrow passage from opposite ends.
    # Keep arbitrary intermediate marks longer than interactions with a moving target.
    return 0<=wm.tick-entry["tick"]<(7200 if entry.get("intermediate") else 2400)


def interrupted_site(wm,step):
    """Two interrupted approaches to the same area need time to clear, even if the intervening retreats succeeded."""
    if (not ordinary(wm,step) or wm.surface!="nauvis" or not wm.alive or wm.me.get("driving")
            or wm.local.get("sortie") or wm.local.get("staging_raid")):
        return False
    goal=step.expect["pos"]
    attempts=[r for r in wm.local.get("interrupted_sites",()) if 0<=wm.tick-r["at"]<2400
              and dist(goal,r["goal"])<=7 and (r["project"]==step.project or dist(r["stop"],goal)<9)]
    return len(attempts)>=2 and wm.tick-attempts[-1]["at"]<1200


def record(wm,step,success,failure):
    if not ordinary(wm,step):
        return
    if wm.surface=="nauvis" and wm.alive and not wm.me.get("driving"):
        marks=wm.local.get("interrupted_sites",[])
        if success and marks:
            wm.local["interrupted_sites"]=[r for r in marks if 0<=wm.tick-r["at"]<2400
                                            and dist(r["goal"],wm.pos)>3]
        if (failure=="interrupted" and not wm.local.get("sortie") and not wm.local.get("staging_raid")
                and not wm.me.get("ticks_to_respawn")):
            mark=dict(at=wm.tick,project=step.project,goal=list(step.expect["pos"]),stop=list(wm.pos))
            wm.local["interrupted_sites"]=(marks+[mark])[-12:]
    history=wm.local.get("walk_failures",[])
    if success:
        if history:
            wm.local["walk_failures"]=[r for r in history if recent(wm,r)
                                        and dist(r["goal"],wm.pos)>2]
        return
    if failure not in ("server_rejected","timeout","unreachable","blocked"):
        return
    history=[r for r in history if recent(wm,r)]
    history.append(dict(tick=wm.tick,stop=list(wm.pos),goal=step.expect["pos"],project=step.project,
                        intermediate=bool(step.expect.get("destination"))))
    wm.local["walk_failures"]=history[-16:]


def redirect(wm,step):
    """Use a reachable approach once. If none exists, give another task a turn."""
    history=wm.local.get("walk_failures")
    if not history or not ordinary(wm,step) or wm.mode!="normal" or not wm.complete:
        return step
    dest=step.expect["pos"]
    cluster=[r for r in history if 0<=wm.tick-r["tick"]<2400 and dist(r["goal"],dest)<4
             and (dist(r["stop"],wm.pos)<6 or r["project"]==step.project)]
    if len(cluster)<2:
        if not step.expect.get("destination"):
            return step
        cluster=[r for r in history if r.get("intermediate") and recent(wm,r) and dist(r["goal"],dest)<=1]
        if not cluster:
            return step
    # A fresh route must improve the remaining gap. Do not bounce between
    # opposite sides of the same machine for an inaccessible interaction.
    gap=dist(wm.pos,dest)
    if gap<3 or len(cluster)>=5:
        return
    options=[]
    for (x,y),cost in component(wm,tuple(map(floor,wm.pos)),limit=1600).items():
        q=[x+.5,y+.5]
        remain=dist(q,dest)
        if (cost<3 or remain>=gap-2 or dist(q,wm.pos)<3 or
                dist(q,wm.pos)>wm.cfg["executor"]["walk_segment"] or
                any(dist(q,r["goal"])<2.5 for r in cluster) or
                any(dist(q,n["pos"])<wm.cfg["reflex"]["avoid_radius"] for n in wm.local.get("nests",{}).values())
                or any(e[1]=="unit" and dist(q,e[2:4])<22 for e in wm.view.get("enemies",()))):
            continue
        options.append((remain+.24*cost,q))
    if not options:
        return
    q=min(options)[1]
    via=walk(wm,q,"绕过连续受阻的工位入口",tol=.8,project=step.project,detour=False)
    via.expect["destination"]=step.expect.get("destination",dest)
    for k in ("pickup_item","pickup_order","inspection","gather"):
        if k in step.expect:
            via.expect[k]=step.expect[k]
    return via
