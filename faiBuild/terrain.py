"""Fit a design into the ground the player really has.

area (world tiles): {"origin": [x0, y0], "rows": ["..~~....", "...#....", ...], "inputs": [...], "outputs": [...]}
  zones, one letter per tile - what faibuild may do there:
    '.'  free ground: build
    'C'  clearable: something stands there that may be demolished and rebuilt - build, and list it in "clear"
    'I'  free ground where belts may come in from outside (when no "inputs" are given)
    'M'  an existing line that may be MODIFIED (only an extension of that line touches it - extend.py)
    'R'  reference only: read it, never touch it (stations, other lines, the bus ...)
    'A'  reserved pedestrian / maintenance corridor
    '~' water, '#' cliff / rock / crack, anything else: not buildable
  or {"tiles": [[x, y], ...]} = the buildable tiles.
  inputs:  [{"item": "iron-plate", "tile": [x, y], "dir": "east"}] - the CALLER says where each item arrives (a belt on
           that tile flowing that way, or the end of the caller's belt pointing there); faibuild routes from there
  outputs: [{"item": "inserter", "tile": [x, y], "dir": "north"}] - where the product must leave (a belt on that tile
           flowing that way); faibuild routes its product belt to it
  faibuild adapts to the factory it is given; the factory never has to adapt to faibuild's ports.

A design is made in the canonical frame (fb.make); here every way to lay it down is tried: 8 orientations (4 turns,
mirrored or not - a mirrored design is made again, fluid machines need to know) x every position, and the layout
variants (rows / compact / bus; Gleba: its loop). A placement counts only if EVERY tile an entity covers is buildable,
and every input port's feed tile and every output port's exit tile too (a belt has to reach them). A smaller design
that sticks out of the area does not fit - the extra ground is not there or belongs to something else.
Among the placements that fit, the one that leaves the rest of the area in one piece is taken: it hugs the area's
edges (most of its border touches blocked ground). If nothing fits at the rate asked, the highest rate that fits is
searched (the area decides the rate)."""
import math
import geo, orient as O

FLOWS = ("south", "north", "east", "west")
PERP = {"south": ("east", "west"), "north": ("east", "west"), "east": ("north", "south"), "west": ("north", "south")}


def parse(area):
    """-> set of buildable world tiles"""
    if area is None: return None
    if isinstance(area, (set, frozenset)): return set(area)
    if "tiles" in area: return {tuple(t) for t in area["tiles"]}
    x0, y0 = area.get("origin", [0, 0])
    return {(x0 + i, y0 + j) for j, row in enumerate(area["rows"]) for i, c in enumerate(row) if c in BUILD}


BUILD = ".CI"
DIRS = {"north": 0, "east": 4, "south": 8, "west": 12}


def zone(area, t):
    if not area or "rows" not in area: return "."
    x0, y0 = area.get("origin", [0, 0]); i, j = t[0] - x0, t[1] - y0
    rows = area["rows"]
    return rows[j][i] if 0 <= j < len(rows) and 0 <= i < len(rows[j]) else " "


def to_clear(area, d):
    """tiles of zone 'C' the design covers: demolish what stands there first"""
    out = set()
    for e in d.get("place", []):
        dd = DIRS.get(e["direction"], e["direction"]) if isinstance(e["direction"], str) else e["direction"]
        for t in geo.tiles({"n": e["item"], "x": e["x"], "y": e["y"], "d": dd}):
            if zone(area, t) == "C": out.add(t)
    return sorted(out)


def blocked_from(area, existing_place):
    """buildable tiles minus what an existing line already covers"""
    m = parse(area)
    for e in existing_place or []:
        for t in geo.tiles({"n": e["item"], "x": e["x"], "y": e["y"], "d": DIRS.get(e.get("direction"),e.get("direction",0))}):
            m.discard(t)
    return m


