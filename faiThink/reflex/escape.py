"""Recover a character sealed between a construction site and water."""
import math
from collections import deque

from faiThink.core.registry import position, slot_key
from faiThink.skills.base import DELTAS, Step, footprint, place, walk


def reachable(wm, start, openings=(), limit=180):
    todo = deque([start])
    visited = {start}
    while todo and len(visited) < limit:
        x, y = todo.popleft()
        for dx, dy in DELTAS.values():
            cell = x+dx, y+dy
            if cell in visited or not (wm.tile(cell) == "." or cell in openings):
                continue
            visited.add(cell)
            todo.append(cell)
    return visited


def fresh_obstruction(wm):
    # Several alternative goals may each fail exactly once. Group those
    # recent errors even when the work order chose a different waypoint.
    count=0
    for f in wm.mem.get("failures",{}).values():
        age=wm.tick-f["tick"]
        if not 0<=age<18000 or not path_error(f):
            continue
        if f["count"]>=2:
            return True
        if age<1800:
            count+=1
    return count>=2


def water_only(wm,p,row):
    """The plain water pipe can be refilled from the plant's own supply."""
    if (row["name"]!="pipe" or wm.surface!="nauvis" or p.get("owner")!="self"
            or p.get("kind")!="belt-power" or row.get("quality") not in (None,"normal")
            or not row.get("fluid") or not all(f[0]=="water" for f in row["fluid"])
            or not row.get("links") or wm.frames.get("inv",{}).get("main",{}).get("free",0)<1):
        return False
    for link in row["links"].values():
        other=wm.at(link["pos"],link["name"])
        if not wm.registry.owns(wm.surface,other) or link.get("unit")!=other.get("unit"):
            return False
    return True


def well_pipe(wm,p,row):
    """Temporarily open a verified branch in a new, self-built oil field."""
    if (wm.surface!="nauvis" or p.get("owner")!="self" or p.get("kind")!="well"
            or p.get("resource")!="crude-oil" or p.get("transport")!="pipe"
            or row["name"]!="pipe" or not row.get("links") or not row.get("fluid")
            or p.get("status") not in ("building","degraded") or p.get("started")
            or p.get("delivered") or row["pos"] in (p.get("tap"),p.get("joins"))
            or p.get("confirmed",{}).get(slot_key(wm.surface,row["pos"]))!="pipe"
            or not wm.fresh("self","world","view","inv")
            or wm.frames.get("inv",{}).get("main",{}).get("free",0)<1
            or any(f[0]!="crude-oil" for f in row["fluid"])):
        return False
    for link in row["links"].values():
        other=wm.at(link["pos"],link["name"])
        if (not wm.registry.owns(wm.surface,other) or link.get("unit")!=other.get("unit")
                or wm.registry.owned[slot_key(wm.surface,other["pos"])]["project"]!=p["id"]):
            return False
    return True


def passage(wm):
    """Check enclosure, open one verified exit and restore it from outside."""
    if wm.me.get("remote_view") or wm.players or wm.mem.get("shared") or not wm.complete:
        return None
    if path := wm.mem.get("egress"):
        if path["surface"] != wm.surface:
            return None
        if wm.tick-path["at"] > 10800:
            wm.mem.pop("egress", None)
            return None
        target = path["target"]
        if math.dist(wm.pos, target) > 3:
            return walk(wm, target, "走出临时通道", tol=1, project=path["project"])
        if d := path.get("part"):
            pid, pos = path["project"], position(d)
            p = wm.registry.projects[pid]
            row = wm.at(pos, ghosts=True)
            if not row and wm.visible(pos) and wm.stock[d["item"]]:
                return place(d, pid, "恢复临时移开的部件")
            if row and wm.registry.owns(wm.surface, row) and row.get("name") == d["item"]:
                if path.get("resume") and all(slot_key(wm.surface, position(r)) in wm.registry.owned
                                               for r in p["parts"]):
                    p["status"] = path["resume"]
                for key in list(wm.mem["failures"]):
                    if path_error(wm.mem["failures"][key]):
                        del wm.mem["failures"][key]
        wm.mem.pop("egress", None)
        return None
    if not fresh_obstruction(wm):
        return None
    start = tuple(map(math.floor, wm.pos))
    pocket = reachable(wm, start)
    if len(pocket) >= 180:
        return None
    candidates = []
    for p in wm.registry.projects.values():
        if p["surface"] != wm.surface or p["status"] not in ("building", "installed", "degraded",
                                                              "running", "commissioning"):
            continue
        for d in p["parts"]:
            if d["item"] not in ("pipe", "small-electric-pole", "inserter", "fast-inserter","stone-wall"):
                continue
            pos = position(d)
            if math.dist(wm.pos,pos)>wm.cfg["executor"]["reach"]:
                continue
            row = wm.at(pos, d["item"])
            if (not wm.registry.owns(wm.surface, row) or not row.get("unit") or row.get("hand")
                    or row.get("summary") or row.get("deconstruct") or row.get("upgrade_to")
                    or row.get("ghost") or row.get("force") or row.get("quality") not in (None,"normal")
                    or (row.get("fluid") and not (water_only(wm,p,row) or well_pipe(wm,p,row))) or
                    wm.registry.owned[slot_key(wm.surface, pos)]["project"] != p["id"]):
                continue
            free = reachable(wm, start, footprint(d),limit=len(pocket)+150)
            if len(free) < len(pocket)+100:
                continue
            options = [[x+0.5, y+0.5] for x,y in free - pocket - footprint(d)
                       if 4 <= math.dist(pos, [x+0.5,y+0.5]) <= 6.5]
            if not options:
                continue
            target = min(options,key=lambda pt:(bool(wm.at(pt)),math.dist(wm.local["base"],pt)))
            candidates.append((math.dist(pos,wm.pos)+(12 if row.get("fluid") else 0),p,row,target,d))
    if not candidates:
        return None
    _, p, row, target, d = min(candidates, key=lambda c: c[0])
    exit_to = dict(surface=wm.surface, target=target, project=p["id"], at=wm.tick,
                   part=d.copy(), resume=p["status"])
    return Step("pickup", dict(entity=row["unit"]), dict(kind="absent", pos=row["pos"], name=row["name"]),
                p["id"], "临时收起封住出口的自建部件", effects={"egress": exit_to})


def path_error(failure):
    error = failure.get("error") or ""
    return failure.get("failure") == "unreachable" or "no_path" in error or "no reachable free tile" in error
