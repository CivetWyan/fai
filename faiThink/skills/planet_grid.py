"""Local power built by the character. The first panels need no external network."""
import math

from faiThink.core.registry import position
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import part, walk
from faiThink.skills.build import build_list
from faiThink.skills.electric import nearest_pole


def cluster(wm,near,pid,source=None):
    rows = [part("solar-panel",x+1.5,y+1.5) for x in (0,4) for y in (0,4)]
    rows += [part("accumulator",x,8) for x in (1,3,5)]
    rows += [part("small-electric-pole",3.5,y) for y in (3.5,6.5)]
    parts = Site(wm).locate(rows,[near[0]-4,near[1]-4],radius=42)
    if not parts:
        raise ValueError("找不到完整的太阳能场地")
    anchor = position(parts[-2])
    electrify(wm,parts,parts[:7],source)
    return wm.registry.register(pid,wm.surface,wm.tick,"solar",parts,pole=anchor)


def solar(wm,near,count,*,district=None):
    for i in range(count):
        pid = f"solar-{district or wm.surface}-{i+1}"
        p = wm.registry.projects.get(pid)
        if not p:
            if math.dist(near,wm.pos)>39 or not wm.visible(near):
                return False,walk(wm,near,"勘察当地电源位置",project=pid)
            source = nearest_pole(wm,near) if i else None
            if source and not wm.visible(source):
                return False,walk(wm,source,"复核已有电网",project=pid)
            p = cluster(wm,near,pid,source)
        if p["status"] == "running":
            continue
        ready,step = build_list(wm,p)
        if not ready:
            return False,step
        if not wm.visible(p["pole"]):
            return False,walk(wm,p["pole"],"核对当地供电",project=pid)
        pole = wm.at(p["pole"])
        if not wm.registry.owns(wm.surface,pole) or not pole.get("electric_net"):
            return False,None
        units = [wm.at(position(d)) for d in p["parts"][:7]]
        if not all(wm.registry.owns(wm.surface,e) and e.get("electric_net")==pole["electric_net"]
                   for e in units):
            return False,None
        p.update(started=wm.tick,status="running",network=pole["electric_net"])
    return True,None
