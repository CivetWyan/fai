"""Atomic proposals. No references to a client, clock, network or model."""
import math
from dataclasses import dataclass, field

from faiThink.config import prototypes

DIRECTIONS = {"north": 0, "east": 4, "south": 8, "west": 12}
DELTAS = {"north": (0, -1), "east": (1, 0), "south": (0, 1), "west": (-1, 0)}


def direction(value):
    return DIRECTIONS[value] if isinstance(value, str) else int(value or 0)


def footprint(part):
    row = prototypes()["entities"].get(part["item"], {})
    a, b = (row.get("collision_box") or [[-0.4, -0.4], [0.4, 0.4]])[:2]
    w = row.get("tile_width") or max(1, math.ceil(b[0] - a[0] - 0.01))
    h = row.get("tile_height") or max(1, math.ceil(b[1] - a[1] - 0.01))
    if direction(part.get("direction")) in (4, 12):
        w, h = h, w
    x = math.floor(part["x"] - w / 2 + 0.01)
    y = math.floor(part["y"] - h / 2 + 0.01)
    return {(x + dx, y + dy) for dx in range(w) for dy in range(h)}


def part(item, x, y, facing="north", **extras):
    return dict(item=item, x=x, y=y, direction=facing, **extras)


@dataclass
class Step:
    name: str
    args: dict
    expect: dict
    project: str = ""
    reason: str = ""
    channel: str = "do"
    effects: dict = field(default_factory=dict)

    @property
    def key(self):
        args = self.args
        target = self.expect.get("pos", args.get("entity", args.get("target", "")))
        what = args.get("item", args.get("recipe", args.get("tech", "")))
        key = f"{self.project}:{self.name}:{what}:{target}"
        if self.name=="limit_chest":
            # A replacement at the same coordinates has a new inventory bar.
            return key+":"+str(args.get("entity"))+":"+str(args.get("slots"))
        if self.name=="ride_rocket_to_platform":
            return key+str(self.expect.get("unit",""))+":"+str(args["platform_index"])
        if self.expect.get("manifest_load") and not self.expect.get("starter"):
            return key+":whole"
        if self.name=="fuel" and self.args.get("stationary_train"):
            return key+":locomotive:"+str(self.args["entity"])
        if self.expect.get("split_stack"):
            return key+":half"
        return key


def approach_route(wm, target, limit, blocked):
    """Use the known walkable component, even if the route initially goes sideways."""
    from heapq import heappop, heappush
    start = tuple(map(math.floor, wm.pos))
    tx, ty = target
    cliffs = set(cliff_tiles(wm.view))
    ox,oy=wm.view["origin"]
    grid=wm.view["grid"]
    dangers = [(p,min(22,math.dist(start,p))) for q in wm.local.get("nests", {}).values()
               if ox-22 <= (p:=q["pos"])[0] <= ox+len(grid[0])+22 and oy-22 <= p[1] <= oy+len(grid)+22]
    avoided = {tuple(map(math.floor, p)) for p in blocked}
    frontier = [(0, 0, start)]
    prev, best = {start: None}, None
    while frontier:
        _, cost, node = heappop(frontier)
        x, y = node
        distance = math.hypot(x+.5-tx, y+.5-ty)
        if best is None or distance < best[0]:
            best = distance, node
            if distance <= 2:
                break
        for u, v in DELTAS.values():
            n = (x+u, y+v)
            if n in prev or n in cliffs or n in avoided or wm.tile(n) != ".":
                continue
            if any(math.dist(n,p)<r for p,r in dangers):
                continue
            prev[n] = node
            heappush(frontier, (cost+1+abs(n[0]+.5-tx)+abs(n[1]+.5-ty), cost+1, n))
    path = []
    node = best[1]
    while node != start:
        path.append(node)
        node = prev[node]
    if len(path) > 5:
        x, y = path[-min(len(path), limit)]
        return [x+.5, y+.5]


