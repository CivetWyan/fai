"""Lay observed stretches of the crude trunk and verify passive networks in faiBuild."""
from math import dist

from faiThink.core.registry import position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.fluids import avoid_mixing, link, near, pipe_at, tile
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, direction, footprint, part
from faiThink.skills.batch import available
from faiThink.skills.electric import nearest_pole

OIL = "crude-oil"
PIPES = {"pipe", "pipe-to-ground"}


def extent(points):
    return max((max(q)-min(q)+1 for q in zip(*points)),default=0)


def previous(wm):
    """Begin a new span at each pump, including its discharge tube."""
    p = wm.registry.projects
    rows = [r for r in p["well-1"]["parts"] if r["item"] in PIPES]
    for pid in wm.mem["factory_bus"].get("oil_segments",[]):
        segment = p[pid]
        if segment.get("booster"):
            rows = [r for r in segment["parts"] if r["item"] in PIPES and position(r)==segment["end"]]
        else:
            rows.extend(r for r in segment["parts"] if r["item"] in PIPES)
    return rows


def audit(rows, start, end):
    """A distant endpoint is valid only if every mouth is in a reciprocal pair."""
    fb=FaiBuild()
    model=fb._call("layout","Build")
    for r in rows:
        model.add(r["item"],*min(footprint(r)),direction(r.get("direction")))
    component=fb._call("pipe_segments","component",model,model.occ[tile(start)])
    if model.occ.get(tile(end)) not in component or len(component)!=len(rows):
        return False
    for i,r in enumerate(rows):
        if r["item"]=="pipe-to-ground":
            j=fb._call("pipe_segments","buried_partner",model,i)
            if j is None or fb._call("pipe_segments","buried_partner",model,j)!=i:
                return False
    return max(fb._call("pipe_segments","extent",model,component))<=320


def site_for(wm, begin, goal):
    site=Site(wm)
    blocked,tunnels=avoid_mixing(site,[],allow={begin,goal})
    # Also protect registered routes that have not been placed yet.
    for p in wm.registry.projects.values():
        if p["surface"]!=wm.surface or p["status"]=="abandoned":
            continue
        for r in p["parts"]:
            if r["item"] not in PIPES:
                continue
            t=tile(position(r))
            if t not in (begin,goal):
                blocked.update(near(t))
            if r["item"]=="pipe-to-ground":
                tunnels.add(t)
    return site,blocked,tunnels


def booster(wm,start,target):
    """Inlet already exists. The orientation of a 1x2 pump points downstream."""
    begin=tile(start)
    site,blocked,_=site_for(wm,begin,tile(target))
    power=nearest_pole(wm,start)
    if not power or not wm.visible(power):
        return
    for face,(dx,dy) in sorted(DELTAS.items(),key=lambda pair:dist(
            [a+b for a,b in zip(start,pair[1])],target)):
        x,y=start
        pump=part("pump",x+1.5*dx,y+1.5*dy,face,fluid=OIL)
        out=pipe_at((begin[0]+3*dx,begin[1]+3*dy),OIL)
        parts=[pump,out]
        if (not site.fits(parts) or tile(position(out)) in blocked or
                dist(power,position(pump))>42):
            continue
        try:
            electrify(wm,parts,[pump],power)
        except ValueError:
            continue
        used=set().union(*(footprint(r) for r in parts))
        if any(site.free(t) and t not in blocked and t not in used for t in near(tile(position(out)))):
            return parts,position(out)


def exits(site,blocked,begin,goal,ideal,via=None):
    """Explore a broad fan in one search. A lake can force a sideways step."""
    options={}
    left=dist(begin,goal)
    for x in range(begin[0]-46,begin[0]+47):
        for y in range(begin[1]-46,begin[1]+47):
            t=x,y
            radius=dist(t,begin)
            if not 18<=radius<=46 or (not via and dist(t,goal)>left+4) or t in blocked:
                continue
            if via and dist(t,via)>20:
                continue
            if not site.free(t) or not any(n not in blocked and site.free(n) for n in near(t)):
                continue
            # Penalize stopping short more than an extra pair of underground pipes.
            options[t]=.8*dist(t,ideal)+(0 if via else max(0,dist(t,goal)-left+20)*.7)
    return options


def connect(wm,start,target,active):
    begin,goal=tile(start),tile(target)
    site,blocked,tunnels=site_for(wm,begin,goal)
    buried=available(wm,"pipe-to-ground")
    length=dist(begin,goal)
    if length<=50 and wm.visible(target):
        link_rows=link(site,begin,goal,OIL,blocked,tunnels,buried,attached=True)
        if link_rows and audit(active+link_rows[1:],start,target):
            path=link_rows[1:-1]
            # The exposed end of a buried pipe can connect to the inlet itself.
            if path:
                return path,position(path[-1])
    # Stay close to an existing power corridor when skirting water. Its
    # confirmed pole positions provide anchors for an inline pump if required.
    poles=[tile(e["pos"]) for e in wm.registry.local(wm.surface,"small-electric-pole")
           if e["project"].startswith("well-1-relay") and 20<=dist(begin,tile(e["pos"]))<=42
           and dist(tile(e["pos"]),goal)<length-12]
    from faiThink.planners.field_path import corridor
    turn=corridor(wm,begin,goal,35)
    via=turn or min(poles,key=lambda t:dist(t,goal),default=None)
    direct=tuple(round(a+(b-a)*min(1,40/length)) for a,b in zip(begin,goal))
    for point in ([via,direct] if via else [direct]):
        candidates=exits(site,blocked,begin,goal,point,via if point==via else None)
        if not candidates:
            continue
        choices=link(site,begin,point,OIL,blocked,tunnels,buried,attached=True,exits=candidates)
        if choices:
            path=choices[1:]
            end=position(path[-1])
            if audit(active+path,start,end):
                return path,end
    return None
