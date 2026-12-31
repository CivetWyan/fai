"""Resource search with live tiles, remembered patches and a bounded scouting stride."""
import math

from faiThink.planners.site_select import spiral
from faiThink.skills.base import Step, walk


def safe_route(wm, item):
    local = wm.local
    avoid = [r["pos"] for r in local.get("nests", {}).values()]
    avoid.extend(r["pos"] for r in local["dangers"] if wm.tick - r["tick"] < wm.cfg["reflex"]["danger_ticks"])
    if item in ("wood","stone","coal","crude-oil"):
        active=[e[2:4] for e in wm.view.get("enemies", []) if e[1] == "unit"]
        avoid.extend(active)
        if item in ("wood","stone","coal"):
            danger={k:d for k,d in local.get("harvest_threats",{}).items()
                    if 0<=wm.tick-d["tick"]<5400}
            for x,y in active:
                danger[f"{math.floor(x/12)},{math.floor(y/12)}"]=dict(pos=[x,y],tick=wm.tick)
            if danger or "harvest_threats" in local:
                local["harvest_threats"]=danger
                avoid.extend(d["pos"] for d in danger.values() if d["tick"]!=wm.tick or not active)
    def clear_route(p):
        x,y=wm.pos
        dx,dy=p[0]-x,p[1]-y
        radius=wm.cfg["reflex"]["avoid_radius"]
        if item=="crude-oil":
            radius=max(50,radius)
        if item=="wood" and wm.mem.get("factory_bus",{}).get("oil_connected"):
            # Retain more clearance than the field crew's 42-tile
            # danger check, including the stopping tolerance at the tree.
            radius=max(48,radius)
        if item in ("coal","stone") and "blue" in wm.mem.get("factory_bus",{}).get("stages",{}):
            if any(math.dist(p,e["pos"])<48 for e in local.get("nests",{}).values()):
                return False
        for u,v in avoid:
            t=max(0,min(1,((u-x)*dx+(v-y)*dy)/max(dx*dx+dy*dy,.001)))
            closest=math.hypot(x+dx*t-u,y+dy*t-v)
            if math.dist(p,(u,v))<=radius or closest<min(radius,math.hypot(x-u,y-v))-.01:
                return False
        return True
    return clear_route


def harvested(wm, step):
    """Remember successful harvests even when the view still shows the previous tree."""
    pos = step.expect["pos"]
    last = wm.local.get("wood_trip", {})
    if (last.get("project") != step.project or wm.tick-last["since"] > 1200
            or math.dist(last["origin"],pos) > 26):
        last = wm.local["wood_trip"] = dict(project=step.project,since=wm.tick,origin=pos,cut=[])
    last["cut"] = (last["cut"]+[pos])[-16:]
    last["tick"] = wm.tick


def extra_timber(wm, project):
    """Stay in this small patch for at most 20 seconds to save a round trip for poles."""
    trip = wm.local.get("wood_trip", {})
    if (wm.surface != "nauvis" or trip.get("project") != project or wm.queued
            or not 0 <= wm.tick-trip["since"] < 1200 or not 0 <= wm.tick-trip["tick"] < 360
            or wm.stock["wood"] >= wm.cfg["factory"]["wood_reserve"]
            or any(math.dist(e[2:4],wm.pos)<45 for e in wm.view.get("enemies",()))
            or (wm.mem.get("industrial", {}).get("alert") and
                (not wm.mem.get("factory_bus",{}).get("oil_connected") or wm.stock["wood"]>=14))):
        return
    return timber(wm,project,near=trip["origin"])


