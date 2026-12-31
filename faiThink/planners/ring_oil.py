"""Supply a whole enclosure at a permanent corner and grow the two connected banks."""
from math import dist

from faibuild import perimeter as fb
from faiThink.core.registry import position,slot_key,contents
from faiThink.planners import perimeter,pump_station,oil_route
from faiThink.planners.fluids import tile,near,link
from faiThink.skills.base import footprint,direction

OIL="crude-oil"


def corners(zone):
    return [r for r in perimeter.layout(zone,4)["parts"] if r.get("corner")]


def sources(wm,zone):
    """A source must survive both stages; temporary straight pipes are not eligible."""
    targets=corners(zone)
    for e in wm.registry.local(wm.surface,"pipe"):
        p=wm.registry.projects.get(e["project"],{})
        if (p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("perimeter")
                or p.get("status")=="abandoned" or not contents(e,"fluid")[OIL] or e.get("deconstruct")):
            continue
        for c in targets:
            a,z=e["pos"],position(c)
            if dist(a,z)<=120 and not any(dist(z,n["pos"])<55 or dist(a,n["pos"])<52
                    for n in wm.local.get("nests",{}).values()):
                key=slot_key(wm.surface,a)+"->"+slot_key(wm.surface,z)
                if wm.tick>=zone.get("failed_taps",{}).get(key,0):
                    yield dict(source=a,unit=e["unit"],corner=z,key=key)


def center(tap):
    from faiThink.plan.regional import centre
    return centre([(a+b)/2 for a,b in zip(tap["source"],tap["corner"])])


def best(wm,zone):
    # Start on the interior side when one whole side of the ring is
    # already close to the maximum pipe segment extent.
    l,t,r,b=span(zone)
    def score(q):
        x,y=q["source"]
        outside=not (r-320<=x<l+320 and b-320<=y<t+320)
        return (outside, dist(q["source"],q["corner"])+.18*dist(wm.pos,center(q)))
    return min(sources(wm,zone),key=score,default=None)


def outline(zone,corner):
    """Order by distance along the rear pipe. An underground pair bridges a gate."""
    left,top,right,bottom=zone["bounds"]
    left+=fb.INSET
    top+=fb.INSET
    right-=fb.INSET
    bottom-=fb.INSET
    width,height=right-left,bottom-top
    length=2*(width+height)
    def offset(r):
        x,y=r["x"]-.5,r["y"]-.5
        return {"north":x-left,"east":width+y-top,"south":width+height+right-x,
                "west":2*width+height+bottom-y}[r["face"]]
    rows=[r for r in perimeter.layout(zone,4)["parts"] if r["layer"] in ("oil","gun")]
    first=next(r for r in rows if r.get("corner") and position(r)==corner)
    at=offset(first)
    def distance(r):
        n=(offset(r)-at)%length
        return (min(n,length-n),n)
    return [dict(r,fluid=OIL) for r in sorted(rows,key=distance)]


def span(zone):
    """Conservative downstream extent, including the full turret bodies."""
    l,t,r,b=zone["bounds"]
    inset=fb.INSET-2
    return l+inset,t+inset,r-inset+1,b-inset+1


def inlet(wm,site,blocked,tunnels,start,end,extent,layout):
    """Run the branch on the refinery side of the isolating pump when
    the rear manifold already occupies most of the allowed extent."""
    from faiThink.planners.power_poles import electrify
    from faiThink.skills.electric import nearest_pole
    from faiThink.skills.base import part,DELTAS
    from copy import copy
    power=nearest_pole(wm,end,wm.mem.get("power",{}).get("network"))
    if not power or not wm.visible(power) or dist(power,end)>125:
        return
    corner=part("pipe",*end,fluid=OIL)
    # Keep all upstream surface joints away from the bank and every
    # temporary straight pipe. Buried links may cross a future wall.
    isolation=blocked.copy()
    for r in layout["parts"]:
        if r.get("layer") in ("oil","gun"):
            for cell in footprint(r):
                isolation.update(near(cell))
    for face,(u,v) in DELTAS.items():
        pump=part("pump",end[0]-u*1.5,end[1]-v*1.5,face,fluid=OIL)
        dest=(tile(end)[0]-3*u,tile(end)[1]-3*v)
        if dest in isolation or not site.fits([pump,corner]) or not site.free(dest):
            continue
        land=copy(site)
        land.busy=site.busy|footprint(pump)|footprint(corner)
        for cell in sorted(near(tile(start)),key=lambda c:dist(c,dest)):
            if cell in isolation or not land.free(cell):
                continue
            path=link(land,cell,dest,OIL,isolation,tunnels,limit=4600)
            if (not path or pump_station.exceeded(extent,path)
                    or not oil_route.audit(path,position(path[0]),position(path[-1]))):
                continue
            route=[*path,pump,corner]
            try:
                electrify(wm,route,[pump],power,forbidden=site.busy)
            except ValueError:
                continue
            return route


