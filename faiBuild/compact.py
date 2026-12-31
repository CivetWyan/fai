"""Compact line: the smallest build that works, for early game / low rates.

How it thinks (every choice is written into 'why'):
1. A cheap step that feeds several others (copper cable -> circuits AND red circuits) is split into one machine
   per consumer when each share fits one machine, so each copy can hand its product over directly.
2. Machine-to-machine insertion only for 1-in-many-out fast products (copper cable, iron stick): the producer sits next to
   the consumer in the same row, one arm in the 1-tile gap between them. A machine has two sides, so a row is a
   chain: [gear] -> [engine] <- [pipe]. Which links to use is searched over all combinations, keeping each row
   to <= 4 belt items (belt A above: 2 lanes, belt B below the product belt: 2 lanes via long arms) and picking
   the cheapest estimate.
3. Each row:   y0   A  ====>       input belt, items side-loaded at its west head
               y0+1 i P   i P      arm from A into each machine that needs an A item, a pole per machine
               y0+2 [m] > [m] < [m]   machines, direct-insertion arms in the gaps
               y0+5 o L P          output arm (only the machine whose product leaves the row), long arm to B, pole
               y0+6 O  <====       product belt, flows west to the row's west end
               y0+7 B  <====       second input belt (only with 3-4 items)
4. Rows are stacked producers first; the automatic router joins a row's product belt to the row that uses it
   (only plain belts when underground belts / splitters are not researched)."""
import itertools, math, copy
import geo, plan as P, layout as L

N, E_, S_, W_ = 0, 4, 8, 12


def _solid(st):
    return (not st["fluids_in"] and not st["fluids_out"] and len(st["inputs"]) <= 4
            and len(st["products"]) == 1 and geo.etype(st["machine"]) == "assembling-machine"
            and geo.size(st["machine"]) == (3, 3))


def _speed(st):
    return (P.ENT.get(st["machine"]) or {}).get("crafting_speed") or 1


def multiplier(rn):
    """a recipe that turns few items into more, fast (copper cable 1 -> 2, iron stick 1 -> 2, 0.5 s). Players never belt
    these: the item count doubles and the consumer eats them quickly, so they go machine-to-machine, ALWAYS (user rule)."""
    r = P.R[rn]
    ins = [x for x in r.get("ingredients", []) if x.get("type") != "fluid"]
    outs = [x for x in r["results"] if x.get("type") != "fluid"]
    if len(outs) != 1 or not ins or len(ins) != len(r.get("ingredients", [])) or len(outs) != len(r["results"]): return False
    return P.amount(outs[0]) > sum(x["amount"] for x in ins) and r.get("energy", 0.5) <= 1


def reconcile(p, d):
    """Report actual installed counts when dedicated branches round up separately."""
    from collections import Counter
    placed = Counter((e["item"], e.get("recipe")) for e in d.get("place", ()))
    for s in p["stages"]:
        n = placed[s["machine"], s["recipe"]]
        if n <= s["machines"]:
            continue
        s["load"] = round(s["load"] * s["machines"] / n, 3)
        s["machines"] = n
        if "parallel_sections" in p:
            s["machines_per_section"] = n // p["parallel_sections"]
        message = f"{s['recipe']} 分给各组独立制作，实际放置 {n} 台 {s['machine']}。"
        p["why"].append(message)
        if d.get("why") is not None and d["why"] is not p["why"]:
            d["why"].append(message)


def split_shared(stages, why):
    """consumers first, so a producer sees the groups its consumer was already split into (cable -> each circuit group)"""
    copies, out = {}, []
    for st in reversed(stages):
        st = dict(st, id=st["recipe"])
        cons = [cid for c in sorted(set(st["consumers"])) for cid in copies.get(c, [c])]
        cmap = {x["id"]: x for x in out}
        item = st["products"][0] if len(st["products"]) == 1 else None
        if len(cons) > 1 and item and _solid(st) and multiplier(st["recipe"]) and all(c in cmap and _solid(cmap[c]) for c in cons):
            take = {c: cmap[c]["belt_load"].get(item, 0) for c in cons}
            tot = sum(take.values()) or 1
            mx = st.get("max_crafts_per_machine") or _speed(st) / P.R[st["recipe"]].get("energy", 0.5)
            ids, add = [], 0
            for c in cons:
                x = st["crafts_per_s"] * take[c] / tot
                f = x / st["crafts_per_s"]
                nm = max(1, math.ceil(x / mx - 1e-9)); add += nm
                cp = copy.deepcopy(st)
                cp.update(id=f"{st['recipe']}>{c}", crafts_per_s=x, machines=nm, consumer_ids=[c],
                          belt_load={k: v * f for k, v in st["belt_load"].items()})
                out.append(cp); ids.append(cp["id"])
            copies[st["recipe"]] = ids
            why.append(f"{st['recipe']}: feeds {len(cons)} groups ({', '.join(cons)}); split into one group per consumer "
                       f"({add} machines, plan needs {st['machines']}) so each inserts straight into its consumer")
            continue
        st["consumer_ids"] = cons
        copies[st["recipe"]] = [st["id"]]
        out.append(st)
    return list(reversed(out))


