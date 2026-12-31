"""Static checks for generated layouts. No access to a running game."""
from collections import Counter, defaultdict
import math
import geo

REACH = {"small-electric-pole": 2, "medium-electric-pole": 3, "substation": 9, "big-electric-pole": 2}
ELECTRIC = {"inserter", "assembling-machine", "furnace", "decider-combinator",
            "arithmetic-combinator", "lightning-attractor", "rocket-silo", "pump"}
BURNERS = {"burner-inserter", "steel-furnace", "stone-furnace", "biochamber"}
DIRECTIONS = dict(north=0, east=4, south=8, west=12)


def powered_tiles(poles):
    tiles = set()
    for x, y, name in poles:
        r = REACH[name]
        tiles.update((i, j) for i in range(x-r, x+r+1) for j in range(y-r, y+r+1))
    return tiles


def needs_power(name):
    return name not in BURNERS and geo.etype(name) in ELECTRIC


def _relay_path(poles, degree, ends, clear):
    """Bridge a distant load with small poles. Commit only a complete route."""
    import heapq
    available = [(idx, x, y) for idx, (x, y, _) in poles.items() if degree[idx] < 5]
    if not available or not ends:
        return None
    # Search backwards from the load. Prefer larger strides when an entire
    # main bus lies between a lightning collector and the machine rows.
    queue, visited = [], set()
    jumps = [(i, j) for i in range(-7, 8) for j in range(-7, 8) if 0 < i*i+j*j <= 7.5**2]

    def push(tile, route):
        if tile in visited:
            return
        visited.add(tile)
        x, y = tile
        d, idx = min(((x-a)**2 + (y-b)**2, idx) for idx, a, b in available)
        heapq.heappush(queue, (len(route) * 7 + math.sqrt(d), d, idx, tile, route))

    for end in ends:
        push(end, ())
    expanded = 0
    while queue and expanded < 512:
        _, d, idx, (x, y), route = heapq.heappop(queue)
        path = ((x, y), *route)
        if d <= 7.5**2:
            return idx, path
        expanded += 1
        for dx, dy in jumps:
            t = (x + dx, y + dy)
            if t not in visited and clear(t):
                push(t, path)
    return None


def repair_power(b):
    """Fill gaps within wire reach without occupying external ports or arm endpoints."""
    poles = {i: (e["tx"], e["ty"], e["name"]) for i, e in enumerate(b.ents) if e["name"] in REACH}
    if not poles:
        return
    degree = defaultdict(int)
    for i, j in b.wires:
        degree[i] += 1
        degree[j] += 1
    covered = powered_tiles(poles.values())
    keep = {tuple(q[k]) for q in b.ports for k in ("feed_from", "belt_tile") if k in q}
    for q in b.ports:
        if q["kind"] == "output" and q.get("flow") in geo.VEC:
            dx, dy = geo.VEC[q["flow"]]
            x, y = q["belt_tile"]
            keep.add((x + dx, y + dy))
    for e in b.ents:
        if geo.etype(e["name"]) == "inserter":
            keep.update(geo.inserter_ends(dict(n=e["name"], x=e["x"], y=e["y"], d=e["d"])))
    box = getattr(b, "box", None)
    region = box or (min(x for x, _ in b.occ)-2, min(y for _, y in b.occ)-2,
                     max(x for x, _ in b.occ)+2, max(y for _, y in b.occ)+2)

    def clear(t):
        return (t not in b.occ and t not in keep and t not in getattr(b, "forbid", ())
                and region[0] <= t[0] <= region[2] and region[1] <= t[1] <= region[3])

    added = 0
    for e in list(b.ents):
        if not needs_power(e["name"]):
            continue
        x, y = e["tx"], e["ty"]
        w, h = geo.size(e["name"], e["d"])
        if any((i, j) in covered for i in range(x, x+w) for j in range(y, y+h)):
            continue
        ends = [(i, j) for i in range(x-2, x+w+2) for j in range(y-2, y+h+2) if clear((i, j))]
        route = _relay_path(poles, degree, ends, clear)
        if not route:
            continue
        source, path = route
        for i, j in path:
            idx = b.add("small-electric-pole", i, j)
            b.wires.append((source, idx))
            degree[source] += 1
            degree[idx] = 1
            source = idx
            poles[idx] = (i, j, "small-electric-pole")
            covered.update(powered_tiles([poles[idx]]))
            added += 1
    if added:
        b.notes.append(f"自动补设 {added} 根小电杆，已避开传送带接口和机械臂取放位置。")


