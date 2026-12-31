"""Main bus: the general structure players use from early game on.

Canonical frame (orient.py turns it to any direction / side): lanes flow SOUTH, the production units sit EAST.

    x:  -..  lanes (one item each), 2 free columns between lanes          |  units: rows of machines (compact.py),
         ||  ||  ::  ||                                                     furnace rows (layout.module),
         S=  ||  ::  ||   splitter on a lane, east output -> stub ------>  fluid rows (layout.fluid_module)
         ||  ||  =-------- junction pipe of a fluid lane -> pipe ------->  fluid header
         ||  ||  ::  v <-------------------------------------------------  product used by 2+ units = a NEW lane

Fluid lanes ('::') are pipe-to-ground pairs; a plain pipe shows only where a unit takes from it (its junctions), so
parallel lanes never touch (pipes that touch would mix). Taps cross other lanes underground (belts and pipes alike).

What goes on the bus (written into 'why'):
- every raw item / fluid the line takes from outside: one lane each, ONE input at its upstream end;
- every solid product used by two or more units; a product used by one unit goes there by a short belt / pipe;
- fluids made here (sulfuric acid, light oil ...) join their consumers as one local pipe network;
- 1-in-many-out products (copper cable, iron stick) never: machine-to-machine inside a row.
Needs underground belts + splitters (research 'logistics', red science only); without them -> compact layout + a note."""
import copy
import geo, plan as P, layout as L, compact as C, router as RT

N, E_, S_, W_ = 0, 4, 8, 12
PITCH = 3          # lane every 3 columns: lane, gap, gap
EAST = -8          # x of the east-most lane (units start at x=0, their stubs / B heads use x=-1..-3)
PTG_RUN = RT.PTG_MAX - 2