def arm_for(per_s, tech, long=False):
    return P.pick_arm(per_s, long=long, tech=tech)


def _cap(name):
    return dict(P.ARMS).get(name, 0.8)


def search(stages, tech):
    """choose direct links; returns rows [{'seq': [stage...], 'root': stage, 'k': cells, 'links': {(i,j): dir}}]"""
    ids = {st["id"]: st for st in stages}
    recipe_ids = {}
    for st in stages: recipe_ids.setdefault(st["recipe"], []).append(st["id"])
    cons_of = {st["id"]: st["consumer_ids"] for st in stages}
    best_arm = arm_for(1e9, tech)
    cand = []
    for st in stages:
        cs = cons_of[st["id"]]
        if len(cs) != 1 or not _solid(st) or len(st["products"]) != 1: continue
        if cs[0] not in ids: continue          # consumer is a fluid / furnace step (built by layout.py)
        c = ids[cs[0]]
        if not _solid(c): continue
        cand.append((st["id"], c["id"]))
    # RULE (user, 2026-12-13): 1-in-many-out fast intermediates (copper cable, iron stick) go machine-to-machine, always,
    # whatever the ratio; every other intermediate is a row product that travels by belt / the main bus.
    # As many of those links as the geometry allows (a machine has 2 sides); throughput never drops a link - the row
    # gets more cells instead (see _row).
    # mandatory: 1-in-many-out products (cable, iron stick). Optional: any other single-consumer product, taken when
    # it makes the line cheaper (gear -> engine next to each other saves a belt; a long chain may not).
    must = [c for c in cand if multiplier(ids[c[0]]["recipe"])]
    observed = {(a, c): P.ref.direct_votes(ids[a]["recipe"], ids[c]["recipe"], ids[a]["machine"])
                for a, c in cand}
    best = None
    masks = range(1 << len(cand)) if len(cand) <= 12 else [(1 << len(cand)) - 1]
    for mask in masks:
        links = [cand[i] for i in range(len(cand)) if mask >> i & 1]
        r = _rows(stages, ids, links, tech)
        if r is None: continue
        cost = sum(x["cost"] for x in r) + 12 * (len(r) - 1)
        # Prefer observed direct transfers on equal-cost rows. Repeated cells count once per blueprint.
        key = (-len([c for c in links if c in must]), cost, -sum(observed[c] for c in links))
        if best is None or key < best[0]:
            best = (key, r, links)
    if best:
        best = (best[0][1], best[1], best[2], [c for c in must if c not in best[2]])
    return best


def _rows(stages, ids, links, tech):
    out_edge = {a: c for a, c in links}
    ins = {}
    for a, c in links: ins.setdefault(c, []).append(a)
    for c, a in ins.items():
        if len(a) > 2 or (len(a) > 1 and c in out_edge): return None
    rows = []
    for st in stages:
        if st["id"] in out_edge: continue           # not a root
        root = st["id"]
        left, right = [], []
        feeders = ins.get(root, [])
        for side, f in zip((left, right), feeders):
            while f:
                side.append(f)
                nxt = ins.get(f, [])
                if len(nxt) > 1: return None
                f = nxt[0] if nxt else None
        variants = [list(reversed(left)) + [root] + right, list(reversed(right)) + [root] + left] if right else \
                   [list(reversed(left)) + [root], [root] + left]
        bestv = None
        for seq in variants:
            r = _row(seq, ids, ins, links, root, tech)
            if r is None: continue
            if bestv is None or r["cost"] < bestv["cost"]: bestv = r
        if bestv is None: return None
        rows.append(bestv)
    return rows


