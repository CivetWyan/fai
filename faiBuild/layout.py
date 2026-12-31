"""Turn a plan (plan.py) into a concrete build: entities, blueprint string, placement order, input/output ports.

The building block is the row module that dominates the corpus (row pitch = machine width, arms on belts):

    y=0      A  ====>  input belt, its two lanes = up to 2 items (merged in from the sides at the belt head)
    y=1      i i P     input arm per machine (+ small pole)
    y=2..    [machine][machine]...
    y=2+s    o L P     output arm, long-handed arm reaching belt B, pole
    y=3+s    O  <====  product belt (product lands on the far lane)
    y=4+s    B  ====>  2nd input belt (items 3-4), only when needed

Chaining (the corpus' "copper-cable+iron-plate" mixed belt): when a product is used by exactly one later stage,
that stage is built right under it and its belt A IS the product belt O; its other item is merged onto the
free lane at the head. Everything else becomes its own module with ports to connect (a decision for the AI)."""
import json, zlib, base64, math
import geo, plan as P

N, E_, S_, W_ = 0, 4, 8, 12
V21 = 562954249306113


class Build:
    def __init__(s):
        s.ents, s.wires, s.ports, s.notes, s.occ = [], [], [], [], {}

    def add(s, name, tx, ty, d=0, **kw):
        w, h = geo.size(name, d)
        for i in range(w):
            for j in range(h):
                if (tx + i, ty + j) in s.occ:
                    raise ValueError(f"overlap: {name} at {(tx, ty)} hits {s.ents[s.occ[(tx + i, ty + j)]]['name']}")
                s.occ[(tx + i, ty + j)] = len(s.ents)
        e = {"name": name, "tx": tx, "ty": ty, "d": d, "x": tx + w / 2, "y": ty + h / 2}
        e.update({k: v for k, v in kw.items() if v is not None})
        s.ents.append(e)
        return len(s.ents) - 1


def belt_row(b, belt, x_from, x_to, y, flow):
    for x in range(x_from, x_to + 1):
        b.add(belt, x, y, E_ if flow > 0 else W_)


def head_x(W, flow):
    """(H, U): the belt head (nothing feeds it) and the tile after it, where side-loading works."""
    return (-2, -1) if flow > 0 else (W + 1, W)


def recycler_logistics(p):
    """Which locked belt parts are required by these recycling rows?"""
    if p.get("researched") is None:
        return []
    from router import UG
    from tech import Tech
    underground, splitter, _ = UG[p["belt"]]
    tech = Tech(p["researched"])
    missing = set()
    for st in p["stages"]:
        if st["machine"] != "recycler":
            continue
        if st["machines"] > 1 and not tech.entity(underground):
            missing.add(underground)
        if not tech.entity(splitter):
            for item in st["products"]:
                if item in p["base_inputs"] or item == p["target"]:
                    continue
                uses = sum(item in s["inputs"] for s in p["stages"])
                if uses > 1 or (uses and P.line_surplus(p["stages"], item) > 0):
                    missing.add(splitter)
    return sorted(missing)


def recycler_module(b, st, y, belt):
    """Feed 2x4 recyclers from the north. Sort the inventory with filter arms.

    The recycler normally ejects through its front edge. Block both possible
    ejection tiles (mirrors included) so each product leaves by its own arm.
    The three belts run west, passing under the next cell in the row.
    """
    from router import UG
    count = st["machines"]
    assert len(st["inputs"]) == 1 and 1 <= len(st["products"]) <= 3
    xs = [1 + 5 * i for i in range(count)]
    top, bot = [], []
    belt_row(b, belt, 1, xs[-1] + 3, y, -1)
    inlet = xs[-1] + 2
    b.add(belt, inlet, y-1, S_)
    b.ports.append(dict(kind="input", item=st["inputs"][0], belt_tile=[inlet,y-1],
                        feed_from=[inlet,y-2], lane="north", note="回收机进料"))
    for i, x in enumerate(xs):
        b.add("recycler", x, y+2, S_)
        b.add(st["arm_in"][st["inputs"][0]], x, y+1, N)
        top.append(b.add("small-electric-pole", x+1, y+1))
        bot.extend(b.add("small-electric-pole", col, y+6) for col in (x, x+1))
        b.wires.append((top[-1], bot[-1]))
        for j, product in enumerate(st["products"]):
            row = y + 2 + j
            b.add(st["arm_out"], x-1, row, E_, filters=[product])
            if i + 1 < count:
                b.add(UG[belt][0], x+2, row, W_, type="input")
                b.add(UG[belt][0], x-2, row, W_, type="output")
            else:
                b.add(belt, x-2, row, W_)
    for row in (top, bot):
        b.wires.extend(zip(row, row[1:]))
    for j, product in enumerate(st["products"]):
        row, end = y+2+j, y+3*j
        if row == end:
            belt_row(b, belt, -6, -2, row, -1)
        else:
            dy = 1 if end > row else -1
            belt_row(b, belt, -3, -2, row, -1)
            for yy in range(row, end, dy):
                b.add(belt, -4, yy, S_ if dy == 1 else N)
            belt_row(b, belt, -6, -4, end, -1)
        b.ports.append(dict(kind="output", item=product, recipe=st["recipe"], belt_tile=[-6,end],
                            flow=W_, note="分拣回收产物，持续移走余料以防堵塞"))
    return dict(poles=dict(top=top, bot=bot), outputs=[], o_row=y+6, last_row=y+6, has_B=False)


def _heat_poles(b, columns, ym):
    """One medium pole beside each 3x3 machine. Its 7x7 service area
    reaches both arms. Keep a second empty column for the heat backbone."""
    row = [b.add("medium-electric-pole", x + 3, ym + 1) for x in columns]
    b.wires.extend(zip(row, row[1:]))
    return {"top": row, "bot": row}


