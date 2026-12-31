"""Batch nearby clicks from one blueprint and one stack. Audit each slot separately."""
from math import dist

from faiThink.core.registry import position
from faiThink.skills.base import Step, direction, footprint
from faiThink.social.ownership import may_build, own_rebuild

# Underground belts must be clicked in their planned pairs, input first.
TUNNEL = "underground-belt"
ITEMS = {"inserter", "fast-inserter", "long-handed-inserter", "small-electric-pole", "medium-electric-pole",
         "stone-furnace", "steel-furnace", "assembling-machine-1", "assembling-machine-2",
         "transport-belt", "fast-transport-belt", "pipe", "pipe-to-ground", TUNNEL, "lab", "stone-wall",
         "electric-mining-drill", "steam-engine", "boiler"}


def click_reach(wm):
    """Leave room for drift while picking up a stack on a moving belt."""
    from math import floor
    reach=min(8.75,(wm.me.get("build_distance") or 7)-.5)
    under=wm.at([floor(v)+.5 for v in wm.pos])
    if under and under.get("type") in ("transport-belt","underground-belt"):
        return min(reach,6.5)
    return reach


def clear_mark(wm, project, row):
    seen = wm.at(position(row), ghosts=True)
    return not seen or (project is not None and own_rebuild(wm, project["id"], seen, row["item"]))


def available(wm, row, project=None):
    pos = position(row)
    reach = click_reach(wm)
    if dist(wm.pos, pos) > reach or not clear_mark(wm, project, row):
        return False
    return all(wm.tile(c) == "." and ([c[0]+.5, c[1]+.5] == pos or not wm.at([c[0]+.5, c[1]+.5], ghosts=True))
               and max(abs(wm.pos[0]-c[0]-.5), abs(wm.pos[1]-c[1]-.5)) > 1
               for c in footprint(row))


def stack(wm, item):
    return min(12, max((r[2] for r in wm.frames["inv"]["main"]["slots"]
                        if r[1] == item and (len(r) < 4 or r[3] in ("normal", None))), default=0))


def stamp(r):
    d = direction(r.get("direction"))
    if r["item"] == TUNNEL and r.get("type") == "output":
        d = (d+8) % 16
    return [r["x"], r["y"], d]


def paired_marks(wm, project, choices, head, limit):
    if head.get("type") != "input":
        return []
    by_pos = {tuple(position(r)): r for r in project["parts"] if r["item"] == TUNNEL}
    marks = []
    for r in (head, *choices):
        if r["item"] != TUNNEL or r.get("type") != "input" or stamp(r) in marks:
            continue
        other = by_pos.get(tuple(r.get("partner", ())))
        if (not other or other.get("type") != "output" or other.get("partner") != position(r)
                or not available(wm, r, project) or not available(wm, other, project)):
            if r is head:
                return []
            continue
        marks.extend((stamp(r), stamp(other)))
        if len(marks)+2 > limit:
            break
    return marks


def supported(project, item):
    if project.get("kind")=="relay":
        return item=="small-electric-pole" and project.get("id","").startswith("well-1-relay-")
    if item == "stone-wall":
        return project.get("kind")=="wall" and project.get("id","").startswith("wall-")
    if project.get("kind") in ("flame","enclosure","enclosure-feed"):
        return project.get("transport")=="pipe" and item=="pipe"
    return (project.get("transport") == "belt" or
            (project.get("transport") == "pipe" and project.get("kind") == "well"
             and item in ("pipe", "small-electric-pole")))


def series(wm, project, choices, head):
    item = head["item"]
    if (item not in ITEMS or not supported(project, item) or wm.surface != "nauvis"
            or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or (item == "transport-belt" and wm.tick < wm.mem.get("single_belt_until", 0))
            or wm.tick < project.get("single_until", 0) or not available(wm, head, project)):
        return
    limit = stack(wm, item)
    if limit < 2:
        return
    if item == TUNNEL:
        marks = paired_marks(wm, project, choices, head, limit)
    else:
        marks = [stamp(head)]
        for r in choices:
            if r is not head and r["item"] == item and available(wm, r, project):
                marks.append(stamp(r))
                if len(marks) == limit:
                    break
    if len(marks) >= 2:
        action = Step("place_series", dict(item=item, marks=marks),
                      dict(kind="series", name=item, pos=marks[0][:2], targets=[m[:] for m in marks]),
                      project["id"], f"连续安装 {item} × {len(marks)}")
        if not permission(wm, action):
            return action