def design(p, belt=None, tech=None, tries=4, existing=None, mirror=False):
    """existing: the factory's bus in canonical design coordinates (orient.py converts from the world):
       {"lanes": [{"item", "x", "y_from", "y_to", "fluid": bool, "pipes": [[x, y]...]}], "blocked": [[x, y]...]}
    mirror: the result will be mirrored (orient.py) - fluid machines then take their pipes on the mirrored columns."""
    import tech as TE
    tech = tech or TE.Tech(p.get("researched"))
    belt = belt or p.get("belt", "transport-belt")
    L.TECH, L.MIRROR = tech, mirror
    ug, spl, _ = RT.UG.get(belt, RT.UG["transport-belt"])
    if not (tech.entity(ug) and tech.entity(spl)):
        d = C.design(p, belt=belt, tech=tech)
        d["notes"].append("bus: a main bus needs underground belts + splitters (research 'logistics', red science only) - "
                          "built the compact layout instead")
        return d
    why = []
    solid = [st for st in p["stages"] if C._solid(st)]
    other = [st for st in p["stages"] if not C._solid(st)]
    rows = C.arrange(dict(p, stages=solid), tech, why) if solid else []
    if rows is None:
        d = L.design(p, belt=belt); d["notes"].append("bus: 紧凑单元无法容纳所需设备，已采用常规行列布局。"); return d
    if other:
        why.append(f"bus: {[st['recipe'] for st in other]} use furnaces / fluids: built as regular rows for large, furnace or fluid machines, "
                   f"fed from the bus like the others")
    units = _order([("row", r) for r in rows] + [("mod", st) for st in other])
    b = L.Build()
    y, prev = 0, None
    for kind, u in units:
        n0 = len(b.ports)
        if kind == "row":
            info = C.build_row(b, u, y, belt, tech, why)
            top, bot, bottom = info["top"], info["bot"], info["bottom"]
        else:
            top, bot, bottom = _module(b, u, y, belt)
        for x in b.ports[n0:]:
            x["_unit"] = id(u)
            if kind == "mod" and x["kind"] == "input" and not x.get("fluid"):
                x["rate_per_s"] = u["belt_load"].get(x["item"], 0)
        if prev is not None: L.link(b, prev, top)
        prev = bot
        y = bottom + 5                         # room for the tap belts / pipes between units
    target = p["target"]
    # ---- solids: which go on the bus
    outs = {x["item"]: x for x in b.ports if x["kind"] == "output" and not x.get("fluid")}
    ins = [x for x in b.ports if x["kind"] == "input" and not x.get("fluid")]
    used = list(dict.fromkeys(x["item"] for x in ins))
    raw = [i for i in used if i not in outs or i in p["base_inputs"]]
    n_use = {i: len({x["_unit"] for x in ins if x["item"] == i}) for i in used}
    made = [i for i in outs if i in used and i != target and i not in raw]
    # A shared bus ending at a tap has no way to drain recycler
    # co-products. Use a source tree with a dedicated overflow instead.
    inter = [i for i in made if n_use[i] > 1 and P.line_surplus(p["stages"],i)<=0]
    local = [i for i in made if i not in inter]
    # ---- fluids
    fports = [x for x in b.ports if x.get("fluid")]
    made_f = {f for st in p["stages"] for f in st["fluids_out"]}
    fl_all = list(dict.fromkeys(x["item"] for x in fports))
    raw_f = [f for f in fl_all if f not in made_f and any(x["kind"] == "input" for x in fports if x["item"] == f)]
    local_f = [f for f in fl_all if f not in raw_f]
    out_lane = [target] if target in outs else []     # the product leaves on its own lane: a clear end to take it from
    lanes = raw + raw_f + inter + out_lane
    ex = {l["item"]: l for l in (existing or {}).get("lanes", [])}
    new = [it for it in lanes if it not in ex or it == target]
    ex.pop(target, None)
    lx = {it: ex[it]["x"] for it in lanes if it in ex}
    for k, it in enumerate(new):
        lx[it] = EAST - PITCH * (len(new) - 1 - k)
    if ex and new and min(lx[it] for it in new) <= max(l["x"] for l in ex.values()) + 2:
        raise ValueError(f"bus: no room between the existing bus and the units for {len(new)} new lanes {new}: "
                         f"put the origin at least {PITCH * len(new) + 3} tiles further from the bus")
    why.append(f"bus: lanes (far to near) {lanes}: raw {raw + raw_f} come from outside (one input each)"
               + (f"; {inter} are made here and used by several units, so they go on the bus too" if inter else "")
               + (f"; fluids {raw_f} run as pipe-to-ground lanes, a pipe only where a unit taps" if raw_f else "")
               + f"; lanes every {PITCH} tiles so taps cross the others underground")
    if ex:
        why.append(f"bus: the factory bus already carries {[it for it in lanes if it in ex]} - taps only"
                   + (f"; it lacks {new}: new lanes next to it" if new else ""))
    if out_lane:
        why.append(f"bus: the product {target} goes onto its own lane next to the bus and leaves at the lane's end, where nothing "
                   f"else is - so it can be taken away (a belt, a chest, the labs)")
    if local:
        why.append(f"bus: {local} each feed one unit: a short belt from the producer, not the bus")
    if local_f:
        why.append(f"bus: fluids made here {local_f}: one local pipe network from producers to consumers")
    ytop = -3
    span = {}
    for it in lanes:
        if it == target:
            y0 = outs[it]["belt_tile"][1] + 1; span[it] = (y0, max(y0, y) + 2); continue
        if it in raw_f:
            ys = [x["belt_tile"][1] for x in fports if x["item"] == it and x["kind"] == "input"]
        else:
            ys = [x["feed_from"][1] for x in ins if x["item"] == it]
        y0 = ytop if (it in raw or it in raw_f) else outs[it]["belt_tile"][1] + 1
        span[it] = (y0, max(ys) + 2)
    for t in (existing or {}).get("blocked", []):
        _dummy(b, t)
    lane_net = {}
    for it in lanes:
        y0, y1 = span[it]
        if it in ex:
            _existing_lane(b, ex[it], it, y0, y1, ytop, y, belt, lane_net)
            span[it] = (max(ex[it]["y_from"], y0 - 4), min(ex[it]["y_to"], y1 + 2))
            continue
        if it in raw_f:
            junc = sorted({x["belt_tile"][1] for x in fports if x["item"] == it and x["kind"] == "input"})
            lane_net[it] = _fluid_lane(b, it, lx[it], y0, junc)
            b.ports.append({"kind": "input", "item": it, "fluid": True, "belt_tile": [lx[it], y0], "feed_from": [lx[it], y0 - 1],
                            "net": sorted(lane_net[it]), "note": f"main bus lane of {it}: pipe {it} in from the north"})
            continue
        for yy in range(y0, y1 + 1):
            i = b.add(belt, lx[it], yy, S_); b.ents[i]["lane"] = it
        if it == target:
            b.ports.append({"kind": "output", "item": it, "belt_tile": [lx[it], y1], "flow": S_, "recipe": outs[it]["recipe"],
                            "note": f"{it} comes out at the south end of its own lane; nothing is in front of it"})
        if it in raw:
            b.ports.append({"kind": "input", "item": it, "belt_tile": [lx[it], y0], "feed_from": [lx[it], y0 - 1], "lane": "both",
                            "note": f"main bus lane of {it}: bring a belt of {it} in from the north"})
    key = lambda x: (x["item"], tuple(x["belt_tile"]), bool(x.get("fluid")))
    order = ([("out", it) for it in inter + out_lane] + [("local", it) for it in local] +
             [("ftap", key(x)) for x in fports if x["item"] in raw_f and x["kind"] == "input"] +
             [("fnet", f) for f in local_f] +
             [("tap", key(x)) for x in ins if x["item"] in lx])
    best = None
    for _ in range(tries):
        bb = copy.deepcopy(b)
        failed, notes = _connect(bb, p, order, lx, copy.deepcopy(lane_net), belt, tech)
        if best is None or len(failed) < len(best[1]): best = (bb, failed, notes)
        if not failed: break
        order = [o for o in order if o in failed] + [o for o in order if o not in failed]
    b, failed, notes = best
    b.notes += notes
    for x in b.ports: x.pop("_unit", None)
    metered={}
    if not failed and (existing or {}).get("metered_items"):
        import branch_meter
        metered=branch_meter.add(b,p,set(existing["metered_items"])&set(ex),tech)
    _drop_existing(b)
    d = L.finish(b, p, [{"stages": [s["recipe"] for s in u["seq"]] if k == "row" else [u["recipe"]]} for k, u in units])
    if metered:d["branch_meters"]=metered
    d["bus"] = {"lanes": [{"item": it, "x": lx[it], "y_from": span[it][0], "y_to": span[it][1], "flow": "south",
                           "fluid": it in raw_f or bool(ex.get(it, {}).get("fluid")),
                           "source": "existing bus" if it in ex else "outside" if it in raw + raw_f else "made here"} for it in lanes]}
    if ex:
        d["notes"].append("bus: entries marked 'replaces' go ON a belt of the existing bus (a splitter: fast-replace it, or mine "
                          "the belt first); build with 'place' - the blueprint string only holds the new part")
    d["why"] = p.get("why", []) + why
    return d


