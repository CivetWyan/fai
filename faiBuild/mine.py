"""Mine the corpus into data/knowledge.json: how experienced players feed machines, mix belts, space rows,
use beacons and direct insertion - per recipe and as recipe-independent rules."""
import json, math, collections as C
import geo

R = geo.GD["recipes"]
SIDES = "NESW"


def ingr(r, fluid=None):
    return [x["name"] for x in (R.get(r) or {}).get("ingredients", []) if fluid is None or (x.get("type") == "fluid") == fluid]


def prods(r, fluid=None):
    return [x["name"] for x in (R.get(r) or {}).get("results", []) if fluid is None or (x.get("type") == "fluid") == fluid]


class UF:
    def __init__(s): s.p = {}
    def f(s, a):
        s.p.setdefault(a, a)
        while s.p[a] != a:
            s.p[a] = s.p[s.p[a]]; a = s.p[a]
        return a
    def u(s, a, b): s.p[s.f(a)] = s.f(b)


def belt_networks(E, g):
    uf = UF()
    belts = [i for i, e in enumerate(E) if geo.etype(e["n"]) in geo.BELT_TYPES]
    for i in belts:
        uf.f(i)
        e = E[i]; t = geo.etype(e["n"]); vx, vy = geo.VEC.get(e["d"] - e["d"] % 4, (0, -1))
        for (tx, ty) in geo.tiles(e):
            j = g.get((tx + vx, ty + vy))
            if j is not None and j != i and geo.etype(E[j]["n"]) in geo.BELT_TYPES:
                uf.u(i, j)
        if t == "underground-belt" and e.get("t") == "input":
            tx, ty = math.floor(e["x"]), math.floor(e["y"])
            for k in range(1, 11):
                j = g.get((tx + k * vx, ty + k * vy))
                if j is not None and E[j]["n"] == e["n"] and E[j].get("t") == "output":
                    uf.u(i, j); break
    return uf


def side_of(m, tile):
    w, h = geo.size(m["n"], m.get("d", 0))
    x0, y0 = math.floor(m["x"] - w / 2 + 0.001), math.floor(m["y"] - h / 2 + 0.001)
    tx, ty = tile
    if ty < y0: return "N", tx - x0
    if ty >= y0 + h: return "S", tx - x0
    if tx < x0: return "W", ty - y0
    return "E", ty - y0


def canon(cell):
    """cell: list of (side, offset, role, arm, end). Rotation-invariant key (sides only, offsets dropped)."""
    best = None
    for rot in range(4):
        k = tuple(sorted((SIDES[(SIDES.index(s) + rot) % 4], role, arm, end) for s, off, role, arm, end in cell))
        if best is None or k < best: best = k
    return best


