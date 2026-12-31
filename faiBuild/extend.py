"""Extend an existing line instead of building a new one from scratch.

existing = {"place": [{"item", "x", "y", "direction", "recipe"?, "filters"?}, ...]   (world, the line as it stands)
            "taken": {"item": per_min, ...}}   what already leaves the line and is used elsewhere (optional; default:
                                               every final product is fully used - only intermediates can be spare)
1. analyse: what every machine can make / uses at full speed (base productivity counted), and which belt carries what
   (from the arms: a product dropped on a belt rides downstream of that tile; a belt a machine picks from carries its
   inputs - a loop carries everything on it)
2. spare = capacity - own use - taken. A new demand takes what is spare (nutrients, mash/jelly processors, plates,
   circuits ...) and only the missing steps are planned (the planner gets them as 'base' items, capped at the spare)
3. taps: a filter arm next to a belt of the existing line that carries a spare item, dropping onto a new belt - those
   belt ends become the new part's INPUTS; the new part is laid out in the free ground ('.' / 'C') around the line by
   terrain.packed and connected to the taps by belts. The existing line is not changed except for the tap arms
   (zone 'M' tiles beside its belts); 'R' tiles are never touched."""
import math
from collections import Counter, defaultdict
import geo, plan as P

DIRS = {"north": 0, "east": 4, "south": 8, "west": 12}


def _d(e):
    d = e.get("direction", 0)
    return DIRS.get(d, d) if isinstance(d, str) else d


def _speed(m): return (P.ENT.get(m) or {}).get("crafting_speed") or 1