def module(b, st, y0, W, flowA, a_items, b_items, belt, own_A=True, small_pole="small-electric-pole",
           heat_gap=0, direct_in=False, direct_out=False):
    """machines sit at the UPSTREAM end of their product belt O (it flows -flowA), so when the stage below is wider
    every one of its machines sees the product go past (found in-game: a narrow producer at the downstream end
    only fed the first consumer)."""
    """one stage as a row of machines. a_items: belt A lanes [north-lane item, south-lane item] (None = free)."""
    m = st["machine"]; s, _ = geo.size(m)
    furnace = geo.etype(m) == "furnace"
    H, U = head_x(W, flowA)
    extra = st.get("input_lanes", [])[2:]
    if extra:
        # The third belt runs back above A. Stop at the last pickup so it
        # cannot spill onto A's side-loader. Leave the end of A unobstructed.
        assert own_A and flowA == 1 and s >= 3
        y0 += 1
        belt_row(b, belt, 1, W + 2, y0 - 1, -1)
        for j, item in enumerate(extra[0]):
            dy = -1 if j == 0 else 1
            b.add(belt, W + 1, y0 - 1 + dy, S_ if j == 0 else N)
            b.ports.append({"kind": "input", "item": item, "belt_tile": [W + 1, y0 - 1 + dy],
                            "feed_from": [W + 1, y0 - 1 + 2 * dy], "lane": "north" if j == 0 else "south",
                            "note": f"side-loads {item} onto belt C above belt A"})
    if own_A:
        belt_row(b, belt, min(H, 0), max(H, W - 1), y0, flowA)
    for lane, item in zip(("north", "south"), a_items):
        if item is None: continue
        sy, sd = (y0 - 1, S_) if lane == "north" else (y0 + 1, N)
        b.add(belt, U, sy, sd)
        b.ports.append({"kind": "input", "item": item, "belt_tile": [U, sy], "feed_from": [U, sy - 1 if lane == "north" else sy + 1],
                        "lane": lane, "note": f"side-loads {item} onto the {lane} lane of belt A at y={y0}"})
    poles = {"top": [], "bot": []}
    yi, ym, yo = y0 + 1, y0 + 2, y0 + 2 + s
    # arms on belt A: by what one machine really pulls per second (a heavy-armor craft pulls 150 plates)
    # On a shared belt the upstream output has no side-loader. It is
    # still picked up by this row's arm, along with the other lane.
    carried = a_items if own_A else st["inputs"]
    load = sum(st["belt_load"].get(i, 0) for i in carried if i) / st["machines"]
    usable = [(n, c) for n, c in P.ARMS if n not in ("burner-inserter", "long-handed-inserter") and (TECH is None or TECH.entity(n))]
    if not usable:
        raise ValueError(f"{st['recipe']} 需要可用的电力机械臂才能布置传送带。")
    a_arm, n_a = usable[-1][0], 2
    for name, cap in usable:
        if load <= cap * 0.9: a_arm, n_a = name, 1; break
    if n_a == 2:
        for name, cap in usable:
            if load <= 2 * cap * 0.9: a_arm = name; break
        if s < 3 or extra:
            n_a = 1; b.notes.append(f"{st['recipe']}: one arm per machine cannot move {load:.1f}/s and a {s}-wide machine has no room for a second - add machines")
        elif load > 2 * 4.0 * 0.9:
            b.notes.append(f"{st['recipe']}: {load:.1f}/s per machine is more than two bulk arms move - add machines / research stack size")
    b_load = sum(st["belt_load"].get(i, 0) for i in (b_items or []) if i) / st["machines"]
    if b_load > 1.1 * 0.9:
        b.notes.append(f"{st['recipe']}: belt B needs {b_load:.1f}/s per machine, more than a long-handed arm moves (~1.1/s) - add machines")
    pitch = s + heat_gap
    left = 3 if heat_gap else 0
    span = (st["machines"] - 1) * pitch + s
    x_off = W - span - left if flowA > 0 else left
    columns = [x_off + k * pitch for k in range(st["machines"])]
    for x0 in columns:
        b.add(m, x0, ym, N, recipe=None if furnace else st["recipe"])
        cat = catalyst(st)
        if cat and s >= 3:
            # learned (corpus: kovarex 250x): the machine reads its contents, the catalyst arm (filtered) works only while
            # the machine holds less than one craft of it; the other inputs get their own ungated arm - one gated arm for
            # both would stop the U-238 too and the machine would wait for ever
            ci, amt = cat
            mi = len(b.ents) - 1
            b.add(a_arm, x0, yi, N, filters=[ci], circuit={"read": [x0, ym], "mode": "contents", "enable_if": [ci, "<", amt]})
            b.add(a_arm, x0 + 1, yi, N, filters=[i for i in st["inputs"] if i != ci][:5])
            if not any(ci in n for n in b.notes):
                b.notes.append(f"{st['recipe']}: {ci} is a catalyst - put {amt} {ci} into each machine by hand once to start it; "
                               f"its input arm reads the machine (circuit) and only adds {ci} while it holds < {amt}")
        elif not direct_in:
            b.add(a_arm, x0, yi, N)                               # picks from A (north), drops into machine
            if extra:
                b.add("long-handed-inserter", x0 + 1, yi, N)
            elif n_a == 2:
                b.add(a_arm, x0 + 1, yi, N)
        # The corner of a 4x4 or 5x5 machine is too far from the arms in column zero.
        pole_x = x0 + min(s - 1, 2)
        if not heat_gap:
            poles["top"].append(b.add(small_pole, pole_x, yi))
        if direct_out:
            b.add("long-handed-inserter", x0, yo + 1, N)
        else:
            b.add(st["arm_out"], x0, yo, N)
        if b_items:
            b.add("long-handed-inserter", x0 + 1, yo, S_)         # picks from B two tiles south, drops into machine
        if not heat_gap:
            poles["bot"].append(b.add(small_pole, pole_x, yo))
    if heat_gap:
        poles = _heat_poles(b, columns, ym)
    else:
        # relay poles over the whole belt width (where no machine is), so groups above / below can always be wired
        for key, yy in (("top", yi), ("bot", yo)):
            have = sorted(b.ents[i]["tx"] for i in poles[key])
            x = 2
            while x <= W - 1:
                if not any(abs(x - h) <= 1 for h in have):
                    for xx in (x, x - 1, x + 1):
                        if 0 <= xx <= W - 1 and (xx, yy) not in b.occ:
                            poles[key].append(b.add(small_pole, xx, yy)); have.append(xx); break
                x += 3
            poles[key].sort(key=lambda i: b.ents[i]["tx"])
        for row in poles.values():
            for a, c in zip(row, row[1:]): b.wires.append((a, c))
        b.wires.append(nearest(b, poles["top"], poles["bot"]))
    flowO = -flowA
    HO, UO = head_x(W, flowO)
    if not direct_out:
        belt_row(b, belt, min(HO, 0), max(HO, W - 1), yo + 1, flowO)
    if b_items:
        # Put the two feed stubs at the upstream end of the product belt.
        # A west-facing outlet needs room to continue west past the last arm.
        UB = HO - flowO
        HB = UB - flowO
        last = (columns[-1] if flowO > 0 else columns[0]) + 1
        belt_row(b, belt, min(HB, last), max(HB, last), yo + 2, flowO)
        for lane, item in zip(("north", "south"), b_items):
            if item is None: continue
            sy, sd = (yo + 1, S_) if lane == "north" else (yo + 3, N)
            b.add(belt, UB, sy, sd)
            b.ports.append({"kind": "input", "item": item, "belt_tile": [UB, sy], "feed_from": [UB, sy - 1 if lane == "north" else sy + 1],
                            "lane": lane, "note": f"side-loads {item} onto the {lane} lane of belt B at y={yo + 2}"})
    end = 0 if flowO < 0 else W - 1
    return {"o_row": yo + 1, "flowO": flowO, "o_end": [end, yo + 1], "poles": poles, "height": 4 + s + bool(b_items) + bool(extra),
            "has_B": bool(b_items)}


def catalyst(st):
    """(item, amount) when the recipe eats an input it gives back in full (kovarex U-235) - it needs a seed and a gate"""
    r = P.R[st["recipe"]]
    for x in r.get("ingredients", []):
        if x.get("type") != "fluid" and x["amount"] >= 5 and P.net_in(r, x) <= 0: return x["name"], x["amount"]
    return None