def timber(wm, project, *, near=None, scout_further=True, within=None):
    # Mining a large batch by name may chase successive trees well past
    # the original view. Reassess the next tree after each harvest.
    safe = safe_route(wm, "wood")
    home = wm.local["base"]
    trees = sorted(wm.view.get("trees", []),
                   key=lambda p: math.dist(wm.pos, p) + .65*math.dist(home, p))
    trip = wm.local.get("wood_trip", {})
    # One tree in a desert can be a full minute away. On the return
    # leg of a late repair trip, include the next trees in that same grove.
    distant=(near is not None and math.dist(wm.pos,home)>=100 and
             wm.mem.get("factory_bus",{}).get("oil_connected") and
             not wm.mem.get("shared") and not wm.players and wm.surface=="nauvis")
    # A hostile group may disappear from the view when the builder backs
    # away. Don't set out for the same unsafe grove on the very next tick.
    journey=wm.local.get("scouting",{}).get(project+":wood",{})
    prior=journey.get("pos")
    committed=(prior and not wm.visible(prior) and safe(prior) and not journey.get("frontier")
               and 0<=wm.tick-journey.get("progress",-3600)<2700)
    for pos in trees:
        if within and math.dist(pos,within[0])>within[1]:
            continue
        if near is not None and (math.dist(near,pos)>(26 if distant else 12)
                                 or math.dist(wm.pos,pos)>(22 if distant else 10)):
            continue
        if pos in trip.get("cut",()) or not safe(pos) or wm.at(pos):
            continue
        if math.dist(wm.pos, pos) > 22:
            key=",".join(str(math.floor(v/32)) for v in pos)
            if committed or journey.get("blocked",{}).get(key,0)>wm.tick:
                continue
            step = walk(wm, pos, "前往安全林地", tol=4, project=project)
            step.expect["gather"]="wood"
        else:
            step = Step("mine", dict(target=pos, count=1, timeout=20),
                        dict(kind="stock", item="wood", before=wm.stock["wood"], delta=1, pos=pos),
                        project, "采集木材")
        failed = wm.mem["failures"].get(step.key)
        if not failed or wm.tick-failed["tick"] >= wm.cfg["executor"]["avoid_ticks"]:
            return step
    if near is None and scout_further:
        return scout(wm, "wood", project)


def survey_cost(wm, point, item, exploring, blocked):
    cost = math.dist(wm.pos,point) + .5*math.dist(wm.local["base"],point)
    if item!="crude-oil" or not exploring:
        return cost
    # Prefer a clear sector to squeezing through a gap between two nests.
    # The shorter emergency radius remains a hard limit even while backtracking.
    x,y=wm.pos
    dx,dy=point[0]-x,point[1]-y
    clearance=100
    for row in wm.local.get("nests",{}).values():
        u,v=row["pos"]
        t=max(0,min(1,((u-x)*dx+(v-y)*dy)/max(dx*dx+dy*dy,.001)))
        if t>0:
            clearance=min(clearance,math.hypot(x+t*dx-u,y+t*dy-v))
    # A compromised corridor costs a retreat and the same trip a second time.
    cost += 12*max(0,96-clearance)
    for key in blocked:
        x,y=map(int,key.split(","))
        if math.dist(point,(x*32+16,y*32+16))<70:
            cost+=130
    return cost