# ---------------------------------------------------------------- units
def _order(units):
    """producers first"""
    def prods(k, u):
        if k == "row": return {u["root"]["products"][0]}
        return set(u["products"]) | set(u["fluids_out"])
    def needs(k, u):
        if k == "row": return {x for d in u["need"] for x in d}
        return set(u["inputs"]) | set(u["fluids_in"])
    out, seen = [], set()
    def visit(i):
        if i in seen: return
        seen.add(i)
        for j, (k, u) in enumerate(units):
            if j != i and prods(k, u) & needs(*units[i]): visit(j)
        out.append(units[i])
    for i in range(len(units)): visit(i)
    return out


def _module(b, st, y, belt):
    """furnace / fluid steps: the regular row modules (layout.py), product belt leaving west like the compact rows"""
    if st["machine"] == "recycler":
        info = L.recycler_module(b, st, y, belt)
        return info["poles"]["top"], info["poles"]["bot"], info["last_row"] + 1
    if st["fluids_in"] or st["fluids_out"] or any(x.get("type") == "fluid" for x in P.R[st["recipe"]]["results"]):
        info = L.fluid_module(b, st, y, belt)
        prods = [x["name"] for x in P.R[st["recipe"]]["results"] if x.get("type") != "fluid"]
        bottom = info["last_row"]
    else:
        s, _ = geo.size(st["machine"])
        a, bb = L.input_lanes(st)
        info = L.module(b, st, y, max(st["machines"] * s, 3), +1, a, bb, belt)
        prods = st["products"]
        bottom = info["o_row"] + (2 if info["has_B"] else 0)
    for it in prods:
        b.ports.append({"kind": "output", "item": it, "belt_tile": info["o_end"], "recipe": st["recipe"], "flow": W_,
                        "note": f"{it} comes out at the west end of the product belt"})
    return info["poles"]["top"], info["poles"]["bot"], bottom + 1