def analyse(existing):
    place = existing["place"]
    occ = {}
    for i, e in enumerate(place):
        for t in geo.tiles({"n": e["item"], "x": e["x"], "y": e["y"], "d": _d(e)}): occ[t] = i
    made, used = Counter(), Counter()
    machines = Counter()
    for e in place:
        r = e.get("recipe")
        if not r or r not in P.R: continue
        rr = P.R[r]
        cps = _speed(e["item"]) / rr.get("energy", 1)
        prod = P.BASE_PROD.get(e["item"], 0)
        for x in rr["results"]:
            made[x["name"]] += cps * P.net_out(rr, x["name"], prod)
        for x in rr["ingredients"]:
            used[x["name"]] += cps * x["amount"]
        if e["item"] == "biochamber": used["nutrients"] += 0.25          # its fuel (500 kW / 2 MJ)
        machines[r] += 1
    # what rides where: belt tiles -> items
    carries = defaultdict(set)
    belt = lambda t: t in occ and geo.etype(place[occ[t]]["item"]) in geo.BELT_TYPES

    def downstream(t, items, limit=4000):
        seen = set()
        while belt(t) and t not in seen and len(seen) < limit:
            seen.add(t); carries[t] |= items
            e = place[occ[t]]; v = geo.VEC[_d(e)]
            if geo.etype(e["item"]) == "underground-belt" and e.get("type") == "input":
                import router
                reach=next((v[2]for v in router.UG.values() if v[0]==e["item"]),5)
                for k in range(1, reach+1):
                    u = (t[0] + k * v[0], t[1] + k * v[1])
                    if not belt(u):continue
                    other=place[occ[u]]
                    if other["item"]==e["item"] and _d(other)==_d(e):
                        if other.get("type")!="output":return
                        t=u
                        break
                else: return
                continue
            if geo.etype(e["item"])=="splitter":return
            t = (t[0] + v[0], t[1] + v[1])
            if belt(t):
                other=place[occ[t]]
                if other.get("type")=="output" or _d(other)==(_d(e)+8)%16:return
    for p in existing.get("ports",[]):
        if p.get("kind")=="input" and (p.get("belt") or p.get("belt_tile")) and not p.get("fluid"):
            downstream(tuple(map(math.floor,p.get("belt")or p["belt_tile"])),{p["item"]})
    arms = []
    for e in place:
        if geo.etype(e["item"]) != "inserter": continue
        pk, dr = geo.inserter_ends({"n": e["item"], "x": e["x"], "y": e["y"], "d": _d(e)})
        arms.append((e, pk, dr))
    for e, pk, dr in arms:              # products onto belts
        if pk in occ and dr in occ and belt(dr) and place[occ[pk]].get("recipe"):
            r = P.R.get(place[occ[pk]]["recipe"], {})
            items = set(e.get("filters") or [x["name"] for x in r.get("results", []) if x.get("type") != "fluid"])
            downstream(dr, items)
    for e, pk, dr in arms:              # belts machines pick from: their inputs (fed from outside when nobody makes them)
        if pk in occ and belt(pk) and dr in occ and place[occ[dr]].get("recipe"):
            r = P.R.get(place[occ[dr]]["recipe"], {})
            items = set(e.get("filters") or [x["name"] for x in r.get("ingredients", []) if x.get("type") != "fluid"])
            if place[occ[dr]]["item"] == "biochamber": items.add("nutrients")
            if not carries.get(pk): carries[pk] |= items
    # what the line REALLY runs at: machines only work as fast as their products are taken. Start from what leaves
    # the line (taken; not said: the final products at full capacity), walk back through the recipes.
    taken = existing.get("taken")
    finals = {k for k in made if used[k] == 0}
    need = Counter({k: v / 60 for k, v in taken.items()}) if taken is not None else Counter({k: made[k] for k in finals})
    run = Counter()                        # crafts / s per recipe actually needed
    rec = [(e["recipe"], e["item"]) for e in place if e.get("recipe") in P.R]
    cap = Counter(); mach = {}
    for r, m in rec:
        cap[r] += _speed(m) / P.R[r].get("energy", 1); mach[r] = m
    for _ in range(30):
        new = Counter()
        for r in cap:
            rr = P.R[r]; prod = P.BASE_PROD.get(mach[r], 0)
            outs = [(x["name"], P.net_out(rr, x["name"], prod)) for x in rr["results"] if P.net_out(rr, x["name"], prod) > 0]
            want = max([need[n] / a for n, a in outs if a > 0] + [0])
            new[r] = min(cap[r], want)
        # ingredient demand from what runs, plus what leaves
        need2 = Counter({k: v / 60 for k, v in taken.items()}) if taken is not None else Counter({k: made[k] for k in finals})
        for r, c in new.items():
            for x in P.R[r]["ingredients"]: need2[x["name"]] += c * P.net_in(P.R[r],x)
            if mach[r] == "biochamber": need2["nutrients"] += 0.25 * (c / cap[r] if cap[r] else 0) * sum(1 for q, _ in rec if q == r)
        if new == run and need2 == need: break
        run, need = new, need2
    use_real = Counter()
    for r, c in run.items():
        for x in P.R[r]["ingredients"]: use_real[x["name"]] += c * P.net_in(P.R[r],x)
        if mach[r]=="biochamber":use_real["nutrients"]+=.25*c/cap[r]*machines[r]
    spare = {}
    for k, v in (existing.get("supply") or {}).items():     # raw items: what its input belt can bring minus its own use
        if v / 60 - use_real[k] > 1e-6: spare[k] = (v / 60 - use_real[k]) * 60
    for k in made:
        s_ = made[k] - use_real[k] - ((taken or {}).get(k, 0) / 60 if taken is not None else (made[k] if k in finals else 0))
        if s_ > 1e-6: spare[k] = s_ * 60
    if existing.get("observed_spare") is not None:
        spare={k:min(v,existing["observed_spare"].get(k,0))for k,v in spare.items()
               if existing["observed_spare"].get(k,0)>0}
    used = use_real
    return {"made": {k: round(v * 60, 2) for k, v in made.items()}, "used": {k: round(v * 60, 2) for k, v in used.items()},
            "spare_per_min": {k: round(v, 2) for k, v in spare.items()}, "machines": dict(machines),
            "carries": carries, "occ": occ}