def need_tiles(d):
    """canonical tiles the design needs: every entity tile + port feed / exit tiles"""
    occ, extra = set(), set()
    for e in d.get("place", []):
        occ |= set(geo.tiles({"n": e["item"], "x": e["x"], "y": e["y"], "d": e["direction"] if isinstance(e["direction"], int) else 0}))
    for p in d.get("ports", []):
        if "feed_from" in p: extra.add(tuple(p["feed_from"]))
        elif p["kind"] == "output" and isinstance(p.get("flow"), int):
            v = geo.VEC[p["flow"]]; t = p["belt_tile"]
            extra.add((t[0] + v[0], t[1] + v[1]))
    return occ, extra - occ


def frames(mirrored):
    for f in FLOWS:
        for s in PERP[f]:
            fr = O.Frame(f, s)
            if fr.mirrored == mirrored: yield f, s


def place(d, mask, mirrored=False):
    """best placement of canonical design d in mask: (score, flow, side, origin) or None"""
    occ, extra = need_tiles(d)
    if not occ: return None
    if not mask: return None
    import site_grid
    grid=site_grid.Grid(mask)
    step=2 if any(e['item'] in ('cargo-landing-pad','cargo-bay') for e in d['place']) else 1
    best=None
    for f,s in frames(mirrored):
        fr=O.Frame(f,s)
        footprint={tuple(fr.tile(t)) for t in occ}
        needed=footprint|{tuple(fr.tile(t)) for t in extra}
        result=grid.best(footprint,needed,step=step)
        if result is None:
            continue
        (boundary,travel),offset=result
        score=(-boundary,-travel)
        if best is None or score>best[0]:
            best=(score,f,s,offset)
    return best


def fit(make, mask, rate, variants, min_rate=None):
    """make(rate, variant, mirror) -> (p, d canonical). Tries every variant / orientation; if nothing fits at `rate`,
    the highest rate that fits (down to min_rate). Returns (p, d world, report)"""
    tried = []

    def at(r):
        best = None
        for v in variants:
            for mir in (False, True):
                if v=="packed" and (best is not None or mir):
                    continue
                try:
                    p, d = make(r, v, mir)
                except Exception as ex:
                    tried.append(f"{v}{' mirrored' if mir else ''}: {type(ex).__name__} {ex}"); continue
                if not d.get("place"): continue
                import integrity
                checks=integrity.check(d,p)
                if not checks["ok"]:
                    tried.append(f"{v} @ {r}/min "+str([e.get("code") for e in checks["issues"]][:5]))
                    continue
                if d.get("world"):            # packed: already laid into the mask
                    if mir: continue
                    sz = d.get("size")
                    bad = len(d.get("failed", []))
                    if bad:
                        tried.append(f"{v} {sz[0]}x{sz[1]} @ {r}/min: {bad} connection(s) not routed")
                        continue
                    pl = ((-10 ** 6, 0), None, None, None)      # whole designs are preferred when they fit
                else:
                    pl = place(d, mask, mir)
                sz = d.get("size")
                tried.append(f"{v}{' mirrored' if mir else ''} {sz[0]}x{sz[1]} @ {r}/min: {'fits' if pl else 'does not fit'}")
                if pl and (best is None or pl[0] > best[0]):
                    best = (pl[0], p, d, v, mir, pl)
        return best

    r = rate
    best = at(r)
    if best is None and rate:
        lo, hi = (min_rate or rate / 64), rate
        while hi - lo > max(0.02 * rate, 0.05):
            mid = (lo + hi) / 2
            b2 = at(mid)
            if b2: best, lo = (b2, mid)[0], mid
            else: hi = mid
        if best is None and lo < rate:
            best=at(lo)
        if best: r = lo
    if best is None:
        return None, None, {"fits": False, "tried": tried[-12:],
                            "note": "nothing fits this area, even at a much lower rate - a bigger / less broken area is needed"}
    _, p, d, v, mir, (score, f, s, o) = best
    if not d.get("world"):
        fr = O.Frame(f, s, o)
        O.apply(fr, d)
    else:                       # same port fields as an oriented design: belt / feed_from at tile centres
        for x in d.get("ports", []):
            bt = x.pop("belt_tile")
            x["pipe" if x.get("fluid") else "belt"] = [bt[0] + .5, bt[1] + .5]
            if "feed_from" in x: x["feed_from"] = [x["feed_from"][0] + .5, x["feed_from"][1] + .5]
    rep = {"fits": True, "rate": p.get("per_min", r), "asked_rate": rate, "variant": v, "tried": tried[-12:]}
    if not d.get("world"):
        rep.update(bus_flow=f, units_side=s, origin=list(o), edge_contact=score[0])
    if rate and r < rate - 1e-9:
        rep["note"] = f"未找到满足 {rate}/分的可行布局，已试排出 {rep['rate']}/分的版本。"
    # double-check in world tiles
    bad = [t for e in d["place"] for t in geo.tiles({"n": e["item"], "x": e["x"], "y": e["y"], "d": e["direction"]}) if t not in mask]
    if bad: raise AssertionError(f"site.fit placed tiles outside the area: {bad[:5]}")
    return p, d, rep