def main():
    per_recipe = C.defaultdict(lambda: {"machines": 0, "blueprints": set(), "machine": C.Counter(), "in": C.defaultdict(C.Counter),
                                        "out": C.Counter(), "beacons": C.Counter(), "modules": C.Counter(), "pitch": C.Counter(),
                                        "cells": C.Counter(), "di_from": C.Counter(), "di_ratio": [], "examples": []})
    index = []
    rules = {"belt_mix": C.Counter(), "solid_ingr_vs_feed": C.defaultdict(C.Counter), "arms": C.Counter(),
             "di_pairs": C.Counter(), "bp_tags": C.Counter(), "lane_items": C.Counter(), "belts_per_machine": C.defaultdict(C.Counter)}
    for line in open("data/corpus.jsonl", encoding="utf-8"):
        b = json.loads(line); E = b["entities"]; g = geo.grid(E)
        for e in E:
            if geo.etype(e["n"]) == "furnace" and not e.get("r"): e["r"] = "smelting:" + e["n"]
        machines = [i for i, e in enumerate(E) if geo.etype(e["n"]) in geo.MACHINE_TYPES and (e.get("r") in R or str(e.get("r")).startswith("smelting:"))]
        if machines:
            xs = [e["x"] for e in E]; ys = [e["y"] for e in E]
            makes = C.Counter(E[i]["r"] for i in machines)
            index.append({"label": b["label"], "src": b["src"], "path": b["path"], "major": b["major"],
                          "size": [round(max(xs) - min(xs)) + 1, round(max(ys) - min(ys)) + 1], "entities": len(E),
                          "makes": dict(makes.most_common(12)), "beacons": names.get("beacon", 0) if False else None})
        names = C.Counter(e["n"] for e in E)
        tags = []
        if names.get("beacon"): tags.append("beacons")
        if any(n in names for n in ("requester-chest", "passive-provider-chest", "buffer-chest")): tags.append("logistics")
        if any("rail" in n for n in names): tags.append("trains")
        if sum(v for k, v in names.items() if geo.etype(k) == "transport-belt") > 200: tags.append("many_belts")
        for t in tags: rules["bp_tags"][t] += 1
        if not machines: continue
        uf = belt_networks(E, g)
        net_items = C.defaultdict(set)
        mcell = {i: [] for i in machines}
        mset = set(machines)
        for ii, e in enumerate(E):
            if geo.etype(e["n"]) != "inserter": continue
            p, d = geo.inserter_ends(e)
            a, c = g.get(p), g.get(d)
            for m, other, role in ((c, a, "in"), (a, c, "out")):
                if m not in mset: continue
                ot = geo.etype(E[other]["n"]) if other is not None else None
                if ot in geo.BELT_TYPES: end = "belt"
                elif other in mset: end = "machine"
                elif ot in ("container", "logistic-container", "linked-container"): end = "chest"
                elif other is None: end = "none"
                else: end = ot
                side, off = side_of(E[m], d if role == "in" else p)
                mcell[m].append((side, off, role, e["n"], end, other))
                if end == "belt":
                    net = uf.f(other)
                    if role == "in": net_items[net].update(ingr(E[m]["r"], False))
                    else: net_items[net].update(prods(E[m]["r"], False))
        for net, items in net_items.items():
            rules["belt_mix"][len(items)] += 1
            if 1 < len(items) <= 3: rules["lane_items"]["+".join(sorted(items))] += 1
        beacons = [e for e in E if e["n"] == "beacon"]
        bt = set()
        for bc in beacons:
            for (tx, ty) in geo.tiles(bc):
                for dx in range(-3, 4):
                    for dy in range(-3, 4): bt.add((tx + dx, ty + dy, id(bc)))
        bycol = C.defaultdict(list)
        for m in machines:
            e = E[m]; r = e["r"]; K = per_recipe[r]
            K["machines"] += 1; K["blueprints"].add(b["key"]); K["machine"][e["n"]] += 1
            cell = mcell[m]
            for side, off, role, arm, end, other in cell:
                rules["arms"][(arm, role, end)] += 1
                if role == "in":
                    K["in"][end][arm] += 1
                    if end == "machine":
                        pr = E[other]["r"]
                        K["di_from"][pr] += 1; rules["di_pairs"][(pr, r)] += 1
                else:
                    K["out"][end] += 1
            mt = set(geo.tiles(e))
            nb = sum(1 for bc in beacons if any((x, y, id(bc)) in bt for x, y in mt))
            K["beacons"][nb] += 1
            mods = e.get("m")
            if mods:
                if isinstance(mods, dict): K["modules"].update({k: v for k, v in mods.items()})
                else:
                    for it in mods:
                        n = (it.get("id") or {}).get("name")
                        if n: K["modules"][n] += len((it.get("items") or {}).get("in_inventory") or [1])
            K["cells"][canon([c[:5] for c in cell])] += 1
            nsolid = len(ingr(r, False))
            belt_nets = {uf.f(o) for s, off, role, arm, end, o in cell if role == "in" and end == "belt"}
            feed = "+".join(sorted(C.Counter(end for s, off, role, arm, end, o in cell if role == "in").keys())) or "none"
            rules["solid_ingr_vs_feed"][nsolid][feed] += 1
            if feed == "belt": rules["belts_per_machine"][nsolid][len(belt_nets)] += 1
            bycol[("x", e["n"], r, e["y"])].append(e["x"]); bycol[("y", e["n"], r, e["x"])].append(e["y"])
            if len(K["examples"]) < 5 and b["label"] not in K["examples"]: K["examples"].append(b["label"])
        for (ax, n, r, _), vs in bycol.items():
            vs.sort()
            for a, c in zip(vs, vs[1:]):
                if c - a <= 8: per_recipe[r]["pitch"][c - a] += 1
        # direct-insertion machine ratio inside one blueprint
        pairs = C.defaultdict(lambda: [set(), set()])
        for m in machines:
            for s, off, role, arm, end, o in mcell[m]:
                if role == "in" and end == "machine":
                    pairs[(E[o]["r"], E[m]["r"])][0].add(o); pairs[(E[o]["r"], E[m]["r"])][1].add(m)
        for (pr, cr), (ps, cs) in pairs.items():
            if len(cs) >= 2: per_recipe[cr]["di_ratio"].append([pr, len(ps), len(cs)])

    def top(c, n=6): return [[k if isinstance(k, (str, int, float)) else list(k), v] for k, v in c.most_common(n)]
    out = {"recipes": {}, "rules": {}}
    for r, K in per_recipe.items():
        tot_in = {end: sum(c.values()) for end, c in K["in"].items()}
        out["recipes"][r] = {
            "machines": K["machines"], "blueprints": len(K["blueprints"]), "machine": top(K["machine"], 3),
            "feed": {end: {"count": tot_in[end], "arms": top(c, 3)} for end, c in K["in"].items()},
            "output": top(K["out"], 4), "beacons_per_machine": top(K["beacons"], 4), "modules": top(K["modules"], 4),
            "row_pitch": top(K["pitch"], 3), "direct_from": top(K["di_from"], 4),
            "di_ratio": K["di_ratio"][:20], "cells": [[[list(x) for x in k], v] for k, v in K["cells"].most_common(3)],
            "examples": K["examples"]}
    R2 = rules
    out["rules"] = {
        "items_per_belt_network": top(R2["belt_mix"], 8),
        "mixed_belts_common": top(R2["lane_items"], 25),
        "feed_by_solid_ingredients": {k: top(v, 6) for k, v in sorted(R2["solid_ingr_vs_feed"].items())},
        "input_belt_count_by_solid_ingredients": {k: top(v, 5) for k, v in sorted(R2["belts_per_machine"].items())},
        "arms": top(R2["arms"], 20), "direct_insertion_pairs": top(R2["di_pairs"], 40),
        "blueprint_tags": dict(R2["bp_tags"])}
    json.dump(out, open("data/knowledge.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(index, open("data/index.json", "w", encoding="utf-8"), ensure_ascii=False)
    print(len(out["recipes"]), "recipes")


if __name__ == "__main__":
    main()
