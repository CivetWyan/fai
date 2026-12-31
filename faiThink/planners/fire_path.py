"""Avoid re-entering a recent flamethrower impact point after a forced escape."""
from math import dist, floor, hypot

from faiThink.skills.base import walk
from faiThink.skills.egress import staging_access


def firing_arcs(wm):
    from faiThink.skills.base import DELTAS,DIRECTIONS
    facing={DIRECTIONS[k]:d for k,d in DELTAS.items()}
    if wm.surface!="nauvis":
        return []
    return [(g["pos"],facing[g.get("dir",0)]) for g in wm.registry.local(wm.surface,"flamethrower-turret")
            if g.get("dir",0) in facing and g.get("fluid")]


def exposed(point,arcs,margin=0):
    for (x,y),(u,v) in arcs:
        dx,dy=point[0]-x,point[1]-y
        ahead=dx*u+dy*v
        if (3-margin<=ahead and hypot(dx,dy)<=32+margin
                and abs(dx*v-dy*u)<=1.8*ahead+2+margin):
            return True
    return False


def workshop_stance(wm,point,arcs):
    """Keep slow manual repairs behind a live battery or to its side."""
    if dist(wm.pos,point)<=5.9 and not exposed(wm.pos,arcs):
        return True
    if not wm.visible(point):
        return
    x,y=map(floor,point)
    choices=[]
    for i in range(x-5,x+6):
        for j in range(y-5,y+6):
            q=[i+.5,j+.5]
            if (not 1.5<=dist(q,point)<=5.25 or wm.tile(q)!="." or exposed(q,arcs,1)
                    or any(e[1] in ("unit","turret") and dist(e[2:4],q)<28
                           for e in wm.view.get("enemies",()))):
                continue
            choices.append((dist(q,wm.pos),q))
    for _,q in sorted(choices)[:5]:
        step=walk(wm,q,"从喷火射界外维修设施",tol=.5,project="repair")
        if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-3600)>1800:
            return step


def clearance(a,b,c):
    x,y=b[0]-a[0],b[1]-a[1]
    u=max(0,min(1,((c[0]-a[0])*x+(c[1]-a[1])*y)/max(.01,x*x+y*y)))
    return dist(c,[a[0]+u*x,a[1]+u*y])


def engaged(origin,face,units):
    """Use the same forward warning distance for withdrawal and re-entry."""
    x,y=origin
    u,v=face
    return any((p-x)*u+(q-y)*v>0 and hypot(p-x,q-y)<43 for p,q in units)


def reroute(wm,step):
    """Keep both the destination and each leg out of a still active battery."""
    if (wm.surface!="nauvis" or not wm.complete or wm.me.get("remote_view")
            or step.name!="walk_to" or "fire_at" in step.args or step.project in ("reflex","start")
            or not step.expect.get("pos")):
        return step
    units=[e[2:4] for e in wm.view.get("enemies",()) if e[1]=="unit"]
    if not units:
        return avoid_impact(wm,step)
    a=wm.pos
    arcs=[(q,d) for q,d in firing_arcs(wm) if dist(a,q)<=wm.cfg["executor"]["walk_segment"]+40
          and engaged(q,d,units)]
    if not arcs:
        return avoid_impact(wm,step)
    target=step.expect.get("destination") or step.expect["pos"]
    if exposed(target,arcs):
        return
    move=avoid_impact(wm,step)
    if not move:
        return
    b=move.expect["pos"]
    # A worker already at the edge can always leave towards safety.
    if exposed(a,arcs):
        return move if not exposed(b,arcs) else None
    if any(exposed([x+(y-x)*i/20 for x,y in zip(a,b)],arcs) for i in range(1,21)):
        from faiThink.reflex.rescue import sheltered_leg
        return sheltered_leg(wm,target,project=step.project)
    return move


def avoid_impact(wm,step):
    """Return the same walk, a lateral waypoint, or no safe approach for this job."""
    zone=wm.local.get("hot_arc")
    if (not zone or wm.surface!="nauvis" or not wm.complete or wm.me.get("remote_view")
            or step.name!="walk_to" or "fire_at" in step.args or step.project in ("reflex","start")
            or not step.expect.get("pos") or not 0<=wm.tick-zone["tick"]<2100):
        return step
    c=zone["pos"]
    a=wm.pos
    b=step.expect["pos"]
    if dist(a,c)>65 or clearance(a,b,c)>=9 or (dist(a,c)<9 and dist(b,c)>dist(a,c)+3
                                              and clearance(a,b,c)>=dist(a,c)-.4):
        return step
    hot=[e["pos"] for e in wm.view.get("entities",()) if e.get("type")=="fire" and dist(e["pos"],c)<14]
    if (not hot and wm.tick-zone["tick"]>480 and wm.visible(c)
            and not any(u[1]=="unit" and dist(c,u[2:4])<35 for u in wm.view.get("enemies",()))):
        return step
    if dist(b,c)<9:
        return
    # Stay on the same side of the impact, checking both legs. A spot
    # beside the tower can be inaccessible behind the supply pipe.
    dx,dy=b[0]-a[0],b[1]-a[1]
    length=hypot(dx,dy)
    if length<3:
        return
    u,v=dx/length,dy/length
    options=[]
    for side in (-1,1):
        for width in (14,18,22,26):
            for ahead in (-8,-4,0,4,8):
                q=[floor(c[0]+u*ahead-v*side*width)+.5,floor(c[1]+v*ahead+u*side*width)+.5]
                if (not 4<dist(a,q)<=wm.cfg["executor"]["walk_segment"] or wm.tile(q)!="."
                        or clearance(a,q,c)<min(9,dist(a,c)-.3) or clearance(q,b,c)<9
                        or any(clearance(a,q,e)<min(7,dist(a,e)-.3) for e in hot)
                        or any(clearance(a,q,e["pos"])<wm.cfg["reflex"]["avoid_radius"]
                               for e in wm.local.get("nests",{}).values())):
                    continue
                walls=sum(wm.tile([x+(y-x)*i/10 for x,y in zip(a,q)])!="." for i in range(1,10))
                options.append((dist(a,q)+dist(q,b)+walls*3,q))
    for _,q in sorted(options):
        if not staging_access(wm,q):
            continue
        move=walk(wm,q,"绕过刚撤离的喷火区",tol=1,project=step.project,detour=False)
        if 0<=wm.tick-wm.mem["failures"].get(move.key,{}).get("tick",-1800)<1800:
            continue
        move.expect["destination"]=step.expect.get("destination",b)
        return move
