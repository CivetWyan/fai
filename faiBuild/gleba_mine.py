"""Learn how players build Gleba freshness lines from the corpus (every blueprint with biochambers):
belt loops ("sushi") vs straight belts and their size against the machine count, what the arms move (loop <-> machine,
with filters), how spoilage leaves the line, how nutrients reach the biochambers, how pentapod eggs are controlled
(circuit conditions), spoil_priority. -> stdout + data/gleba.json"""
import json, collections as C
import geo
from space_mine import follow, cycles

FRESH_R = {"yumako-processing", "jellynut-processing", "bioflux", "nutrients-from-bioflux", "nutrients-from-spoilage",
           "nutrients-from-yumako-mash", "pentapod-egg", "agricultural-science-pack", "iron-bacteria", "copper-bacteria",
           "iron-bacteria-cultivation", "copper-bacteria-cultivation", "bioplastic", "biosulfur", "rocket-fuel-from-jelly",
           "carbon-fiber", "burnt-spoilage", "biolubricant"}


def filt(e):
    f = e.get("f")
    if not f: return []
    if isinstance(f, str): return [f]
    return [x.get("name") for x in f if isinstance(x, dict) and x.get("name")]


def cond(e):
    c = (e.get("cb") or {}).get("circuit_condition")
    if not c or not (e.get("cb") or {}).get("circuit_enabled", True): return None
    return "%s%s%s" % ((c.get("first_signal") or {}).get("name"), c.get("comparator", "<"),
                       c.get("constant", (c.get("second_signal") or {}).get("name")))


def main():
    out, agg = [], C.defaultdict(C.Counter)
    for line in open("data/corpus.jsonl", encoding="utf-8"):
        b = json.loads(line); E = b["entities"]
        names = C.Counter(e["n"] for e in E)
        if not names["biochamber"]: continue
        rs = C.Counter(e.get("r") for e in E if e.get("r"))
        if sum(v for k, v in rs.items() if k in FRESH_R) < sum(rs.values()) * 0.4: continue   # mostly not Gleba-fresh
        g = geo.grid(E)
        nxt = follow(E, g)
        cyc, sizes = cycles(nxt)
        machine_on = {}
        for i, e in enumerate(E):
            if e.get("r"):
                for t in geo.tiles(e): machine_on[t] = e["r"]
        def where(t):
            j = g.get(t)
            if j is None: return "ground"
            n = E[j]["n"]; ty = geo.etype(n)
            if ty in ("transport-belt", "underground-belt", "splitter"): return "loop" if j in cyc else "belt"
            if E[j].get("r"): return "M:" + E[j]["r"]
            return n
        mv = C.Counter(); spoil = C.Counter(); conds = C.Counter(); nutr = C.Counter(); prio = 0
        for e in E:
            if geo.etype(e["n"]) != "inserter": continue
            pk, dr = geo.inserter_ends({"n": e["n"], "x": e["x"], "y": e["y"], "d": e["d"]})
            a, c = where(pk), where(dr)
            fs = filt(e)
            key = f"{a.split(':')[0]}>{c.split(':')[0]}" + (f" f={'/'.join(sorted(fs))}" if fs else "")
            mv[key] += 1
            if e.get("spoil_priority"): prio += 1
            if "spoilage" in fs: spoil[f"{a.split(':')[0]}>{c}"] += 1
            if fs and "nutrients" in fs and c.startswith("M:"): nutr[f"{a.split(':')[0]}>machine"] += 1
            cd = cond(e)
            if cd: conds[f"{a.split(':')[0]}>{c}: {cd}"] += 1
        bio = names["biochamber"]
        r = {"label": str(b["label"])[:30], "path": "/".join(b["path"])[:30], "bio": bio, "ents": len(E),
             "loops": sorted(sizes, reverse=True)[:5], "loop_belts": len(cyc), "belts": len(nxt),
             "recipes": dict(C.Counter({k: v for k, v in rs.items()}).most_common(6)),
             "moves": dict(mv.most_common(10)), "spoilage": dict(spoil.most_common(5)), "circuits": dict(conds.most_common(8)),
             "spoil_priority_arms": prio,
             "sinks": {k: names[k] for k in ("heating-tower", "recycler", "wooden-chest", "iron-chest", "steel-chest",
                                              "passive-provider-chest", "active-provider-chest", "storage-chest") if names[k]}}
        out.append(r)
        agg["loop"][bool(cyc)] += 1
        for k, v in conds.items():
            agg["cond"][k.split(": ")[1].split("<")[0].split(">")[0].split("=")[0].split("≥")[0].split("≤")[0]] += v
        for k, v in spoil.items(): agg["spoil"][k] += v
    for r in out: print(json.dumps(r, ensure_ascii=False))
    print({k: dict(v.most_common(12)) for k, v in agg.items()})
    json.dump(out, open("data/gleba.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