def check_wires(b):
    """Check explicit copper connections before entity numbers are reordered for manual placement."""
    network = {i: set() for i, e in enumerate(b.ents) if e["name"] in REACH}
    if not network:
        return
    for i, j in b.wires:
        a, c = b.ents[i], b.ents[j]
        if math.hypot(a["x"] - c["x"], a["y"] - c["y"]) > 7.5:
            b.notes.append("电网检查失败，存在超出连接距离的电杆。")
        network[i].add(j)
        network[j].add(i)
    if any(len(links) > 5 for links in network.values()):
        b.notes.append("电网检查失败，有电杆需要连接超过五根铜线。")
    # The existing grid is not re-exported by a retrofit blueprint. Check
    # explicit handoffs against their real wire reach before joining them.
    if getattr(b,"external_links",None):
        by_pos={(b.ents[i]["x"],b.ents[i]["y"]):i for i in network}
        roots=set()
        for q in b.external_links:
            i=by_pos.get(tuple(q["new_pole"]))
            if i is None or math.dist(q["new_pole"],q["existing_pole"])>7.5:
                b.notes.append("电网检查失败，新增电杆无法接到原电网。")
                continue
            if len(network[i])>=5:
                b.notes.append("电网检查失败，新增电杆没有可用接线。")
            roots.add(i)
        for i in roots:
            network[i].update(roots-{i})
    if len(_reachable(network, [next(iter(network))])) != len(network):
        b.notes.append("电网检查失败，部分电杆没有接到主电网。")


def _tile(pt):
    return tuple(math.floor(v) for v in pt)


def _reachable(edges, seeds):
    seen = set(seeds)
    todo = list(seen)
    while todo:
        for nb in edges.get(todo.pop(), ()):
            if nb not in seen:
                seen.add(nb)
                todo.append(nb)
    return seen


def _item_paths(d, plan, ents, footprints, occ, edges, issue):
    """Track possible items per belt and per machine, including direct arms.

    A binary reachability check accepts two unrelated rows connected by a
    stray side-loader. Regular rows use at most two materials on a belt.
    Sushi loops, split inventories and an existing external bus need their
    own model and are excluded by the caller.
    """
    by_recipe = {s["recipe"]: s for s in plan["stages"]}
    by_furnace = defaultdict(list)
    for st in by_recipe.values():
        if geo.etype(st["machine"]) == "furnace":
            by_furnace[st["machine"]].append(st)
    machines, available, sources = {}, defaultdict(set), defaultdict(set)
    for i, e in enumerate(d["place"]):
        if e.get("recipe") in by_recipe:
            machines[i] = [by_recipe[e["recipe"]]]
        elif e["item"] in by_furnace:
            machines[i] = by_furnace[e["item"]]
        for st in machines.get(i, ()):
            available[i].update(st["products"])
    for port in d["ports"]:
        if port.get("fluid") or port["kind"] != "input":
            continue
        idx = occ.get(_tile(port.get("belt_tile") or port["belt"]))
        if idx is not None:
            sources[port["item"]].add(idx)
    arms = []
    for i, e in enumerate(ents):
        if geo.etype(e["n"]) != "inserter":
            continue
        a, b = (occ.get(t) for t in geo.inserter_ends(e))
        if a is None or b is None:
            continue
        filters = set(d["place"][i].get("filters") or ())
        if a in machines and geo.etype(ents[b]["n"]) in geo.BELT_TYPES:
            for item in available[a]:
                if not filters or item in filters:
                    sources[item].add(b)
        if b in machines:
            arms.append((a, b, filters))
    for item, starts in sources.items():
        for idx in _reachable(edges, starts):
            available[idx].add(item)
    delivered = defaultdict(set)
    reported = set()
    for a, b, filters in arms:
        items = available[a]
        delivered[b].update(items & filters if filters else items)
        if a in machines or len(items) <= 2 or frozenset(items) in reported:
            continue
        # A furnace with no fixed recipe can stand for more than one stage.
        # Its labels are alternatives, not simultaneous material streams.
        if any(len(rows) > 1 for rows in by_furnace.values()):
            continue
        issue("mixed_lanes", "同一条双侧料带接入超过两种物料 " + "、".join(sorted(items)), footprints[a][0])
        reported.add(frozenset(items))
    for i, choices in machines.items():
        if len(choices) != 1:
            continue
        stage = choices[0]
        missing = set(stage["inputs"]) - delivered[i] - set(stage["products"])
        if missing:
            issue("missing_feed", f"{stage['recipe']} 缺少可达的进料 " + "、".join(sorted(missing)), footprints[i][0])
    for port in d["ports"]:
        if port.get("fluid") or port["kind"] != "output":
            continue
        idx = occ.get(_tile(port.get("belt_tile") or port["belt"]))
        if idx is not None and port["item"] not in available[idx]:
            issue("wrong_output", f"{port['item']} 没有通往指定出口的料带", footprints[idx][0])


