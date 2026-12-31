"""Aquilo. Route heat pipes from exposed edges without touching production or its feeds.

Heat spreads to buildings across a corner. Pipes themselves need side-to-side
contact. Report thermal demand once per building, even if several pipes touch it.
"""
from collections import Counter, defaultdict, deque
import math

import geo
import planner_reference as ref
import tech

FACTS = ref.DATA.get("heating") or {}
KW = dict(FACTS.get("kw", {}))
if KW:KW.setdefault("pumpjack",50)  # Normal 2.1.26 prototype, 833.333 J/tick.
STEPS = tuple(geo.VEC.values())
ADJACENT = tuple((x, y) for x in (-1, 0, 1) for y in (-1, 0, 1)
                 if (x or y) and (FACTS.get("diagonal") or not x*y))


def _neighbors(t):
    for dx, dy in STEPS:
        yield t[0] + dx, t[1] + dy


def _reserve(ports, occupied):
    """Keep the approach to every belt or pipe free, including the end of a sink."""
    for q in ports:
        x, y = q["belt_tile"]
        if q.get("feed_from"):
            a, b = q["feed_from"]
            dx, dy = a-x, b-y
        elif q.get("flow") in geo.VEC:
            dx, dy = geo.VEC[q["flow"]]
        else:
            continue
        for k in range(1, 5):
            t = x+dx*k, y+dy*k
            if t in occupied:
                break
            yield t


def _paths(start, free, covered, wanted):
    """Grow a tree to the closest remaining demand, reusing previously built pipes."""
    tree = {start}
    wanted = wanted - covered.get(start, set())
    while wanted:
        prev = dict.fromkeys(sorted(tree))
        fringe = list(prev)
        while fringe:
            nxt = []
            for v in fringe:
                for t in _neighbors(v):
                    if t in free and t not in prev:
                        prev[t] = v
                        nxt.append(t)
            if not nxt:
                return None
            best = max(nxt, key=lambda t: len(wanted.intersection(covered.get(t, ()))))
            if not wanted.isdisjoint(covered.get(best, ())):
                while best not in tree:
                    tree.add(best)
                    wanted.difference_update(covered.get(best, ()))
                    best = prev[best]
                break
            fringe = nxt
    return tree


def _crossings(b, p, missing, groups, covered):
    """A one-tile heat pipe crossing through a straight belt, between two
    underground endpoints. Leave all taps, sideloads and wiring untouched.
    Only commit after every blocked consumer has a route.
    """
    import router

    if len(missing) > 12 or not groups:
        return {}
    allowed = tech.Tech(p.get("researched"))
    locked = {tuple(q["belt_tile"]) for q in b.ports}
    hands = set()
    for e in b.ents:
        if geo.etype(e["name"]) == "inserter":
            hands.update(geo.inserter_ends(dict(e, n=e["name"])))
        if e.get("circuit"):
            c = e["circuit"]
            refs = c.get("read") or c.get("read_belt")
            locked.add((e["tx"], e["ty"]))
            if refs:
                for t in refs if isinstance(refs[0], (tuple, list)) else [refs]:
                    locked.add(tuple(t))

    def possible(t):
        if t in hands or t not in b.occ:
            return
        e = b.ents[b.occ[t]]
        name, d = e["name"], e["d"]
        if name not in router.UG or not allowed.entity(router.UG[name][0]):
            return
        prev, end = router.add(t, d, -1), router.add(t, d)
        for q in (prev, t, end):
            if q in locked or q not in b.occ:
                return
            piece = b.ents[b.occ[q]]
            if piece["name"] != name or piece["d"] != d:
                return
            for side in ((d+4) % 16, (d-4) % 16):
                other = router.add(q, side)
                if other in b.occ and geo.etype(b.ents[b.occ[other]]["name"]) in geo.BELT_TYPES:
                    return
        # Entry and exit are straight through, not part of an underground
        # pair on the same axis. Do not put a tunnel under an existing run.
        for off in range(-router.UG[name][2]-1, router.UG[name][2]+2):
            q = router.add(t, d, off)
            if q in b.occ and b.ents[b.occ[q]]["name"] == router.UG[name][0]:
                return
        for off in (-2, 2):
            q = router.add(t, d, off)
            if q not in b.occ or (b.ents[b.occ[q]]["name"], b.ents[b.occ[q]]["d"]) != (name, d):
                return
        return prev, end, router.UG[name][0]

    choices = {}
    for (x, y), i in b.occ.items():
        if i not in missing:
            continue
        for dx, dy in ADJACENT:
            t = x+dx, y+dy
            if t in choices:
                continue
            path = possible(t)
            if path:
                choices[t] = path
    edits = {}
    for t in sorted(choices):
        prev, end, ug = choices[t]
        if not locked.isdisjoint((prev, t, end)):
            continue
        group = next(((cells, wanted) for cells, wanted in groups
                      if any(adj in cells for adj in _neighbors(t))), None)
        if not group:
            continue
        hits = {b.occ.get((t[0]+dx, t[1]+dy)) for dx, dy in ADJACENT} & missing
        if not hits:
            continue
        cells, wanted = group
        cells.add(t)
        wanted.update(hits)
        covered[t] = hits
        edits[t] = (prev, end, ug)
        locked.update((prev, t, end))
        missing -= hits
    return edits