def _row(seq, ids, ins, links, root, tech):
    if True:
        # cells: every machine of the chain once per cell. Enough cells for the slowest member, and for the arms:
        # top arm (belt A), long arm (belt B), the direct arms in the gaps and the output arm must all keep up.
        tot = []
        for i in seq:
            st = ids[i]
            got = {ids[f]["products"][0] for f in ins.get(i, [])}
            tot.append({x: st["belt_load"].get(x, 0) for x in st["inputs"] if x not in got})
        allitems = {}
        for d in tot:
            for x, v in d.items(): allitems[x] = max(allitems.get(x, 0), v)
        if len(allitems) > 4: return None
        order = sorted(allitems, key=lambda x: -allitems[x])
        A, B = order[:2], order[2:]
        if B and not tech.entity("long-handed-inserter"): return None
        cap = _cap(arm_for(1e9, tech)[0]) * 0.9
        reasons = {"machines": max(ids[i]["machines"] for i in seq)}
        reasons["belt-A arm"] = max(math.ceil(sum(v for x, v in d.items() if x in A) / cap - 1e-9) for d in tot)
        reasons["long arm"] = max([math.ceil(sum(v for x, v in d.items() if x in B) / (_cap("long-handed-inserter") * 0.9) - 1e-9) for d in tot] + [0])
        for a, c in links:
            if a in seq:
                st = ids[a]
                reasons["direct arm " + a] = math.ceil(st["crafts_per_s"] * sum(P.gross_out(x, P.BASE_PROD.get(st["machine"], 0)) for x in P.R[st["recipe"]]["results"]) / cap - 1e-9)
        rt = ids[root]
        reasons["output arm"] = math.ceil(rt["crafts_per_s"] * sum(P.gross_out(x, P.BASE_PROD.get(rt["machine"], 0)) for x in P.R[rt["recipe"]]["results"]) / cap - 1e-9)
        k = max(1, max(reasons.values()))
        need = [{x: v / k for x, v in d.items()} for d in tot]
        row = {"seq": [ids[i] for i in seq], "root": ids[root], "k": k, "A": A, "B": B, "need": need,
               "k_why": max(reasons, key=lambda r: reasons[r]) if k > 1 else None,
               "links": [(a, c) for a, c in links if a in seq]}
        try:          # the real entity count of this row, built on scratch
            sb = L.Build(); build_row(sb, row, 0, "transport-belt", tech, [])
            row["cost"] = len(sb.ents)
        except ValueError:
            return None
        return row


def build_row(b, row, y0, belt, tech, why):
    seq, k = row["seq"], row["k"]
    A = (row["A"] + [None, None])[:2]; B = (row["B"] + [None, None])[:2] if row["B"] else None
    yi, ym, yo, yO, yB = y0 + 1, y0 + 2, y0 + 5, y0 + 6, y0 + 7
    n = len(seq)
    poles_top, poles_bot = [], []
    xmaxA = xmaxB = -1
    xminB = 4 * k * n
    roots_x = []
    ids = [s["id"] for s in seq]
    for c in range(k):
        for j, st in enumerate(seq):
            x0 = (c * n + j) * 4
            need = row["need"][j]
            b.add(st["machine"], x0, ym, N, recipe=st["recipe"])
            if any(x in A for x in need):
                load = sum(v for x, v in need.items() if x in A)
                b.add(arm_for(load, tech)[0], x0, yi, N); xmaxA = max(xmaxA, x0)
            poles_top.append(b.add("small-electric-pole", x0 + 2, yi))
            bot = False
            if B and any(x in B for x in need):
                b.add("long-handed-inserter", x0 + 1, yo, S_); xmaxB = max(xmaxB, x0 + 1); bot = True
                xminB = min(xminB, x0 + 1)
            if st["id"] == row["root"]["id"]:
                b.add(st["arm_out"], x0, yo, N); roots_x.append(x0); bot = True
            if bot:
                pb = b.add("small-electric-pole", x0 + 2, yo); poles_bot.append(pb)
                b.wires.append((poles_top[-1], pb))
            if j + 1 < n:          # gap column: direct insertion between neighbours
                nb = seq[j + 1]
                if (st["id"], nb["id"]) in row["links"]:
                    flow = st["crafts_per_s"] * P.amount(next(x for x in P.R[st["recipe"]]["results"])) / k
                    b.add(arm_for(flow, tech)[0], x0 + 3, ym + 1, W_)        # picks west (producer), drops east
                elif (nb["id"], st["id"]) in row["links"]:
                    flow = nb["crafts_per_s"] * P.amount(next(x for x in P.R[nb["recipe"]]["results"])) / k
                    b.add(arm_for(flow, tech)[0], x0 + 3, ym + 1, E_)
    for a, c in zip(poles_top, poles_top[1:]): b.wires.append((a, c))
    # belt A from its head (x=-2) to the last arm that takes from it; side-load stubs at x=-1
    L.belt_row(b, belt, -2, max(xmaxA, 0), y0, +1)
    for lane, item in zip(("north", "south"), A):
        if item is None: continue
        sy, sd = (y0 - 1, S_) if lane == "north" else (y0 + 1, N)
        b.add(belt, -1, sy, sd)
        b.ports.append({"kind": "input", "item": item, "belt_tile": [-1, sy], "feed_from": [-1, sy - 1 if lane == "north" else sy + 1],
                        "lane": lane, "note": f"side-loads {item} onto the {lane} lane of belt A at y={y0}"})
    # product belt: from the last output arm west to x=0
    L.belt_row(b, belt, 0, max(roots_x), yO, -1)
    item = row["root"]["products"][0]
    b.ports.append({"kind": "output", "item": item, "belt_tile": [0, yO], "recipe": row["root"]["recipe"], "flow": W_,
                    "note": f"{item} comes out at the west end of the product belt"})
    if B:
        # Feed from the far end to keep the west-facing outlet extensible.
        stub = max(xmaxB, max(roots_x)) + 2
        L.belt_row(b, belt, xminB, stub + 1, yB, -1)
        for lane, it in zip(("north", "south"), B):
            if it is None: continue
            sy, sd = (yO, S_) if lane == "north" else (yB + 1, N)
            b.add(belt, stub, sy, sd)
            b.ports.append({"kind": "input", "item": it, "belt_tile": [stub, sy], "feed_from": [stub, sy - 1 if lane == "north" else sy + 1],
                            "lane": lane, "note": f"side-loads {it} onto the {lane} lane of belt B at y={yB}"})
    for q in b.ports:
        if q["kind"] == "input" and "rate_per_s" not in q:
            q["rate_per_s"] = sum(d.get(q["item"], 0) for d in row["need"]) * k
    chain = " ".join(f"[{s['recipe']}]" + ("" if j + 1 == n else (" -> " if (s["id"], seq[j + 1]["id"]) in row["links"] else
                     (" <- " if (seq[j + 1]["id"], s["id"]) in row["links"] else " | "))) for j, s in enumerate(seq))
    why.append(f"row y={y0}: {chain}" + (f" x{k}" if k > 1 else "") + f"; belt A {[x for x in A if x]}" +
               (f", belt B {[x for x in B if x]} (long arms)" if B else "") + f"; product {item} leaves west")
    return {"top": poles_top, "bot": poles_bot or poles_top, "bottom": yB + (1 if B and B[1] else 0) if B else yO}


