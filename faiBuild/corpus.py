"""Corpus: every blueprint the user gave us (md files, gitee, yxgclt.com, BobAAAces), flattened out of books and
normalised to Factorio 2.x (entity renames, 16-way directions). Output: data/corpus.jsonl, one blueprint per line."""
import json, zlib, base64, hashlib, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
BP = os.path.join(HERE, "data", "src")
OUT = os.path.join(HERE, "data", "corpus.jsonl")

RENAME = {  # 1.1 -> 2.0
    "filter-inserter": "fast-inserter", "stack-inserter": "bulk-inserter", "stack-filter-inserter": "bulk-inserter",
    "logistic-chest-active-provider": "active-provider-chest", "logistic-chest-passive-provider": "passive-provider-chest",
    "logistic-chest-storage": "storage-chest", "logistic-chest-buffer": "buffer-chest",
    "logistic-chest-requester": "requester-chest", "curved-rail": "legacy-curved-rail",
    "straight-rail": "legacy-straight-rail",
    "speed-module": "speed-module", "productivity-module": "productivity-module",
}
MAJOR2 = 2


def dec(s):
    return json.loads(zlib.decompress(base64.b64decode(s.strip()[1:])))


def walk(obj, path, src, out, major):
    if "blueprint_book" in obj:
        b = obj["blueprint_book"]
        v = b.get("version")
        mj = (v >> 48) if v else major
        for c in b.get("blueprints") or []:
            walk(c, path + [b.get("label") or "?"], src, out, mj)
    elif "blueprint" in obj:
        b = obj["blueprint"]
        v = b.get("version")
        mj = (v >> 48) if v else major
        ents = []
        for e in b.get("entities") or []:
            d = e.get("direction", 0) or 0
            if mj < MAJOR2:
                d *= 2           # 1.x 8-way -> 2.x 16-way
            r = {"n": RENAME.get(e["name"], e["name"]), "x": e["position"]["x"], "y": e["position"]["y"], "d": d}
            if e.get("recipe"): r["r"] = e["recipe"]
            if e.get("type"): r["t"] = e["type"]                        # underground in/out, loader
            if e.get("items"): r["m"] = e["items"]                      # modules (1.1 dict / 2.0 list)
            if e.get("input_priority") or e.get("output_priority"): r["prio"] = [e.get("input_priority"), e.get("output_priority")]
            if e.get("filter") or e.get("filters"): r["f"] = e.get("filter") or e.get("filters")
            if e.get("quality"): r["q"] = e["quality"]
            if e.get("control_behavior"): r["cb"] = e["control_behavior"]          # circuit settings (read modes, conditions)
            for k in ("use_filters", "filter_mode", "spoil_priority"):
                if e.get(k) is not None: r[k] = e[k]
            r["_no"] = e.get("entity_number")
            for side, cons in (e.get("connections") or {}).items():               # 1.x wires: per entity
                if not isinstance(cons, dict): continue
                for col, lst in cons.items():
                    if col in ("red", "green"):
                        for c in lst: r.setdefault("_w1", []).append([col, c.get("entity_id"), side, c.get("circuit_id", 1)])
            ents.append(r)
        if not ents:
            return
        # wires -> per entity "w": [[other entity index, colour], ...] (circuit network only; copper wires dropped)
        no = {e["_no"]: i for i, e in enumerate(ents) if e.get("_no") is not None}
        COL = {1: "red", 2: "green", 3: "red", 4: "green"}                        # 2.x wire connector ids
        def link(i, j, col):
            if i is None or j is None or i == j: return
            ents[i].setdefault("w", [])
            if [j, col] not in ents[i]["w"]: ents[i]["w"].append([j, col])
        for w in b.get("wires") or []:
            a, ca, z, cz = w
            if ca in COL and cz in COL: link(no.get(a), no.get(z), COL[ca]); link(no.get(z), no.get(a), COL[ca])
        for i, e in enumerate(ents):
            for col, other, side, cid in e.pop("_w1", []):
                link(i, no.get(other), col); link(no.get(other), i, col)
        for e in ents: e.pop("_no", None)
        key = hashlib.sha1(json.dumps(sorted((e["n"], e["x"], e["y"], e["d"]) for e in ents)).encode()).hexdigest()
        out.append({"key": key, "src": src, "path": path, "label": b.get("label"), "desc": (b.get("description") or "")[:300],
                    "major": mj, "entities": ents,
                    "tiles": len(b.get("tiles") or [])})


def sources():
    with open(os.path.join(BP, "queue.json"), encoding="utf-8") as stream:
        q = json.load(stream)
    for x in q:
        if x.get("s") and x["op"] in ("into", "direct"):
            yield x["id"].split("/")[0], x["s"]
    with open(os.path.join(BP, "all.json"), encoding="utf-8") as stream:
        all_entries = json.load(stream)
    for x in all_entries:
        if not x["kind"].startswith("ERR") and "星维" in x["file"]:
            yield "xingwei", x["s"]


def main():
    out, seen = [], set()
    for src, s in sources():
        tmp = []
        walk(dec(s), [], src, tmp, 1)
        for b in tmp:
            if b["key"] not in seen:
                seen.add(b["key"]); out.append(b)
    with open(OUT, "w", encoding="utf-8") as f:
        for b in out:
            f.write(json.dumps(b, ensure_ascii=False) + "\n")
    from collections import Counter
    print(len(out), "blueprints,", sum(len(b["entities"]) for b in out), "entities")
    print(Counter(b["src"] for b in out))
    print(Counter(b["major"] for b in out))


if __name__ == "__main__":
    main()
