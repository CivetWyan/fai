"""Space platform layout: a belt loop round the hub, not a main bus (learned from the 30 platform blueprints in the
corpus: 27 use loops, none has a chest, collectors sit on the edge, crushers / machines take from the loop and put
back onto it, products go into the hub).

    y=yT-1-h ..  [m][m][m]...            top machines (the second half of the line)
    y=yT-1       i + o i + o ...          arm from the loop into the machine | pole | arm back onto the loop
    y=yT  (-6)   >>>>>>>>>>>>>>>>>v       top belt, flows east
    y=-5         i   i                    filter arms: the final product from the loop into the hub
                 ^ [  hub 8x8  ]  v  V C  right side: overflow voids (V, an arm throwing the item off the edge,
                 ^ [ -4 .. 3   ]  v  i C  only while that item backs up the loop: circuit condition on the belt
    y=yB  (5)    ^<<<<<<<<<<<<<<<<<       under it), then collectors (C, sticking out over the edge) and their arms
    y=yB+1       i + o i + o ...          bottom row: the first stages (crushers first: chunks enter on the right)
    y=yB+2 ..    [m][m][m]...
                 solar panels below (space: no night, no accumulators)

Everything travels on the INNER lane (every arm drops onto the far lane; clockwise loop, machines outside), so the
outer lane stays empty. Nothing may stay on the loop for good: every item except the product has a void, the product
has the hub. Build it with the blueprint (the hub builds the ghosts itself, foundation tiles included); the place
list carries the same filters / circuit settings."""
import math
from collections import Counter
import geo, plan as P, layout as L

N, E_, S_, W_ = 0, 4, 8, 12
BELT_SPEED = {name: rate / 8 for name, rate in P.BELTS.items()}
CHUNKS = ("metallic-asteroid-chunk", "carbonic-asteroid-chunk", "oxide-asteroid-chunk")
POWER_KW = {"assembling-machine-1": 77, "assembling-machine-2": 150, "assembling-machine-3": 375, "electric-furnace": 180,
            "crusher": 520, "chemical-plant": 210, "electromagnetic-plant": 2000, "foundry": 2500, "cryogenic-plant": 1500,
            "recycler": 180, "inserter": 13, "fast-inserter": 46, "long-handed-inserter": 20, "bulk-inserter": 81,
            "asteroid-collector": 300}
SOLAR_KW = 60


def _chemistry(b, cells, yT, x, poles, arm, target):
    """Ice melts into a water header. Fuel leaves through a separate header
    across the top of the water pipe. A corner of the tank taps the product.
    """
    ym = yT - 4
    water, product = [], []
    for cell in cells:
        stage = cell["st"]
        melt = stage["recipe"] == "ice-melting"
        x0 = x + 1
        direction = S_ if melt else N
        b.add("chemical-plant", x0, ym, direction, recipe=stage["recipe"])
        pickup = x0 if L.MIRROR and not melt else x0 + 2
        b.add(arm, pickup, yT - 1, S_, filters=stage["inputs"])
        poles.append(b.add("small-electric-pole", x0 + 1, yT - 1))
        # Standard chemical plant, first input/output boxes. A reflected
        # machine uses the other column when transformed back to the world.
        col = 2 if melt else 0
        col = 2 - col if L.MIRROR else col
        b.add("pipe", x0 + col, ym - 1)
        water.append(x0 + col)
        if not melt:
            # The output faces the loop. Run it back along the free side,
            # going under the water header to avoid any common pipe tiles.
            side = x0 + 3 if L.MIRROR else x0 - 1
            b.add("pipe", x0 + col, yT - 1)
            b.add("pipe", side, yT - 1)
            b.add("pipe-to-ground", side, ym + 2, S_)
            b.add("pipe-to-ground", side, ym - 3, N)
            product.append(side)
        x += 5
    def header(taps, y):
        for col in range(min(taps), max(taps) + 1):
            b.add("pipe", col, y)
    header(water, ym - 2)
    if product:
        header(product, ym - 4)
    end, y = (max(product), ym - 4) if product else (max(water), ym - 2)
    b.add("storage-tank", end - 2, y - 3, E_ if L.MIRROR else N)
    b.ports.append({"kind": "output", "item": target, "fluid": True, "belt_tile": [end, y],
                    "feed_from": [end + 1, y], "note": "从储罐的输出总管接出，水管和成品管分开。"})