def design(p, belt=None, tech=None, bus=True):
    import tech as TE
    tech = tech or TE.Tech(p.get("researched"))
    belt = belt or p.get("belt", "transport-belt")
    why = []
    if any(not _solid(st) for st in p["stages"]):
        d = L.design(p, belt=belt)
        d["notes"].append("compact: 流体、熔炉、大型设备或多物料工序使用常规行列布局。")
        return d
    rows = arrange(p, tech, why)
    if rows is None:
        d = L.design(p, belt=belt); d["notes"].append("compact: no row arrangement fits (more than 4 belt items, or one machine pulls more than a long-handed arm moves) - used the regular layout")
        return d
    b = L.Build()
    y, prev = 0, None
    for row in rows:
        info = build_row(b, row, y, belt, tech, why)
        if prev is not None: L.link(b, prev["bot"], info["top"])
        prev = info
        y = info["bottom"] + 4
    if bus:
        import router
        b.notes += router.connect(b, p, belt, tech=tech)
    d = L.finish(b, p, [{"stages": [s["recipe"] for s in r["seq"]]} for r in rows])
    d["why"] = p.get("why", []) + why
    return d


def arrange(p, tech, why):
    """the rows (machine chains) of a solid line, producers first; None when no arrangement fits"""
    stages = split_shared(p["stages"], why)
    best = search(stages, tech)
    if best is None: return None
    cost, rows, links, left = best
    for a, c in links:
        source = next(st for st in stages if st["id"] == a)
        votes = P.ref.direct_votes(source["recipe"], c.split(">")[0], source["machine"])
        if votes:
            why.append(f"{a} → {c} 采用直插，在 {votes} 份 2.x 玩家设计中观察到该设备和配方组合。")
        if multiplier(a.split(">")[0]):
            why.append(f"{a} -> {c}: machine-to-machine ({a.split('>')[0]} is 1-in-many-out and fast: never on a belt)")
        else:
            why.append(f"{a} -> {c}: machine-to-machine because it saves belts here (allowed, not required)")
    for a, c in left:
        why.append(f"{a} -> {c}: should be machine-to-machine, but {c} has no free side left (a machine has 2) - goes by belt")
    for r in rows:
        if r["k_why"] and r["k"] > max(s["machines"] for s in r["seq"]):
            why.append(f"row {r['root']['recipe']}: {r['k']} cells, more than the machines need, because the {r['k_why']} "
                       f"must keep up (one arm moves ~{_cap(arm_for(1e9, tech)[0])}/s)")
    # producers first: a row goes after every row that feeds it
    made_by = {r["root"]["products"][0]: i for i, r in enumerate(rows)}
    order, seen = [], set()
    def visit(i):
        if i in seen: return
        seen.add(i)
        for d in rows[i]["need"]:
            for x in d:
                if x in made_by and made_by[x] != i: visit(made_by[x])
        order.append(i)
    for i in range(len(rows)): visit(i)
    return [rows[i] for i in order]
