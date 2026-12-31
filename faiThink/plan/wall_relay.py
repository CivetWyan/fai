"""Bypass a two-terminal copper relay before recovering a pole on a wall."""
from math import dist,floor
from faiThink.core.registry import position,slot_key
from faiThink.planners.perimeter import layout,POLES
from faiThink.skills import wiring
from faiThink.skills.base import Step,footprint,part,place,walk
from faiThink.skills.logistics_self import supply

POLE="small-electric-pole"


def wired(a,b):
    return all(any(t.get("unit")==v["unit"] for t in (u.get("wires") or ())) for u,v in ((a,b),(b,a)))


def observed(wm,e):
    return (e and e.get("unit") and e.get("name") in wiring.REACH and not e.get("force") and
            not e.get("deconstruct") and not e.get("upgrade_to") and not e.get("summary") and
            e.get("electric_net") and e.get("wire_reach") and "wires" in e and wm.registry.owns(wm.surface,e))


def relay(wm,e):
    """Only relocate plain poles that do not supply any local consumers."""
    if (not wiring.session(wm) or not observed(wm,e) or e["name"]!=POLE or not e.get("wires_checked")
            or e.get("circuit_wires") or e.get("electric_net")!=wm.mem["power"]["network"]
            or not e.get("supply") or not wm.visible(e["pos"])):
        return False
    x,y=e["pos"]
    for other in wm.view["entities"]:
        if other.get("name") in POLES or not other.get("pos") or dist(other["pos"],e["pos"])>10:
            continue
        if (other.get("electric_net") or other.get("ghost") or other.get("summary")):
            if any(max(abs(i+.5-x),abs(j+.5-y))<=e["supply"] for i,j in footprint(
                    part(other["name"],*other["pos"],other.get("dir",0)))):
                return False
    return True


def route(wm,old,ends,zone):
    """Use one or two new poles, clear of all final layers, including the checkerboard."""
    x,y=old["pos"]
    occupied=set()
    for spacing in (2,4):
        for r in layout(zone,spacing)["parts"]:
            if dist(position(r),old["pos"])<10:
                occupied.update(footprint(r))
    for p in wm.registry.projects.values():
        if p["surface"]!=wm.surface or p.get("status") in ("abandoned","retired"):
            continue
        for r in p["parts"]+p.get("rails",[]):
            if dist(position(r),old["pos"])<9:
                occupied.update(footprint(r))
    spots=[[x+i,y+j] for i in range(-4,5) for j in range(-4,5)
           if (floor(x+i),floor(y+j)) not in occupied and wm.tile([x+i,y+j])=="."
           and not wm.at([x+i,y+j],ghosts=True)]
    a,b=ends
    pairs=[]
    for u in spots:
        if dist(u,a["pos"])>min(7.5,a["wire_reach"]):
            continue
        for v in spots:
            if dist(v,b["pos"])<=min(7.5,b["wire_reach"]) and dist(u,v)<=7.5:
                path=[u] if u==v else [u,v]
                pairs.append((len(path),dist(a["pos"],u)+dist(u,v)+dist(b["pos"],v),
                              sum(dist(r,old["pos"]) for r in path),path))
    if pairs:
        return min(pairs)[-1]


def chain(wm,p):
    job=p.get("wall_relay")
    if not job:
        return
    old=wm.find(job["old"])
    if (not relay(wm,old) or old["pos"]!=job["pos"] or not wiring.assigned(wm,p,old)
            or wm.mem.get("decision_stop") or wm.mem.get("goal")!="auto"):
        return
    a,b=[wm.find(i) for i in job["ends"]]
    extra=[wm.at(q,POLE) for q in job["path"]]
    if not all(observed(wm,e) and e["electric_net"]==old["electric_net"] for e in (a,b)):
        return
    if (not wired(old,a) or not wired(old,b) or not all(wiring.assigned(wm,p,e) and observed(wm,e) for e in extra)
            or not {wire["unit"] for wire in old["wires"]}<={e["unit"] for e in (a,*extra,b)}):
        return
    return [a,*extra,b]


def cable(p,a,b):
    return Step("link_poles",dict(source=a["unit"],target=b["unit"],redundant=True),
                dict(kind="copper_link",pos=b["pos"],units=[a["unit"],b["unit"]],wall_relay=True),
                p["id"],"先接通绕开墙线的并联铜线")