# ---------------------------------------------------------------- lanes
def _fluid_lane(b, it, x, y0, junc):
    """plain pipe at the top (input) and at every junction row, pipe-to-ground pairs in between"""
    ids = set()
    def pipe(yy):
        i = b.add("pipe", x, yy); b.ents[i]["lane"] = it; ids.add(i)
    def ptg(yy, d):
        i = b.add("pipe-to-ground", x, yy, d); b.ents[i]["lane"] = it; ids.add(i)
    rows = [y0] + [j for j in junc if j > y0]
    pipe(y0)
    for ya, yb in zip(rows, rows[1:]):
        while yb - ya - 1 > 2:
            e = ya + 1; o = min(yb - 1, e + 1 + PTG_RUN)
            ptg(e, N); ptg(o, S_)                 # the open side faces the pipe it connects to
            if o == yb - 1: break
            pipe(o + 1); ya = o + 1
        else:
            for yy in range(ya + 1, yb): pipe(yy)
        pipe(yb)
    return ids


def _existing_lane(b, l, it, y0, y1, ytop, ybot, belt, lane_net):
    if l["y_from"] > y0 or l["y_to"] < y1:
        b.notes.append(f"bus: the existing {it} lane runs y={l['y_from']}..{l['y_to']} but the units need it over y={y0}..{y1}: extend it")
    lo, hi = max(l["y_from"], ytop - 25), min(l["y_to"], ybot + 25)     # all of it beside the design is an obstacle
    if l.get("fluid"):
        pipes = {tuple(t) for t in l.get("pipes", [])}
        lane_net[it] = set()
        for yy in range(lo, hi + 1):
            if (l["x"], yy) in pipes:
                i = b.add("pipe", l["x"], yy); b.ents[i].update(lane=it, existing=True); lane_net[it].add(i)
            else:
                _dummy(b, (l["x"], yy))
        if not lane_net[it]:
            b.notes.append(f"bus: the existing {it} lane has no plain pipe near the units to tap (list them in 'pipes')")
        return
    for yy in range(lo, hi + 1):
        i = b.add(belt, l["x"], yy, S_); b.ents[i].update(lane=it, existing=True)


def _dummy(b, t):
    if tuple(t) in b.occ: return
    b.ents.append({"name": "_existing", "tx": t[0], "ty": t[1], "d": 0, "x": t[0] + .5, "y": t[1] + .5, "existing": True})
    b.occ[tuple(t)] = len(b.ents) - 1


def _drop_existing(b):
    """the existing bus is only an obstacle / tap source: it is not part of what gets built"""
    keep = [i for i, e in enumerate(b.ents) if not e.get("existing")]
    m = {o: n for n, o in enumerate(keep)}
    b.ents = [b.ents[i] for i in keep]
    b.wires = [(m[a], m[c]) for a, c in b.wires]
    b.occ = {t: m[i] for t, i in b.occ.items() if i in m}
    for x in b.ports:
        if "net" in x: x["net"] = [m[i] for i in x["net"] if i in m]


# ---------------------------------------------------------------- routing
def _find(b, ref):
    item, tile, fluid = ref
    return next((x for x in b.ports if x["kind"] == "input" and x["item"] == item and tuple(x["belt_tile"]) == tile
                 and bool(x.get("fluid")) == fluid), None)


def _connect(b, p, order, lx, lane_net, belt, tech):
    r = RT.Router(b, belt, tech)
    failed = []
    for kind, ref in order:
        n0 = len(r.notes)
        if kind == "out":
            port = next((x for x in b.ports if x["kind"] == "output" and not x.get("fluid") and x["item"] == ref), None)
            ok = port is not None and _output(r, port, lx[ref])
        elif kind == "local":
            src = next((x for x in b.ports if x["kind"] == "output" and not x.get("fluid") and x["item"] == ref), None)
            sinks = [x for x in b.ports if x["kind"] == "input" and not x.get("fluid") and x["item"] == ref]
            ok = src is not None and bool(sinks) and r.belt_tree(ref, ("port", src), sinks) and len(r.notes) == n0
            if ok:
                excess=P.line_surplus(p["stages"],ref)
                if excess>0:ok=r.overflow(ref,excess*60)
        elif kind == "ftap":
            port = _find(b, ref)
            ok = port is None or _ftap(r, port, lane_net[ref[0]])
        elif kind == "fnet":
            ok = _fnet(r, p, ref)
        else:
            port = _find(b, ref)
            ok = port is None or _tap(r, port, ref[0])
        if not ok: failed.append((kind, ref))
    r.limit_branches()
    return failed, r.notes