def shared_reach(wm,project,choices,head):
    """Walk beside a group instead of repeatedly stopping at its far edge."""
    item=head["item"]
    if (item not in ITEMS or item=="stone-wall" or
            (item=="transport-belt" and wm.tick<wm.mem.get("single_belt_until",0)) or
            not supported(project,item) or wm.surface!="nauvis" or wm.players or
            wm.mem.get("shared") or wm.me.get("remote_view") or not wm.complete or
            wm.tick<project.get("single_until",0)):
        return
    a=position(head)
    reach=min(8.75,(wm.me.get("build_distance") or 7)-.5)
    if not reach<dist(wm.pos,a)<40 or stack(wm,item)<2:
        return
    near=[r for r in choices if r["item"]==item and dist(a,position(r))<=2*(reach-1)
          and wm.visible(position(r)) and clear_mark(wm, project, r)]
    pairs={}
    if item==TUNNEL:
        outputs={tuple(position(r)):r for r in project["parts"] if r["item"]==TUNNEL and r.get("type")=="output"}
        for r in near:
            other=outputs.get(tuple(r.get("partner",())))
            if (other and r.get("type")=="input" and other.get("partner")==position(r)
                    and wm.visible(position(other)) and clear_mark(wm, project, other)):
                pairs[tuple(position(r))]=position(other)
        if tuple(a) not in pairs:
            return
    elif len(near)<(3 if item=="transport-belt" else 2):
        return
    from math import floor
    from faiThink.skills.base import walk
    x,y=map(floor,a)
    margin=reach-.9
    possible=[]
    for i in range(x-8,x+9):
        for j in range(y-8,y+9):
            q=[i+.5,j+.5]
            if (dist(q,a)>margin or dist(q,wm.pos)<2 or wm.tile(q)!="." or
                    wm.at(q,ghosts=True) or max(abs(q[0]-a[0]),abs(q[1]-a[1]))<=2):
                continue
            group=[r for r in near if dist(q,position(r))<=margin and
                   max(abs(q[0]-r["x"]),abs(q[1]-r["y"]))>2]
            if pairs:
                whole=[r for r in group if (other:=pairs.get(tuple(position(r)))) and dist(q,other)<=margin
                       and max(abs(q[0]-other[0]),abs(q[1]-other[1]))>2]
                if head not in whole:
                    continue
                size=2*len(whole)
            else:
                size=len(group)
            if size<(3 if item=="transport-belt" else 2):
                continue
            possible.append((-size,dist(q,wm.pos),q))
    if not possible:
        return
    from faiThink.skills.egress import staging_access
    for _,_,q in sorted(possible):
        if any(dist(q,p["pos"])<wm.cfg["reflex"]["avoid_radius"] for p in wm.local.get("nests",{}).values()):
            continue
        move=walk(wm,q,"靠近同批施工位置",tol=.65,project=project["id"])
        failure=wm.mem["failures"].get(move.key)
        if failure and wm.tick-failure["tick"]<wm.cfg["executor"]["avoid_ticks"]:
            # Let the normal single click approach find a new direction.
            return
        if staging_access(wm,q):
            return move