def stationary_waypoint(wm, stop, destination, limit):
    """Keep an intermediate construction stop off belts that carry the worker away."""
    def moving(q):
        row=wm.at(q)
        return row and row["name"].endswith(("transport-belt","underground-belt"))
    center=tuple(math.floor(x)+.5 for x in stop)
    if not moving(center):
        return stop
    # The alternative must be connected to the same corridor and cannot
    # turn a short field leg into an excursion across a row of machines.
    visited={center}
    front=[center]
    for _ in range(3):
        next_row=[]
        for x,y in front:
            for dx,dy in DELTAS.values():
                q=x+dx,y+dy
                if q not in visited and wm.tile(q)==".":
                    visited.add(q)
                    next_row.append(q)
        options=[q for q in next_row if not moving(q) and math.dist(wm.pos,q)<=limit
                 and math.dist(q,destination)<math.dist(wm.pos,destination)-4]
        if options:
            return min(options,key=lambda q:math.dist(q,destination)+math.dist(stop,q))
        front=next_row
    return stop


def walk(wm, pos, reason, tol=2.0, project="", *, detour=True):
    destination=list(pos)
    dist = math.dist(pos, wm.pos)
    limit = wm.cfg["executor"]["walk_segment"]
    intermediate=dist>limit
    if (detour and intermediate and wm.complete and wm.surface=="nauvis"
            and wm.mem.get("factory_bus") and project and not project.startswith("counterattack-")
            and max(math.dist(p,wm.local["base"]) for p in (wm.pos,pos))>105):
        from faiThink.planners.field_path import corridor
        if via:=corridor(wm,wm.pos,pos,limit):
            pos=via
            dist=math.dist(pos,wm.pos)
            tol=min(tol,2)
    x, y = [round(a + (b-a)*min(1, limit/max(dist, 1)), 2) for a, b in zip(wm.pos, pos)]
    if intermediate and detour and wm.complete:
        key = f"{project}:walk_to::{[x,y]}"
        failure = wm.mem.get("failures", {}).get(key)
        failed = failure and wm.tick - failure["tick"] < wm.cfg["executor"]["avoid_ticks"]
        leg=wm.mem.get("blocked_leg",{})
        repeated=(leg.get("surface")==wm.surface and leg.get("project")==project
                  and 0<leg.get("until",0)-wm.tick<=1800
                  and math.dist(wm.pos,leg["start"])<9 and math.dist([x,y],leg["end"])<8)
        if repeated:
            # Walk around the repeated intermediate mark. Never change the
            # requested destination or cross a nest to get around it.
            alt=approach_route(wm,destination,limit//2,[[x,y]])
            if alt and math.dist(alt,[x,y])>8 and math.dist(wm.pos,alt)>tol:
                x,y=alt
        if failed or wm.tile([x, y]) != ".":
            via = approach_route(wm, pos, limit, [[x,y]] if failed else [])
            if via:
                x, y = via
    if intermediate and wm.tile([x, y]) != ".":
        # The intermediate waypoint has no semantic significance. Avoid aiming at a
        # building or crash wreck and then rejecting a successful path around it.
        nearby = [(math.floor(x)+i+0.5, math.floor(y)+j+0.5)
                  for i in range(-6, 7) for j in range(-6, 7)]
        x, y = min((p for p in nearby if wm.tile(p) == "."),
                   key=lambda p: math.dist(p, [x, y])+0.3*math.dist(p, pos), default=(x, y))
    if (intermediate and detour and wm.complete and wm.surface=="nauvis"
            and project.startswith(("bus-","wall-flame-","guard-sector-","flame-front-"))
            and wm.mem.get("goal")=="auto" and not wm.players and not wm.mem.get("shared")
            and not wm.me.get("remote_view") and wm.mode=="normal"
            and not any(math.dist(e[2:4],(x,y))<40 for e in wm.view.get("enemies",()))):
        x,y=stationary_waypoint(wm,(x,y),destination,limit)
        # Precision matters at the final placement stance. A partial leg
        # only needs to reach the next stretch of walkable floor.
        tol=max(tol,2.0)
    if (intermediate and detour and wm.complete and wm.surface=="nauvis" and wm.mem.get("goal")=="auto"
            and wm.mem.get("factory_bus") and not wm.me.get("remote_view") and project!="reflex"):
        from faiThink.skills.rail_safety import landing
        (x,y),tol=landing(wm,(x,y),destination,tol)
    elif not intermediate and wm.surface=="nauvis" and wm.mem.get("goal")=="auto" and project!="reflex":
        from faiThink.skills.rail_safety import final_stance
        (x,y),tol=final_stance(wm,[x,y],tol)
    expect=dict(kind="near",pos=[x,y],tol=tol+1.5)
    if intermediate:
        expect["destination"]=destination
    return Step("walk_to", dict(x=x, y=y, tol=tol, timeout=45),expect, project, reason)


def cliff_tiles(view):
    """Conservative clearance for the rotated cliff boxes in a live view."""
    for row in view.get("entities",[]):
        if not row.get("cliff_box"):
            continue
        a,b,c,d,turns = row["cliff_box"]
        angle = turns*math.tau
        u,v = abs(math.cos(angle)),abs(math.sin(angle))
        dx,dy = (u*(c-a)+v*(d-b))/2,(v*(c-a)+u*(d-b))/2
        cx,cy = (a+c)/2,(b+d)/2
        for i in range(math.floor(cx-dx),math.ceil(cx+dx)):
            for j in range(math.floor(cy-dy),math.ceil(cy+dy)):
                yield i,j


def approach(wm, step):
    """For long trips, aim at a reachable interaction tile instead of the occupied entity."""
    if (step.name not in ("take", "insert", "fuel", "pickup", "repair", "rotate", "limit_chest", "set_recipe", "place","place_tile","put_into_slot")
            or wm.me.get("remote_view") or not wm.complete):
        return step
    target = step.expect.get("pos")
    previous_build = wm.mem.get("failures",{}).get(step.key,{}) if step.name=="place" else {}
    # A belt can carry us out of range after arriving at the edge of a site.
    # Retry from a closer, preferably stationary tile.
    closer = previous_build.get("failure") in ("blocked","unreachable")
    if not target or math.dist(wm.pos, target) <= (4.25 if closer else 6):
        return step
    cliffs = set(cliff_tiles(wm.view))
    failures = wm.mem.get("failures",{})
    tried = {k for k,f in failures.items() if f.get("project")==step.project
             and ":walk_to:" in k and 0<=wm.tick-f["tick"]<wm.cfg["executor"]["avoid_ticks"]}
    if step.name=="rotate":
        reach = wm.me.get("reach",0)
    elif step.name in ("insert","take","fuel","set_recipe","put_into_slot"):
        reach = min(8.75,max(0,(wm.me.get("reach") or 0)-1.25))
    else:
        reach = wm.me.get("build_distance",0) if step.name=="place" and not closer else 0
        if not cliffs and not tried:
            reach = min(8.5,reach)
    if reach and math.dist(wm.pos,target)<=reach-0.35:
        if step.name=="place":
            step.args["from_here"] = True
        return step
    from collections import deque
    start = tuple(map(math.floor, wm.pos))
    if start in cliffs and not any((cell := (start[0]+u,start[1]+v)) not in cliffs
                                   and wm.tile(cell)=="." for u,v in DELTAS.values()):
        # A cliff's rotated rectangle covers less area than its conservative
        # pathfinding envelope. Leave that envelope before planning a detour.
        sx,sy = start
        candidates = []
        for i in range(sx-5,sx+6):
            for j in range(sy-5,sy+6):
                if (i,j) in cliffs or wm.tile([i,j])!=".":
                    continue
                pos = [i+.5,j+.5]
                if math.dist(pos,wm.pos)<1.1:
                    continue
                move = walk(wm,pos,"离开悬崖边缘",.45,step.project)
                age = wm.tick-wm.mem.get("failures",{}).get(move.key,{}).get("tick",-100000)
                candidates.append((age<3600,math.dist(pos,wm.pos),i,j,move))
        if candidates:
            move = min(candidates)[-1]
            move.args["timeout"] = 6
            move.expect["tol"] = 0.9
            return move
    queue, previous = deque([start]), {start: None}
    tx,ty = target
    # A belt may be the only path. Avoid final positions on the actual build tile.
    radius = min(wm.cfg["executor"]["reach"]-2, 4.5)
    if reach:
        radius = max(radius,min(8.5,reach-1.5))
    origin = wm.view["origin"]
    grid = wm.view["grid"]
    ox,oy = origin
    belts = {tuple(map(math.floor,e["pos"])) for e in wm.view.get("entities",[])
             if e.get("type") in ("transport-belt","underground-belt","splitter","loader")
             and "pos" in e}
    from faiThink.skills.rail_safety import workplace,safe_stop
    track=workplace(wm,target)
    fallback = None
    while queue:
        node = x,y = queue.popleft()
        if (node!=start and 1.5 <= math.hypot(tx-x-0.5,ty-y-0.5) <= radius
                and (not track or safe_stop((x+.5,y+.5),track,1))):
            path = []
            while node != start:
                path.append(node)
                node = previous[node]
            limit = wm.cfg["executor"]["walk_segment"]
            interim = len(path)>limit
            # Mid-route waypoints are disposable. A belt can move the player
            # a tile between stop and observation. Avoid four fine corrections
            # and a second unstick attempt when still far from the interaction.
            length=min(len(path),limit)
            if interim:
                length=next((i for i in range(limit,max(1,limit-5),-1)
                             if path[-i] not in belts),limit)
            x,y = path[-length]
            point,tol=[x+.5,y+.5],4 if interim else 1
            if (interim and wm.surface=="nauvis" and wm.mem.get("goal")=="auto" and wm.complete
                    and wm.mem.get("factory_bus") and not wm.me.get("remote_view")):
                from faiThink.skills.rail_safety import landing
                point,tol=landing(wm,point,target,tol)
            action = walk(wm,point,"走近工位再操作",tol,step.project)
            action.expect["tol"] = tol+2 if interim else 1.5
            if interim:
                # Keep the real destination across all approach waypoints,
                # including ordinary off-rail pickup trips.
                action.expect["destination"]=list(target)
            # A running belt can move the character off the waypoint between
            # the stop command and a fresh observation. Only the last segment
            # has a known interaction that can be reached from another tile.
            if len(path) <= limit:
                action.expect["interaction"] = target
                action.expect["radius"] = max(4.25 if closer else 6, reach-.35)
            # Don't propose an intermediate step the executor would immediately
            # mark as complete while the original interaction is still out of range.
            if action.key not in tried and math.dist(wm.pos,action.expect["pos"])>action.expect["tol"]:
                if (x,y) not in belts:
                    return action
                fallback = fallback or action
            # This approach already failed. Search past the blocked waypoint
            # for another interaction tile instead of deferring the whole line.
            node = x,y = path[0]
        for dx,dy in DELTAS.values():
            a,b = x+dx, y+dy
            if ((a,b) not in previous and (a,b) not in cliffs
                    and 0 <= b-oy < len(grid) and 0 <= a-ox < len(grid[b-oy])
                    and grid[b-oy][a-ox] == "."):
                previous[a,b] = node
                queue.append((a,b))
    return fallback or step


def transfer(wm, action, row, item, count, project, reason):
    args = dict(entity=row.get("unit") or dict(name=row["name"], pos=row["pos"]), item=item)
    if count is not None:
        args["count"] = int(count)
    exp = dict(kind="stock", item=item, before=wm.stock[item],
               delta=1 if action == "take" else -1, pos=row["pos"])
    if action == "take" and prototypes()["items"].get(item, {}).get("type") in ("gun","armor","ammo"):
        exp["equipped_before"] = equipped_count(wm, item)
    return Step(action, args, exp, project, reason)


def craft(wm, recipe, count, project, reason):
    info = prototypes()["recipes"][recipe]
    product = max(info["results"], key=lambda r: r.get("amount", 0))
    item = product["name"]
    exp = dict(kind="craft", item=item, before=wm.stock[item], queued=wm.queued[recipe],
               amount=product["amount"] * count)
    if prototypes()["items"].get(item, {}).get("type") in ("gun", "armor", "ammo"):
        exp["equipped_before"] = equipped_count(wm, item)
    return Step("craft", dict(recipe=recipe, count=count, wait=False), exp, project, reason)


def equipped_count(wm, item):
    return sum(qty for section in ("ammo", "guns", "armor")
               for _, key, qty, *_ in wm.frames["inv"].get(section, {}).get("slots", []) if key == item)


def gained(wm, expect):
    delta = wm.stock[expect["item"]] - expect["before"]
    if "equipped_before" in expect:
        delta += equipped_count(wm, expect["item"]) - expect["equipped_before"]
    return delta


def place(row, project, reason):
    args = {k: row[k] for k in ("item", "x", "y", "direction") if k in row}
    entity = prototypes()["items"][row["item"]].get("place_result") or row["item"]
    # The second ordinary click faces the entrance. Once paired, both
    # observed entities point downstream and the second becomes an exit.
    if row.get("type")=="output" and entity.endswith("underground-belt"):
        face=(direction(row["direction"])+8)%16
        args["direction"]=next(key for key,v in DIRECTIONS.items() if v==face)
    return Step("place", args, dict(kind="built", name=entity, pos=[row["x"], row["y"]]),
                project, reason)


def research(tech):
    return Step("research", dict(tech=tech), dict(kind="research", tech=tech), "research", "安排研究")