def show(mask, d=None):
    """ASCII picture: '.' free ground, ' ' not buildable, letters = the design"""
    g = {}
    for e in (d or {}).get("place", []):
        for t in geo.tiles({"n": e["item"], "x": e["x"], "y": e["y"], "d": e["direction"]}):
            g[t] = (e["item"][0].upper() if geo.etype(e["item"]) in geo.MACHINE_TYPES else
                    "=" if "belt" in e["item"] or "splitter" in e["item"] else "i" if "inserter" in e["item"] else
                    "p" if "pole" in e["item"] else "+" if "pipe" in e["item"] else "o")
    ts = set(mask) | set(g)
    xs = [t[0] for t in ts]; ys = [t[1] for t in ts]
    return "\n".join("".join(g.get((x, y), "." if (x, y) in mask else " ") for x in range(min(xs), max(xs) + 1))
                     for y in range(min(ys), max(ys) + 1))


# ------------------------------------------------------------------ packed: modules placed one by one around obstacles
def entries(area, mask):
    """where belts may come in from outside: tiles marked 'I' in the rows, else every buildable tile on the area's
    outer box edge (pointing inward)"""
    out = []
    if area and area.get("inputs"):          # the caller's belts: {item: [(tile, flow)]}
        per = {}
        for q in area["inputs"]:
            per.setdefault(q["item"], []).append((tuple(q["tile"]), DIRS.get(q["dir"], q["dir"])))
        return per
    if area and "rows" in area:
        x0, y0 = area.get("origin", [0, 0])
        for j, row in enumerate(area["rows"]):
            for i, c in enumerate(row):
                if c == "I":
                    t = (x0 + i, y0 + j)
                    for v, (u, w) in geo.VEC.items():
                        if isinstance(v, int) and (t[0] - u, t[1] - w) not in mask: out.append((t, v))
    if out: return out
    xs = [t[0] for t in mask]; ys = [t[1] for t in mask]
    if not mask: return out
    left,right,top,bottom=min(xs),max(xs),min(ys),max(ys)
    for t in sorted(mask):
        if t[0] == left: out.append((t, 4))
        if t[0] == right: out.append((t, 12))
        if t[1] == top: out.append((t, 8))
        if t[1] == bottom: out.append((t, 0))
    return out


def _rot_cell(t, k):
    x, y = t
    for _ in range(k % 4): x, y = -y - 1, x
    return (x, y)


def _modules(b, groups):
    """split a build_only rows layout into its groups: [{ents, ports, wires}] in the group's own tiles"""
    ys = sorted(g["y"] for g in groups) + [10 ** 6]
    # a group starts one row above its first belt: the side-load stubs of its north lane sit in the gap row
    gi = lambda y: max(k for k in range(len(groups)) if ys[k] - 1 <= y) if y >= ys[0] - 1 else 0
    mods = [{"ents": [], "ports": [], "wires": [], "idx": {}} for _ in groups]
    for i, e in enumerate(b.ents):
        m = mods[gi(e["ty"])]; m["idx"][i] = len(m["ents"]); m["ents"].append(dict(e))
    for pt in b.ports:
        mods[gi(pt["belt_tile"][1])]["ports"].append(dict(pt))
    for a, c in b.wires:
        for m in mods:
            if a in m["idx"] and c in m["idx"]: m["wires"].append((m["idx"][a], m["idx"][c]))
    for m, g in zip(mods, groups): m["stages"] = g.get("stages", [])
    return [m for m in mods if m["ents"]]


