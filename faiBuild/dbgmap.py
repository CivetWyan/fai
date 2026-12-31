"""ascii map of a Build (debug)"""
import geo
CH = {"transport-belt": "><v^", "underground-belt": "}{", "pipe": "=", "pipe-to-ground": "u", "small-electric-pole": "P", "splitter": "S"}
def show(b, ports=()):
    g = {}
    for e in b.ents:
        w, h = geo.size(e["name"], e["d"]); t = geo.etype(e["name"])
        for i in range(w):
            for j in range(h):
                if e["name"] == "transport-belt": c = {4: ">", 12: "<", 8: "v", 0: "^"}[e["d"]]
                elif t == "underground-belt": c = "U" if e.get("type") == "input" else "D"
                elif t == "inserter": c = {0: "i", 8: "!", 4: "-", 12: "-"}[e["d"]] if e["name"] != "long-handed-inserter" else "L"
                elif t in geo.MACHINE_TYPES: c = "#"
                else: c = CH.get(e["name"], "?")
                g[(e["tx"] + i, e["ty"] + j)] = c
    for p in ports:
        g[tuple(p.get("feed_from", p["belt_tile"]))] = "*"
    xs = [k[0] for k in g]; ys = [k[1] for k in g]
    for y in range(min(ys), max(ys) + 1):
        print("%4d " % y + "".join(g.get((x, y), ".") for x in range(min(xs), max(xs) + 1)))
    print("x from", min(xs))