def catalyst_module(b, st, y0, belt, small_pole="small-electric-pole"):
    """a recipe that gives its catalyst back (kovarex) as the corpus builds it: a small belt LOOP round the machine row,
    output arms put everything back on the loop, and three circuit gates keep it from jamming or starving:
      - each machine reads its contents; its catalyst arm (filtered) adds only while it holds < one craft (red wire)
      - the feed arm puts the other inputs (U-238) on the loop only while the loop holds < a few crafts of it (red)
      - the take-off arm (filtered: catalyst) moves it to the product belt only while machines + loop hold more than
        the machines need (green wire over all machines and the loop) - the surplus, never the seed
        x=-3 -2 -1 0 ...             W
    y0        A>>>>>>>>>>>>>>>>>>>>v      loop (clockwise)
    yi        ^  i c p i c p       v      i: catalyst arm (gated), c: other-input arm, p: pole
    ym  F f > ^  [ M ][ M ]        v      F: feed stub (port), f: feed arm (gated)
    ...       ^                    v
    yo        ^  o . p o . p       v      o: output arm (everything back on the loop)
    yo+1      ^<<<<<<<<<<<<<<<<<<<<<
    yo+2         t                         t: take-off arm (gated), onto P
    yo+3      P<<<                         P: product belt -> output port"""
    m = st["machine"]; s, _ = geo.size(m)
    n = st["machines"]; W = n * s
    ci, amt = catalyst(st)
    others = [i for i in st["inputs"] if i != ci]
    arm = "fast-inserter" if TECH is None or TECH.entity("fast-inserter") else "inserter"
    yi, ym = y0 + 1, y0 + 2
    yo = ym + s
    # the loop
    for x in range(-1, W): b.add(belt, x, y0, E_)
    b.add(belt, W, y0, S_)
    for y in range(y0 + 1, yo + 1): b.add(belt, W, y, S_); b.add(belt, -1, y, N)
    b.add(belt, W, yo + 1, W_)
    for x in range(0, W): b.add(belt, x, yo + 1, W_)
    b.add(belt, -1, yo + 1, N)
    poles = {"top": [], "bot": []}
    machines = []
    for k in range(n):
        x0 = k * s
        machines.append([x0, ym])
        b.add(m, x0, ym, N, recipe=st["recipe"])
        b.add(arm, x0, yi, N, filters=[ci], circuit={"read": [x0, ym], "mode": "contents", "enable_if": [ci, "<", amt]})
        b.add(arm, x0 + 1, yi, N, filters=others[:5])
        poles["top"].append(b.add(small_pole, x0 + 2, yi))
        b.add(arm, x0, yo, N)                                      # everything out, back onto the loop
        poles["bot"].append(b.add(small_pole, x0 + 2, yo))
    # feed: the other inputs come on a stub belt at x=-3 and an arm puts them on the loop's left side
    yf = ym
    b.add(belt, -3, yf, E_)
    cap_o = max(10, 2 * sum(x["amount"] for x in P.R[st["recipe"]]["ingredients"] if x["name"] in others) * n)
    b.add(arm, -2, yf, W_, circuit={"read": [-1, yf + 1], "mode": "entire_belt_hold", "enable_if": [others[0], "<", cap_o]})
    poles["top"].append(b.add(small_pole, -2, yf + 1))
    b.ports.append({"kind": "input", "item": others[0], "belt_tile": [-3, yf], "feed_from": [-4, yf],
                    "note": f"{others[0]} for the {st['recipe']} loop: its arm puts it on the loop while the loop holds < {cap_o}"})
    # take-off: the surplus catalyst (= the product) leaves the loop onto P
    keep = amt * n + 1
    b.add(arm, 1, yo + 2, N, filters=[ci],
          circuit={"read": machines + [[W, yi]], "mode": "entire_belt_hold", "wire": "green", "enable_if": [ci, ">", keep]})
    for x in range(0, max(2, W - 1)): b.add(belt, x, yo + 3, W_)
    for row in poles.values():
        row.sort(key=lambda i: b.ents[i]["tx"])
        for a, c in zip(row, row[1:]): b.wires.append((a, c))
    b.wires.append(nearest(b, poles["top"], poles["bot"]))
    b.notes.append(f"{st['recipe']}: {ci} is a catalyst - put {amt} {ci} into each machine by hand once to start it. "
                   f"Circuits (learned from the corpus, kovarex x250): machine reads its contents, its {ci} arm adds while < {amt}; "
                   f"feed arm adds {others[0]} while the loop holds < {cap_o}; take-off arm moves {ci} to the product belt while "
                   f"machines + loop hold > {keep} (green wire). Build it from the blueprint: filters and wires are in it")
    return {"o_row": yo + 3, "flowO": -1, "o_end": [0, yo + 3], "poles": poles, "last_row": yo + 3, "has_B": False,
            "outputs": [ci]}