def _smelt_links(p):
    """Group furnaces with the sole consumer of their plates where a direct arm fits."""
    stages = {s["recipe"]: s for s in p["stages"]}
    links = {}
    for product, downstream in (("iron-plate", "steel-plate"), ("copper-plate", "copper-cable")):
        smelter, user = stages.get(product), stages.get(downstream)
        if not smelter or not user or p["target"] == product:
            continue
        if any(product in s["inputs"] and s is not user for s in p["stages"]):
            continue
        per_cell, extra = divmod(smelter["machines"], user["machines"])
        if extra or per_cell not in (1, 2) or smelter["machine"] != "electric-furnace":
            continue
        if user["inputs"] == [product] and geo.size(user["machine"]) == (3, 3):
            links[downstream] = (product, per_cell, smelter["inputs"][0])
    return links


def _direct_cell(b, cell, x, y, top, poles, arm, target, thr, producers):
    # The 1:1 pair mirrors below the hub. For a 2:1 cell, both outer
    # smelters insert into the middle cable assembler from opposite sides.
    material, count, ore = cell["direct"]
    dy = -1 if top else 1
    ym = y - 4 if top else y + 2
    inputs = [(x, x, x+3, W_)] if top or count == 2 else [(x+4, x+6, x+3, E_)]
    dst, drop = (x+4, x+6) if top else (x, x)
    if count == 2:
        inputs.append((x+8, x+10, x+7, E_))
        dst, drop = x+4, x+5
    for furnace, take, gap, direction in inputs:
        b.add("electric-furnace", furnace, ym, N, recipe=material)
        b.add(arm, take, y+dy, S_ if top else N, filters=[ore])
        b.add(arm, gap, y+2*dy, direction, filters=[material])
        poles.append(b.add("small-electric-pole", furnace+1, y+dy))
    b.add(cell["m"], dst, ym, N, recipe=cell["st"]["recipe"])
    b.add(arm, drop, y+dy, N if top else S_, **_gate(cell, target, drop, y, thr, producers))
    poles.append(b.add("small-electric-pole", dst + (2 if count == 2 else 1), y+dy))