def _output(r, port, x):
    """a unit's product belt -> the top of its lane (the lane starts one tile below the product belt)"""
    b = r.b
    r.refresh(keep_ports={id(port)})
    st = RT.add(tuple(port["belt_tile"]), port["flow"])
    goal = (x, port["belt_tile"][1])
    if not r.belt_ok(goal): r.notes.append(f"bus: {port['item']}: the top of its lane is taken"); return False
    res = _astar(r, [(st, port["flow"], 0, None)], {goal: S_})
    if res is None:
        r.notes.append(f"bus: {port['item']}: no belt from its unit onto the bus - route it from {port['belt_tile']} yourself"); return False
    r.lay_belt(res[1], S_)
    b.ports.remove(port)
    return True


def _tap(r, port, item):
    """a splitter on the lane, its east output belt to the unit's input stub"""
    b = r.b
    r.refresh(keep_ports={id(port)})
    stub = tuple(port["belt_tile"]); gd = b.ents[b.occ[stub]]["d"]
    goals = {}
    for v in (RT.opp(gd), (gd + 4) % 16, (gd + 12) % 16):
        g = RT.add(stub, v)
        if r.belt_ok(g) or (g == tuple(port.get("feed_from", ())) and g not in b.occ):
            goals[g] = RT.opp(v)
    starts = []
    for i, e in enumerate(b.ents):
        if e.get("lane") != item or e["name"] != r.belt: continue
        t = (e["tx"], e["ty"])
        up, dn = b.occ.get((t[0], t[1] - 1)), b.occ.get((t[0], t[1] + 1))
        if up is None or dn is None or b.ents[up].get("lane") != item or b.ents[dn].get("lane") != item: continue
        if b.ents[up]["name"] != r.belt or b.ents[dn]["name"] != r.belt: continue
        q = (t[0] + 1, t[1]); qn = (q[0], q[1] + 1); qb = (q[0], q[1] - 1)
        if not (r.free(q) and q not in r.arm and r.belt_ok(qn)): continue
        if qb in b.occ and geo.etype(b.ents[b.occ[qb]]["name"]) in geo.BELT_TYPES: continue
        starts.append((qn, S_, 3, (t, q, S_)))
    if not starts or not goals:
        r.notes.append(f"bus: {item}: no room for a tap to the port at {stub} - feed it there yourself"); return False
    res = _astar(r, starts, goals)
    if res is None:
        r.notes.append(f"bus: {item}: no belt from the bus to the port at {stub} - feed it there yourself"); return False
    tag, path = res
    t, q, d = tag
    i = b.occ[t]; e = b.ents[i]
    if e.pop("existing", None): e["replaces"] = e["name"]     # a splitter put into the factory's own bus
    w, hh = geo.size(r.splitter, d)
    e.update({"name": r.splitter, "tx": min(t[0], q[0]), "ty": min(t[1], q[1]), "d": d})
    e["x"], e["y"] = e["tx"] + w / 2, e["ty"] + hh / 2
    b.occ[q] = i
    r.spurs.append((port, r.lay_belt(path, goals[path[-1][0]])))
    b.ports.remove(port)
    return True


def _ftap(r, port, net):
    """a pipe from a junction of the fluid lane to the unit's header (pipe-to-ground under the other lanes)"""
    b = r.b
    r.refresh(keep_ports={id(port)})
    tgt = set(port["net"])
    r.block = set()
    path = None
    for _ in range(6):
        path = r.astar_pipe(net, tgt)
        if path is None: break
        dup = r.self_cross(path)
        if not dup: break
        r.block |= dup; path = None
    if path is None:
        r.notes.append(f"bus: {port['item']}: no pipe from the bus to the header at {port['belt_tile']} - pipe it there yourself"); return False
    net |= tgt | r.lay_pipe(path)
    b.ports.remove(port)
    return True


def _fnet(r, p, fl):
    """a fluid made here: one network from producers to consumers (router.fluid_net), drained where it must be"""
    b = r.b
    ps = [x for x in b.ports if x.get("fluid") and x["item"] == fl]
    if len(ps) < 2: return True                 # a single header stays a port
    want_out = fl == p["target"] or P.line_surplus(p["stages"], fl) > 0
    n0 = len(r.notes)
    return r.fluid_net(fl, ps, False, want_out) and len(r.notes) == n0


def _astar(r, starts, goals):
    r.block = set()
    for _ in range(6):
        tag, path = r.astar_belt(starts, goals)
        if path is None: return None
        dup = r.self_cross(path)
        if tag is not None and tag[1] in r.path_tiles(path): dup.add(tag[1])
        if not dup: return tag, path
        r.block |= dup
    return None