def valid(wm,step,*,receipt=False):
    p=wm.registry.projects.get(step.project,{})
    seq=chain(wm,p)
    if not seq or p.get("owner")!="self" or wm.surface!=p["surface"]:
        return False
    pairs=list(zip(seq,seq[1:]))
    job=p["wall_relay"]
    if step.name=="pickup":
        return (step.expect.get("pos")==job["pos"] and step.args==dict(entity=job["old"])
                and all(wired(a,b) for a,b in pairs))
    for a,b in pairs:
        expected=cable(p,a,b)
        if step.name=="link_poles" and step.channel=="do" and step.expect==expected.expect and step.args==expected.args:
            if receipt:
                return wired(a,b)
            return (wiring.free(wm,a) and wiring.free(wm,b) and dist(a["pos"],b["pos"])<=min(a["wire_reach"],b["wire_reach"])
                    and not any(t.get("unit")==v["unit"] for u,v in ((a,b),(b,a)) for t in u["wires"]))
    return False


def acknowledge(wm,step):
    p=wm.registry.projects[step.project]
    job=p.get("wall_relay")
    if not job or step.args["entity"]!=job["old"]:
        return
    k=slot_key(wm.surface,job["pos"])
    p["parts"]=[r for r in p["parts"] if r["item"]!=POLE or position(r)!=job["pos"]]
    for attr in ("confirmed","missing_units"):
        p.get(attr,{}).pop(k,None)
    bus=wm.mem["factory_bus"]
    z=bus["enclosures"][job["area"]]
    z.pop("obstacles",None)
    z.pop("destination",None)
    bus["count"]=max(0,bus.get("count",0)-1)
    p.pop("wall_relay")


def propose(wm,bus,key):
    from faiThink.plan.fortification import can_work
    zone=bus["enclosures"][key]
    if not wiring.session(wm) or not wm.stock["stone-wall"] or not zone.get("posts"):
        return
    points=sorted(zone["posts"],key=lambda q:dist(wm.pos,q))
    for q in points:
        if dist(wm.pos,q)>52 or not can_work(wm,q):
            continue
        old=wm.at(q,POLE)
        if not relay(wm,old):
            continue
        p=wm.registry.projects[wm.registry.owned[slot_key(wm.surface,q)]["project"]]
        job=p.get("wall_relay")
        if not job:
            ends=[wm.find(t["unit"]) for t in old["wires"]]
            if (len(ends)!=2 or not all(observed(wm,e) and wired(old,e) and len(e["wires"])<5 for e in ends)
                    or not any(r["item"]==POLE and position(r)==q for r in p["parts"]) or p["owner"]!="self"):
                continue
            path=route(wm,old,ends,zone)
            if not path:
                continue
            if wm.stock[POLE]<len(path):
                return supply(wm,{POLE:len(path)},p["id"])[1]
            job=p["wall_relay"]=dict(old=old["unit"],pos=q,ends=[e["unit"] for e in ends],path=path,area=key)
            p["parts"].extend(part(POLE,*pt,detour=old["unit"]) for pt in path)
            bus["count"]=bus.get("count",0)+len(path)
        if job["old"]!=old["unit"]:
            continue
        for pt in job["path"]:
            if not wm.at(pt,ghosts=True):
                if not wm.stock[POLE]:
                    return supply(wm,{POLE:1},p["id"])[1]
                return place(part(POLE,*pt),p["id"],"在城墙两侧安装旁路电杆")
        seq=chain(wm,p)
        if not seq:
            continue
        for a,b in zip(seq,seq[1:]):
            if wired(a,b):
                continue
            if max(dist(wm.pos,r["pos"]) for r in (a,b))>7:
                mid=[(i+j)*.5 for i,j in zip(a["pos"],b["pos"])]
                return walk(wm,mid,"靠近并联铜线两端",tol=1,project=p["id"])
            step=cable(p,a,b)
            if valid(wm,step):
                return step
            break
        else:
            return Step("pickup",dict(entity=old["unit"]),dict(kind="absent",name=POLE,pos=q,wall_relay=True),
                        p["id"],"确认旁路铜线连通后回收占用墙线的电杆")
