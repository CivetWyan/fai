"""Learn how players build space platforms from the corpus (no hub-less / ground blueprints): belt loops vs single belts,
where collectors / crushers / hub / thrusters sit, what every inserter moves between, chests, power. -> stdout / json"""
import json, math, collections as C, sys
import geo

SP = {"asteroid-collector", "thruster", "space-platform-hub", "crusher", "cargo-bay"}


def follow(E, g):
    """successor of each belt entity (next belt it feeds straight into, undergrounds jump)"""
    nxt = {}
    for i, e in enumerate(E):
        t = geo.etype(e["n"])
        if t not in ("transport-belt", "underground-belt", "splitter"): continue
        v = geo.VEC.get(e["d"] - e["d"] % 4, (0, -1))
        if t == "underground-belt" and e.get("t") == "input":
            tx, ty = math.floor(e["x"]), math.floor(e["y"])
            for k in range(1, 12):
                j = g.get((tx + v[0] * k, ty + v[1] * k))
                if j is not None and geo.etype(E[j]["n"]) == "underground-belt" and E[j].get("t") == "output" and E[j]["d"] == e["d"]:
                    nxt[i] = [j]; break
            continue
        outs = []
        for (tx, ty) in geo.tiles(e):
            j = g.get((tx + v[0], ty + v[1]))
            if j is not None and j != i and geo.etype(E[j]["n"]) in ("transport-belt", "underground-belt", "splitter"):
                if j not in outs: outs.append(j)
        nxt[i] = outs
    return nxt


def cycles(nxt):
    """belt entities on a directed cycle (Tarjan SCC, size > 1)"""
    idx, low, st, on, out, n = {}, {}, [], set(), set(), [0]
    sys.setrecursionlimit(100000)
    def sc(v):
        idx[v] = low[v] = n[0]; n[0] += 1; st.append(v); on.add(v)
        for w in nxt.get(v, []):
            if w not in idx: sc(w); low[v] = min(low[v], low[w])
            elif w in on: low[v] = min(low[v], idx[w])
        if low[v] == idx[v]:
            comp = []
            while True:
                w = st.pop(); on.discard(w); comp.append(w)
                if w == v: break
            if len(comp) > 1: out.update(comp); out_sizes.append(len(comp))
    out_sizes = []
    for v in list(nxt):
        if v not in idx: sc(v)
    return out, out_sizes


def kind(E, g, t):
    j = g.get(t)
    if j is None: return "-"
    n = E[j]["n"]; ty = geo.etype(n)
    if ty in ("transport-belt", "underground-belt", "splitter"): return "belt"
    if n in SP or ty in geo.MACHINE_TYPES: return n if n in SP else ("machine:" + n)
    return ty


def main():
    agg = C.Counter(); rows = []
    for line in open("data/corpus.jsonl", encoding="utf-8"):
        b = json.loads(line); E = b["entities"]
        names = C.Counter(e["n"] for e in E)
        if not names["space-platform-hub"]: continue
        g = geo.grid(E)
        nxt = follow(E, g)
        cyc, sizes = cycles(nxt)
        belts = len(nxt)
        hub = next(e for e in E if e["n"] == "space-platform-hub")
        xs = [e["x"] for e in E]; ys = [e["y"] for e in E]
        W, H = max(xs) - min(xs), max(ys) - min(ys)
        moves = C.Counter()
        for e in E:
            if geo.etype(e["n"]) != "inserter": continue
            pk, dr = geo.inserter_ends({"n": e["n"], "x": e["x"], "y": e["y"], "d": e["d"]})
            a, c = kind(E, g, pk), kind(E, g, dr)
            if a == "belt" and pk in g and g[pk] in cyc: a = "loop"
            if c == "belt" and dr in g and g[dr] in cyc: c = "loop"
            moves[a + ">" + c] += 1
        def rel(n):     # where these sit: distance from the hub / to the nearest edge of the platform (fraction)
            es = [e for e in E if e["n"] == n]
            if not es: return None
            edge = [min(e["x"] - min(xs), max(xs) - e["x"], e["y"] - min(ys), max(ys) - e["y"]) for e in es]
            south = sum(1 for e in es if e["y"] > hub["y"]) / len(es)
            return {"n": len(es), "edge_dist_med": sorted(edge)[len(edge) // 2], "south_of_hub": round(south, 2)}
        chests = sum(v for k, v in names.items() if "chest" in k)
        r = {"label": b["label"][:28], "ents": len(E), "size": [round(W), round(H)], "belts": belts,
             "loop_belts": len(cyc), "loops": sorted(sizes, reverse=True)[:4], "chests": chests,
             "collector": rel("asteroid-collector"), "crusher": rel("crusher"), "thruster": rel("thruster"),
             "moves": dict(moves.most_common(10)),
             "power": {k: names[k] for k in ("solar-panel", "accumulator", "steam-turbine", "fusion-generator", "heating-tower") if names[k]},
             "defence": {k: names[k] for k in ("gun-turret", "laser-turret", "rocket-turret", "railgun-turret") if names[k]}}
        rows.append(r)
        agg["platforms"] += 1; agg["with_loop"] += bool(cyc); agg["chests"] += bool(chests)
    for r in rows: print(json.dumps(r, ensure_ascii=False))
    print(dict(agg))


if __name__ == "__main__":
    main()
