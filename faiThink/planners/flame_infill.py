"""Replace two straight, temporary oil joints with a matching outward gun."""
from math import dist, floor

from faiThink.core.registry import contents, position, slot_key
from faiThink.planners.firewall import armed,axis
from faiThink.planners.flame import TURRET,connected,trunk
from faiThink.skills.base import Step,footprint,part,place,walk
from faiThink.social.ownership import may_build

KEY="flame_infill"


def gaps(line):
    """Accept both the older six-tile pitch and the four-tile starter pattern."""
    if not (basis:=axis(line)):
        return
    _,(u,v)=basis
    along=lambda r:r["x"]*v+r["y"]*u
    guns=sorted((r for r in line["parts"] if r["item"]==TURRET),key=along)
    for a,b in zip(guns,guns[1:]):
        if (a["x"]-b["x"])*u+(a["y"]-b["y"])*v or along(b)-along(a) not in (4,6):
            continue
        for k in range(2,int(along(b)-along(a)),2):
            mark=part(TURRET,a["x"]+v*k,a["y"]+u*k,a["direction"])
            area=footprint(mark)
            replaced=[r for r in line["parts"] if footprint(r)&area]
            if len(replaced)==2 and all(r["item"]=="pipe" and r.get("fluid")==line["oil"]
                                        and (r["x"]-mark["x"])*u+(r["y"]-mark["y"])*v==-1
                                        for r in replaced):
                yield mark,replaced


def clear(wm,line,gun,pipes):
    cells=footprint(gun)
    oil=line["oil"]
    if (not may_build(wm,cells) or tuple(map(floor,wm.pos)) in cells
            or any(r.get("source") in [position(d) for d in pipes] and r["status"]!="abandoned"
                   for r in wm.registry.projects.values() if r["surface"]==wm.surface)):
        return False
    joints={tuple(position(r)) for r in pipes}
    for x,y in cells:
        pos=[x+.5,y+.5]
        if tuple(pos) in joints:
            continue
        if wm.tile(pos)!="." or wm.at(pos,ghosts=True):
            return False
    if any(footprint(d)&cells for p in wm.registry.projects.values()
           if p is not line and p["surface"]==wm.surface and p["status"]!="abandoned"
           for d in p["parts"]+p.get("rails",[])):
        return False
    for pos in joints:
        row=wm.at(pos,"pipe")
        if (not wm.registry.owns(wm.surface,row) or row.get("summary") or not row.get("unit")
                or row.get("force") or row.get("quality") not in (None,"normal")
                or row.get("deconstruct") or row.get("upgrade_to")
                or not contents(row,"fluid")[oil] or len(row.get("links",{}))!=2
                or wm.registry.owned[slot_key(wm.surface,pos)]["project"]!=line["id"]):
            return False
        for link in row["links"].values():
            peer=wm.at(link["pos"],link["name"])
            if (not wm.registry.owns(wm.surface,peer) or link["unit"]!=peer.get("unit")
                    or wm.registry.owned[slot_key(wm.surface,link["pos"])]["project"]!=line["id"]):
                return False
    span=trunk(wm) if line.get("on_trunk") else line["parts"]
    return bool(span and connected([gun],[r for r in span if r not in pipes]))


def moving(wm):
    e=wm.at([floor(c)+.5 for c in wm.pos])
    return bool(e and e["name"].endswith(("transport-belt","underground-belt","splitter")))


def stance(wm,line,gun):
    """Stay still for two pipe removals and the replacement placement."""
    _,(u,v)=axis(line)
    x,y=position(gun)
    choices=[]
    for back in (3,4,5):
        for offset in range(-3,4):
            pos=[floor(x-back*u+offset*v)+.5,floor(y-back*v+offset*u)+.5]
            if (dist(pos,[x,y])>4.8 or wm.tile(pos)!="." or wm.at(pos,ghosts=True)
                    or dist(wm.pos,pos)<.55):
                continue
            step=walk(wm,pos,"从内侧接近预留喷火炮位",.35,line["id"])
            if wm.tick-wm.mem.get("failures",{}).get(step.key,{}).get("tick",-2400)<2400:
                continue
            choices.append((dist(pos,[x-3*u,y-3*v]),dist(pos,wm.pos),pos,step))
    if choices:
        return min(choices,key=lambda v:v[:3])[-1]