def taps(existing, info, items, mask):
    """for each item: places where a filter arm can take it off a belt of the existing line: arm tile next to a belt
    tile that carries it, drop tile beyond - both on free ground. -> {item: [(arm_tile, arm_dir, drop_tile, flow)]}"""
    out = {}
    wired={tuple(map(math.floor,t))for e in existing["place"]for t in (e.get("circuit")or {}).get("read_at",[])}
    for it in items:
        cand = []
        for t, its in info["carries"].items():
            if it not in its: continue
            old=existing["place"][info["occ"][t]]
            if (t in wired or geo.etype(old["item"])!="transport-belt" or old.get("circuit")
                    or old.get("control_behavior") or old.get("wired")or old.get("protected")):
                continue
            for v, (u, w) in geo.VEC.items():
                a = (t[0] + u, t[1] + w); dr = (t[0] + 2 * u, t[1] + 2 * w)
                if a in mask and dr in mask:
                    # arm direction = pickup side: it picks from t, which lies opposite to v
                    cand.append((a, (v + 8) % 16, dr, v))
        out[it] = cand
    return out


def plan_extension(item, per_min, existing, planet="nauvis", researched=None, belt="transport-belt", tappable=None,external=()):
    """plan only what the existing line cannot already give. Returns (plan, info). tappable: items a tap can reach
    (they ride a belt with free ground beside it) - others cannot be reused"""
    info = analyse(existing)
    spare = {k: v for k, v in info["spare_per_min"].items() if tappable is None or k in tappable}
    base = set(P.base_for(planet)) | set(external)
    for name in external: spare.pop(name,None)
    reuse = {}
    if item in spare and per_min and spare[item] >= per_min - 1e-6:      # it is already there: just take it off
        p = P.plan(item, per_min, base=base | {item}, planet=planet, researched=researched, belt=belt)
        p["reuse"] = {item: per_min}
        p["stages"], p["base_inputs"] = [], {item: per_min}        # the planner may still plan the target itself
        p.setdefault("why", []).append(f"extend: the existing line already has {round(spare[item], 1)}/min {item} spare - "
                                       f"no new machines, only a tap")
        return p, info
    rejected=set()
    for _ in range(2*len(spare)+2):
        p = P.plan(item, per_min, base=base | set(reuse), planet=planet, researched=researched, belt=belt)
        over = [k for k in reuse if p["base_inputs"].get(k, 0) > spare.get(k, 0) + 1e-6]
        # try to reuse every intermediate the plan makes that the line has spare of
        cand = [k for k in spare if k not in rejected and k not in reuse and k!=item and (
                (k not in base and any(k in st["products"] for st in p["stages"]))     # a step it already has
                or k in p["base_inputs"])]                                            # a raw item its belt can spare
        if not over and not cand: break
        for k in over:
            reuse.pop(k)
            rejected.add(k)
        for k in cand: reuse[k] = spare[k]
        if over and not cand: continue
    if "nutrients" in reuse:      # the planner leaves fuel out of base_inputs: the biochambers' burn, per min
        burn = sum(st["crafts_per_s"] * P.R[st["recipe"]].get("energy", 1) / _speed("biochamber") * 0.25 * 60
                   for st in p["stages"] if st["machine"] == "biochamber")
        if burn: p["base_inputs"]["nutrients"] = round(burn, 2)
    p["reuse"] = {k: round(min(p["base_inputs"].get(k, 0), spare[k]), 2) for k in reuse if k in p["base_inputs"]}
    for k,v in p["reuse"].items():
        p["input_sources"][k]=dict(kind="specified",label="原产线分流")
        row=p["input_budget"].setdefault(k,dict(net=v,reserve_pct=0,recommended=v))
        row.update(limit=spare[k],spare=round(spare[k]-row["recommended"],5))
    p.setdefault("why", []).append(
        f"extend: the existing line ({sum(info['machines'].values())} machines) has spare {info['spare_per_min']} per min; "
        f"the new part takes {p['reuse']} from it and makes only {[st['recipe'] for st in p['stages']]}")
    return p, info