def add(b, p):
    """Return exterior connections. Never install a partial or disconnected network."""
    if not KW or not tech.Tech(p.get("researched")).entity("heat-pipe"):
        return dict(heat_status="technology" if KW else "missing_data")
    if len(b.occ) > 12000:
        return dict(heat_status="size")
    x0, x1 = min(x for x,y in b.occ)-1, max(x for x,y in b.occ)+1
    y0, y1 = min(y for x,y in b.occ)-1, max(y for x,y in b.occ)+1
    if (x1-x0+1)*(y1-y0+1) > 60000:
        return dict(heat_status="size")
    reserved = set(_reserve(b.ports, b.occ))
    free = {(x,y) for x in range(x0, x1+1) for y in range(y0, y1+1)
            if (x,y) not in b.occ and (x,y) not in reserved and (x,y) not in getattr(b,"heat_forbid",())}
    demand = {i for i,e in enumerate(b.ents) if e["name"] in KW}
    covered = defaultdict(set)
    for (x,y), i in b.occ.items():
        if i in demand:
            for dx, dy in ADJACENT:
                t = x+dx, y+dy
                if t in free:
                    covered[t].add(i)
    # Group free squares by cardinal connectivity. An enclosed pocket of air
    # cannot be fed from outside, even if it touches many machines.
    edge = sorted(t for t in free if t[0] in (x0, x1) or t[1] in (y0, y1))
    def components(available):
        rest=set(available)
        groups=[]
        for root in edge:
            if root not in rest:continue
            cells, needed = {root}, set()
            rest.remove(root)
            todo = [root]
            for t in todo:
                needed.update(covered.get(t, ()))
                for q in _neighbors(t):
                    if q in rest:
                        rest.remove(q)
                        cells.add(q)
                        todo.append(q)
            if needed:groups.append((cells, needed))
        return groups
    groups=components(free)
    missing = demand.difference(*(g[1] for g in groups))
    blocked = missing.copy()
    edits = _crossings(b, p, missing, groups, covered) if missing else {}
    if missing and p.get("heat_crossings") and len(b.occ)<=2600 and len(missing)<=350:
        import heat_bridges
        edits=heat_bridges.solve(b,p,free,edge,covered,demand,ADJACENT)
        if edits:
            groups=components(free)
            missing=demand.difference(*(g[1] for g in groups))
    if missing:
        return dict(heat_status="blocked", heat_blocked=[
            [b.ents[i]["tx"], b.ents[i]["ty"]] for i in sorted(blocked)])
    pipes, inlets = set(), []
    while demand:
        cells, needed = max(groups, key=lambda g: len(g[1] & demand))
        wanted = needed & demand
        choices = [t for t in edge if t in cells]
        # A central source shortens the longest branch. Try each side and
        # prefer fewer pipes among equally useful routes.
        cx, cy = (x0+x1)/2, (y0+y1)/2
        roots = []
        for axis, at in [(0, x0), (0, x1), (1, y0), (1, y1)]:
            side = [t for t in choices if t[axis] == at]
            if side:
                roots.append(min(side, key=lambda t: abs(t[0]-cx)+abs(t[1]-cy)))
        best = min(((_paths(t, cells, covered, wanted), t) for t in roots),
                   key=lambda pair: (len(pair[0]), pair[1]))
        branch, start = best
        pipes.update(branch)
        inlets.append(list(start))
        demand -= wanted
    for x, y in sorted(pipes):
        if (x,y) in edits and len(edits[x,y])==4:
            heat_bridges.apply(b,(x,y),edits[x,y])
        elif (x,y) in edits:
            prev, end, ug = edits[x,y]
            b.ents[b.occ[prev]].update(name=ug, type="input")
            b.ents[b.occ[end]].update(name=ug, type="output")
            b.ents[b.occ[x,y]].update(name="heat-pipe", d=0)
        else:
            b.add("heat-pipe", x, y)
    if edits:
        actual=[edit for pt,edit in edits.items()if pt in pipes]
        pipes_below=sum(e[2]=="pipe-to-ground"for e in actual)
        b.notes.append(f"布置 {len(actual)-pipes_below} 对地下传送带和 {pipes_below} 对地下管道供热管穿越，保留原有取放料位置。")
    return dict(heat_inlets=inlets, heat_status="routed")