def _turned(m, k):
    """module m turned k quarter turns clockwise, shifted to start at (0, 0): (ents, ports, tiles)"""
    ents, tiles = [], set()
    for e in m["ents"]:
        w, h = geo.size(e["name"], e["d"])
        cells = [_rot_cell((e["tx"] + i, e["ty"] + j), k) for i in range(w) for j in range(h)]
        ne = dict(e, tx=min(c[0] for c in cells), ty=min(c[1] for c in cells), d=(e["d"] + 4 * k) % 16)
        if e.get("circuit") and e["circuit"].get("read"):
            rd = e["circuit"]["read"]
            rd = [list(_rot_cell(tuple(q), k)) for q in rd] if isinstance(rd[0], list) else list(_rot_cell(tuple(rd), k))
            ne["circuit"] = dict(e["circuit"], read=rd)
        ents.append(ne); tiles |= set(cells)
    ports = []
    for pt in m["ports"]:
        q = dict(pt, belt_tile=list(_rot_cell(tuple(pt["belt_tile"]), k)))
        if "feed_from" in pt: q["feed_from"] = list(_rot_cell(tuple(pt["feed_from"]), k))
        if isinstance(pt.get("flow"), int): q["flow"] = (pt["flow"] + 4 * k) % 16
        ports.append(q)
    x0 = min(t[0] for t in tiles); y0 = min(t[1] for t in tiles)
    sh = lambda t: (t[0] - x0, t[1] - y0)
    for e in ents:
        e["tx"] -= x0; e["ty"] -= y0
        if e.get("circuit") and e["circuit"].get("read"):
            rd = e["circuit"]["read"]
            e["circuit"]["read"] = [list(sh(q)) for q in rd] if isinstance(rd[0], list) else list(sh(rd))
    for q in ports:
        q["belt_tile"] = list(sh(q["belt_tile"]))
        if "feed_from" in q: q["feed_from"] = list(sh(q["feed_from"]))
    return ents, ports, {sh(t) for t in tiles}