def scout(wm, item, project, goal=None, *, attempts=3):
    local = wm.local
    # A trip can take several walking actions. Keep the destination until the
    # chunk comes into sight, a better observation arrives or a route fails.
    trips = local.setdefault("scouting", {})
    state = trips.setdefault(project + ":" + item, {})
    blocked = {k:t for k,t in state.get("blocked", {}).items() if wm.tick < t}
    state["blocked"] = blocked
    def key(pos):
        return ",".join(str(math.floor(v/32)) for v in pos)
    clear_route = safe_route(wm, item)
    previous = state.get("pos")
    if item=="crude-oil":
        stuck=False
        count=len(local["explored"])
        sweep=state.setdefault("coverage",dict(count=count,since=wm.tick,origin=list(wm.pos)))
        if (count!=sweep["count"] or wm.tick<sweep["since"]
                or math.dist(sweep["origin"],wm.pos)>150):
            sweep.update(count=count,since=wm.tick,origin=list(wm.pos))
        elif (state.get("frontier") and wm.tick-sweep["since"]>=2700
                and math.dist(wm.pos,local["base"])>120):
            # A scout can be walking continuously but covering the same shore.
            # Compare new chunks separately from progress toward a waypoint.
            stuck=True
            old=[a for a in state.get("slow_sectors",()) if a["until"]>wm.tick]
            old.append(dict(pos=list(wm.pos),until=wm.tick+18000))
            state["slow_sectors"]=old[-5:]
            if previous:
                blocked[key(previous)]=wm.tick+18000
                state.pop("pos",None)
                previous=None
            sweep.update(since=wm.tick,origin=list(wm.pos))
        if (not state.get("retreat") and not goal and not local["resources"].get(item)
                and math.dist(wm.pos,local["base"])>250
                and (stuck or len(blocked)>=28) and wm.tick>=state.get("escape_after",0)):
            state["retreat"]=dict(origin=list(wm.pos),started=wm.tick)
            state["escape_after"]=wm.tick+18000
            state.pop("pos",None)
            previous=None
        if back:=state.get("retreat"):
            if (math.dist(back["origin"],wm.pos)<220 and math.dist(wm.pos,local["base"])>110
                    and wm.tick-back["started"]<4800 and not local["resources"].get(item)):
                step=walk(wm,local["base"],"沿原路退出封闭岸线，改查其他区块",project=project)
                if (math.dist(wm.pos,step.expect["pos"])>step.args["tol"] and
                        wm.mem.get("failures",{}).get(step.key,{}).get("tick",-1)<back["started"]):
                    return step
            state.pop("retreat",None)
    if previous:
        failure = wm.mem.get("failures", {}).get(state.get("step"))
        distance = math.dist(wm.pos,previous)
        if distance < state["distance"] - 4:
            state.update(distance=distance, progress=wm.tick)
        revealed = state.get("frontier") and [math.floor(c/32) for c in previous] in local["explored"]
        if (failure and failure["tick"] >= state["sent"]) or not 0 <= wm.tick-state["progress"] < 2700:
            blocked[key(previous)] = wm.tick + wm.cfg["executor"]["avoid_ticks"]
            previous = None
        elif revealed or wm.visible(previous) or not clear_route(previous):
            previous = None
        if not previous:
            state.pop("pos", None)
    candidates = []
    for patch in local["resources"].get(item, {}).values():
        if not wm.visible(patch["pos"]):
            candidates.append(patch["pos"])
    radar = wm.frames.get("radar", {})
    if radar.get("surface") == wm.surface:
        for chunk in radar.get("chunks", []):
            if any(r[0] == item for r in chunk.get("r", [])):
                target = [v * 32 + 16 for v in chunk["c"]]
                if not wm.visible(target):
                    candidates.append(target)
    if goal and not wm.visible(goal):
        candidates.insert(0, goal)
    candidates = [p for p in candidates if key(p) not in blocked and clear_route(p)]
    if previous and (not candidates or previous in candidates):
        target = previous
    else:
        exploring = not candidates
        if not candidates:
            candidates = frontier(wm, blocked, clear_route)
            if item=="crude-oil" and math.dist(wm.pos,local["base"])>120:
                # A frontier selected solely in spawn order can send the
                # scout across the whole base after every newly seen strip.
                # Also compare clear unexplored sectors near the character.
                candidates.extend(frontier(wm,blocked,clear_route,center=wm.pos,radius=6))
        if not candidates:
            return None
        explored=set(map(tuple,local["explored"])) if exploring and item=="crude-oil" else set()
        if explored:
            from faiThink.planners.field_path import crosses_water
            lakes=frozenset(map(tuple,local.get("lake_cells",())))
            avoid=[a["pos"] for a in state.get("slow_sectors",()) if a["until"]>wm.tick]
        def score(p):
            cost=survey_cost(wm,p,item,exploring,blocked)
            if explored:
                if crosses_water(wm.pos,p,lakes):
                    cost+=800
                for sector in avoid:
                    cost+=5*max(0,265-math.dist(sector,p))
                x,y=(math.floor(c/32) for c in p)
                # Favour sweeps along a new edge over isolated holes in the map.
                cost+=4*sum((x+i,y+j) in explored for i in range(-2,3) for j in range(-2,3))
            return cost
        target = min(candidates,key=score)
        state.update(pos=list(target), progress=wm.tick, distance=math.dist(wm.pos,target), frontier=exploring)
    step = walk(wm, target, f"勘探 {item}", tol=4, project=project)
    step.expect["gather"]=item
    # A walkable point on this bank can be the closest point to a distant
    # frontier yet already inside the movement tolerance. Never wait for
    # the 45 s lack-of-progress timer to expire at the same shore.
    if math.dist(wm.pos,step.expect["pos"])<=step.args["tol"]:
        state.pop("pos",None)
        x,y=(math.floor(v/32) for v in target)
        radius=1 if state.get("frontier") else 0
        for i in range(x-radius,x+radius+1):
            for j in range(y-radius,y+radius+1):
                blocked[f"{i},{j}"]=wm.tick+wm.cfg["executor"]["avoid_ticks"]
        if attempts:
            return scout(wm,item,project,goal,attempts=attempts-1)
        if math.dist(wm.pos,local["base"])>80:
            return walk(wm,local["base"],"勘探遇到断岸，返回已知陆地",project=project)
        return
    state.update(step=step.key, sent=wm.tick)
    return step


