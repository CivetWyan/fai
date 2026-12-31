"""Learn how players use circuit signals from the corpus: which entities carry circuit settings, what they read /
what condition they act on, what they are wired to, and in which line (the recipes of the machines next to them).
-> stdout summary + data/circuits.json (pattern counts per entity type and per recipe context)"""
import json, math, os, sys, collections as C
import geo

HERE = os.path.dirname(os.path.abspath(__file__))


def sig(s):
    if not s: return "?"
    return s.get("name") or s.get("type") or "?"


def describe(e):
    """a short pattern string for one entity's circuit settings (signal names kept, numbers dropped)"""
    cb, t = e.get("cb") or {}, geo.etype(e["n"])
    p = []
    if t in ("inserter",):
        if cb.get("circuit_mode_of_operation") in (1,) or cb.get("circuit_set_filters"): p.append("set_filters")
        if cb.get("circuit_condition") and cb.get("circuit_enabled", cb.get("circuit_mode_of_operation", 0) == 0):
            c = cb["circuit_condition"]; p.append("enable:%s%s%s" % (sig(c.get("first_signal")), c.get("comparator", "<"),
                                                                    sig(c.get("second_signal")) if c.get("second_signal") else "N"))
        if cb.get("connect_to_logistic_network"): p.append("logistic_cond")
        if cb.get("circuit_read_hand_contents"): p.append("read_hand")
        if cb.get("circuit_set_stack_size"): p.append("set_stack")
    elif t in ("transport-belt",):
        if cb.get("circuit_read_hand_contents"): p.append("read_belt:%s" % {0: "pulse", 1: "hold", 2: "entire"}.get(cb.get("circuit_contents_read_mode", 0), "?"))
        if cb.get("circuit_enabled") and cb.get("circuit_condition"):
            c = cb["circuit_condition"]; p.append("enable:%s%s" % (sig(c.get("first_signal")), c.get("comparator", "<")))
    elif t in ("assembling-machine", "furnace"):
        if cb.get("set_recipe"): p.append("set_recipe")
        if cb.get("read_contents"): p.append("read_contents")
        if cb.get("read_ingredients"): p.append("read_ingredients")
        if cb.get("read_working"): p.append("read_working")
        if cb.get("circuit_enabled"): c = cb.get("circuit_condition") or {}; p.append("enable:%s%s" % (sig(c.get("first_signal")), c.get("comparator", "<")))
    elif t == "decider-combinator":
        dc = cb.get("decider_conditions") or {}
        conds = dc.get("conditions") or ([dc] if dc.get("first_signal") or dc.get("comparator") else [])
        outs = dc.get("outputs") or ([{"signal": dc.get("output_signal")}] if dc.get("output_signal") else [])
        p.append("decider:" + "&".join("%s%s%s" % (sig(c.get("first_signal")), c.get("comparator", "<"),
                                                    sig(c.get("second_signal")) if c.get("second_signal") else "N") for c in conds)
                 + "->" + ",".join(sig(o.get("signal")) for o in outs))
    elif t == "arithmetic-combinator":
        a = cb.get("arithmetic_conditions") or {}
        p.append("arith:%s%s%s->%s" % (sig(a.get("first_signal")), a.get("operation", "*"),
                                        sig(a.get("second_signal")) if a.get("second_signal") else "N", sig(a.get("output_signal"))))
    elif t == "constant-combinator":
        p.append("constant")
    elif t in ("container", "logistic-container", "storage-tank", "space-platform-hub", "cargo-landing-pad"):
        p.append("read_contents" if cb.get("read_contents", True) else "")
    elif t == "asteroid-collector":
        if cb.get("circuit_set_filters") or cb.get("set_filter"): p.append("set_filters")
        if cb.get("read_contents") or cb.get("include_hands"): p.append("read_contents")
    elif t == "pump" or t == "offshore-pump":
        if cb.get("circuit_condition"): c = cb["circuit_condition"]; p.append("enable:%s%s" % (sig(c.get("first_signal")), c.get("comparator", "<")))
    elif t == "selector-combinator":
        p.append("selector:%s" % cb.get("operation", "?"))
    else:
        p.append(t + ":" + ",".join(sorted(k for k in cb if cb[k] not in (False, None, 0))[:4]))
    return " ".join(x for x in p if x) or "wired"


def main():
    by_type = C.defaultdict(C.Counter)          # entity type -> pattern -> count
    by_recipe = C.defaultdict(C.Counter)        # recipe of the nearest machine -> "type pattern" -> count
    bp_recipe = C.defaultdict(set)              # recipe -> blueprints with circuits next to it
    ex = C.defaultdict(list)
    n_bp = n_bp_c = 0
    for line in open(os.path.join(HERE, "data", "corpus.jsonl"), encoding="utf-8"):
        b = json.loads(line); E = b["entities"]; n_bp += 1
        circ = [i for i, e in enumerate(E) if e.get("cb") or e.get("w")]
        if not circ: continue
        n_bp_c += 1
        machines = [(e["x"], e["y"], e["r"]) for e in E if e.get("r")]
        for i in circ:
            e = E[i]; t = geo.etype(e["n"])
            if t in ("electric-pole", "power-switch", "lamp"): continue
            d = describe(e)
            by_type[t][d] += 1
            if machines:
                mx, my, r = min(machines, key=lambda m: (m[0] - e["x"]) ** 2 + (m[1] - e["y"]) ** 2)
                if (mx - e["x"]) ** 2 + (my - e["y"]) ** 2 <= 36:
                    k = t + " " + d
                    by_recipe[r][k] += 1; bp_recipe[r].add(b["label"] or "?")
                    if len(ex[r]) < 3 and (b["label"] or "?") not in ex[r]: ex[r].append(b["label"] or "?")
    print(f"{n_bp} blueprints, {n_bp_c} use circuits")
    for t, c in sorted(by_type.items(), key=lambda x: -sum(x[1].values()))[:14]:
        print(f"\n== {t} ({sum(c.values())})")
        for k, v in c.most_common(6): print(f"   {v:6d}  {k[:110]}")
    print("\n== per recipe (circuit entities within 6 tiles of a machine on it), top 40 by blueprints")
    for r in sorted(bp_recipe, key=lambda r: -len(bp_recipe[r]))[:40]:
        top = ", ".join(f"{k[:60]} x{v}" for k, v in by_recipe[r].most_common(3))
        print(f"  {r:38s} bps={len(bp_recipe[r]):3d}  {top}")
    json.dump({"by_type": {t: dict(c.most_common(30)) for t, c in by_type.items()},
               "by_recipe": {r: {"blueprints": len(bp_recipe[r]), "examples": ex[r], "patterns": dict(by_recipe[r].most_common(15))}
                             for r in by_recipe}},
              open(os.path.join(HERE, "data", "circuits.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