def packed(p, mask, belt, area=None, margin=2, post=None, route_extra=(), anchors=(), prebuilt=None, pre=None):
    """the rows layout's groups placed one by one into the mask (4 turns each), then joined by the router's belts
    (A*, undergrounds over cracks) and relay poles. Returns a WORLD design or raises ValueError if a group finds no
    room."""
    import layout as L, router
    if prebuilt:              # a layout made elsewhere (a Gleba loop): placed as one block, turned as needed
        import tech as TE
        b0, groups = prebuilt; L.TECH = TE.Tech(p.get("researched"))
    else:
        b0, groups = L.design(p, belt=belt, bus=False, build_only=True)
    mods = _modules(b0, groups)
    ent = entries(area, mask)
    if isinstance(ent,dict):
        default=entries(dict(area,inputs=[]),mask)
        for item in p["base_inputs"]:
            ent.setdefault(item,default)
    fixed = {}                                     # (item, port kind that meets it) -> caller tiles
    for q in (area or {}).get("inputs", []):
        for kk in ("input", "connect"): fixed.setdefault((q["item"], kk), []).append(tuple(q["tile"]))
    for q in (area or {}).get("outputs", []):
        fixed.setdefault((q["item"], "output"), []).append(tuple(q["tile"]))
    taken = set()                                  # tiles of placed groups
    near = set()                                   # their margin ring + the caller's belt ends (never built over)
    for q in (area or {}).get("inputs", []) + (area or {}).get("outputs", []):
        t = tuple(q["tile"]); v = geo.VEC[DIRS.get(q["dir"], q["dir"])]
        for k in range(-1, 3): near.add((t[0] + k * v[0], t[1] + k * v[1]))
    placed = []                                    # (module, ents, ports, offset)
    xs = [t[0] for t in mask]; ys = [t[1] for t in mask]
    import site_grid
    for m in mods:
        grid=site_grid.Grid(mask,near,taken,margin)
        best = None
        for k in range(4):
            ents, ports, tiles = _turned(m, k)
            need = set(tiles) | {tuple(q["feed_from"]) for q in ports if "feed_from" in q}
            for q in ports:            # an output's belt continues one tile past its end: that tile must be ground too
                if q["kind"] == "output" and isinstance(q.get("flow"), int):
                    v = geo.VEC[q["flow"]]; need.add((q["belt_tile"][0] + v[0], q["belt_tile"][1] + v[1]))
            links=[]
            for q in ports:
                mates=[(r["belt_tile"][0]+off[0],r["belt_tile"][1]+off[1])
                       for _,_,prior,off in placed for r in prior
                       if r["item"]==q["item"] and r["kind"]!=q["kind"]]
                mates+=fixed.get((q["item"],q["kind"]),[])
                if mates: links.append((q["belt_tile"],mates))
            result=grid.best(tiles,need,links)
            if result is not None and (best is None or result[0]<best[0]):
                best=(result[0],k,ents,ports,tiles,result[1])
        if best is None:
            raise ValueError(f"no room for the group {m['stages']} anywhere in the area")
        _, k, ents, ports, tiles, (ox, oy) = best
        taken |= {(a + ox, c + oy) for (a, c) in tiles}
        near |= {(a + ox + u, c + oy + v) for (a, c) in tiles for u in (-1, 0, 1) for v in (-1, 0, 1)} - taken
        placed.append((m, ents, ports, (ox, oy)))
    # ---- one world build
    b = L.Build()
    b.pinned={tuple(q["tile"]):q["item"] for key in ("inputs","outputs") for q in (area or {}).get(key,[])
              if not q.get("candidate")}
    poles_of = []
    for m, ents, ports, (ox, oy) in placed:
        ids = []
        for e in ents:
            kw = {kk: v for kk, v in e.items() if kk not in ("name", "tx", "ty", "d", "x", "y")}
            if kw.get("circuit") and kw["circuit"].get("read"):
                rd = kw["circuit"]["read"]
                kw["circuit"] = dict(kw["circuit"], read=[[q[0] + ox, q[1] + oy] for q in rd] if isinstance(rd[0], list) else [rd[0] + ox, rd[1] + oy])
            ids.append(b.add(e["name"], e["tx"] + ox, e["ty"] + oy, e["d"], **kw))
        for a, c in m["wires"]: b.wires.append((ids[a], ids[c]))
        for q in ports:
            q["belt_tile"] = [q["belt_tile"][0] + ox, q["belt_tile"][1] + oy]
            if "feed_from" in q: q["feed_from"] = [q["feed_from"][0] + ox, q["feed_from"][1] + oy]
            if q.get("net"):
                q["net"]=[ids[m["idx"][i]] for i in q["net"] if i in m["idx"]]
            b.ports.append(q)
        poles_of.append([i for i in ids if geo.etype(b.ents[i]["name"]) == "electric-pole"])
    box = (min(xs), min(ys), max(xs), max(ys))
    # belts may also run through route_extra (free tiles of an existing line that may be changed - zone 'M')
    rx = set(route_extra)
    if rx:
        box = (min(box[0], min(t[0] for t in rx)), min(box[1], min(t[1] for t in rx)),
               max(box[2], max(t[0] for t in rx)), max(box[3], max(t[1] for t in rx)))
    b.forbid = {(x, y) for x in range(box[0] - 1, box[2] + 2) for y in range(box[1] - 1, box[3] + 2)} - set(mask) - rx
    b.box, b.entries = box, ent
    # the caller's outputs first: the product belt claims its way out before the input belts fill the ground
    notes = pre(b, poles_of) or [] if pre else []      # extend.py tap-only: the tap arm + its belt is the product port
    notes += _outputs(b, p, belt, area, L.TECH)
    notes += router.connect(b, p, belt, tech=L.TECH)
    for key,kind in (("inputs","input"),("outputs","output")):
        for q in (area or {}).get(key,[]):
            if not L.P.is_fluid(q["item"]): continue
            ports=[t for t in b.ports if t.get("fluid") and t["kind"]==kind and t["item"]==q["item"]]
            v=DIRS.get(q["dir"],q["dir"])
            if len(ports)!=1 or not _pipe_output(b,ports[0],tuple(q["tile"]),v if kind=="output" else router.opp(v),belt,L.TECH):
                notes.append(f"{kind} {q['item']}: no pipe path to {q['tile']}")
    if post: notes += post(b, poles_of) or []         # extend.py: tap arms on the existing line
    anc = []                                          # existing poles: the new part joins their network first
    for e in anchors:
        w, h = geo.size(e["item"], 0)
        tx, ty = math.floor(e["x"] - w / 2 + .001), math.floor(e["y"] - h / 2 + .001)
        anc.append(len(b.ents))
        b.ents.append({"name": e["item"], "tx": tx, "ty": ty, "d": 0, "x": e["x"], "y": e["y"], "anchor": True})
    notes += _power(b, ([anc] if anc else []) + poles_of, set(mask) | rx)
    to_existing = []
    if anc:                                           # take the anchors out again: they are not part of the new build
        keep = [i for i in range(len(b.ents)) if i not in set(anc)]
        idx = {o: n for n, o in enumerate(keep)}
        for a_, c_ in b.wires:
            if a_ in anc or c_ in anc:
                nw, ol = (c_, a_) if a_ in anc else (a_, c_)
                to_existing.append({"new_pole": [b.ents[nw]["x"], b.ents[nw]["y"]], "existing_pole": [b.ents[ol]["x"], b.ents[ol]["y"]]})
        b.wires = [(idx[a_], idx[c_]) for a_, c_ in b.wires if a_ in idx and c_ in idx]
        b.ents = [b.ents[i] for i in keep]
        b.occ = {t: idx[i] for t, i in b.occ.items() if i in idx}
        b.external_links=to_existing
    d = L.finish(b, p, [{"stages": m["stages"]} for m, *_ in placed])
    d["notes"] = list(d.get("notes", [])) + [n for n in notes if n not in d.get("notes", [])]
    d["world"] = True
    if anchors: d["wire_to_existing"] = to_existing
    d["failed"] = [n for n in notes if " no " in n]
    return d