def culture_bins(place, ents=None, occ=None):
    """Identify the actual cultivator -> maturation chest -> ore arms, in any frame."""
    sources = {i: e["recipe"].removesuffix("-cultivation") for i, e in enumerate(place)
               if e.get("recipe") in ("iron-bacteria-cultivation", "copper-bacteria-cultivation")}
    if not sources:
        return
    if ents is None:
        ents = [dict(n=e["item"], d=DIRECTIONS.get(e.get("direction"), e.get("direction", 0)),
                     x=e["x"], y=e["y"]) for e in place]
    if occ is None:
        occ = geo.grid(ents)
    incoming, outgoing = [], defaultdict(list)
    for i, arm in enumerate(ents):
        if geo.etype(arm["n"]) != "inserter":
            continue
        pick, drop = map(occ.get, geo.inserter_ends(arm))
        if pick in sources and drop is not None and geo.etype(ents[drop]["n"]) == "container":
            incoming.append((drop, i, sources[pick]))
        if pick is not None and geo.etype(ents[pick]["n"]) == "container":
            outgoing[pick].append(i)
    for chest, arm, culture in incoming:
        yield chest, arm, outgoing[chest], culture, culture.replace("bacteria", "ore")


def check(d, plan):
    """Check real tiles, directed belts and underground pairs, independent of orientation."""
    issues = []
    def issue(code, message, at=None, level="error"):
        q = dict(code=code, message=message, level=level)
        if at is not None:
            q["tile"] = list(at)
        if q not in issues:
            issues.append(q)

    target = plan["target"]
    if "input_sources" in plan:
        import planet_resources
        for item in plan["base_inputs"]:
            if not planet_resources.valid_source(plan, item):
                issue("invalid_source", f"{item} 的来源与当前星球和指定供料不符。")
    if plan.get("source_only"):
        method = plan["input_sources"].get(target, {}).get("label", "外部供料")
        issue("source_only", f"上游通过{method}直接提供该物资，无需建造合成线。", level="info")
        return dict(ok=False, issues=issues)
    if d.get("missing_logistics"):
        issue("missing_logistics", d["notes"][0])
        return dict(ok=False, issues=issues)
    for item in sorted(set(plan.get("extra_inputs", [])) | set(plan.get("upstream_inputs", {}))):
        issue("unknown_source", f"{item} 缺少已落实的物料来源。请检查科技或明确指定外部供料。")
    if not d.get("place") or not d.get("blueprint") or not plan.get("stages"):
        reason = next(iter(d.get("notes") or plan.get("notes") or []), "")
        if plan.get("per_min") == 0:
            message = "供料不足，规划产量为零。"
        elif target not in geo.GD["items"] and target not in geo.GD["recipes"] and not any(
                target == x["name"] for r in geo.GD["recipes"].values() for x in r["results"] + r["ingredients"]):
            message = "无法识别物品，请检查名称。"
        elif "unavailable" in reason:
            message = "当前星球或可用设备无法制造该物品。"
        else:
            message = "未生成可建造的产线，请检查配方、科技和地形。"
        if not issues or message == "无法识别物品，请检查名称。":
            issue("empty", message)
        return dict(ok=False, issues=issues)

    if plan.get("planet")=="fulgora":
        import plan as production
        outlets={p["item"] for p in d.get("ports",[]) if p.get("kind")=="output"}
        for stage in plan["stages"]:
            if stage.get("machine")!="recycler":continue
            for name in stage["products"]:
                if name in outlets:continue
                if production.line_surplus(plan["stages"],name)>0:
                    issue("recycle_dead_end",f"{name} 的拆解产量大于本线消耗，必须保留连续余料出口。")
    platform = plan.get("planet") == "space-platform"
    existing = {l["item"] for l in d.get("bus", {}).get("lanes", []) if l.get("source") == "existing bus"}
    ents = []
    occ, footprints, poles = {}, [], []
    for i, e in enumerate(d["place"]):
        direction = DIRECTIONS.get(e["direction"], e["direction"])
        raw = dict(n=e["item"], d=direction, x=e["x"], y=e["y"], type=e.get("type"))
        ents.append(raw)
        ts = geo.tiles(raw)
        footprints.append(ts)
        for t in ts:
            if t in occ:
                issue("overlap", "建筑占地重叠", t)
            occ[t] = i
        if raw["n"] in REACH:
            poles.append((*ts[0], raw["n"]))
    # Furnaces select a recipe from their inputs, so their place records omit it.
    def stage_key(machine, recipe):
        return machine, None if geo.etype(machine) == "furnace" else recipe
    required = Counter()
    for stage in plan["stages"]:
        required[stage_key(stage["machine"], stage["recipe"])] += stage["machines"]
    placed = Counter(stage_key(e["item"], e.get("recipe")) for e in d["place"])
    for (machine, recipe), count in (required - placed).items():
        issue("stage", f"{recipe or machine} 工序缺少 {count} 台 {machine}")
    covered = powered_tiles(poles)
    starts, ends = set(), set()
    inputs, outputs = set(existing), set()
    for q in d.get("ports", []):
        item = q["item"]
        pt = _tile(q.get("belt_tile") or q.get("pipe") or q["belt"])
        if q["kind"]=="tap" and d.get("extend"):
            inputs.add(item)
            point=_tile(q["feed_from"])
            tap=next((t for t in d["extend"]["taps"] if t["item"]==item and tuple(t["arm"])==point),None)
            stub=tuple(tap["on_existing_belt"]) if tap else None
            if (point not in occ or pt not in occ or stub not in occ or
                    geo.etype(ents[occ[point]]["n"])!="inserter" or
                    not d["place"][occ[stub]].get("replaces") or
                    item not in d["place"][occ[point]].get("filters",[]) or
                    tuple(geo.inserter_ends(ents[occ[point]]))!=(stub,pt)):
                issue("tap",f"{item} 的分流点与取料机械臂不匹配。",point)
            else:
                starts.add(occ[stub])
            continue
        if q["kind"] == "connect":
            issue("open_port", f"{item} 的内部连接未完成", pt)
        if q["kind"] == "input":
            inputs.add(item)
            if item not in plan["base_inputs"]:
                issue("unbudgeted", f"{item} 的入口没有对应的原料预算。", pt)
        if q["kind"] == "output":
            outputs.add(item)
        if pt not in occ:
            issue("port", f"{item} 接口缺少实体", pt)
        elif not q.get("fluid"):
            if geo.etype(ents[occ[pt]]["n"]) not in geo.BELT_TYPES:
                issue("port", f"{item} 接口未接传送带", pt)
            (starts if q["kind"] == "input" else ends).add(occ[pt])
        if q.get("feed_from") and _tile(q["feed_from"]) in occ:
            issue("obstructed", f"{item} 进料位置被占用", _tile(q["feed_from"]))
    connectors=[]
    if not platform:
        import ingress
        connectors,denied=ingress.solve(d.get("ports",[]),occ,ents,plan)
        for name,pt in denied:
            issue("boxed_input",f"{name} 的接口没有可用进料通道，需修改外部接驳或使用总线布局。",pt)
        if target not in outputs:
            issue("output", f"缺少 {target} 的成品出口")
        for name in sorted(set(plan["base_inputs"]) - inputs):
            issue("input", f"缺少 {name} 的原料入口")

    for chest, arm, unload, culture, ore in culture_bins(d["place"], ents, occ):
        def only(i, name):
            e = d["place"][i]
            return (e.get("filters") == [name] and e.get("use_filters", True)
                    and e.get("filter_mode", "whitelist") == "whitelist")

        if not only(arm, culture):
            issue("culture_filter", f"菌种入箱臂只能抓取 {culture}，避免把变质物带入矿箱。", footprints[arm][0])
        if not unload:
            issue("culture_exit", f"矿箱缺少 {ore} 出料臂。", footprints[chest][0])
        for i in unload:
            if not only(i, ore):
                issue("culture_exit", f"矿箱出料臂只能抓取 {ore}，保留尚未转化的菌种。", footprints[i][0])
    edges, reverse = defaultdict(set), defaultdict(set)
    pickups, drops, paired = set(), set(), set()
    for i, e in enumerate(ents):
        name, direction = e["n"], e["d"]
        kind = geo.etype(name)
        tiles = footprints[i]
        if not platform and needs_power(name) and covered.isdisjoint(tiles):
            issue("power", f"{name} 不在电杆覆盖范围内", tiles[0])
        if kind == "inserter":
            pick, drop = geo.inserter_ends(e)
            for t, group in ((pick, pickups), (drop, drops)):
                if t not in occ:
                    if not platform and not existing:
                        issue("hand", "机械臂取放位置为空", t)
                elif geo.etype(ents[occ[t]]["n"]) in geo.BELT_TYPES:
                    group.add(occ[t])
            continue
        if kind not in geo.BELT_TYPES:
            continue
        dx, dy = geo.VEC[direction]
        if kind == "underground-belt" and e["type"] == "input":
            from router import UG
            reach = next((v[2] for v in UG.values() if v[0] == name), 5)
            x, y = tiles[0]
            for step in range(1, reach + 1):
                j = occ.get((x + step*dx, y + step*dy))
                if j is None or ents[j]["n"] != name or ents[j]["d"] != direction:
                    continue
                if ents[j]["type"] == "output" and j not in paired:
                    paired.add(j)
                    edges[i].add(j)
                break
            if not edges[i]:
                issue("underground", "地下传送带入口没有配对的出口", (x, y))
        else:
            for x, y in tiles:
                j = occ.get((x+dx, y+dy))
                if j is None or geo.etype(ents[j]["n"]) not in geo.BELT_TYPES:
                    continue
                dst = ents[j]
                if dst["type"] == "output" or dst["d"] == (direction+8) % 16:
                    continue
                if geo.etype(dst["n"]) == "splitter" and direction != dst["d"]:
                    continue
                edges[i].add(j)
        for j in edges[i]:
            reverse[j].add(i)
    for i, e in enumerate(ents):
        if e["type"] == "output" and geo.etype(e["n"]) == "underground-belt" and i not in paired:
            issue("underground", "地下传送带出口没有配对的入口", footprints[i][0])
    if not existing and not platform:
        supplied = _reachable(edges, starts | drops)
        drained = _reachable(reverse, pickups | ends)
        for i in sorted((pickups | ends) - supplied):
            issue("unfed", "传送带无法从进料口或出料臂获得物品", footprints[i][0])
        for i in sorted((starts | drops) - drained):
            issue("stranded", "传送带无法到达取料臂或出口", footprints[i][0])
        if plan.get("planet") != "gleba" and not d.get("extend"):
            _item_paths(d, plan, ents, footprints, occ, edges, issue)
    if target == "agricultural-science-pack" and plan.get("per_min", 0) < 10:
        issue("light_load", "低于 10 瓶/分时，维持繁殖的额外耗料可能使出口间歇停产，请核对分段实收。", level="warning")
    for note in plan.get("capacity_warnings", []):
        issue("capacity", note, level="warning")
    for note in d.get("notes", []):
        if note.startswith("电网检查失败"):
            issue("network", note)
        if note.startswith("gleba: 缺少算术运算器"):
            issue("meter", note.removeprefix("gleba: "), level="warning")
        if note.startswith("bus:") and " no " in note:
            issue("routing", note, level="warning" if "feed" in note and "connect" not in note else "error")
        if note.startswith("fulgora:") and ("no free powered" in note or "farther than" in note):
            issue("lightning", note, level="warning")
    for name, data in plan.get("input_budget", {}).items():
        if data["net"] == 0 and data["limit"] == 0 and name in inputs:
            issue("starter", f"{name} 的稳态用量为零，但启动时仍需供料")
    result = dict(issues=issues)
    if connectors:result["connectors"]=connectors
    if plan.get("planet") == "aquilo":
        import heating
        heat = heating.assess(ents, footprints, occ, d)
        result["heating"] = heat
        if heat["uncovered"] or not heating.KW:
            tile = heat["blocked"][0] if heat["blocked"] else heat["first_uncovered"]
            issue("heating", heating.message(heat), tile, level="warning")
    return dict(result, ok=not any(q["level"] == "error" for q in issues))
