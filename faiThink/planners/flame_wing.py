"""Extend the open end of an oil battery toward losses behind that flank."""
from math import dist

from faiThink.core.registry import position
from faiThink.planners.firewall import armed,axis
from faiThink.planners.flame import TURRET,connected,requisition,service,trunk
from faiThink.planners.fluids import avoid_mixing,near,pipe_at,tile
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS,part,walk


def losses(wm,lines):
    """Count destroyed *positions* once. Ignore earlier casualties and repairs inside the arc."""
    seen=[a for a in wm.local.get("attacks",()) if a.get("lost") and a.get("pos")
          and 0<=wm.tick-a["tick"]<72000 and a.get("name") not in ("stone-wall","land-mine")]
    if len(seen)<5:
        return
    for p in lines:
        if (not p.get("front") or p.get("owner")!="self" or p.get("oil_span")
                or p.get("status")!="running" or p.get("wing_retry",0)>wm.tick
                or not (basis:=axis(p))):
            continue
        center,(u,v)=basis
        if dist(center,wm.local["base"])>152:
            continue
        guns=[r for r in p["parts"] if r["item"]==TURRET]
        for side in (-1,1):
            a,b=v*side,u*side
            end=max(guns,key=lambda d:d["x"]*a+d["y"]*b)
            pts=set()
            for hit in seen:
                if hit["tick"]<=p.get("first_armed",p.get("installed",p["created_tick"])):
                    continue
                x,y=hit["pos"][0]-end["x"],hit["pos"][1]-end["y"]
                if -29<=x*u+y*v<=6 and 4<=x*a+y*b<=28:
                    pts.add(tuple(hit["pos"]))
            if len(pts)>=5:
                yield len(pts),p,end,(a,b)


def design(wm,line,end,side):
    """Leave a two-pipe socket when there is only one new gun to spend."""
    from faiThink.planners.branches import foundation,outlets_to_protect,reserve
    if not armed(wm,line):
        return
    _,(u,v)=axis(line)
    a,b=side
    x,y=position(end)
    def gun(n):
        return part(TURRET,x+n*a,y+n*b,end["direction"])
    site=Site(wm)
    bus=wm.mem["factory_bus"]
    site.busy.update(reserve(bus.get("spares",())))
    site.busy.update(outlets_to_protect(foundation(wm),[]))
    oil=line["oil"]
    def rear(n):
        return tile([x-u+n*a,y-v+n*b])
    forbidden,tunnels=avoid_mixing(site,[])
    for p in wm.registry.projects.values():
        if p["surface"]!=wm.surface or p.get("status")=="abandoned":
            continue
        for r in p["parts"]:
            if r["item"] in ("pipe","pipe-to-ground"):
                forbidden.update(near(tile(position(r))))
                if r["item"]=="pipe-to-ground":
                    tunnels.add(tile(position(r)))
    for e in wm.view["entities"]:
        if e.get("pos")==position(end) and e["name"]==TURRET:
            continue
        for port in e.get("ports",()):
            if port.get("to"):
                forbidden.add(tile(port["to"]))
    span=trunk(wm) if line.get("on_trunk") else line["parts"]
    if not span or rear(1.5) in forbidden:
        return
    # Leave room for a full future turret in front of the two pipes.
    if site.fits([gun(2),gun(4)]):
        if any(rear(i) in forbidden for i in (2.5,3.5,4.5)):
            return
        new=[gun(2)] if wm.stock[TURRET]>=2 else [pipe_at(rear(n),oil) for n in (1.5,2.5)]
        new.append(gun(4))
        return new if connected(new,span) else None
    # A loaded belt can occupy the only approach to a damaged flank.
    # Go under it without displacing the belt or the adjacent gun post.
    # Both mouths are reserved permanently, never as an infill socket.
    if "fluid-handling" not in wm.done:
        return
    face=next(k for k,d in DELTAS.items() if d==(a,b))
    back=next(k for k,d in DELTAS.items() if d==(-a,-b))
    crossed=False
    for gap in (6,8,10):
        buried=[rear(i+.5) for i in range(2,gap-2)]
        if tunnels.intersection(buried):
            break
        for cell in buried:
            e=wm.at([v+.5 for v in cell])
            if (e and e["name"].endswith(("transport-belt","underground-belt"))
                    and wm.registry.owns(wm.surface,e)):
                crossed=True
        if not crossed or any(rear(gap+i) in forbidden for i in (-1.5,-.5,.5)):
            continue
        rows=[pipe_at(rear(1.5),oil,back),pipe_at(rear(gap-1.5),oil,face),gun(gap)]
        if site.fits(rows) and connected(rows,span):
            return rows


def propose(wm,lines):
    from faiThink.plan.progress import safe_shift
    bus=wm.mem.get("factory_bus",{})
    if (wm.mem.get("goal")!="auto" or not safe_shift(wm,bus,transit=True)
            or wm.mem.get("flame_infill") or wm.tick<bus.get("wing_retry",0)
            or wm.queued or any(p["status"]!="running" for p in lines)
            or dist(wm.pos,wm.local["base"])>154):
        return
    choices=list(losses(wm,lines))
    if not choices:
        return
    _,line,end,side=min(choices,key=lambda q:(-q[0],dist(wm.pos,position(q[2]))))
    if not wm.stock[TURRET]:
        if any(wm.registry.projects[k].get("freight") and not wm.registry.projects[k].get("auto_tick")
               for k in bus.get("jobs",())):
            return
        return requisition(wm)
    pos=position(end)
    if dist(wm.pos,pos)>32:
        return walk(wm,pos,"复查受袭产线侧面的喷火炮位",6,line["id"])
    if any(e[1]=="unit" and dist(e[2:4],pos)<46 for e in wm.view.get("enemies",())):
        return
    rows=design(wm,line,end,side)
    if not rows:
        line["wing_retry"]=wm.tick+18000
        return
    line.setdefault("first_armed",line.get("installed",line["created_tick"]))
    line["parts"].extend(rows)
    line.update(status="degraded",wing_at=wm.tick,check_after=wm.tick,
                bbox=[[fn(r[k] for r in line["parts"]) for k in ("x","y")] for fn in (min,max)])
    bus["wing_retry"]=wm.tick+1800
    return service(wm,line)