def frontier(wm, blocked, clear_route, *, center=None, radius=100):
    """Bound the number of *safe* choices. An infested ring may hide a free route."""
    local = wm.local
    candidates = []
    known = set(map(tuple, local["explored"]))
    origin = [math.floor(c/32) for c in (center or local["base"])]
    for dx, dy in spiral(radius):
        x, y = origin[0]+dx, origin[1]+dy
        if (x,y) in known or f"{x},{y}" in blocked:
            continue
        pos = [x*32+16,y*32+16]
        if not wm.visible(pos) and clear_route(pos):
            candidates.append(pos)
            if len(candidates) >= 48:
                break
    return candidates


def gather(wm, item, count, project):
    if item == "wood" and wm.surface == "nauvis":
        return timber(wm, project)
    view = wm.view
    visible = (any(r["name"] == item and any(wm.tile(tile) == "." for tile in r["tiles"])
                   for r in view.get("resources", [])) or (item == "wood" and view.get("trees")))
    rocks = [r for r in view.get("rocks", []) if item == "stone" or (item == "coal" and r[0] == "huge-rock")]
    quarry=(item in ("coal","stone") and wm.surface=="nauvis" and
            "blue" in wm.mem.get("factory_bus",{}).get("stages",{}))
    if quarry:
        clear_route=safe_route(wm,item)
        options=[(math.dist(wm.pos,p),p,amount) for r in view.get("resources",[]) if r["name"]==item
                 for x,y,amount in r["tiles"] if amount>0 and wm.tile((x,y))=="."
                 and clear_route(p:=[x+.5,y+.5]) and not wm.at(p,ghosts=True)]
        tiles=sorted(options)
        visible=bool(tiles)
    if rocks and (not visible or quarry):
        # The nearest outcrop can be on a live approach to the base. Choose
        # a specific safe one so the mining skill cannot switch to that rock.
        clear_route=safe_route(wm,item)
        for rock in sorted(rocks,key=lambda r:math.dist(wm.pos,r[1:3])):
            p=rock[1:3]
            if wm.at(p) or not clear_route(p):
                continue
            if quarry and tiles and math.dist(wm.pos,p)>tiles[0][0]+25:
                break
            step=Step("mine",dict(target=p,count=1,timeout=25,exact_natural=rock[0]),
                      dict(kind="stock",item=item,before=wm.stock[item],delta=1,pos=p),
                      project,"开采岩石补充 "+item)
            failed=wm.mem.get("failures",{}).get(step.key)
            if failed and wm.tick-failed["tick"]<wm.cfg["executor"]["avoid_ticks"]:
                continue
            if math.dist(wm.pos,p)>22:
                step=walk(wm,p,"接近安全的岩石",tol=3,project=project)
            failed=wm.mem.get("failures",{}).get(step.key)
            if not failed or wm.tick-failed["tick"]>=wm.cfg["executor"]["avoid_ticks"]:
                return step
        if not visible:
            return scout(wm,item,project)
    if not visible and not rocks:
        return scout(wm, item, project)
    if item=="stone" and visible:
        from faiThink.skills.rebuild import quarry_order
        count=quarry_order(wm,project,count)
    n = min(max(int(math.ceil(count)), wm.cfg["factory"]["wood_reserve"] if item == "wood" else 1),
            wm.cfg["executor"]["max_mine"])
    if not visible:
        n = 1
    if quarry:
        for gap,pos,amount in tiles:
            size=min(n,amount)
            exact=Step("mine",dict(target=item,resource_pos=pos,count=size,timeout=85),
                       dict(kind="stock",item=item,pos=pos,before=wm.stock[item],delta=size),
                       project,f"定点采集 {item} ×{size}")
            if wm.tick-wm.mem["failures"].get(exact.key,{}).get("tick",-99999)<wm.cfg["executor"]["avoid_ticks"]:
                continue
            if gap<=16:
                return exact
            step=walk(wm,pos,"接近安全矿点",tol=3,project=project)
            if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-99999)>=wm.cfg["executor"]["avoid_ticks"]:
                return step
        return scout(wm,item,project)
    return Step("mine", dict(target=item, count=n, timeout=85),
                dict(kind="stock", item=item, before=wm.stock[item], delta=n),
                project, f"采集 {item} ×{n}")


def clear(wm, cells, project):
    for p in wm.view.get("trees", []) + [r[1:3] for r in wm.view.get("rocks", [])]:
        if any(abs(p[0]-x-0.5) < 1.5 and abs(p[1]-y-0.5) < 1.5 for x, y in cells):
            return Step("mine", dict(target=p, count=1, timeout=45),
                        dict(kind="clear", pos=p), project, "清理工地")
    return None