def _power(b, groups, mask, reach=7.0):
    """join the groups' pole networks: a wire when two poles are close, else relay poles on free tiles - a pole may
    stand anywhere free within wire reach of the last one (wires pass over belts and machines)"""
    import heapq
    pos = lambda i: (b.ents[i]["x"], b.ents[i]["y"])
    dist = lambda p_, q_: ((p_[0] - q_[0]) ** 2 + (p_[1] - q_[1]) ** 2) ** 0.5
    groups = [g for g in groups if g]
    if not groups: return []
    done, notes = list(groups[0]), []
    free = set(mask)-set(b.occ)-set(getattr(b,"pinned",{}))
    for q in b.ports:
        if "feed_from" in q: free.discard(tuple(q["feed_from"]))
        if q.get("kind")=="output" and isinstance(q.get("flow"),int):
            dx,dy=geo.VEC[q["flow"]]
            x,y=q["belt_tile"]
            free.discard((x+dx,y+dy))
    radius=math.ceil(reach)
    for g in groups[1:]:
        a, c = min(((a, c) for a in done for c in g), key=lambda ac: dist(pos(ac[0]), pos(ac[1])))
        if dist(pos(a), pos(c)) <= reach + 0.5:
            b.wires.append((a, c)); done += g; continue
        # fewest relay poles: Dijkstra over free tiles, a step = one wire span
        goal_pts = [pos(q) for q in g]
        start = pos(a)
        best = {None: 0}; par = {}
        pq = [(0, 0, start, None)]
        seen = set(); end = None
        cnt = 0
        while pq:
            n, _, pt, t = heapq.heappop(pq)
            if t in seen: continue
            seen.add(t)
            if any(dist(pt, gp) <= reach for gp in goal_pts): end = t; break
            x,y=map(math.floor,pt)
            for u in ((x+i,y+j) for i in range(-radius,radius+1) for j in range(-radius,radius+1)):
                if u not in free or u in par: continue
                up = (u[0] + .5, u[1] + .5)
                if dist(pt, up) <= reach:
                    cnt += 1; par.setdefault(u, t)
                    heapq.heappush(pq, (n + 1 + dist(up, goal_pts[0]) / 1000, cnt, up, u))
        if end is None and pq == [] and not any(dist(start, gp) <= reach for gp in goal_pts):
            notes.append("power: no free ground within wire reach between two groups - wire them yourself"); done += g; continue
        chain_ = []
        t = end
        while t is not None: chain_.append(t); t = par.get(t)
        last = a
        for t in reversed(chain_):
            free.discard(t)
            q = b.add("small-electric-pole", t[0], t[1]); b.wires.append((last, q)); last = q
        tgt = min(g, key=lambda q: dist(pos(last), pos(q)))
        b.wires.append((last, tgt)); done += g
    return notes


