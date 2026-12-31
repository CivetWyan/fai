"""Keep the character clear of the running lines, including through station throats."""
from math import dist, floor, sin, cos, pi

from faiThink.skills.base import walk


def gap(pt,r):
    x,y=r["start"]
    dx,dy=r["end"][0]-x,r["end"][1]-y
    t=max(0,min(1,((pt[0]-x)*dx+(pt[1]-y)*dy)/(dx*dx+dy*dy)))
    return dist(pt,(x+dx*t,y+dy*t))-(.9 if r["item"].startswith("curved") else 0)


def near(wm,p):
    for r in p["rails"]:
        if dist(wm.pos,r["start"])<22:
            yield r


def clear(wm,p):
    return all(gap(wm.pos,r)>=2.4 for r in near(wm,p))


def refuge(wm,rows,pid):
    """Prefer a short step perpendicular to the line, off moving belts."""
    x,y=map(floor,wm.pos)
    places=[]
    belt={tuple(map(floor,e["pos"])) for e in wm.view["entities"]
          if e.get("type") in ("transport-belt","underground-belt","splitter") and e.get("pos")}
    for i in range(x-8,x+9):
        for j in range(y-8,y+9):
            q=[i+.5,j+.5]
            d=dist(q,wm.pos)
            if (d>8 or d<1 or (i,j) in belt or wm.tile(q)!="." or
                    any(gap(q,r)<3.5 for r in rows)):
                continue
            blocked=sum(wm.tile([(1-k/8)*a+(k/8)*b for a,b in zip(wm.pos,q)])!="." for k in range(2,8))
            places.append((d+blocked*3,q))
    for _,q in sorted(places):
        step=walk(wm,q,"退出列车通行范围，复核安全距离",.55,pid)
        failure=wm.mem.get("failures",{}).get(step.key,{})
        if not 0<=wm.tick-failure.get("tick",-1200)<1200:
            return step


def leave(wm,p,pid):
    rows=list(near(wm,p))
    if any(gap(wm.pos,r)<2.4 for r in rows):
        if step:=refuge(wm,rows,pid):
            return step
        raise ValueError("暂不放行列车，站台附近没有已确认的安全落脚点")


def running_track(wm):
    """Return ground rail geometry for all commissioned services, even between trains."""
    seen=set()
    for p in wm.registry.projects.values():
        if (p.get("kind")!="rail-network" or p.get("surface")!=wm.surface or p.get("owner")!="self"
                or not p.get("auto_tick") or p.get("status")=="abandoned"):
            continue
        for line in (p,wm.registry.projects.get(p.get("shared_with"))):
            if not line or line["id"] in seen:
                continue
            seen.add(line["id"])
            for r in line.get("rails",()):
                if "start" in r and "end" in r and not r["item"].startswith("elevated-"):
                    yield r


def crossing_exit(wm,step):
    """Never interrupt a live walk moving off the rails with a stop command."""
    if (step.name!="walk_to" or wm.surface!="nauvis" or not wm.alive or not wm.me.get("walking")
            or not wm.fresh("self") or wm.me.get("driving") or wm.me.get("remote_view")
            or "walk_dir" not in wm.me or not step.expect.get("pos")):
        return False
    here=wm.pos
    theta=wm.me["walk_dir"]*pi/8
    ahead=[here[0]+5*sin(theta),here[1]-5*cos(theta)]
    dest=step.expect["pos"]
    rows=[r for r in running_track(wm) if dist(r["start"],here)<14]
    if dist(here,dest)<3+step.args.get("tol",0):
        if dist(ahead,dest)>=dist(here,dest) or not safe_stop(dest,rows,step.args.get("tol",0)):
            return False
    return bool(rows and any(gap(here,r)<2.5 for r in rows) and all(gap(ahead,r)>2.5 for r in rows))


def intersects(a,b,r):
    """Two points straddle the rail's chord on a direct leg."""
    def side(p,q,t):
        return (q[0]-p[0])*(t[1]-p[1])-(q[1]-p[1])*(t[0]-p[0])
    c,d=r["start"],r["end"]
    return side(a,b,c)*side(a,b,d)<=0 and side(c,d,a)*side(c,d,b)<=0 and (
        max(a[0],b[0])>=min(c[0],d[0]) and max(c[0],d[0])>=min(a[0],b[0]) and
        max(a[1],b[1])>=min(c[1],d[1]) and max(c[1],d[1])>=min(a[1],b[1]))


def workplace(wm,target):
    """Ground track near the last interaction, even with no engine in sight."""
    if (wm.surface!="nauvis" or not wm.complete or wm.mem.get("goal")!="auto"
            or not wm.mem.get("factory_bus") or wm.me.get("remote_view") or wm.me.get("driving")):
        return []
    return [r for r in running_track(wm) if dist(r["start"],target)<26]