def _station_power(b, orbit, demand, left, right, top):
    """A stationary platform distributes power through its foundation."""
    import industry as I
    location=I.world(orbit,orbit=True)
    pct=I.LOCATIONS[location]["space_solar_pct"]
    if not pct or pct<=0:
        raise ValueError("目标轨道没有足够的太阳能，需另配电源。")
    # Poles used by the general-purpose layout can be removed before
    # numbering circuit wires. Circuit readers still target world tiles.
    grid=L.Build()
    grid.notes=list(b.notes)
    grid.ports=list(b.ports)
    for e in b.ents:
        if not e["name"].endswith("electric-pole"):
            grid.add(**e)
    peak=I.power_draw([dict(item=e["name"]) for e in grid.ents])["peak_mw"]*1000
    kw=max(peak,demand)
    output=SOLAR_KW*pct/100
    panels=math.ceil(kw/output)
    if panels>1000:
        raise ValueError("所需太阳能板超过单个平台规模，请降低产量或改用其他电源。")
    width=max(1,(right-left+1)//3)
    for k in range(panels):
        grid.add("solar-panel",left+3*(k%width),top+3*(k//width))
    return grid,dict(orbit=location,solar_pct=pct,panel_kw=output,estimated_kw=kw,
                     solar_panels=panels,capacity_kw=panels*output)


def design(p, belt=None, tech=None, *, orbit=None):
    import tech as TE
    tech = tech or TE.Tech(p.get("researched"))
    belt = belt or p.get("belt", "transport-belt")
    why = list(p.get("why", []))
    b = L.Build()
    chemistry = [st for st in p["stages"] if st["fluids_in"] or st["fluids_out"]]
    if not P.platform_chemistry_supported(p):
        return dict(_empty(), notes=["平台流体模块暂时只支持融冰、普通推进剂与氧化剂。"], why=why)
    if set(p["base_inputs"]) - set(CHUNKS):
        return dict(_empty(), notes=["该平台还需要外部原料，请选择可由星岩块独立供料的目标。"], why=why)
    arm = "fast-inserter" if tech.entity("fast-inserter") else "inserter"
    target = p["target"]
    # A 30 SPM starter consumes less than one chunk of each sort per
    # minute. Keep a dedicated filter per sort and the pilot's coordinates.
    # Its busiest output moves 30 items/min even with a single assembler.
    starter = (orbit == "nauvis" and target == "space-science-pack"
               and 0 < p["per_min"] <= 30 and len(p["base_inputs"]) == 3
               and max(p["base_inputs"].values()) <= 1 and tech.entity("inserter"))
    if starter:
        arm = "inserter"
        why.append("新地星首座科研平台每种星岩块每分钟需求不足一块，各用一台专用采集器。"
                   "普通机械臂分拣，成品用双臂送入枢纽。采集速度随实际星岩分布变化。")
    # the machines in flow order: producers first (chunks enter on the right side, so the bottom row - flowing west -
    # gets the first stages, then the top row flowing east)
    cells = []
    direct = _smelt_links(p)
    bypass = {entry[0] for entry in direct.values()}
    if "steel-plate" in direct:
        votes = P.ref.DATA["counts"].get("ground_furnace_direct", 0)
        why.append(f"本地有 {votes} 份地面玩家蓝图采用电炉直插。此平台铁板只用于炼钢，"
                   "按配方速度将铁炉与钢炉一对一连接，铁板无需占用环带。")
    if "copper-cable" in direct:
        why.append(f"每台铜线机由 {direct['copper-cable'][1]} 台电炉直接供料，环带不再运铜板。")
    for st in p["stages"]:
        if st["recipe"] in bypass:
            continue
        m = st["machine"]
        d = E_ if geo.size(m)[0] < 3 else N           # crushers are 2x3: turned they are 3 wide, 2 high
        w, h = geo.size(m, d)
        link = direct.get(st["recipe"])
        if link:
            w += 4 * link[1]
        for _ in range(st["machines"]):
            cells.append({"st": st, "m": m, "d": d, "w": w, "h": h, "direct": link})
    wet = [c for c in cells if c["st"] in chemistry]
    cells = [c for c in cells if c["st"] not in chemistry]
    total = sum(c["w"] for c in cells)
    bottom, top, acc = [], [], 0
    for c in cells:
        (bottom if wet or acc < total / 2 else top).append(c); acc += c["w"]
    xL = -6
    span = max(sum(c["w"] for c in bottom), sum(c["w"] for c in top) + len(wet) * 5, 10)
    loop_items = _loop_items(p)
    loop_items = [item for item in loop_items if item not in bypass]
    voids = [i for i in loop_items if i != target and not i.endswith("asteroid-chunk")]
    need_chunks = [c for c in CHUNKS if c in p["base_inputs"]]
    n_coll = {c: max(1 if starter else 2, math.ceil(p["base_inputs"][c] / 60 / 1.0)) for c in need_chunks}    # ~1 chunk/s per collector (rough)
    side_rows = len(voids) + 3 * sum(n_coll.values())
    yT = -6
    yB = max(5, yT + 1 + side_rows + 1)                 # the right side must hold the voids and the collectors
    X = xL + 1 + span
    why.append(f"space: loop belt round the hub ({X - xL + 1}x{yB - yT + 1}); {len(bottom)} machines below it (first stages), "
               f"{len(top) + len(wet)} above it. " +
               ("成品进入独立储罐，出口可直接接管。" if wet else "成品经筛选臂送入枢纽。"))
    loop_tiles = 2 * (X - xL + 1) + 2 * (yB - yT - 1)
    cap = loop_tiles * 4                                   # items the inner lane holds
    n_kinds = len(voids) + len(n_coll) + 1                  # every capped item + the product, which needs free places
    base_thr = max(6, int(0.4 * cap / n_kinds))              # per item: together they fill < half of the inner lane (arms overshoot)
    # a busy item needs more of it on the loop: an arm only sees what passes by, and one lap takes loop_tiles / speed
    # seconds - keep ~2 laps' worth of its use on the belt (cable for circuits: ~1/s on a 30 s lap -> 60)
    lap_s = loop_tiles / BELT_SPEED.get(belt, 1.875)
    use = Counter()
    for st in p["stages"]:
        for it, r in st.get("belt_load", {}).items(): use[it] += r
    thr_of = {it: max(base_thr, math.ceil(2 * use[it] * lap_s)) for it in loop_items}
    over = sum(thr_of.values()) / (0.7 * cap)
    if over > 1:                                             # the caps must leave room for the product
        thr_of = {it: max(4, int(v / over)) for it, v in thr_of.items()}
        b.notes.append(f"space: the loop ({loop_tiles} tiles of {belt}) is short for this rate - a faster belt or a bigger "
                       f"loop lets more of each item ride along")
    thr = lambda it: thr_of.get(it, base_thr)
    producers = Counter(x for st in p["stages"] for x in st["products"])
    # ---- the loop (clockwise)
    for x in range(xL, X + 1):
        b.add(belt, x, yT, S_ if x == X else E_)
        b.add(belt, x, yB, N if x == xL else W_)
    for y in range(yT + 1, yB):
        b.add(belt, X, y, S_)
        b.add(belt, xL, y, N)
    # ---- machine rows
    poles_top, poles_bot = [], []
    x = xL
    for c in top:
        x0, ym = x, yT - 1 - c["h"]
        if c["direct"]:
            _direct_cell(b, c, x0, yT, True, poles_top, arm, target, thr, producers)
            x += c["w"]
            continue
        b.add(c["m"], x0, ym, c["d"], recipe=c["st"]["recipe"])
        b.add(arm, x0, yT - 1, S_, filters=c["st"]["inputs"][:5])   # picks its inputs from the loop (south), into the machine
        b.add(arm, x0 + c["w"] - 1, yT - 1, N, **_gate(c, target, x0 + c["w"] - 1, yT, thr, producers))  # from the machine onto the inner lane
        if c["w"] >= 3: poles_top.append(b.add("small-electric-pole", x0 + 1, yT - 1))
        x += c["w"]
    if wet:
        _chemistry(b, wet, yT, x, poles_top, arm, target)
    x = X - 1
    for c in bottom:
        x0, ym = x - c["w"] + 1, yB + 2
        if c["direct"]:
            _direct_cell(b, c, x0, yB, False, poles_bot, arm, target, thr, producers)
            x = x0 - 1
            continue
        b.add(c["m"], x0, ym, c["d"], recipe=c["st"]["recipe"])
        b.add(arm, x0 + c["w"] - 1, yB + 1, N, filters=c["st"]["inputs"][:5])   # picks its inputs from the loop (north)
        b.add(arm, x0, yB + 1, S_, **_gate(c, target, x0, yB, thr, producers))   # picks from the machine (south), onto the inner lane
        if c["w"] >= 3: poles_bot.append(b.add("small-electric-pole", x0 + 1, yB + 1))
        x = x0 - 1
    # ---- the hub: filter arms put the product in (the hub takes anything, so the filter matters)
    hub_arms = []
    for hx in (() if wet else (-3, 2)):
        hub_arms.append(b.add(arm if starter else "fast-inserter", hx, yT + 1, N, filters=[target]))
    poles_hub = [b.add("small-electric-pole", -1, yT + 1)]
    # ---- right side: voids first (flow south), then the collectors
    y = yT + 1
    void_rows = []
    for it in voids:
        i = b.add(arm if starter else "fast-inserter", X + 1, y, W_, filters=[it],
                  circuit={"read_belt": [X, y], "mode": "entire_belt_hold", "enable_if": [it, ">=", 2 * thr(it)]})
        void_rows.append((i, y)); y += 1
    coll = []
    for ch, n in n_coll.items():
        for _ in range(n):
            ci = b.add("asteroid-collector", X + 2, y, E_, chunk_filter=[ch])
            b.add(arm, X + 1, y + 1, E_,                 # picks from the collector (east), onto the loop's inner lane,
                  circuit={"read_belt": [X, y + 1], "mode": "entire_belt_hold", "enable_if": [ch, "<", thr(ch)]})  # only while the loop is short of it
            coll.append((ci, y)); y += 3
    side_poles = []
    yy = yT + 1
    while yy < yB:
        t = (X - 1, yy)
        if t not in b.occ: side_poles.append(b.add("small-electric-pole", X - 1, yy))
        yy += 5
    # ---- power: solar panels under the bottom row (space has no night)
    machines_kw = sum(P.ref.fact(e["name"], "power_kw", POWER_KW.get(e["name"], 0)) for e in b.ents)
    station=None
    if orbit is not None:
        bottom_edge=max(y for x,y in b.occ)+1
        # The general corpus uses 300 kW per collector. For this normal
        # quality station use the prototype's passive plus one active arm,
        # including all simultaneous machine and inserter loads and drains.
        if starter:
            import industry as I
            if all(e["name"] in I.ENERGY for e in b.ents if geo.etype(e["name"]) in
                   ("furnace","assembling-machine","asteroid-collector","inserter")):
                machines_kw=I.power_draw([dict(item=e["name"]) for e in b.ents])["peak_mw"]*1000
        b,station=_station_power(b,orbit,machines_kw,xL,X,bottom_edge)
        n_solar=station["solar_panels"]
        why.append(f"驻留 {station['orbit']} 轨道，日照 {station['solar_pct']}%，"
                   f"按每块 {station['panel_kw']:g} kW 安装 {n_solar} 块太阳能板，平台基座直接供电。")
    else:
        n_solar = math.ceil(machines_kw / SOLAR_KW)
        ys = yB + 2 + max([c["h"] for c in bottom] + [3]) + 1
        sol_poles = []
        cols = max(1, (X - xL + 1) // 3)
        for k in range(n_solar):                              # panel rows 3 high, a pole row under each
            b.add("solar-panel", xL + 3 * (k % cols), ys + 4 * (k // cols))
        for r in range(math.ceil(n_solar / cols)):
            for px in range(xL + 1, X + 1, 6):
                if (px, ys + 4 * r + 3) not in b.occ: sol_poles.append(b.add("medium-electric-pole", px, ys + 4 * r + 3))
        why.append(f"space: power {machines_kw / 1000:.1f} MW -> {n_solar} solar panels (60 kW each in orbit, no night)")
        # ---- wires: every pole row chained, rows joined by relays
        groups = [g for g in (poles_top, poles_hub, side_poles, poles_bot, sol_poles) if g]
        for g in groups:
            g.sort(key=lambda i: (b.ents[i]["ty"], b.ents[i]["tx"]))
            for a, c in zip(g, g[1:]):
                if math.dist((b.ents[a]["x"], b.ents[a]["y"]), (b.ents[c]["x"], b.ents[c]["y"])) <= 7.5: b.wires.append((a, c))
                else: L.link(b, [a], [c])
        for g1, g2 in zip(groups, groups[1:]): L.link(b, g1, g2)
        _cover(b, arm)
    # ---- foundation: everything but the void drop tiles and the collectors' outer column
    tiles = set()
    for e in b.ents:
        w, h = geo.size(e["name"], e["d"])
        for i in range(w):
            for j in range(h): tiles.add((e["tx"] + i, e["ty"] + j))
    xs = [t[0] for t in tiles]; ys_ = [t[1] for t in tiles]
    if station:
        # A contiguous hull with no enclosed voids. Trim the corners
        # above the machine rows and beside the last row of panels.
        from collections import defaultdict
        rows=defaultdict(list)
        for tx,ty in tiles:
            rows[ty].append(tx)
        for ty in range(min(ys_),max(ys_)+1):
            line=rows[ty] or [xL,X]
            tiles.update((tx,ty) for tx in range(min(line),max(line)+1))
    else:
        for tx in range(min(xs), X + 2):
            for ty in range(min(ys_), max(ys_) + 1): tiles.add((tx, ty))
    for ci, cy in coll:
        for j in range(3): tiles.discard((X + 4, cy + j))       # the collector hangs one tile over the edge
    for i, vy in void_rows: tiles.discard((X + 2, vy))           # the void arm drops into empty space
    for hx in range(-4, 4):
        for hy in range(-4, 4): tiles.add((hx, hy))
    why.append(f"space: overflow voids for {voids}: an arm throws the item off the edge only while the loop holds 2x its cap (a safety only) "
               f"(belt read as 'entire belt hold'; caps {thr_of}, ~2 laps ({lap_s:.0f} s each) of each item's use, together < 70% of the {cap} places) - "
               f"no item can fill the loop and block it")
    why.append(f"space: machine output arms (all but the product's) put only while the loop holds less than their item's cap - "
               f"an over-built step (a crusher makes ~10 ore a craft) fills up and stops instead of flooding the loop")
    why.append(f"space: collector arms read the loop and put a chunk only while it holds less than the chunk's cap - chunks wait in the "
               f"collector instead of flooding the loop (no chunk voids needed)")
    why.append(f"space: collectors {dict(n_coll)} (filtered to their chunk, ~1 chunk/s each - real rate depends on the orbit)")
    if station:
        b.notes.append(f"仅按 {station['orbit']} 轨道日照配置电源。离轨前请重新核算，星岩产量以实测为准。")
    else:
        b.notes.append("平台按新地星轨道的定点生产设计，实际采集量会随轨道变化。")
    d = L.finish(b, p, [{"stages": [st["recipe"] for st in p["stages"]]}])
    d["tiles"] = [{"name": "space-platform-foundation", "position": {"x": t[0], "y": t[1]}} for t in sorted(tiles)]
    d["hub"] = {"x": 0, "y": 0, "note": "the platform hub is already there (centre 0,0, 8x8); the design is placed relative to it"}
    _blueprint_extras(d, b, p)
    d["why"] = why
    d["platform"] = {"furnace_pairs": sum(1 for c in cells if c["direct"] and c["st"]["recipe"] == "steel-plate"), "loop_tiles": loop_tiles, "belt": belt, "limits": thr_of, "collectors": dict(n_coll),
                     "solar_panels": n_solar, "estimated_kw": machines_kw, "output": "tank" if wet else "hub"}
    if station:
        d["platform"].update(station)
    return d


def _gate(c, target, bx, by, thr, producers):
    """an output arm puts its product on the loop only while the loop holds < thr of it: a machine that makes more than
    needed fills up and stops (and stops eating its inputs) instead of flooding the loop"""
    prods = [x for x in c["st"]["products"] if x != target and not x.endswith("asteroid-chunk")]
    if not prods or target in c["st"]["products"]: return {}
    # several products (advanced crushing: iron + copper ore): gate on the one no other step makes - that is what the step
    # is there for; the others ride along and their overflow void keeps them in check
    prods.sort(key=lambda x: producers.get(x, 0))
    return {"circuit": {"read_belt": [bx, by], "mode": "entire_belt_hold", "enable_if": [prods[0], "<", thr(prods[0])]}}


def _loop_items(p):
    out = []
    for st in p["stages"]:
        for x in st["inputs"] + st["products"]:
            if x not in out: out.append(x)
    return out


def _cover(b, arm):
    """a small pole within 2 tiles of every arm on its row (machines stand next to their arms)"""
    poles = [e for e in b.ents if e["name"] in ("small-electric-pole", "medium-electric-pole")]
    for i, e in enumerate(list(b.ents)):
        if geo.etype(e["name"]) != "inserter": continue
        if any(abs(e["tx"] - q["tx"]) <= 2 and abs(e["ty"] - q["ty"]) <= 2 for q in poles): continue
        for dx in (1, -1, 2, -2, 0):
            for dy in (0, 1, -1):
                t = (e["tx"] + dx, e["ty"] + dy)
                if t not in b.occ:
                    j = b.add("small-electric-pole", *t)
                    near = min((k for k, q in enumerate(b.ents) if q["name"].endswith("electric-pole") and k != j),
                               key=lambda k: math.dist((b.ents[k]["x"], b.ents[k]["y"]), (b.ents[j]["x"], b.ents[j]["y"])))
                    b.wires.append((j, near)); poles.append(b.ents[j]); break
            else: continue
            break


def _blueprint_extras(d, b, p):
    """filters, circuit settings and foundation tiles into the blueprint string and the place list"""
    import json, zlib, base64
    raw = json.loads(zlib.decompress(base64.b64decode(d["blueprint"][1:])))
    ents = raw["blueprint"]["entities"]
    for i, e in enumerate(b.ents):              # filters and circuits come from layout.to_blueprint already
        if e.get("chunk_filter"):
            ents[i]["chunk-filter"] = [{"index": k + 1, "name": n} for k, n in enumerate(e["chunk_filter"])]
    raw["blueprint"]["tiles"] = d["tiles"]
    d["blueprint"] = "0" + base64.b64encode(zlib.compress(json.dumps(raw, separators=(",", ":")).encode(), 9)).decode()
    pos = {(e["x"], e["y"]): e for e in b.ents}
    for q in d["place"]:
        e = pos.get((q["x"], q["y"]))
        if e is None: continue
        # L.finish already translated circuit readers to entity centres for orient.apply.
        if e.get("chunk_filter"):
            q["chunk_filter"] = e["chunk_filter"]


def _empty():
    return {"blueprint": None, "size": [0, 0], "groups": [], "ports": [], "notes": [], "materials": {}, "place": [], "tiles": []}