def resume(wm,order):
    """The original pipe bill stays authoritative until the new turret is confirmed."""
    line=wm.registry.projects.get(order["line"])
    def abort():
        wm.mem.pop(KEY,None)
        if line and line["status"]!="abandoned":
            line.update(status="degraded",infill_retry=wm.tick+10800)
    if (not line or line["status"]=="abandoned" or line.get("owner")!="self"
            or not 0<=wm.tick-order["tick"]<1200 or line["surface"]!=wm.surface
            or not wm.stock[TURRET] or dist(wm.pos,position(order["gun"]))>8):
        return abort()
    for pos,unit in order["pipes"]:
        row=wm.at(pos,ghosts=True)
        if row:
            if (row["name"]!="pipe" or row.get("unit")!=unit or not wm.registry.owns(wm.surface,row)
                    or wm.registry.owned[slot_key(wm.surface,pos)]["project"]!=line["id"]):
                return abort()
            step=Step("pickup",dict(entity=unit),dict(kind="absent",name="pipe",pos=pos),
                      line["id"],"收回喷火炮位的临时直管",effects={KEY:order})
            break
    else:
        if (not may_build(wm,footprint(order["gun"])) or
                any(wm.tile(q)!="." for q in footprint(order["gun"]))):
            return abort()
        step=place(order["gun"],line["id"],"在预留炮位加装同向喷火炮塔")
        step.expect["infill"]=order
    if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-1800)<600:
        return abort()
    return step


def acknowledge(wm,step):
    """Swap receipts only after the unit, position and item have been verified."""
    order=step.expect["infill"]
    line=wm.registry.projects[step.project]
    removed={tuple(pos) for pos,_ in order["pipes"]}
    line["parts"]=[r for r in line["parts"] if r["item"]!="pipe" or tuple(position(r)) not in removed]
    line["parts"].append(order["gun"])
    for pos in removed:
        line.get("confirmed",{}).pop(slot_key(wm.surface,pos),None)
    line.update(status="installed",infill_at=wm.tick,check_after=wm.tick)
    wm.mem.pop(KEY,None)


def propose(wm):
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or wm.mem.get("goal")!="auto" or not wm.complete or not wm.fresh("view","world","inv","self")):
        return
    if order:=wm.mem.get(KEY):
        return resume(wm,order)
    if (not wm.stock[TURRET] or wm.mem.get("expedition") or wm.mem.get("cargo")
            or wm.local.get("sortie") or wm.local.get("staging_raid") or wm.mode!="normal"
            or wm.frames["inv"]["main"].get("free",0)<2 or wm.tick-wm.mem.get("under_attack",-900)<600
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<44 for e in wm.view.get("enemies",()))):
        return
    lines=[p for p in wm.registry.projects.values() if p.get("front") and p.get("kind")=="flame"
           and p.get("owner")=="self" and p["surface"]==wm.surface and p["status"]!="abandoned"]
    if any(p["status"]!="running" for p in lines):
        return
    choices=[(dist(wm.pos,position(g)),p,g,joints) for p in lines if p.get("infill_retry",0)<=wm.tick
             and not p.get("oil_span") for g,joints in gaps(p) if dist(wm.pos,position(g))<=55]
    for gap,line,gun,pipes in sorted(choices,key=lambda t:t[0]):
        if (any(e[1]=="unit" and dist(position(gun),e[2:4])<46 for e in wm.view.get("enemies",()))
                or not armed(wm,line) or not clear(wm,line,gun,pipes)):
            continue
        if gap>5 or moving(wm):
            if step:=stance(wm,line,gun):
                return step
            continue
        order=dict(line=line["id"],gun=gun,tick=wm.tick,
                   pipes=[[position(d),wm.at(position(d),"pipe")["unit"]] for d in pipes])
        return resume(wm,order)