def safe_stop(point,rows,tol):
    return all(gap(point,r)>=2.75+tol for r in rows)


def final_stance(wm,point,tol):
    """Keep a complete stop and its error margin off both lanes of a live line."""
    rows=workplace(wm,point)
    if not rows or safe_stop(point,rows,tol):
        return point,tol
    if safe_stop(point,rows,.55) and wm.tile(point)==".":
        return point,min(tol,.55)
    x,y=map(floor,point)
    belts={tuple(map(floor,e["pos"])) for e in wm.view.get("entities",()) if e.get("pos")
           and e.get("type") in ("transport-belt","underground-belt","splitter","loader","fire")}
    choices=[]
    for i in range(x-8,x+9):
        for j in range(y-8,y+9):
            q=[i+.5,j+.5]
            if ((i,j) in belts or dist(q,point)>8 or wm.tile(q)!="." or not safe_stop(q,rows,.55)
                    or any(dist(q,e["pos"])<wm.cfg["reflex"]["avoid_radius"]
                           for e in wm.local.get("nests",{}).values())):
                continue
            crossing=any(intersects(wm.pos,q,r) for r in rows)
            choices.append((dist(point,q)+.1*dist(wm.pos,q)+3*crossing,q))
    if choices:
        return min(choices)[1],min(.55,tol)
    # Leave the constraint visible to the scheduler so it can defer only
    # this order and continue with a different job.
    return point,tol


def unsafe_stop(wm,step):
    if step.name!="walk_to" or step.project=="reflex":
        return False
    pos=step.expect.get("pos")
    return bool(pos and not safe_stop(pos,workplace(wm,pos),step.args.get("tol",.6)))


def landing(wm,point,dest,tol):
    """Shift an ordinary intermediate waypoint off the railway, keeping its final destination."""
    tracks=[r for r in running_track(wm) if dist(r["start"],point)<60]
    rows=[r for r in tracks if dist(r["start"],point)<25]
    if not rows:
        return point,tol
    crossing=any(intersects(wm.pos,point,r) for r in tracks)
    if not crossing and all(gap(point,r)>=tol+2.5 for r in rows):
        return point,tol
    x,y=map(floor,point)
    belts={tuple(map(floor,e["pos"])) for e in wm.view.get("entities",())
           if e.get("type") in ("transport-belt","underground-belt","splitter") and e.get("pos")}
    candidates=[]
    radius=16 if crossing else 8
    for i in range(x-radius,x+radius+1):
        for j in range(y-radius,y+radius+1):
            q=(i+.5,j+.5)
            if ((i,j) in belts or wm.tile(q)!="." or not 5<dist(q,wm.pos)<=wm.cfg["executor"]["walk_segment"]
                    or dist(q,dest)>=dist(wm.pos,dest)-4 or any(gap(q,r)<4.4 for r in rows)
                    or any(dist(q,e["pos"])<wm.cfg["reflex"]["avoid_radius"] for e in wm.local.get("nests",{}).values())):
                continue
            candidates.append((dist(point,q)+.2*dist(q,dest),q))
    if candidates:
        if crossing:
            # Avoid cutting into a return loop just for a waypoint.
            # A leg across both tracks may require a real crossing.
            through=any(intersects(point,dest,r) for r in tracks)
            if through:
                for _,q in sorted(candidates):
                    if not any(intersects(wm.pos,q,r) or intersects(q,dest,r) for r in tracks):
                        return q,min(1.0,tol)
        return min(candidates)[1],min(1.0,tol)
    return point,tol


def dodge(wm):
    """A local, moving, identified train can pre-empt a crossing or an interaction."""
    if (wm.surface!="nauvis" or not wm.complete or wm.me.get("remote_view") or wm.me.get("driving")
            or not wm.fresh("view","self") or not wm.view.get("trains")):
        return
    for tr in wm.view["trains"]:
        if not tr.get("speed") or not tr.get("front_stock"):
            continue
        engine=wm.find(tr["front_stock"])
        if not engine or dist(engine["pos"],wm.pos)>50:
            continue
        for p in wm.registry.projects.values():
            if (p.get("kind")!="rail-network" or p.get("surface")!=wm.surface or p.get("owner")!="self"
                    or p.get("train_id")!=tr["id"] or p.get("cars")!=tr.get("carriage_units")):
                continue
            parent=wm.registry.projects.get(p.get("shared_with"),p)
            rows=list(near(wm,parent))
            if parent is not p:
                rows.extend(near(wm,p))
            if any(gap(wm.pos,r)<2 for r in rows):
                return refuge(wm,rows,"reflex")