def _pipe_output(b, port, tile, direction, belt, tech):
    """Extend a single header to a specified outlet. Leave the original port intact on failure."""
    import router
    r = router.Router(b, belt, tech)
    r.refresh(keep_ports={id(port)})
    r.reserved.discard(tile)
    end = router.add(tile, direction)
    if end in b.occ or end in r.reserved or end in r.arm or end in r.fed:
        return False
    r.reserved.update(r.arm | r.fed | {end})
    # Rebuild the header's entity IDs after the module has been rotated and moved.
    net = {i for i in port.get("net",[]) if 0<=i<len(b.ents)}
    todo = [tuple(port["belt_tile"])]
    while todo:
        pos = todo.pop()
        i = r.fluid.get(pos)
        if i is None or i in net or b.ents[i]["name"] != "pipe":
            continue
        net.add(i)
        todo.extend(router.add(pos, d) for d in geo.VEC)
    if any(r.fluid.get(router.add(end, d)) not in net | {None} for d in geo.VEC):
        return False
    if b.occ.get(tile) not in net:
        path = r.astar_pipe(net, set(), end_tile=tile)
        if not path or r.self_cross(path):
            return False
        net.update(r.lay_pipe(path))
    port.update(belt_tile=list(tile), feed_from=list(end), net=sorted(net),
                note=f"{port['item']} {port['kind']} via the requested pipe")
    return True


def _outputs(b, p, belt, area, tech):
    """route each product to the tile the caller named: a belt stub there (flowing the given way) is the goal"""
    import router
    notes = []
    for q in (area or {}).get("outputs", []):
        t, v = tuple(q["tile"]), DIRS.get(q["dir"], q["dir"])
        fluid = [x for x in b.ports if x.get("fluid") and x["item"] == q["item"]]
        if fluid:
            continue
        src = next((x for x in b.ports if x["kind"] == "output" and x["item"] == q["item"] and not x.get("fluid")), None)
        if src is None: notes.append(f"output {q['item']}: the design has no such product"); continue
        if t in b.occ: notes.append(f"output {q['item']}: the tile {list(t)} is taken"); continue
        b.add(belt, t[0], t[1], v)
        sink = {"kind": "connect", "item": q["item"], "belt_tile": list(t), "note": "caller's output"}
        b.ports.append(sink)
        r = router.Router(b, belt, tech)
        if not r.belt_tree(q["item"], ("port", src), [sink]) or any(" no " in n for n in r.notes):
            notes += [n for n in r.notes] or [f"output {q['item']}: no belt path to {list(t)}"]
            continue
        b.ports.append({"kind": "output", "item": q["item"], "belt_tile": list(t), "flow": v,
                        "note": f"{q['item']} leaves here, where the caller asked"})
    return notes