def design_extension(item, per_min, existing, area, planet="nauvis", researched=None, belt="transport-belt"):
    """the new part beside the existing line: plan the deficit, pack it into the free ground, tap the spare items"""
    import terrain as TR, layout as L
    area = dict(area)
    info0 = analyse(existing)
    build = TR.blocked_from(area, existing["place"])               # '.' / 'C' minus the line itself
    # tiles next to the line where a tap arm may stand: free ground or free tiles of the 'M' zone
    x0, y0 = area.get("origin", [0, 0])
    mz = {(x0 + i, y0 + j) for j, row in enumerate(area.get("rows", [])) for i, c in enumerate(row) if c == "M"}
    arm_ok = (build | mz) - set(info0["occ"])
    # keep clear what the line itself needs: tiles its belts run into, its arms' pick / drop tiles
    for i, e in enumerate(existing["place"]):
        t = geo.etype(e["item"])
        if t in ("transport-belt", "underground-belt", "splitter"):
            for c in geo.tiles({"n": e["item"], "x": e["x"], "y": e["y"], "d": _d(e)}):
                # 'M' tiles come back as route_extra below. Keep the ends of existing
                # belts clear there too, or old products side-load onto the new inputs.
                v = geo.VEC[_d(e)]
                end = (c[0] + v[0], c[1] + v[1])
                build.discard(end)
                arm_ok.discard(end)
        elif t == "inserter":
            for c in geo.inserter_ends({"n": e["item"], "x": e["x"], "y": e["y"], "d": _d(e)}):
                build.discard(c); arm_ok.discard(c)
    keep_clear = set()
    for e_ in existing["place"]:
        if geo.etype(e_["item"]) == "inserter":
            keep_clear |= set(geo.inserter_ends({"n": e_["item"], "x": e_["x"], "y": e_["y"], "d": _d(e_)}))
    tp_all = taps(existing, info0, list(info0["spare_per_min"]), arm_ok)
    tp_all = {k: [c for c in v if c[0] in arm_ok and c[2] in arm_ok] for k, v in tp_all.items()}
    p, info = plan_extension(item, per_min, existing, planet, researched, belt,
                             tappable={k for k, v in tp_all.items() if v},
                             external={q["item"]for q in area.get("inputs",[])})
    reuse = p.get("reuse", {})
    ins = list(area.get("inputs", []))
    cand = {}
    for it in reuse:
        for a, adir, dr, flow in tp_all[it]:
            cand[(it, dr)] = (a, adir)
            ins.append({"item": it, "tile": list(dr), "dir": flow, "candidate":True})
    area["inputs"] = ins
    used_taps = []

    def cand_tap(b, it, a, adir, poles_of):
        """a filter arm on the old belt at a, powered by an old / new pole or one put beside it"""
        notes = []
        arm = "bulk-inserter" if (L.TECH is None or L.TECH.entity("bulk-inserter")) else "fast-inserter"
        # the arm takes only while the old belt keeps enough for its own machines: it reads that belt (the whole loop)
        # on a green wire of its own (the old line's gates use red). The old belt tile goes into the blueprint as it is
        # ('replaces'): pasting it only adds the reading and the wire.
        pk = geo.inserter_ends({"n": arm, "x": a[0] + .5, "y": a[1] + .5, "d": adir})[0]
        ob = next((o for o in existing["place"] if geo.etype(o["item"]) in ("transport-belt",)
                   and (math.floor(o["x"]), math.floor(o["y"])) == tuple(pk)), None)
        gate = None
        if ob is not None and tuple(pk) not in b.occ:
            caps = [o["circuit"]["enable_if"][2] for o in existing["place"] if (o.get("circuit") or {}).get("enable_if")
                    and o["circuit"]["enable_if"][0] == it and o["circuit"]["enable_if"][1] in ("<", "<=")]
            keep = max(4, int(0.6 * max(caps))) if caps else 20
            b.add(ob["item"], pk[0], pk[1], _d(ob), replaces=ob["item"])
            gate = {"read": list(pk), "mode": "entire_belt_hold", "wire": "green", "enable_if": [it, ">=", keep]}
            notes.append(f"extend: the tap for {it} at {list(a)} works only while the old belt holds >= {keep} {it}")
        b.add(arm, a[0], a[1], adir, filters=[it], circuit=gate)
        cx, cy = a[0] + .5, a[1] + .5
        poles = [(pe["x"], pe["y"]) for pe in existing["place"] if geo.etype(pe["item"]) == "electric-pole"] + \
                [(be["x"], be["y"]) for be in b.ents if geo.etype(be["name"]) == "electric-pole"]
        if not any(abs(px - cx) < 2.5 + .5 and abs(py - cy) < 2.5 + .5 for px, py in poles):
            spot = next((t for r_ in (1, 2) for t in sorted(((a[0] + u, a[1] + w) for u in range(-r_, r_ + 1) for w in range(-r_, r_ + 1)),
                                                             key=lambda t: abs(t[0] - a[0]) + abs(t[1] - a[1]))
                         if t in arm_ok and t not in b.occ and t not in keep_clear), None)
            if spot is None: notes.append(f"extend: no free tile for a pole beside the tap at {list(a)} - power it yourself")
            else: poles_of.append([b.add("small-electric-pole", spot[0], spot[1])])
        used_taps.append({"item": it, "arm": list(a), "on_existing_belt": list(geo.inserter_ends(
            {"n": arm, "x": a[0] + .5, "y": a[1] + .5, "d": adir})[0])})
        return notes

    def post(b, poles_of):
        notes = []
        for q in list(b.ports):
            key = (q["item"], tuple(q["belt_tile"]))
            if q["kind"] == "input" and key in cand:
                a, adir = cand[key]
                if a in b.occ: notes.append(f"extend: tap for {q['item']} at {list(a)} is taken"); continue
                notes += cand_tap(b, q["item"], a, adir, poles_of)
                q["kind"] = "tap"
                q["note"] = f"{q['item']} taken from the existing line by the filter arm at {list(a)} (spare there: {reuse[q['item']]}/min)"
        return notes
    anchors = [e for e in existing["place"] if geo.etype(e["item"]) == "electric-pole"]
    if not p["stages"]:          # only taps: the target itself is spare - a filter arm takes it, a belt carries it away
        cs = tp_all.get(item, [])
        if not cs: raise ValueError(f"{item} is spare on the line but no tile beside its belts is free for a tap arm")
        outs = [tuple(q["tile"]) for q in area.get("outputs", []) if q["item"] == item]
        if outs: cs = sorted(cs, key=lambda c: min(abs(c[2][0] - u) + abs(c[2][1] - v) for u, v in outs))
        a, adir, dr, flow = cs[0]

        def tap_out(b, poles_of):
            k = cand_tap(b, item, a, adir, poles_of)
            b.add(belt, dr[0], dr[1], flow)
            b.ports.append({"kind": "output", "item": item, "belt_tile": list(dr), "flow": flow,
                            "note": f"{item} taken off the existing line (spare there) by the filter arm at {list(a)}"})
            return k
        import layout as L_, tech as TE
        d = TR.packed(p, build, belt, area, route_extra=arm_ok - build, anchors=anchors,
                      prebuilt=(L_.Build(), []), pre=tap_out)
        d["extend"] = {"spare_before": info["spare_per_min"], "reuse": {item: per_min}, "taps": used_taps, "new_stages": []}
        d["plan"] = p
        return d
    pre = None
    if planet == "gleba":          # the new part is a Gleba loop of its own; its feeds are tapped off the old loop
        import gleba as GL
        bb, gg, extra = GL.design(p, build_only=True)
        pre = (bb, gg)
        p.setdefault("why", []).extend(extra["why"])
    d = TR.packed(p, build, p.get("belt", belt), area, post=post, route_extra=arm_ok - build, anchors=anchors, prebuilt=pre)
    d["extend"] = {"spare_before": info["spare_per_min"], "reuse": reuse, "taps": used_taps,
                   "new_stages": [(st["recipe"], st["machines"]) for st in p["stages"]]}
    d["plan"] = p
    return d