def design(wm,zone,tap):
    """Tap an observed oil segment only after proving mixing, bypass and extent."""
    start=tap["source"]
    end=tap["corner"]
    pipe=wm.at(start,"pipe")
    if (not wm.visible(end) or not wm.registry.owns(wm.surface,pipe)
            or pipe.get("unit")!=tap["unit"] or not contents(pipe,"fluid")[OIL]
            or pipe.get("summary") or pipe.get("deconstruct") or not wm.complete):
        return
    extent=pump_station.extent(wm,pipe)
    if not extent:
        return
    first,last=tile(start),tile(end)
    site,blocked,tunnels=oil_route.site_for(wm,first,last)
    if not site.free(last) or last in blocked:
        return
    layout=perimeter.layout(zone,4)
    for row in layout["parts"]+layout["spare"]:
        if tile(position(row))==last and row.get("corner"):
            continue
        site.busy.update(footprint(row))
        if row["item"]==fb.TUNNEL:
            tunnels.add(tile(position(row)))
    for row in wm.view.get("entities",()):
        for port in row.get("ports",()):
            if port.get("to") and row.get("unit")!=tap["unit"]:
                blocked.add(tile(port["to"]))
    def paths(source):
        for cell in sorted(near(tile(source)),key=lambda c:dist(c,last)):
            if cell in blocked or not site.free(cell):
                continue
            path=link(site,cell,last,OIL,blocked,tunnels,limit=6000)
            if path and oil_route.audit(path,position(path[0]),end):
                yield path
    outside=pump_station.exceeded(extent,outline(zone,end))
    if not outside:
        for path in paths(start):
            if not pump_station.exceeded(extent,path):
                return path
    # Isolate at the receiving end first for a ring with little spare length.
    l,t,r,b=span(zone)
    if max(r-l,b-t)>=300:
        if route:=inlet(wm,site,blocked,tunnels,start,end,extent,layout):
            return route
    # Keep one isolated segment per defence district. An oversize branch
    # must never disable the refinery or the adjacent district.
    pump=oil_route.booster(wm,start,end)
    if not pump:
        return
    kit,out=pump
    if any(footprint(r)&site.busy for r in kit):
        return
    for r in kit:
        site.busy.update(footprint(r))
    # A shortest unrestricted path can make a one-tile excursion
    # outside the 320-cell limit although a slightly longer route fits.
    l,t,r,b=span(zone)
    if pump_station.exceeded((l,t,r,b),[kit[1]]):
        return
    first_out=tile(out)
    x0=min(l,first_out[0])
    y0=min(t,first_out[1])
    x1=max(r,first_out[0]+1)
    y1=max(b,first_out[1]+1)
    ox,oy=wm.view["origin"]
    for j,row in enumerate(wm.view["grid"],oy):
        for i in range(ox,ox+len(row)):
            if not (x1-320<=i<x0+320 and y1-320<=j<y0+320):
                site.busy.add((i,j))
    for path in paths(out):
        if not pump_station.exceeded(span(zone),[kit[1],*path]):
            return [*kit,*path]


def connected(wm,row,pid):
    q=position(row)
    e=wm.registry.owned.get(slot_key(wm.surface,q),{})
    return (e.get("project")==pid and e.get("name")==row["item"] and not e.get("deconstruct")
            and (row["item"] not in (fb.TOWER,fb.TUNNEL,"pump")
                 or e.get("dir")==direction(row["direction"])))


def in_service(wm,row):
    e=wm.registry.owned.get(slot_key(wm.surface,position(row)),{})
    return bool(e.get("name")==fb.TOWER and e.get("dir")==direction(row["direction"])
                and not e.get("deconstruct") and contents(e,"fluid")[OIL]>0)