def relay_pair(wm,project,missing,head):
    """Stand between two consecutive poles, then check actual click reach afresh."""
    if (not supported(project,head["item"]) or wm.surface!="nauvis" or wm.players or
            wm.mem.get("shared") or wm.me.get("remote_view") or not wm.complete or
            wm.tick<project.get("single_until",0) or stack(wm,head["item"])<2):
        return
    if step:=series(wm,project,missing,head):
        return step
    a=position(head)
    if available(wm, head, project) or dist(wm.pos,a)>40:
        return
    from faiThink.skills.base import walk
    for other in missing:
        if other is head or other["item"]!=head["item"]:
            continue
        b=position(other)
        if not 4<=dist(a,b)<=wm.cfg["factory"]["pole_reach"]:
            continue
        point=[(x+y)/2 for x,y in zip(a,b)]
        if (wm.tile(point)!="." or dist(wm.pos,point)<2 or not wm.visible(b)
                or any(dist(point,e["pos"])<wm.cfg["reflex"]["avoid_radius"]
                       for e in wm.local.get("nests",{}).values())):
            continue
        step=walk(wm,point,"走到相邻杆位之间铺设输电线",tol=.8,project=project["id"])
        failed=wm.mem.get("failures",{}).get(step.key)
        if not failed or wm.tick-failed["tick"]>=wm.cfg["executor"]["avoid_ticks"]:
            return step


def permission(wm, step):
    project = wm.registry.projects.get(step.project, {})
    item, marks = step.args.get("item"), step.args.get("marks")
    if (wm.surface != "nauvis" or project.get("surface") != wm.surface
            or project.get("owner") != "self" or not supported(project, item)
            or not wm.complete or not wm.fresh("world", "inv", "view", "self")
            or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or wm.me.get("cursor") or step.channel != "do"):
        return "requires a visible private construction site"
    if (set(step.args) != {"item", "marks"} or item not in ITEMS or not isinstance(marks, list)
            or not 2 <= len(marks) <= stack(wm, item) or step.expect.get("kind") != "series"
            or item != step.expect.get("name") or marks != step.expect.get("targets")):
        return "changed placement series or insufficient stack"
    plan = {tuple(stamp(r)): r for r in project["parts"] if r["item"] == item}
    used = set()
    for mark in marks:
        if not isinstance(mark, list) or len(mark) != 3 or not all(type(v) in (int, float) for v in mark):
            return "invalid coordinates"
    for i,mark in enumerate(marks):
        r = plan.get(tuple(mark))
        if not r or not available(wm, r, project) or used.intersection(footprint(r)):
            return "unplanned, overlapping or unavailable footprint"
        if item == TUNNEL and (len(marks)%2 or r.get("type") != ("input","output")[i%2]
                or r.get("partner") != marks[i^1][:2] or (mark[2]+8)%16 != marks[i^1][2]):
            return "incomplete or mismatched underground pair"
        used.update(footprint(r))
    if not may_build(wm, used):
        return "protected site"


def confirmed(wm, step):
    if (not wm.complete or wm.players or wm.mem.get("shared") or not wm.fresh("world", "view")
            or wm.registry.projects.get(step.project, {}).get("surface") != wm.surface):
        return []
    rows = []
    for x, y, d in step.expect["targets"]:
        row = wm.at([x, y], step.expect["name"])
        if row and row.get("unit") and not row.get("force") and not row.get("deconstruct"):
            rows.append(row)
    return rows


def observed(wm, step):
    rows = confirmed(wm, step)
    if step.expect["name"] == TUNNEL:
        targets = step.expect["targets"]
        return len(rows) == len(targets) and len(rows)%2 == 0 and all(
            r.get("io") == ("input","output")[i%2] and r.get("dir") == targets[i - i%2][2]
            and (r.get("pair") or {}).get("pos") == targets[i^1][:2]
            for i,r in enumerate(rows))
    return len(rows) == len(step.expect["targets"]) and all(
        r.get("type") not in ("transport-belt", "inserter", "pipe-to-ground", "mining-drill", "boiler") or r.get("dir") == m[2]
        for r, m in zip(rows, step.expect["targets"]))


def acknowledge(wm, step, ok):
    # A rotated inserter is ours but still needs alignment on the next survey.
    for row in confirmed(wm, step):
        wm.registry.installed(wm.surface, row, step.project, wm.tick)
    if not ok:
        wm.registry.projects[step.project]["single_until"] = wm.tick + 1800