def assess(ents, footprints, occ, design):
    """Inspect the actual placed objects, not the nominal stages in the plan."""
    inlets = design.get("heat_inlets", [])
    reason = design.get("heat_status", "fixed")
    counts = Counter(e["n"] for e in ents if e["n"] in KW)
    load = sum(KW[key]*n for key, n in counts.items())
    pipe = {t for t,i in occ.items() if ents[i]["n"] == "heat-pipe"}
    reached = {tuple(v) for v in inlets} & pipe
    queue = deque(reached)
    while queue:
        for t in _neighbors(queue.popleft()):
            if t in pipe and t not in reached:
                reached.add(t)
                queue.append(t)
    cold = []
    for i, e in enumerate(ents):
        if e["n"] in KW and not any((x+dx, y+dy) in reached
                                    for x,y in footprints[i] for dx,dy in ADJACENT):
            cold.append(list(footprints[i][0]))
    available = ref.fact("heating-tower", "heat_output_kw", 0)
    return dict(status=reason if reason != "routed" or not cold else "disconnected",
                demand_kw=load, entities=sum(counts.values()), uncovered=len(cold),
                blocked=design.get("heat_blocked", []), first_uncovered=cold[0] if cold else None,
                tower_min=math.ceil(load / available) if available else None,
                by_item={k: v*KW[k] for k,v in sorted(counts.items())}, pipes=len(pipe),
                inlets=inlets, source=FACTS.get("source"), threshold_c=FACTS.get("threshold_c"))


def taps(design, area=None, *, limit=90):
    """Map the existing pipe tree to serviceable entry points.

    The hop budget guides site layout only. It is not a prediction of pipe
    temperature. A tap is usable when a straight approach is clear and
    connected to the exterior without crossing a declared material port.
    """
    import yard
    import ingress
    pipes={(math.floor(e["x"]),math.floor(e["y"]))for e in design["place"]if e["item"]=="heat-pipe"}
    if not pipes:return {}
    roots={tuple(t)for t in design.get("heat_inlets",[]) if tuple(t) in pipes}
    if not roots:return {}
    occ={t for e in design["place"]for t in yard.tiles(e)}
    x0,y0,x1,y1=yard.bounds(occ)
    reserve=set()
    for p in design.get("ports",[]):
        port=p.get("pipe")or p.get("belt")
        if not port:continue
        x,y=map(math.floor,port)
        if p.get("feed_from"):
            a,b=map(math.floor,p["feed_from"])
            u,v=a-x,b-y
        elif p.get("flow")in ingress.DIRECTIONS:
            u,v=geo.VEC[ingress.DIRECTIONS[p["flow"]]]
        else:continue
        for i in range(1,5):reserve.add((x+i*u,y+i*v))
    mask=None
    if area is not None:
        import terrain
        mask=terrain.parse(area)
    def approach(t):
        x,y=t
        for u,v in STEPS:
            end=x+u,y+v
            a,b=end
            while (a,b)not in occ and (a,b)not in reserve:
                if mask is not None and (a,b)not in mask:break
                if a<x0 or b<y0 or a>=x1 or b>=y1:
                    return end
                a,b=a+u,b+v
    def distances(starts):
        d={t:0 for t in starts}
        todo=list(d)
        for t in todo:
            for n in _neighbors(t):
                if n not in d and n in pipes:
                    d[n]=d[t]+1
                    todo.append(n)
        return d
    d=distances(roots)
    base=max(d.values())
    options={a:b for a in sorted(pipes)if (b:=approach(a))}
    selected={root:options[root]for root in sorted(roots) if root in options}
    blocked=sorted(roots-selected.keys())
    boosted=[]
    for _ in range(6):
        current=max(d.values())
        if current<=limit:break
        # Pick an accessible branch end far from all current sources.
        # Long tips behind solid walls remain flagged for temperature checks.
        choices=[a for a,v in options.items() if a in d and d[a]>limit//2 and v not in selected.values()]
        if not choices:break
        at=max(choices,key=d.get)
        boosted.append(dict(pipe=list(at),connect_from=list(options[at]),prior_hops=d[at]))
        selected[at]=options[at]
        d=distances(roots|selected.keys())
    return dict(required=[dict(pipe=list(k),connect_from=list(v))for k,v in selected.items()if k in roots],
                blocked=[list(t)for t in blocked],optional=boosted,max_hops=base,with_optional_hops=max(d.values()),
                guidance="从 connect_from 向 pipe 接入外部热源。额外接点用于缩短热传递距离，实际解冻时间仍需测量。")


def message(report):
    """A full route still requires an external heat source."""
    if not KW:
        return "缺少玄冥星耗热数据，请重新生成 Wiki 参考数据后检查供热。"
    required = f"玄冥星防冻需 {report['demand_kw']/1000:.3f} MW。"
    if report["uncovered"]:
        why = {"technology": "热管科技未解锁", "blocked": f"有 {len(report['blocked'])} 处无法从外围接入热管，本图未铺管",
               "disconnected": "热管断开", "size": "布局过大"}.get(report["status"], "保留原有占地")
        return required + f"{why}，{report['uncovered']} 处需另接供热，未供热时会冻结。"
    return (required + f"已铺 {report['pipes']} 根热管，请在 {len(report['inlets'])} 处接外部热源，"
            f"保持末端高于 {report['threshold_c']}°C。")