def spread(boxes, n):
    """which boxes the game gives each of a recipe's n fluids when the machine has more boxes than fluids (found
    in-game 2026-12-13, cryogenic plant + fluoroketone: fluorine -> boxes 1, 2; ammonia -> box 3): box j (0-based, in
    index order) gets fluid floor(j * n / len(boxes)). Equal counts: box k <- fluid k."""
    boxes = sorted(boxes); m = len(boxes)
    return [[bx for j, bx in enumerate(boxes) if j * n // m == k] for k in range(n)]


def fluid_rotation(m, n_in, n_out, recipe=None):
    """(direction, {box index: connection}, input boxes, output boxes): fluid ingredient k goes into one of the boxes
    the game assigns it (spread), same for results. One connection per fluid; fewest east/west connections, then
    inputs north / outputs south. Mirrored lines only turn machines north/south (see col_of)."""
    best = None
    for d in ((N, S_) if MIRROR else (N, S_, E_, W_)):
        cs = geo.fluid_conns(m, d)
        ins = {c["index"] for c in cs if c["ptype"] == "input"}
        outs = {c["index"] for c in cs if c["ptype"] == "output"}
        if len(ins) < n_in or len(outs) < n_out: continue
        pick, cost, ib, ob = {}, 0, [], []
        inputs, outputs = spread(ins, n_in), spread(outs, n_out)
        if recipe:
            inputs = geo.fluid_groups(ins, inputs, recipe, "input")
            outputs = geo.fluid_groups(outs, outputs, recipe, "output")
        for groups, pref, lst in ((inputs, (N, S_), ib), (outputs, (S_, N), ob)):
            for grp in groups:
                opts = sorted([c for c in cs if c["index"] in grp],
                              key=lambda c: (pref.index(c["side"]) if c["side"] in pref else 5, c["index"]))
                c = opts[0]; pick[c["index"]] = c; lst.append(c["index"])
                cost += 0 if c["side"] == pref[0] else 1 if c["side"] in pref else 4
        if best is None or cost < best[0]: best = (cost, d, pick, ib, ob)
    if best is None:
        raise ValueError(f"{m}: has no {n_in} fluid inputs and {n_out} outputs")
    return best[1], best[2], best[3], best[4]


def fluid_module(b, st, y0, belt, small_pole="small-electric-pole", pipe="pipe", ptg="pipe-to-ground",
                 heat_aisle=False, heat_gap=0):
    """a row of fluid machines (chemical plant, refinery, foundry, cryogenic / electromagnetic plant, biochamber,
    assembler with a fluid box). Any side works:

        y0 ..      top headers: fluids whose connection is on the north side, and inputs on the east / west side;
                   one header pipe (whole width) each, pipe-to-ground below it at the column it feeds
        yb         belt B (3rd / 4th solid ingredient), reached by long-handed arms, flows west
        ya         belt A (1st / 2nd solid ingredient, a lane each), flows east
        yi         arms | pipe-to-ground up into the machine's north connection | poles
        ym ..      [machine] gap [machine] gap ...   (gap 3 wide when a connection is on the east / west side:
                   that side's pipe column, poles, the next machine's side column)
        yo         output arm | pipe-to-ground from the south connection | poles
        yO         product belt O (solid products), flows west
        yO+1 ..    bottom headers: south connections and outputs on the east / west side
    East / west connections: a pipe next to the machine, fed by a pipe-to-ground pair down / up the side column.
    Recipe fluid ingredients go to the input boxes in order, fluid results to the output boxes (checked in-game)."""
    m = st["machine"]; r = P.R[st["recipe"]]
    fin = [x["name"] for x in r["ingredients"] if x.get("type") == "fluid"]
    fout = [x["name"] for x in r["results"] if x.get("type") == "fluid"]
    sin = list(st["inputs"]) if st.get("inputs") is not None else [x["name"] for x in r["ingredients"] if x.get("type") != "fluid"]
    sout = [x["name"] for x in r["results"] if x.get("type") != "fluid"]
    if len(sin) > 6:
        raise ValueError(f"{st['recipe']}: {len(sin)} solid ingredients exceed three belts")
    d, pick, ib, ob = fluid_rotation(m, len(fin), len(fout), st["recipe"])
    s, hgt = geo.size(m, d)
    cs = geo.fluid_conns(m, d)
    # mirrored later: lay pipes where they land on the real connection after the flip (columns and east / west swap)
    col_of = (lambda c: s - 1 - c) if MIRROR else (lambda c: c)
    side_of = (lambda sd: {E_: W_, W_: E_}.get(sd, sd)) if MIRROR else (lambda sd: sd)
    conn = {}       # box -> (side in the layout, col or row, fluid, kind)
    for k, idx in enumerate(ib): c = pick[idx]; conn[idx] = (side_of(c["side"]), col_of(c["col"]) if c["side"] in (N, S_) else c["row"], fin[k], "input")
    for k, idx in enumerate(ob): c = pick[idx]; conn[idx] = (side_of(c["side"]), col_of(c["col"]) if c["side"] in (N, S_) else c["row"], fout[k], "output")
    sides = any(v[0] in (E_, W_) for v in conn.values())
    thermal = heat_gap and not sides and s == hgt == 3
    g = 3 if sides else heat_gap if thermal else 1
    n = st["machines"]; pitch = s + g; W = g + n * pitch
    top = [i for i, v in conn.items() if v[0] == N or (v[0] in (E_, W_) and v[3] == "input")]
    bot = [i for i, v in conn.items() if i not in top]
    A, B, C = sin[:2], sin[2:4], sin[4:]
    aisle = bool(heat_aisle and top and A and not B and not sides)
    yb = y0 + 2 * len(top) + int(aisle); ya = yb + (1 if B else 0); yi = ya + 1; ym = yi + 1; yo = ym + hgt; yO = yo + 1
    hy_top = {i: y0 + 2 * k for k, i in enumerate(top)}
    # A belt returning under a fluid outlet can seal off every space for heat.
    lower_gap = bool(heat_aisle and sout and bot and not C and not sides)
    hy_bot = {i: yO + 2 + bool(C) + lower_gap + 2 * k for k, i in enumerate(bot)}
    used_n = {v[1] for v in conn.values() if v[0] == N}; used_s = {v[1] for v in conn.values() if v[0] == S_}
    free_n = [c for c in range(s - 1, -1, -1) if c not in used_n]; free_s = [c for c in range(s - 1, -1, -1) if c not in used_s]
    if lower_gap and s - 1 in used_s and 0 not in used_s:
        free_s.reverse()
    if aisle and s - 1 in used_n and 0 not in used_n:
        # Leave the input arm on the edge opposite the pipe, with space for
        # heat next to the arm. The fluid header gets a separate heat aisle.
        free_n.reverse()
    if A and not free_n: raise ValueError(f"{m}: no free column for an input arm")
    if B and len(free_n) < 2: raise ValueError(f"{m}: no free column for a second (long-handed) input arm")
    if sout and not free_s: raise ValueError(f"{m}: no free column for an output arm")
    if C and len(free_s) <= bool(sout): raise ValueError(f"{m}: no free column for belt C")
    for v in (E_, W_):
        rows = sorted(c[1] for c in conn.values() if c[0] == v)
        if any(q - p < 2 for p, q in zip(rows, rows[1:])): raise ValueError(f"{m}: two connections next to each other on one side")
    usable = [nm for nm, cap in P.ARMS if nm not in ("burner-inserter", "long-handed-inserter") and (TECH is None or TECH.entity(nm))]
    if A:
        if not usable:
            raise ValueError(f"{st['recipe']} 需要电力机械臂接入固体原料。")
        H, U = head_x(W, +1)
        belt_row(b, belt, min(H, 0), W - 1, ya, +1)
        for lane, item in zip(("north", "south"), (A + [None])[:2]):
            if item is None: continue
            sy, sd = (ya - 1, S_) if lane == "north" else (ya + 1, N)
            b.add(belt, U, sy, sd)
            b.ports.append({"kind": "input", "item": item, "belt_tile": [U, sy], "feed_from": [U, sy - 1 if lane == "north" else sy + 1],
                            "lane": lane, "note": f"side-loads {item} onto the {lane} lane of belt A at y={ya}"})
        load = sum(st["belt_load"].get(i, 0) for i in A) / n
        a_arm = next((nm for nm, cap in P.ARMS if nm in usable and load <= cap * 0.9), usable[-1])
    if B:
        # B runs west above A. The next tile after x=0 is the southbound
        # feed stub of A. Stop at the last long inserter or B side-loads A.
        belt_row(b, belt, g + free_n[1], W + 2, yb, -1)
        for lane, item in zip(("north", "south"), (B + [None])[:2]):
            if item is None: continue
            sy, sd = (yb - 1, S_) if lane == "north" else (yb + 1, N)
            b.add(belt, W + 1, sy, sd)
            b.ports.append({"kind": "input", "item": item, "belt_tile": [W + 1, sy], "feed_from": [W + 1, sy - 1 if lane == "north" else sy + 1],
                            "lane": lane, "note": f"side-loads {item} onto the {lane} lane of belt B at y={yb} (long-handed arms)"})
    if C:
        # The lower long arm reaches over the product belt. The other
        # side of its belt is free for a sixth solid. Pipes pass below both.
        xc, yc, stub = free_s[int(bool(sout))], yO + 1, W + 2
        belt_row(b, belt, g + xc, stub + 1, yc, -1)
        for k, item in enumerate(C):
            dy = -1 if k == 0 else 1
            b.add(belt, stub, yc + dy, S_ if dy < 0 else N)
            b.ports.append({"kind": "input", "item": item, "belt_tile": [stub, yc + dy],
                            "feed_from": [stub, yc + 2 * dy], "lane": "north" if dy < 0 else "south",
                            "note": f"{item} 由成品带下方的长臂输入"})
    for i in top + bot:
        side, _, fl, kind = conn[i]; hy = hy_top.get(i, hy_bot.get(i))
        # Two parallel headers can seal in a pipe-to-ground. End both at
        # the last machine column so a heat pipe can turn around the corner.
        width = W - int(heat_aisle and i in top and len(top) > 1 and not sides and not st.get("coolant"))
        net = [b.add(pipe, x, hy) for x in range(width)]
        b.ports.append({"kind": kind, "item": fl, "fluid": True, "belt_tile": [width - 1, hy], "feed_from": [width, hy], "net": net,
                        **({"recipe": st["recipe"]} if kind == "output" else {}),
                        "note": f"{fl}: header pipe at y={hy}, " + ("pipe it into the east end" if kind == "input" else
                                                                     "comes out of the east end; if nothing takes it the machines stop")})
        if kind=="output" and st["recipe"]=="coal-liquefaction" and fl=="heavy-oil":
            b.add("storage-tank",W,hy-2,N if MIRROR else E_,prime=fl)
            b.ports[-1]["feed_from"]=[W-1,hy+1]
        if kind=="output" and st.get("water_limit") and fl=="water":
            b.add("storage-tank",W,hy-2,N if MIRROR else E_,duty="condensate")
            b.ports[-1]["feed_from"]=[W-1,hy+1]
        if kind == "output" and st.get("coolant") == fl:
            # Tank's southwest port touches the last pipe. A reflected
            # design uses the opposite diagonal of the tank.
            b.add("storage-tank", W, hy - 2, N if MIRROR else E_, coolant=fl)
            b.ports[-1]["feed_from"] = [W - 1, hy + 1]
    def under(x, ya_, yb_):        # a pipe-to-ground pair, open ends facing ya_ (above) and yb_ (below)
        if yb_ - ya_ > 11: raise ValueError(f"{m}: pipe-to-ground run {yb_ - ya_} too long at x={x}")
        b.add(ptg, x, ya_, N); b.add(ptg, x, yb_, S_)
    arms = []
    for j in range(n):
        x0 = g + j * pitch
        b.add(m, x0, ym, d, recipe=st["recipe"])
        for i in top + bot:
            side, cr, fl, kind = conn[i]
            if side == N: under(x0 + cr, hy_top[i] + 1, yi)
            elif side == S_: under(x0 + cr, yo, hy_bot[i] - 1)
            else:
                gx = x0 + s if side == E_ else x0 - 1
                b.add(pipe, gx, ym + cr)
                if i in top: under(gx, hy_top[i] + 1, ym + cr - 1)
                else: under(gx, ym + cr + 1, hy_bot[i] - 1)
        if A:
            index = b.add(a_arm, x0 + free_n[0], yi, N)
            if st.get("coolant") == "fluoroketone-hot":
                b.ents[index]["makeup"] = True
            arms.append((index, yi))
        if B: arms.append((b.add("long-handed-inserter", x0 + free_n[1], yi, N), yi))
        if sout: arms.append((b.add(st["arm_out"], x0 + free_s[0], yo, N), yo))
        if C: arms.append((b.add("long-handed-inserter", x0 + xc, yo, S_), yo))
    if thermal:
        poles = _heat_poles(b, (g + j * pitch for j in range(n)), ym)
    else:
        # poles: every arm and every machine within 2 tiles of a pole on its row (yi / yo), neighbours <= 7 apart
        poles = {"top": [], "bot": []}
        for key, yy in (("top", yi), ("bot", yo)):
            need = sorted([b.ents[a]["tx"] for a, ry in arms if ry == yy] + [g + j * pitch + (s - 1) // 2 for j in range(n)])
            have = []
            for x in need:
                if any(abs(x - h) <= 2 for h in have): continue
                for xx in (x, x + 1, x - 1, x + 2, x - 2):
                    if (xx, yy) not in b.occ:
                        poles[key].append(b.add(small_pole, xx, yy)); have.append(xx); break
                else: raise ValueError(f"{m}: no room for a pole near x={x} y={yy}")
            have.sort()
            for p_, q_ in zip(list(have), list(have)[1:]):          # relays where two poles are too far apart
                xx = p_
                while q_ - xx > 7:
                    c = next((t for t in range(xx + 7, xx, -1) if (t, yy) not in b.occ), None)
                    if c is None: raise ValueError(f"{m}: no room for a relay pole on y={yy}")
                    poles[key].append(b.add(small_pole, c, yy)); xx = c
            poles[key].sort(key=lambda i: b.ents[i]["tx"])
        for row in poles.values():
            for a, c in zip(row, row[1:]): b.wires.append((a, c))
        b.wires.append(nearest(b, poles["top"], poles["bot"]))
    if sout:
        HO, UO = head_x(W, -1)
        belt_row(b, belt, 0, max(HO, W - 1), yO, -1)
    last = max(list(hy_bot.values()) + [yO + 2 if C else yO if sout else yo])
    return {"o_row": yO, "flowO": -1, "o_end": [0, yO], "poles": poles, "last_row": last, "has_B": False, "W": W}


def link(b, xs, ys, reach=7.5):
    """wire two pole sets; when they are too far apart, walk relay poles across free tiles between them"""
    dist = lambda p, q: ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** 0.5
    pos = lambda i: (b.ents[i]["x"], b.ents[i]["y"])
    keep = {tuple(p["feed_from"]) for p in b.ports if "feed_from" in p} | {tuple(p["belt_tile"]) for p in b.ports}
    ys_ = [b.ents[i]["ty"] for i in xs + ys]; xs_ = [b.ents[i]["tx"] for i in xs + ys]
    cur = list(xs)
    for _ in range(10):
        a, c = nearest(b, cur, ys)
        if dist(pos(a), pos(c)) <= reach:
            b.wires.append((a, c)); return
        # Only cells in reach can win. Keep the previous row-major tie
        # break and resolve the nearest origin pole once for the winner.
        candidates=set()
        west,east,top,bottom=min(xs_)-3,max(xs_)+3,min(ys_),max(ys_)
        for i in cur:
            x,y=pos(i)
            for ty in range(max(top,math.ceil(y-reach-.5)),min(bottom,math.floor(y+reach-.5))+1):
                dy=ty+.5-y
                width=math.sqrt(max(0,reach*reach-dy*dy))
                for tx in range(max(west,math.ceil(x-width-.5)),min(east,math.floor(x+width-.5))+1):
                    if (tx,ty) not in b.occ and (tx,ty) not in keep:
                        candidates.add((tx,ty))
        if not candidates: break
        targets=[pos(i) for i in ys]
        _,ty,tx=min((min((x-tx-.5)**2+(y-ty-.5)**2 for x,y in targets),ty,tx) for tx,ty in candidates)
        q=(tx+.5,ty+.5)
        ca=min(cur,key=lambda i: dist(q,pos(i)))
        r = b.add("small-electric-pole", tx, ty)
        b.wires.append((ca, r)); cur = [r]
    raise ValueError(f"no relay pole path between poles {[pos(i) for i in xs[:2]]} and {[pos(i) for i in ys[:2]]}")


def input_lanes(st):
    if "input_lanes" in st:
        near, far = st["input_lanes"][:2]
        return near, (far + [None])[:2]
    return lanes(st["inputs"])


def lanes(items, fixed_south=None):
    """Assign up to 4 belt items to A (2 lanes) and B (2 lanes), keeping the pairs players mix most together."""
    items = [i for i in items if i != fixed_south]
    a = [None, fixed_south]
    rest = list(items)
    if fixed_south is None:
        rest.sort(key=lambda i: -max([P.pair_score(i, j) for j in items if j != i] or [0]))
        a = [rest.pop(0) if rest else None, None]
        if rest:
            best = max(rest, key=lambda j: P.pair_score(a[0], j)); rest.remove(best); a[1] = best
    else:
        if rest:
            best = max(rest, key=lambda j: P.pair_score(fixed_south, j)); rest.remove(best); a[0] = best
    bb = (rest + [None, None])[:2] if rest else None
    if rest and len(rest) > 2:
        raise ValueError(f"{len(items) + (1 if fixed_south else 0)} belt items: more than 4 not supported by the row module")
    return a, bb


TECH = None      # what is researched (tech.Tech) for the design being built; None = everything
MIRROR = False   # the design gets mirrored (x -> -x) afterwards (orient.py): fluid pipes go to the mirrored columns


def design(p, belt="transport-belt", gap=1, bus=True, build_only=False, heat_aisle=False):
    """build_only: return (Build, groups) before the automatic bus - terrain.packed places the groups itself"""
    global TECH
    import tech as TE
    TECH = TE.Tech(p.get("researched"))
    b = Build()
    # 1) decide which stages chain under the one above (product used only by it, <=2 belt items, no belt B above)
    heat_gap = 2 if (p.get("heat_spacing") and p.get("route_heat") and p.get("planet") == "aquilo"
                     and TECH.entity("medium-electric-pole")) else 0
    plan_rows = []
    for st in p["stages"]:
        s, _ = geo.size(st["machine"])
        if st["machine"] == "recycler":
            plan_rows.append(dict(st=st, recycle=True, chain=None, w=st["machines"]*5))
            continue
        if st["fluids_in"] or st["fluids_out"] or any(x.get("type") == "fluid" for x in P.R[st["recipe"]]["results"]):
            plan_rows.append({"st": st, "fluid": True, "chain": None, "w": st["machines"] * (s + 1)}); continue
        if catalyst(st) and not st["fluids_in"]:
            plan_rows.append({"st": st, "cat": True, "chain": None, "w": st["machines"] * s + 4}); continue
        prev = plan_rows[-1] if plan_rows else None
        chain_item = None
        if prev and not prev.get("fluid") and not prev.get("cat") and not prev.get("recycle") and prev["st"]["consumers"] == [st["recipe"]] and len(prev["st"]["inputs"]) <= 2 and len(st["inputs"]) <= 2:
            ci = [i for i in st["inputs"] if i in prev["st"]["products"]]
            chain_item = ci[0] if ci else None
        extra = heat_gap if geo.size(st["machine"]) == (3, 3) else 0
        width = max(st["machines"] * s, 3)
        if extra:
            width += (st["machines"] - 1) * extra + 6
        plan_rows.append({"st": st, "chain": chain_item, "w": width, "heat_gap": extra})
    groups, cur = [], None
    for r in plan_rows:
        if r is None:
            cur = None; continue
        if r["chain"] and cur: cur["rows"].append(r)
        else:
            cur = {"rows": [r]}; groups.append(cur)
    # With both arms on the same tile a fast shared belt can take
    # the insert past the downstream pickup. A matched iron/steel pair
    # has exactly one consumer and equal furnace times per iron plate.
    for group in groups:
        rows = group["rows"]
        if len(rows) != 2 or rows[1].get("chain") != "iron-plate":
            continue
        ip, steel = (r["st"] for r in rows)
        if (ip["recipe"] == "iron-plate" and steel["recipe"] == "steel-plate"
                and ip["machine"] == steel["machine"] == "electric-furnace"
                and ip["machines"] == steel["machines"] and TECH.entity("long-handed-inserter")
                and not any(r.get("fluid") or r.get("cat") for r in rows)):
            rows[0]["direct_out"] = rows[1]["direct_in"] = True
            b.notes.append(f"铁板炉与炼钢炉一对一直插，共 {ip['machines']} 组。")
    # 2) build each group, belts as wide as its widest row
    y = 0
    last_bot = None
    for g in groups:
        W = max(r["w"] for r in g["rows"])
        info = None
        for r in g["rows"]:
            new_ports = len(b.ports)
            st = r["st"]
            if r.get("recycle"):
                info = recycler_module(b, st, y, belt)
                if last_bot is not None: link(b, last_bot, info["poles"]["top"])
            elif r.get("fluid"):
                first = len(b.ents)
                info = fluid_module(b, st, y, belt, heat_aisle=heat_aisle, heat_gap=heat_gap)
                if st.get("light_oil_limit"):
                    # The tank's southwest connection touches the end of the
                    # light-oil header. Leave a free tap for the next stage.
                    port = next(q for q in b.ports[new_ports:] if q["item"] == "light-oil" and q["kind"] == "output")
                    x, hy = port["belt_tile"]
                    b.add("storage-tank", x + 1, hy - 2, N if MIRROR else E_)
                    port["feed_from"] = [x, hy + 1]
                    producer = next(e for e in b.ents[first:] if e.get("recipe") == st["recipe"])
                    producer["circuit"] = dict(mode="contents", read=[x + 1, hy - 2],
                                               enable_if=["light-oil", "<", st["light_oil_limit"]])
                if last_bot is not None: link(b, last_bot, info["poles"]["top"])
            elif r.get("cat"):
                info = catalyst_module(b, st, y, belt)
                if last_bot is not None: link(b, last_bot, info["poles"]["top"])
            elif info is None:
                a, bb = input_lanes(st)
                info = module(b, st, y, W, +1, a, bb, belt, heat_gap=r["heat_gap"],
                              direct_out=r.get("direct_out", False))
                if last_bot is not None:      # power: the next group's first pole hangs on the group above
                    link(b, last_bot, info["poles"]["top"])
            else:
                a, bb = lanes(st["inputs"], fixed_south=r["chain"])
                top = info
                info = module(b, st, top["o_row"], W, top["flowO"], [a[0], None], bb, belt, own_A=False,
                              heat_gap=r["heat_gap"], direct_in=r.get("direct_in", False))
                b.wires.append(nearest(b, top["poles"]["bot"], info["poles"]["top"]))
                b.ports = [x for x in b.ports if not (x["kind"] == "output" and x.get("recipe") == prev_recipe)]
            for it in (info["outputs"] if "outputs" in info else [] if r.get("fluid") else st["products"]) + ([x["name"] for x in P.R[st["recipe"]]["results"] if x.get("type") != "fluid"] if r.get("fluid") else []):
                b.ports.append({"kind": "output", "item": it, "belt_tile": info["o_end"], "recipe": st["recipe"], "flow": E_ if info["flowO"] > 0 else W_,
                                "note": f"{it} comes out at the end of the product belt (its far lane); the belt backs up when full"})
            for q in b.ports[max(0, new_ports - int(bool(r.get("chain")))):]:
                if q["kind"] != "input":continue
                q["consumer"]=st["recipe"]
                if not q.get("fluid"):
                    q["rate_per_s"] = st["belt_load"].get(q["item"], 0)
                load=st.get("fluid_load"if q.get("fluid")else"belt_load",{}).get(q["item"])
                if load is not None:q["demand_per_min"]=load*60
            prev_recipe = st["recipe"]
        last_bot = info["poles"]["bot"]
        g["y"] = y; g["stages"] = [r["st"]["recipe"] for r in g["rows"]]; del g["rows"]
        y = info.get("last_row", info["o_row"] + (2 if info["has_B"] else 0)) + 1 + gap
    if build_only: return b, groups
    if not b.ents:
        return {"blueprint": None, "ports": [], "notes": b.notes, "groups": [], "materials": {}, "place": []}
    if bus:
        import router
        # Incoming stubs and product exits can require the very same tile.
        # Detect this before running several expensive searches across the map.
        approaches = set()
        conflict = False
        for port in b.ports:
            if port.get("feed_from"):
                t = tuple(port["feed_from"])
            elif port.get("flow") in geo.VEC:
                t = router.add(tuple(port["belt_tile"]), port["flow"])
            else:
                continue
            if t in approaches or t in b.occ:
                conflict = True
            approaches.add(t)
        if gap == 1 and conflict:
            # An extra tile accommodates both directions. On long lines a third
            # tile also gives a splitter branch room to turn.
            # Large mixed recipes put competing belts, oil and water in the
            # same aisle. Four tiles allow the splitter and fluid headers
            # to use independent crossings. Keep the narrow fallback too.
            if len(groups)>=18 and sum(bool(s["fluids_in"]) for s in p["stages"])>=5 and not router.wide(b):
                distances=(4,3,5,2)
            else:
                distances = (3, 5, 2, 4) if len(groups) >= 8 else (2, 3, 4, 5)
            options = [*distances, 1]
        else:
            options = [1, 2, 3, 4, 5] if gap == 1 else [gap]
        best = None
        need_straight = False
        for distance in options:
            if distance == gap:
                trial, parts = b, groups
            else:
                try:
                    trial, parts = design(p, belt=belt, gap=distance, build_only=True, heat_aisle=heat_aisle)
                except ValueError:
                    continue
            # If several geometries are available, try opening the aisle
            # before spending six searches on a boxed-in route.
            retries = (3 if distance==4 else 2) if len(options) > 1 and distance == options[0] and len(groups) >= 8 else 6
            trial.notes += router.connect(trial, p, belt, tech=TECH, tries=retries)
            problems = sum(n.startswith("bus:") and " no " in n for n in trial.notes) + sum(
                tuple(q["feed_from"]) in trial.occ for q in trial.ports if q.get("feed_from"))
            # Use a technology-compatible tunnel through a fluid header.
            # Prefer a direct approach for simpler belt-only crossings.
            import ingress
            pairs,denied=ingress.solve(trial.ports,trial.occ,trial.ents,p)
            if not need_straight and len(groups)<8 and not heat_aisle:
                for pair in pairs:
                    x,y=pair["exit"]
                    dx,dy=geo.VEC[ingress.DIRECTIONS[pair["direction"]]]
                    obstacle=trial.ents[trial.occ[x-dx,y-dy]]
                    need_straight |= geo.etype(obstacle["name"])in geo.BELT_TYPES
            tight=0
            if need_straight:
                for q in trial.ports:
                    if q.get("kind")=="input"and q.get("feed_from")and not q.get("fluid"):
                        behind=tuple(2*a-b for a,b in zip(q["feed_from"],q["belt_tile"]))
                        tight+=behind in trial.occ
            problems=problems*1000000+len(denied)*1000+tight
            if best is None or problems < best[0]:
                best = problems, trial, parts, distance
            if not problems:
                break
        _, b, groups, used = best
        if used > gap:
            b.notes.append("已加宽行间距，重新连接受阻的原料入口。")
    return finish(b, p, groups)


def nearest(b, xs, ys):
    d = lambda a, c: (b.ents[a]["x"] - b.ents[c]["x"]) ** 2 + (b.ents[a]["y"] - b.ents[c]["y"]) ** 2
    return min(((a, c) for a in xs for c in ys), key=lambda ac: d(*ac))


def coolant_control(b, p):
    """Use two isolated fluid signals to prioritise returns over fresh fluoroketone."""
    tanks = {i: e["coolant"] for i, e in enumerate(b.ents) if e.get("coolant")}
    prime=next((i for i,e in enumerate(b.ents)if e.get("prime")=="heavy-oil"),None)
    if not tanks and prime is None:
        return
    taps = [i for i, e in enumerate(b.ents) if e.get("makeup")]
    poles = [i for i, e in enumerate(b.ents) if geo.etype(e["name"]) == "electric-pole"]

    def path(start, end):
        # Use existing poles as wire relays so a larger rate and a wider
        # aisle need no special-case coordinates.
        prev = {start: None}
        todo = [start]
        for i in todo:
            a = b.ents[i]
            for j in [end, *poles]:
                if j in prev:
                    continue
                e = b.ents[j]
                if (e["x"] - a["x"]) ** 2 + (e["y"] - a["y"]) ** 2 > 7.5 ** 2:
                    continue
                prev[j] = i
                if j == end:
                    result = []
                    while j != start:
                        result.append(j)
                        j = prev[j]
                    return result[::-1]
                todo.append(j)
        raise ValueError("储罐缺少可达的电杆，无法接通补液控制。")

    limit=p.get("auto_primer",{}).get("water_limit")
    if limit is not None:
        cond=next(i for i,e in enumerate(b.ents)if e.get("duty")=="condensate")
        for i,e in enumerate(b.ents):
            if e.get("recipe")!="steam-condensation":continue
            relays=path(i,cond)
            e["circuit"]=dict(read=[[b.ents[j]["tx"],b.ents[j]["ty"]] for j in relays],
                              wire="red",enable_if=["water","<",limit])
        b.notes.append(f"冷凝水低于 {limit} 才允许冷凝蒸汽，优先保留液化所需蒸汽。")
    if prime is not None:
        # Isolate the seed supply from downstream consumers while the
        # refinery restarts. The tank shares the refinery output manifold.
        for i,e in enumerate(b.ents):
            name=e.get("recipe")
            if not name or name=="coal-liquefaction": continue
            starting=name=="simple-coal-liquefaction" and p.get("auto_primer")
            if not starting and not any(v["name"]=="heavy-oil" for v in P.R[name]["ingredients"]): continue
            if e.get("circuit"):
                raise ValueError("重油留底控制与现有控制回路冲突。")
            relays=path(i,prime)
            e["circuit"]=dict(read=[[b.ents[j]["tx"],b.ents[j]["ty"]] for j in relays],
                              wire="green",enable_if=["heavy-oil","<",p["auto_primer"]["below"]] if starting else ["heavy-oil",">",200])
            if starting:e["duty"]="oil_primer"
        if p.get("auto_primer"):
            b.notes.append(f"简易液化在重油低于 {p['auto_primer']['below']} 时补油，超过 200 后下游才取油。")
        else:
            b.notes.append("重油储罐超过 200 后才允许下游取油。首次启动需从启动管口加入重油，不能直接抽空储罐。")
    if not tanks:
        return
    if not taps or len(tanks) != 2:
        raise ValueError("冷却回路需要冷热两只储罐和新制进料臂。")
    cold = next(st for st in p["stages"] if st["recipe"] == "fluoroketone-cooling")
    reserve = max(100, math.ceil(cold["fluid_load"]["fluoroketone-cold"] * 45))
    # Everything < reserve includes the empty state, allowing a cold start.
    for arm in taps:
        relays = []
        src = arm
        for dest in sorted(tanks, key=tanks.get, reverse=True):
            relays.extend(path(src, dest))
            src = dest
        b.ents[arm]["circuit"] = {
            "read": [[b.ents[j]["tx"], b.ents[j]["ty"]] for j in relays],
            "wire": "green", "enable_if": ["signal-everything", "<", reserve],
        }
    b.notes.append(f"热氟酮回收优先。冷热两罐存量都低于 {reserve} 时才向新制工厂补充锂和固体燃料。")


def _surplus_ammonia(b,p):
    """Give local users of separator ammonia priority over off-site sinks."""
    if p.get("planet")!="aquilo" or p.get("target")=="ammonia" or getattr(b,"box",None):
        return
    load=sum(s.get("fluid_load",{}).get("ammonia",0) for s in p.get("stages",[]) if "ammonia" in s.get("fluids_in",()))
    if not load:return
    outlets=[q for q in b.ports if q.get("fluid") and q.get("kind")=="output" and q["item"]=="ammonia"]
    if not outlets:return
    import tech
    unlocked=tech.Tech(p.get("researched"))
    enabled=all(unlocked.entity(n)for n in ("storage-tank","pump","decider-combinator"))
    for q in outlets:
        x,y=q["belt_tile"]
        # Work in the pre-rotation frame. The N-facing tank has a NW
        # and SE connection. A mirrored frame reverses that diagonal.
        if (not enabled or list(q.get("feed_from",[]))!=[x+1,y] or
            any((a,c) in b.occ for a in range(x+1,x+9) for c in range(y-3,y+2))):
            b.notes.append("氨同时用于本线。外接排料泵需按库存限流，避免抽空分离器与消耗设备的共用管路。")
            continue
        limit=min(12000,max(1600,math.ceil(load*30/100)*100))
        b.add("storage-tank",x+1,y-2,N if MIRROR else E_)
        b.add("pump",x+4,y-2,E_,circuit=dict(read=[x+1,y-2],mode="contents",
                                              wire="green",enable_if=["ammonia",">",limit]))
        end=b.add("pipe",x+6,y-2)
        q.update(belt_tile=[x+6,y-2],feed_from=[x+7,y-2],net=[end],overflow_above=limit,
                 note=f"保留本线用氨。仅储罐超过 {limit} 时输出余氨。")
        b.notes.append(f"分离出的氨由本线优先使用。储罐超过 {limit} 后泵出余氨，仍需接通出口。")


def _limit_slow_outputs(b,p):
    """On an oil-limited Fulgora line, leave rare material for the last
    shared consumers. Stop unloading, never the belt itself.
    """
    if not any(s.get("light_oil_limit")for s in p["stages"]):return
    # The metered, pre-sorted line has a separate quota for every input.
    # Keep its measured oil-only control. A sorter feeding nearby machines
    # directly can flood a branch, so limit slow intermediate outputs there.
    if p.get("base_inputs") and p["base_inputs"].keys() <= p.get("supply_limits",{}).keys():
        return
    limits={}
    for st in p["stages"]:
        if len(st["products"])!=1 or not st.get("consumers")or st.get("fluids_out"):continue
        item=st["products"][0]
        if item==p["target"]or st["recipe"].endswith("-recycling"):continue
        rate=sum(v["belt_load"].get(item,0)for v in p["stages"])
        if 0<rate<=.6:limits[st["recipe"]]=(item,4+math.ceil(rate*60))
    applied={}
    for arm in b.ents:
        if geo.etype(arm["name"])!="inserter" or arm.get("circuit"):continue
        a,t=geo.inserter_ends(dict(arm,n=arm["name"]))
        if a not in b.occ or t not in b.occ:continue
        source,output=b.ents[b.occ[a]],b.ents[b.occ[t]]
        name=source.get("recipe")
        if name not in limits or geo.etype(output["name"])!="transport-belt":continue
        if output.get("circuit") or output.get("meter")or output.get("branch_meter"):continue
        item,cap=limits[name]
        arm.update(duty="buffer:"+item,circuit=dict(read_belt=list(t),wire="green",mode="entire_belt_hold",
                                                    enable_if=[item,"<",cap]))
        applied[item]=cap
    if applied:
        p["belt_buffers"]=applied
        b.notes.append("限供重油时，低流量中间品按约一分钟用量和小批余量控制出料臂。保留主带连续流动。")


def finish(b, p, groups):
    if p.get("planet") == "fulgora" and not p.get("dedicated_lightning"):
        import lightning, tech as TE
        b.notes += lightning.add(b, p, TE.Tech(p.get("researched")))
    if p.get("planet") != "space-platform":
        import integrity
        _surplus_ammonia(b,p)
        if p.get("outlet_tanks"):
            import fluid_terminals
            fluid_terminals.attach(b,p,MIRROR)
        integrity.repair_power(b)
        coolant_control(b, p)
        _limit_slow_outputs(b,p)
        if p.get("parallel_sections", 1) > 1:
            import parallel_lines
            parallel_lines.expand(b, p, groups)
        integrity.check_wires(b)
    # a port whose item is produced inside the design is an internal connection, not something to feed
    made = {x["name"] for st in p["stages"] for x in P.R[st["recipe"]]["results"]}
    for x in b.ports:
        if x["kind"] == "input" and x["item"] in made and x["item"] not in p["base_inputs"]:
            x["kind"] = "connect"; x["note"] += " - this item is made by another module of this design: route its product belt here"
    for x in b.ports: x.pop("net", None)
    thermal = {}
    if p.get("planet") == "aquilo" and p.get("route_heat") and b.ents:
        import heating
        thermal = heating.add(b, p)
    bp = to_blueprint(b, p)
    order = sorted(range(len(b.ents)), key=lambda i: (geo.etype(b.ents[i]["name"]) not in geo.MACHINE_TYPES,
                                                       geo.etype(b.ents[i]["name"]) != "electric-pole", b.ents[i]["ty"], b.ents[i]["tx"]))
    place = [{"item": b.ents[i]["name"], "x": b.ents[i]["x"], "y": b.ents[i]["y"], "direction": b.ents[i]["d"],
              **({"recipe": b.ents[i]["recipe"]} if b.ents[i].get("recipe") else {}),
              **({"type": b.ents[i]["type"]} if b.ents[i].get("type") else {}),
              **({"replaces": b.ents[i]["replaces"]} if b.ents[i].get("replaces") else {}),
              **({"filters": b.ents[i]["filters"]} if b.ents[i].get("filters") else {}),
              **({"output_priority": b.ents[i]["output_priority"]} if b.ents[i].get("output_priority") else {}),
              **({"filter": b.ents[i]["filter"]} if b.ents[i].get("filter") else {}),
              **({"override_stack_size": b.ents[i]["override_stack_size"]} if b.ents[i].get("override_stack_size") else {}),
              **({"bar": b.ents[i]["bar"]} if b.ents[i].get("bar") else {}),
              **({k: b.ents[i][k] for k in ("meter", "arithmetic", "branch_meter", "duty") if k in b.ents[i]}),
              **({"circuit": _circ(b, b.ents[i]["circuit"])} if b.ents[i].get("circuit") else {})} for i in order]
    # Preserve the explicit pole graph on the manual placement path too.
    # Game auto-connections may skip a relay when a row has many neighbours.
    positions = {idx: e for idx, e in zip(order, place)}
    for i, j in b.wires:
        if i in positions and j in positions:
            positions[i].setdefault("copper_to", []).append([positions[j]["x"], positions[j]["y"]])
    xs = [e["tx"] for e in b.ents]; ys = [e["ty"] for e in b.ents]
    from collections import Counter
    return {**thermal, "blueprint": bp, "size": [max(xs) - min(xs) + 3, max(ys) - min(ys) + 3], "groups": groups,
            "ports": b.ports, "notes": b.notes, "materials": dict(Counter(e["name"] for e in b.ents)), "place": place,
            "coords": "tile coordinates relative to the design origin; place_blueprint centres the blueprint, so use 'place' for manual building"}


def _readers(b, c):
    """entity indexes a circuit setting reads: 'read' is one tile or a list of tiles (the network sums them)"""
    r = c.get("read") or c.get("read_belt")
    tiles = r if isinstance(r[0], (list, tuple)) else [r]
    return [b.occ[tuple(t)] for t in tiles]


def _circ(b, c):
    """a circuit setting for the place list: what to read (centres, same frame as x / y), wire colour, the condition"""
    js = _readers(b, c)
    return dict(c, read_at=[[b.ents[j]["x"], b.ents[j]["y"]] for j in js], read_kind=[geo.etype(b.ents[j]["name"]) for j in js])


def _condition(test):
    item, op, value = test
    signal = "virtual" if item.startswith("signal-") else "fluid" if P.is_fluid(item) else "item"
    return {"first_signal": {"type": signal, "name": item}, "constant": value,
            "comparator": {">=": "≥", "<=": "≤"}.get(op, op)}


def decider_conditions(c):
    """Emit one unit of the first signal for A and B, optionally also for C."""
    test = _condition(c["enable_if"])
    conditions = [test, dict(_condition(c["requires"]), compare_type="and")]
    if c.get("or_if"):
        conditions.append(dict(_condition(c["or_if"]), compare_type="or"))
    return {"conditions": conditions, "outputs": [{"signal": test["first_signal"], "copy_count_from_input": False}]}


def to_blueprint(b, p):
    ents = []
    for i, e in enumerate(b.ents):
        r = {"entity_number": i + 1, "name": e["name"], "position": {"x": e["x"], "y": e["y"]}}
        if e["d"]: r["direction"] = e["d"]
        if e.get("recipe"): r["recipe"] = e["recipe"]
        if e.get("type"): r["type"] = e["type"]
        if e.get("output_priority"): r["output_priority"] = e["output_priority"]
        if e.get("filter"): r["filter"] = {"name": e["filter"], "quality": "normal", "comparator": "="}
        if e.get("override_stack_size"): r["override_stack_size"] = e["override_stack_size"]
        if e.get("bar"): r["bar"] = e["bar"]          # a chest limited to its first n slots
        if e.get("filters"):
            r["use_filters"] = True; r["filter_mode"] = "whitelist"
            r["filters"] = [{"index": k + 1, "name": n, "quality": "normal", "comparator": "="} for k, n in enumerate(e["filters"])]
        ents.append(r)
    cwires = []
    for i, e in enumerate(b.ents):              # circuit: the arm acts on what another entity reads (learned: data/circuits.json)
        c = e.get("circuit")
        if not c: continue
        if e["name"] == "decider-combinator":
            ents[i]["control_behavior"] = {"decider_conditions": decider_conditions(c)}
        else:
            ents[i]["control_behavior"] = {"circuit_enabled": True, "circuit_condition": _condition(c["enable_if"])}
        col = 2 if c.get("wire") == "green" else 1
        prev = i
        for j in _readers(b, c):
            t = geo.etype(b.ents[j]["name"])
            if t == "transport-belt":
                ents[j]["control_behavior"] = {"circuit_enabled": False, "circuit_read_hand_contents": True,
                                               "circuit_contents_read_mode": {"pulse": 0, "hold": 1, "entire_belt_hold": 2}[c.get("mode", "hold")]}
            elif t in ("assembling-machine", "furnace"):
                ents[j]["control_behavior"] = {"read_contents": True, "include_in_crafting": True}
            else:
                ents[j].setdefault("control_behavior", {})
            # A decider reads on connectors 1/2 and emits its result on 3/4.
            wire = [prev + 1, col, j + 1, col + 2 if t == "decider-combinator" else col]
            if wire not in cwires and wire[2:] + wire[:2] not in cwires:
                cwires.append(wire)
            prev = j
    import meter
    meter.blueprint(b.ents, ents, cwires)
    if any(e.get("branch_meter") for e in b.ents):
        import branch_meter
        branch_meter.blueprint(b.ents, ents, cwires)
    item = p["target"]
    bp = {"blueprint": {"item": "blueprint", "label": f"faibuild {item} {p['per_min']}/min", "entities": ents,
                        "wires": [[a + 1, 5, c + 1, 5] for a, c in b.wires] + cwires,
                        "icons": [{"signal": {"type": "item", "name": item}, "index": 1}] if item in P.I else [],
                        "version": V21}}
    return "0" + base64.b64encode(zlib.compress(json.dumps(bp, separators=(",", ":")).encode(), 9)).decode()
