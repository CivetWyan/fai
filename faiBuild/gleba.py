"""Gleba freshness lines (v2). Learned from the user's Gleba blueprints (gleba_mine.py, data/gleba.json) and the user's
rules for freshness:

  * a sushi belt LOOP, not a main bus (small loops early, one big loop late); every arm that puts something on a loop
    reads the whole loop and works only while it holds less than that item's cap - nothing floods, nothing waits to rot
  * short-lived intermediates (yumako mash 3 min, jelly 4 min) never touch a belt: they are made on demand right next
    to the machine that uses them - the fruit processor stands beside its consumer and an arm puts the mash / jelly
    straight in. Fruit (60 min) and bioflux (2 h) ride the loop.
  * what a spoiled item turns into decides how it is handled:
      - spoilage (fruit, mash, jelly, nutrients, packs): burnable - it leaves every machine by its own arm and the loop
        by sink arms into heating towers
      - ore (iron / copper bacteria): NOT burnable - bacteria have their own line (design_bacteria), the ore leaves by
        filter arms onto an ore belt; it never goes near a heating tower and never into a fruit loop
      - an enemy (a pentapod egg hatches): dangerous - eggs ride their OWN small loop with only the machines that use
        them; breeding is circuit-gated to what is used, surplus eggs are burnt, turrets guard the egg loop
  * spoiling before the machine (in a processor's output, on the loop) -> spoilage arm / sink; inside the machine (the
    game moves it to the output) -> the machine's spoilage arm; after (on the loop) -> sink arms
  * only breeding (pentapod-egg) and bacteria cultivation make items fresh again; eggs never come from an endless
    source: a few are put in by hand once and the breeders keep them alive
  * cold start: nutrients come from recipes; with no running biochamber an assembler processes fruit into a chest where
    it spoils, a second assembler makes nutrients from that spoilage - gated, it runs only while the loop is short

    y=-6        ========= water header (only over water machines)
    y=-4..-2    [P]a[C]a[P] [M] [G G] [F] [S] [H] [T]   main loop machines (cell: P processor, a arm, C consumer)
    y=-1        p i . s p i o s ...                      arm row (i input, o product - gated, s spoilage / junk)
    y=0/1       >>>>>>>>>>>>>>>>v / ^<<<<<<<<<<<<<<<<    main (fruit) loop
    y=2         t t t                                    transfer arms main loop -> egg loop (gated on the egg loop)
    y=3/4       >>>>>>>>>>>>>>>>v / ^<<<<<<<<<<<<<<<<    egg loop (only egg machines)
    y=5         arm row
    y=6..8      [D] [B] [B] [A] [H] [T] [D]              turrets, breeders, egg users, sink + egg burner, take-off
    y=9/10      water stubs / header"""
import meter
import math, os, json
from collections import Counter
import geo, plan as P, layout as L

N, E_, S_, W_ = 0, 4, 8, 12
BELT_SPEED = {name: items / 8 for name, items in P.BELTS.items()}
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "spoil.json"), encoding="utf-8") as f:
    SPOIL = json.load(f)
NUTRIENT_PER_S = P.BIOCHAMBER_W / P.NUTRIENT_J
SINK = "heating-tower"
SCIENCE_HAND = 2    # one swing can feed two crafts, leave seed even on simultaneous pickups
EGG_FOOD = next(i["amount"] for i in P.R["pentapod-egg"]["ingredients"] if i["name"] == "nutrients")
EGG_BATCH = math.ceil(P.gross_out(P.R["pentapod-egg"]["results"][0], P.BASE_PROD["biochamber"]))
SHORT_TICKS = 5 * 3600         # shorter-lived than nutrients (5 min): made on demand next to its user, never on a belt
BACTERIA = {"iron-bacteria": ("iron-ore", "iron-bacteria-cultivation", "jellynut-processing", "jelly"),
            "copper-bacteria": ("copper-ore", "copper-bacteria-cultivation", "yumako-processing", "yumako-mash")}
ORE_OF = {v[0]: k for k, v in BACTERIA.items()}


def spoils(item): return item in SPOIL


def spoil_kind(item):
    """what spoiling makes of it: 'burn' (spoilage), 'ore' (bacteria: useful, cannot burn), 'danger' (a trigger:
    a pentapod egg hatches an enemy), None (does not spoil)"""
    s = SPOIL.get(item)
    if not s: return None
    if s.get("trigger"): return "danger"
    return "burn" if s.get("result") == "spoilage" else "ore"


def short(item):
    s = SPOIL.get(item)
    return bool(s) and spoil_kind(item) == "burn" and s["ticks"] < SHORT_TICKS


def fresh(st):
    """a step for a loop: it runs in a biochamber or touches anything that spoils"""
    return st["machine"] == "biochamber" or any(spoils(x) for x in st["inputs"] + st["products"])


def wanted(p):
    return p["target"] in BACTERIA or p["target"] in ORE_OF or any(fresh(st) for st in p["stages"])


def _best_arm(names, tech):
    order = ["inserter", "fast-inserter", "bulk-inserter", "stack-inserter"]
    ok = [a for a in list(names) + ["fast-inserter"] if a in order and (tech is None or tech.entity(a))] or ["inserter"]
    return max(ok, key=order.index)


def _assembler(tech):
    return next((a for a in ("assembling-machine-3", "assembling-machine-2", "assembling-machine-1") if tech.entity(a)),
                "assembling-machine-1")


def _speed(m): return (P.ENT.get(m) or {}).get("crafting_speed") or 1


def _out_per_machine(recipe, item, m="biochamber"):
    r = P.R[recipe]
    return _speed(m) / r.get("energy", 1) * P.net_out(r, item, P.BASE_PROD.get(m, 0))


def _nutrient_use(st):
    if st["machine"] != "biochamber": return 0
    return st["crafts_per_s"] * P.R[st["recipe"]].get("energy", 1) / _speed("biochamber") * NUTRIENT_PER_S


def _caps(use, items, loop_tiles, belt, base=6, share=0.5):
    """per item: ~1 lap of its use (at most 15 % of the loop), all together < share of the loop (the rest is room for spoilage on its way out)"""
    lap_s = loop_tiles / BELT_SPEED.get(belt, 1.875)
    # ~1 lap of its use is enough (the makers stand along the loop and refill it every lap); no single item gets
    # more than 15 % of the loop - else it fills the lane its makers drop on and the other lane stays empty
    top = max(base, int(0.15 * loop_tiles * 8))
    thr = {it: min(top, max(base, math.ceil(1.2 * use[it] * lap_s))) for it in items}
    over = sum(thr.values()) / (share * loop_tiles * 8) if thr else 0       # both lanes
    if over > 1: thr = {it: max(4, int(v / over)) for it, v in thr.items()}
    return thr, over > 1


def _batch_floor(thr, sts):
    """a cap must hold what ONE craft gives plus what one craft takes: a nutrients-from-bioflux craft gives 60 (40 +
    50 %), a breeder takes 30 - with a cap of 10 the product arm stops after 10, the other 50 wait in the machine and
    rot (user, 2026-12-15). Raises thr in place; returns {item: (batch out, batch in)} for the why"""
    out_b, in_b = Counter(), Counter()
    for st in sts:
        r = P.R[st["recipe"]]
        for q in st["products"]:
            out_b[q] = max(out_b[q], math.ceil(P.net_out(r, q, P.BASE_PROD.get(st["machine"], 0))))
        for i in r["ingredients"]:
            in_b[i["name"]] = max(in_b[i["name"]], i["amount"])
        if st["machine"] == "biochamber": in_b["nutrients"] = max(in_b["nutrients"], 1)    # fuel
    got = {}
    for it in list(thr):
        need = out_b[it] + in_b[it]
        if need > thr[it]: thr[it] = need; got[it] = (out_b[it], in_b[it])
    return got


def _stage(recipe, machine, count, cps, role):
    r = P.R[recipe]
    return {"recipe": recipe, "machine": machine, "machines": count, "role": role, "crafts_per_s": cps,
            "max_crafts_per_machine": _speed(machine) / r["energy"],
            "inputs": [i["name"] for i in r["ingredients"]], "products": [q["name"] for q in r["results"]],
            "fluids_in": [], "fluids_out": [], "fluid_load": {},
            "belt_load": {i["name"]: i["amount"] * cps for i in r["ingredients"] if not short(i["name"])}}


def _net_nutrients(recipe):
    """The makers fuel each other. Subtract their own burn from each batch."""
    r = P.R[recipe]
    return P.net_out(r, "nutrients", P.BASE_PROD["biochamber"]) - r["energy"] / _speed("biochamber") * NUTRIENT_PER_S


def _add_core(p, n_use, tech):
    recipe = "nutrients-from-yumako-mash"
    am = _assembler(tech)
    cr = n_use / _net_nutrients(recipe)
    fruit = cr * 4 / 2
    pairs = max(1, math.ceil(cr * P.R[recipe]["energy"] / _speed("biochamber") / 2),
                math.ceil(fruit * P.R["yumako-processing"]["energy"] / _speed(am) / 2))
    yp = _stage("yumako-processing", am, 2 * pairs, fruit, "core")
    nm = _stage(recipe, "biochamber", 2 * pairs, cr, "core")
    ignition = _stage("nutrients-from-spoilage", am, pairs, 0, "ignition")
    p["stages"] = [yp, nm, ignition] + p["stages"]
    p["base_inputs"]["yumako"] = p["base_inputs"].get("yumako", 0) + fruit * 60
    p["why_stages"].append(f"gleba: {pairs} nutrient pair(s) need {fruit * 60:.2f} yumako/min in assemblers for "
                           f"{cr * 60:.2f} crafts/min of {recipe}, including their own fuel. "
                           "Steady rates exclude ignition, restarts and spoilage losses.")


def _is_egg_stage(st):
    return any(spoil_kind(x) == "danger" for x in st["inputs"] + st["products"])


def _allocate(st):
    """Use whole machines first. A spare machine should respond only to a shortage."""
    cap = st["max_crafts_per_machine"]
    left = st["crafts_per_s"]
    loads = []
    for _ in range(st["machines"]):
        run = min(cap, max(0, left))
        loads.append(run)
        left -= run
    st["machine_crafts_per_s"] = loads


def _trigger(st, index, cap, batch):
    """A partly loaded machine starts later, in steps of one consumer batch."""
    if index == 0 or "machine_crafts_per_s" not in st:
        return cap
    share = st["machine_crafts_per_s"][index] / st["max_crafts_per_machine"]
    if share >= 1 - 1e-6:
        return cap
    return min(cap, max(1, round(cap * share / batch)) * batch)


def core_plan(item, per_min, base, tier, belt, ro, tech):
    """Split egg fuel from main-loop fuel BEFORE sizing the fruit processors and applying supply limits."""
    def plan(extra=None):
        return P._plan(item, per_min, base | {"nutrients"}, tier, belt, ro, "gleba", tech, extra=extra,
                       electric="coal" not in base)

    p = plan()
    if item != "nutrients" and not any(s["machine"] == "biochamber" for s in p["stages"]):
        return None

    def demand(st):
        ingredients = P.R[st["recipe"]]["ingredients"]
        cost = sum(i["amount"] for i in ingredients if i["name"] == "nutrients")
        return cost * st["crafts_per_s"] + _nutrient_use(st)

    egg_need = sum(demand(s) for s in p["stages"] if _is_egg_stage(s))
    egg_recipe = "nutrients-from-bioflux"
    if egg_need and tech.recipe(egg_recipe) and any("bioflux" in s["inputs"] for s in p["stages"]):
        cr = egg_need / _net_nutrients(egg_recipe)
        # The egg loop needs its own nutrient pair. Supply its bioflux from the main loop.
        recipe = P.R[egg_recipe]
        flux = cr * next(i["amount"] for i in recipe["ingredients"] if i["name"] == "bioflux")
        p = plan({"bioflux": flux})
        # One output arm moves the full batch including built-in productivity.
        batch = P.gross_out(recipe["results"][0], P.BASE_PROD["biochamber"])
        capacity = min(_speed("biochamber") / recipe["energy"], 0.9 * P.pick_arm(1e9, tech=tech)[1] / batch)
        n = max(2, math.ceil(cr / capacity - 1e-9))
        fuel = _stage(egg_recipe, "biochamber", n, cr, "egg-fuel")
        fuel["max_crafts_per_machine"] = capacity
        _allocate(fuel)
        p["stages"].append(fuel)
        p["why_stages"].append(f"gleba: {n} egg-loop biochambers on {egg_recipe} need {flux * 60:.2f} bioflux/min "
                               f"({batch:g} nutrients per batch, {capacity * 60:.2f} crafts/min per output arm)")
        # Waiting for the egg reserve and for bioflux costs working time.
        # Keep a quarter of each science machine's capacity free, and give
        # each its own bioflux cell. A second consumer alone still starves.
        science = next((s for s in p["stages"] if s["recipe"] == "agricultural-science-pack"), None)
        if science:
            science["planned_capacity"] = 0.75 * science["max_crafts_per_machine"]
            users = math.ceil(science["crafts_per_s"] / science["planned_capacity"] - 1e-6)
            for st in p["stages"]:
                if st["recipe"] in ("agricultural-science-pack", "bioflux") and st["machines"] < users:
                    st["machines"] = users
                    st["load"] = round(st["crafts_per_s"] * P.R[st["recipe"]]["energy"] / (_speed(st["machine"]) * users), 3)
            p["why_stages"].append(f"gleba: allow 25% idle time for egg and bioflux delivery. "
                                   f"Use {users} science machine(s) with at least {users} bioflux cell(s).")
        for st in p["stages"]:
            if st["recipe"] == "pentapod-egg":
                _allocate(st)
                rates = [round(v * 60, 2) for v in st["machine_crafts_per_s"]]
                p["why_stages"].append(f"gleba: breeder demand {rates} crafts/min by machine, full machines first")
        egg_need = 0
    # A single fast processor cannot serve several direct-insertion cells.
    procs, rest, short_by = _cell_parts([s for s in p["stages"] if fresh(s) and not _is_egg_stage(s)])
    # Each side of the bioflux machine has room for one processor. Early
    # inserters may require more cells than the bioflux recipe itself needs.
    for st in rest:
        cells_needed = st["machines"]
        for i in P.R[st["recipe"]]["ingredients"]:
            name = i["name"]
            if name not in short_by:
                continue
            proc = short_by[name]
            output = P.net_out(P.R[proc["recipe"]], name, P.BASE_PROD.get(proc["machine"], 0))
            capacity = proc["max_crafts_per_machine"] * output
            cells_needed = max(cells_needed, math.ceil(st["crafts_per_s"] * i["amount"] / capacity - 1e-6))
        if cells_needed > st["machines"]:
            st["machines"] = cells_needed
            st["load"] = round(st["crafts_per_s"] * P.R[st["recipe"]]["energy"] / (_speed(st["machine"]) * cells_needed), 3)
            p["why_stages"].append(f"{st['recipe']} 按相邻加工机的实际供给能力扩为 {cells_needed} 组，果泥和果冻就地直插。")
    cells, _ = _cells(rest, short_by)
    counts = Counter(proc["recipe"] for _, _, (_, left, right) in cells for proc in (left, right) if proc)
    for st in procs:
        n = counts[st["recipe"]]
        if n > st["machines"]:
            st["machines"] = n
            st["load"] = round(st["crafts_per_s"] * P.R[st["recipe"]]["energy"] / (_speed(st["machine"]) * n), 3)
            p["why_stages"].append(f"gleba: {n} x {st['recipe']} to give each consumer its own direct feed")
    n_use = sum(demand(s) for s in p["stages"] if not _is_egg_stage(s) and s.get("role") != "egg-fuel")
    p["base_inputs"].pop("nutrients", None)
    _add_core(p, n_use + egg_need + (per_min / 60 if item == "nutrients" else 0), tech)
    return p


def bacteria_plan(item, per_min, belt, tech, base=None):
    bact = ORE_OF.get(item, item)
    ore, cult, proc, _ = BACTERIA[bact]
    fruit = P.R[proc]["ingredients"][0]["name"]
    cps = per_min / 60 / P.net_out(P.R[cult], bact, P.BASE_PROD["biochamber"])
    # The same arm supplies starter bacteria, bioflux and fuel. Allow for
    # laps without a usable seed and for returning bacteria to the belt.
    capacity = .65 * _speed("biochamber") / P.R[cult]["energy"]
    n = max(1, math.ceil(cps / capacity - 1e-9))
    cultivation = _stage(cult, "biochamber", n, cps, "cultivation")
    cultivation["planned_capacity"] = capacity
    p = {"target": item, "per_min": per_min, "belt": belt,
         "notes": [f"培养 {bact}，保留菌种后直接输出活菌。" if item == bact else
                   f"培养 {bact}，保留菌种，多余细菌在箱中变质为 {ore}。"],
         "stages": [_stage(proc, "biochamber", 1, 0, "starter"), _stage(bact, "biochamber", 1, 0, "starter"), cultivation],
         "base_inputs": {fruit: 0, "bioflux": cps * 60},
         "why_stages": [f"{cult} 每分钟需合成 {cps * 60:.2f} 次。考虑等料和回种，按单机上限的 65% 配置 {n} 台。"
                        f"启动时需要 {fruit}，即使其稳态净耗为零。"]}
    # Cultivation needs a steady bioflux stream, not a free source of
    # preprocessed fruit. Keep each perishable intermediate in a direct cell.
    if "bioflux" not in (base or ()) and all(tech.recipe(rn) for rn in
            ("bioflux", "yumako-processing", "jellynut-processing")):
        bonus = P.BASE_PROD["biochamber"]
        rate = cps / P.net_out(P.R["bioflux"], "bioflux", bonus)
        cells = [_stage("bioflux", "biochamber", 1, rate, "ore-flux")]
        p["base_inputs"].pop("bioflux")
        for part, rn in (("yumako-mash", "yumako-processing"), ("jelly", "jellynut-processing")):
            need = next(x["amount"] for x in P.R["bioflux"]["ingredients"] if x["name"] == part)
            runs = rate * need / P.net_out(P.R[rn], part, bonus)
            cells.append(_stage(rn, "biochamber", 1, runs, "ore-flux"))
            source = P.R[rn]["ingredients"][0]
            p["base_inputs"][source["name"]] = runs * source["amount"] * 60
        # In the integrated ore test one adjacent pair sustained about
        # 10-11 bioflux crafts/min, limited by fresh mash hand-off.
        cells[0]["planned_capacity"] = min(cells[0]["max_crafts_per_machine"], 10 / 60)
        count = max(math.ceil(st["crafts_per_s"] / st.get("planned_capacity", st["max_crafts_per_machine"])
                              - 1e-9) for st in cells)
        for st in cells:
            st["machines"] = max(1, count)
        p["stages"].extend(cells)
        p["why_stages"].append(f"每分钟需要 {cps*60:g} 个生物通量。果泥和果冻由相邻生物舱直插，"
                               f"按每组每分钟 10 次合成布置 {count} 组。")
    _add_core(p, sum(_nutrient_use(st) for st in p["stages"]), tech)
    return p


def set_ore_window(p,seconds,tech=None):
    """Store stop thresholds in the plan before geometry is generated."""
    loops=dict(p.get("ore_lines",{}))
    if p["target"]in ORE_OF and any(st.get("role")=="cultivation"for st in p["stages"]):
        loops[p["target"]]=p
    if seconds is not None:
        if isinstance(seconds,bool)or not isinstance(seconds,(float,int))or not 0<=seconds<=6:
            raise ValueError("ore_window_s 需在 0 到 6 秒之间。")
        if not loops:raise ValueError("只有句芒星培养出矿的产线才能设置积矿停机延时。")
    if not loops:return
    windows={}
    for key,loop in loops.items():
        machines=next(st["machines"] for st in loop["stages"]if st.get("role")=="cultivation")
        # At high throughput, six ore can be in flight on the return
        # before the filtered arm has completed one collection.
        window=seconds if seconds is not None else 2 if machines>=4 and (loop is p or loop["per_min"]>=600-1e-6) else 0
        threshold=max(6,min(40,math.ceil(loop["per_min"]*window/60-1e-9)))
        shorten=bool(machines>=4 and (window or loop.get("smelter_feed")))
        policy=dict(window_s=window,stop_at=threshold,overflow_at=2*threshold,short_reserve=shorten)
        # A small smelter with locally produced bioflux can draw nutrients
        # too early. Reserve the first fruit for ignition and defer seeding.
        if (p["target"] in ("copper-plate","iron-plate") and 45<=p["per_min"]<=120
                and tech and tech.entity("decider-combinator")
                and loop["stages"][1]["machines"]==2
                and any(s["recipe"]=="bioflux" and s.get("role")=="ore-flux" for s in loop["stages"])):
            policy.update(core_limit=18,seed_flux=2)
            p["why"].append("培养环先做营养素，生物通量到 2 再给菌种机进料。两组核心分别在环上营养素达到 18、9 时停果。")
        windows[key]=policy
        loop["ore_control"]=policy
        if window:
            p["why"].append(f"{key} 回流积矿达到 {threshold} 时暂停进料，达到 {2*threshold} 时分流到缓冲箱。按每秒出矿量留出暂存空间。")
    p["ore_windows"]=windows


def add_ore_lines(p, upstream, belt, tech, base):
    """Replace the smelter's ore demand with the actual cost of its bacteria loop."""
    loops = {}
    for ore, recipe in upstream.items():
        rate = p["base_inputs"].get(ore, 0)
        if not rate or not tech.recipe(recipe) or not tech.entity("biochamber"):
            continue
        loop = bacteria_plan(ore, rate, belt, tech, base)
        if any(st["role"] == "cultivation" and st["machines"] >= 4 for st in loop["stages"]):
            loop["smelter_feed"] = True
            p["limit_ore_buffers"] = True
        loops[ore] = loop
        del p["base_inputs"][ore]
        for item, need in loop["base_inputs"].items():
            p["base_inputs"][item] = p["base_inputs"].get(item, 0) + need
        p["why_stages"].append(f"为冶炼行供应 {rate:g} {ore}/分，单独培养细菌并在箱中变质。"
                               "启动和生物通量用料已合并到果实需求。")
    if loops:
        p["ore_lines"] = loops
        p["stages"] = [dict(s, ore_line=ore) for ore, loop in loops.items() for s in loop["stages"]] + p["stages"]


def _core_why(pairs, n_use, per_nm, cap):
    return [f"gleba: nutrients: a core of {pairs} pair(s) at the head of the loop - an assembler turns yumako into "
            f"mash and an arm puts it straight into a biochamber making nutrients-from-yumako-mash (4 mash -> 9 "
            f"nutrients with +50 %, 1 yumako -> 2 mash -> 4.5 nutrients); the two biochambers of a pair fuel each "
            f"other, so the core never waits for fuel from the loop. Needed {n_use * 60:.0f}/min, a pair makes up to "
            f"{2 * per_nm * 60:.0f}/min; the product arms put nutrients on the loop while it holds < {cap}",
            "gleba: cold start: the first nutrient comes from spoilage (10 -> 1, a tenth - far too dear to run "
            "the line on): the first assembler also puts mash into a 1-slot chest behind it (its own output "
            "holds only 8, less than the 10 one nutrient needs); it spoils there and an assembler beside the chest makes "
            "nutrients-from-spoilage and puts it straight into the first biochamber's fuel slot - one "
            "nutrient = 2 crafts = 18 nutrients, the pair then runs itself. The chest feeds the starter only when the loop has no "
            "nutrients. Its own tower clears spoiled starter output so it can restart. The core's first nutrients never "
            "touch the loop - no other machine can take them, so the rest of the line needs no start-up gates"]


def _seed_rate(sts):
    """seeds per second the fruit processors give (the biochamber's +50 % productivity counts for seeds too)"""
    out = Counter()
    for st in sts:
        for q in st["products"]:
            if q.endswith("-seed"):
                out[q] += st["crafts_per_s"] * P.net_out(P.R[st["recipe"]], q, P.BASE_PROD.get(st["machine"], 0))
    return out


def _seed_why(sts, seeds, rate):
    fruit = Counter()
    for st in sts:
        for i in P.R[st["recipe"]]["ingredients"]:
            if i["name"] in ("yumako", "jellynut"): fruit[i["name"] + "-seed"] += st["crafts_per_s"] * i["amount"]
    parts = [f"{sd}: {rate[sd] * 60:.2f}/min out, the {fruit[sd] * 60:.0f} fruit/min eaten here need {fruit[sd] * 60 / 50:.2f} "
             f"trees/min replanted (1 tree = 50 fruit)" for sd in seeds if sd in rate]
    return ("gleba: SEEDS are an output, not junk - every fruit tree is planted from a seed and gives ~50 fruit; processing "
            "drops a seed 2 % of the time, so an assembler gives back exactly 1 seed per tree (any loss and the farms die out) "
            "and a biochamber 1.5 (+50 % productivity) - fruit is processed in biochambers (assemblers for the nutrient "
            "core); the seeds leave by their own take-off for the farms, and the heating tower burns them only when that "
            "output backs up (>= 2 x cap on the loop). " + "; ".join(parts))


class Side:
    """one side of a loop: arm row ya next to loop row yb, machines from y_m (3 rows), away-from-loop sign sgn"""
    def __init__(s, name, ya, yb, y_m, top):
        s.name, s.ya, s.yb, s.y_m, s.top = name, ya, yb, y_m, top
        s.sgn = -1 if top else 1
        s.to_loop, s.from_loop = (N, S_) if top else (S_, N)     # arm direction = pickup side
        s.poles, s.water, s.fluid_out = [], [], []


def _loop(b, belt, x0, x1, y0, y1):
    """a loop: row y0 east, row y1 west, the ends down / up - the band between the rows holds machines (they fill
    the outer lane, machines outside fill the inner lane); returns its length in tiles"""
    for x in range(x0, x1 + 1):
        b.add(belt, x, y0, S_ if x == x1 else E_)
        b.add(belt, x, y1, N if x == x0 else W_)
    for y in range(y0 + 1, y1):
        b.add(belt, x1, y, S_)
        b.add(belt, x0, y, N)
    return 2 * (x1 - x0 + 1) + 2 * (y1 - y0 - 1)


class Ctx:
    def __init__(s, b, tech, belt, thr, junk, keep=(), late=(), hi=0, go=None):
        s.b, s.tech, s.belt, s.thr, s.junk, s.keep = b, tech, belt, thr, list(junk), list(keep)
        s.late, s.hi = set(late), hi     # biochambers off the nutrient chain: they wait until the loop holds >= hi
        s.started = set()                # recipes that already have their one cold-start copy
        s.local_egg_fuel = False
        s.bar = None                     # bacteria spoil chests: slots used (design_bacteria sets it)
        s.export_live = False
        s.go = go                        # the signal "the nutrient chain runs" (bioflux on the loop)
        s.arm = _best_arm(["bulk-inserter"], tech)     # corpus loops: bulk arms (a fast arm misses items on a fast loop)


    def later(s, recipe):
        """staged cold start: the FIRST copy of each recipe takes the few spoilage nutrients; every further copy
        waits (loop nutrients >= hi) - spread over many machines they sit in fuel slots and rot (user, in-game)"""
        if not s.hi: return recipe in s.late
        if recipe in s.late: return True
        if recipe in s.started: return s.go or True     # a further copy of a chain step: once the chain runs
        s.started.add(recipe); return False

    def cap(s, it): return s.thr.get(it, 6)

    def gate(s, side, x, it, op, v):
        return {"read": [x, side.yb], "mode": "entire_belt_hold", "enable_if": [it, op, v]}

    def decide(s, side, x, gate):
        """The free column after a machine holds a decider. The arm sees only its output."""
        s.b.add("decider-combinator", x, side.y_m, N, circuit=gate)
        return {"read": [x, side.y_m], "mode": "hold", "enable_if": [gate["enable_if"][0], ">", 0]}

    def junk_filter(s, st):
        """what leaves a machine by its own arm: spoilage (also what spoiled inside), by-products nothing uses (seeds),
        ore of bacteria that spoiled inside"""
        out = ["spoilage"] + [q for q in st["products"] if q in s.junk] + list(s.keep)
        return list(dict.fromkeys(out))[:5]


def _machine(c, side, x, st, inputs=None, out_gate=True, in_gate=None, out_items=None, late=None, loop_fuel=True,
             input_stack=None):
    """machine at x+1 (3 wide), arms on the arm row: x+1 input, x+2 product, x+3 spoilage / junk"""
    b = c.b
    d = N
    if st["fluids_out"] and not st["fluids_in"]:
        # the fluid product leaves on the side away from the loop: a stub up / down to the output header
        want = N if side.top else S_
        for dd in (N, E_, S_, W_):
            cc = next((k for k in geo.fluid_conns(st["machine"], dd) if k["ptype"] == "output" and k["side"] == want), None)
            if cc: d = dd; break
        else: raise ValueError(f"{st['machine']}: no fluid output on the far side")
        side.fluid_out.append(x + 1 + cc["col"])
    elif st["fluids_in"]:
        if side.top:
            d, pick, ib, ob = L.fluid_rotation(st["machine"], 1, 0)
            cc = pick[ib[0]]
        else:
            d = S_
            cc = next(k for k in geo.fluid_conns(st["machine"], S_) if k["ptype"] == "input")
        side.water.append(x + 1 + cc["col"])
    m = b.add(st["machine"], x + 1, side.y_m, d, recipe=st["recipe"])
    ins = list(st["inputs"]) if inputs is None else list(inputs)
    if st["machine"] == "biochamber" and "nutrients" not in ins and loop_fuel: ins.append("nutrients")
    if late is None: late = st["recipe"] in c.late
    if isinstance(late, list) and in_gate is None and c.hi:
        in_gate = c.gate(side, x + 1, late[0], late[1], late[2])
    elif late and in_gate is None and st["machine"] == "biochamber" and c.hi:
        # not on the nutrient chain: its input arm works only once the loop holds >= hi nutrients, so in a cold start
        # the first (half-fresh) nutrients go to the machines that make more nutrients, not to this one
        in_gate = c.gate(side, x + 1, "nutrients", ">=", c.hi)
    if ins:
        b.add(c.arm, x + 1, side.ya, side.from_loop, filters=ins[:5], circuit=in_gate, override_stack_size=input_stack)
    prods = out_items if out_items is not None else \
        [q for q in st["products"] if q not in c.junk and q not in c.keep and q != "spoilage"]
    if prods:
        circ = c.gate(side, x + 2, prods[0], "<", c.cap(prods[0])) if out_gate else None
        b.add(c.arm, x + 2, side.ya, side.to_loop, filters=prods[:5], circuit=circ)
    b.add("fast-inserter", x + 3, side.ya, side.to_loop, filters=c.junk_filter(st))
    return m


def _row(c, side, slots, x=1):
    """lay the slots along one side from x; returns the x after the last slot"""
    b = c.b
    for kind, w, data in slots:
        side.poles.append(b.add("small-electric-pole", x, side.ya))
        if kind == "M":                     # machines on the loop: data = (st, options for _machine)
            st, o = data
            for k in range(w // 4):
                if k: side.poles.append(b.add("small-electric-pole", x + 4 * k, side.ya))
                _machine(c, side, x + 4 * k, st, **dict({"late": c.later(st["recipe"])}, **o))
        elif kind == "seed":
            # A seed-only processor has no mash/jelly consumer. Insert the
            # perishable side product directly into an adjacent heating tower.
            st = data
            seed = st["planned_for"]
            gate = c.gate(side, x + 1, seed, "<", c.cap(seed))
            _machine(c, side, x, st, out_items=[], in_gate=gate)
            side.poles.append(b.add("small-electric-pole", x + 4, side.ya))
            b.add(SINK, x + 5, side.y_m, N, duty='organic_overflow')
            b.add(c.arm, x + 4, side.y_m + 1, W_, filters=[q for q in st["products"] if short(q)])
        elif kind == "C":                   # cell: [P] a [C] a [P] - the short-lived item goes straight from P into C
            st, left, right = data
            xc = x + (4 if left else 0)
            sh = [i for i in st["inputs"] if short(i)]
            lt = c.later(st["recipe"])
            # the consumer takes fuel only once its own processors have put something in it (it reads itself): an
            # empty consumer never holds the nutrients its processors need to start
            own = {"read": [xc + 1, side.y_m], "mode": "hold", "enable_if": [sh[0], ">=", 1]} if sh else None
            _machine(c, side, xc, st, inputs=[i for i in st["inputs"] if not short(i)], late=lt, in_gate=own)
            for pst, xp, dmid, xmid in ((left, x, W_, xc), (right, xc + 4, E_, xc + 4)):
                if not pst: continue
                if xp != x: side.poles.append(b.add("small-electric-pole", xp, side.ya))
                elif xc != x: side.poles.append(b.add("small-electric-pole", xc, side.ya))
                item = next(q for q in pst["products"] if q in sh)
                _machine(c, side, xp, pst, out_items=[], late=lt)      # no product arm: it never touches the loop
                b.add(c.arm, xmid, side.y_m + 1, dmid, filters=[item])   # processor -> consumer, nothing else
        elif kind == "G":                   # nutrient makers side by side, feeding each other's fuel slot
            st = data
            for k in range(w // 4):
                if k: side.poles.append(b.add("small-electric-pole", x + 4 * k, side.ya))
                # the first maker takes the cold start's nutrients from the loop; the others get fuel only from their
                # neighbour (the arms below) - they never hold loop nutrients, and never stop when the loop runs low
                gate = None
                if st.get("role") == "egg-fuel":
                    trigger = _trigger(st, k, c.cap("nutrients"), EGG_FOOD)
                    gate = c.gate(side, x + 4 * k + 1, "nutrients", "<", trigger)
                _machine(c, side, x + 4 * k, st, loop_fuel=(k == 0 or not c.hi), in_gate=gate)
            for k in range(w // 4 - 1):
                xb = x + 4 * k + 4
                r0 = side.y_m + 1 if side.top else side.y_m      # the two rows nearest the poles of the arm row
                b.add("fast-inserter", xb, r0, W_, filters=["nutrients"])
                b.add("fast-inserter", xb, r0 + 1, E_, filters=["nutrients"])
        elif kind == "F":                   # feed: a stub belt from outside, a gated arm onto the loop
            it = data
            b.add(c.belt, x + 2, side.ya + side.sgn, side.from_loop)
            drop = x + 2
            if side.name == "bacteria":
                # Read a single tile of the ore exit directly above this arm. One
                # backed-up lane holds 4. The second arm still limits the fruit loop.
                ore, = c.keep
                drop = x + 4
                side.poles.append(b.add("small-electric-pole", x + 3, side.ya))
                b.add("fast-inserter", x + 3, side.ya + side.sgn, W_,
                      circuit={"read": [x + 3, side.y_m - 4], "mode": "hold", "enable_if": [ore, "<", 4]})
                b.add(c.belt, drop, side.ya + side.sgn, side.from_loop)
            # what rots on the stub (fruit / nutrients waiting there) goes onto the loop too - the sinks take it;
            # else one spoiled item at the stub's end blocks the feed for good
            b.add("fast-inserter", drop, side.ya, side.to_loop, filters=[it] + (["spoilage"] if spoils(it) else []),
                  circuit=c.gate(side, drop, it, "<", c.cap(it)))
            b.ports.append({"kind": "input", "item": it, "belt_tile": [x + 2, side.ya + side.sgn],
                            "feed_from": [x + 2, side.ya + 2 * side.sgn],
                            "note": f"{it} in: its arm puts it on the {side.name} loop while the loop holds < {c.cap(it)}"})
        elif kind == "H":                   # sink: heating tower, two spoilage arms (never gated), optional egg burner
            burn, egg_gate = data[0], data[1]
            seed = data[2] if len(data) > 2 else None
            b.add(SINK, x + 1, side.y_m, N, duty='organic_overflow')
            # spoilage the line itself uses (carbon, carbon fiber ...): burn only the surplus (>= 2 x its cap)
            sg = c.gate(side, x + 1, "spoilage", ">=", 2 * c.cap("spoilage")) if "spoilage" in c.thr else None
            if sg:          # one gated arm for spoilage, one always-on arm for the junk (seeds)
                b.add(c.arm, x + 1, side.ya, side.from_loop, filters=["spoilage"], circuit=sg)
                rest = [q for q in burn if q != "spoilage"]
                if rest: b.add(c.arm, x + 3, side.ya, side.from_loop, filters=rest[:5])
            else:
                b.add(c.arm, x + 1, side.ya, side.from_loop, filters=burn[:5])
                b.add(c.arm, x + 3, side.ya, side.from_loop, filters=burn[:5])
            if egg_gate:
                # Remove one excess egg per swing. A full bulk hand drains the breeding reserve.
                b.add("fast-inserter", x + 2, side.ya, side.from_loop, filters=["pentapod-egg"],
                      override_stack_size=1, circuit=egg_gate)
            elif seed:      # seeds are an OUTPUT (new trees); burnt only when the seed output backs up and they pile up
                b.add(c.arm, x + 2, side.ya, side.from_loop, filters=[seed],
                      circuit=c.gate(side, x + 2, seed, ">=", 2 * c.cap(seed)))
        elif kind == "T":                   # take-off: filter arm onto an output belt
            it, reserve = data if isinstance(data, tuple) else (data, 0)
            gate = c.gate(side, x + 2, it, ">", reserve) if reserve else None
            b.add(c.arm, x + 2, side.ya, side.from_loop, filters=[it], circuit=gate,
                  override_stack_size=1 if reserve else None)
            fl = N if side.top else S_
            b.add(c.belt, x + 2, side.ya + side.sgn, fl)
            b.add(c.belt, x + 2, side.ya + 2 * side.sgn, fl)
            b.ports.append({"kind": "output", "item": it, "belt_tile": [x + 2, side.ya + 2 * side.sgn], "flow": fl,
                            "note": f"{it} leaves the {side.name} loop here (filter arm); the belt backs up when full"})
        elif kind == "N":                   # nutrient core: [YP] > [NM] <> [NM] < [YP], spoilage assembler behind
            yp, nm, pairs = data
            # When the egg loop has local fuel, the main core supplies light loads and startup only.
            def mash_gate(x_arm, threshold):
                if c.local_egg_fuel:
                    return c.gate(side, x_arm, "nutrients", "<", threshold)
            def fruit_feed(pos, limit):
                # Match the upstream fruit intake to the mash hand. Keep only
                # one nutrient craft's fruit in transit during light demand.
                _machine(c, side, pos, yp, out_items=[], in_gate=mash_gate(pos + 1, limit),
                         input_stack=fruit_hand if c.local_egg_fuel else None)
            mash_batch = next(i["amount"] for i in P.R[nm["recipe"]]["ingredients"] if i["name"] == "yumako-mash")
            fruit_hand = math.ceil(mash_batch / P.net_out(P.R[yp["recipe"]], "yumako-mash"))
            am = _assembler(c.tech)
            r0 = side.y_m + 1 if side.top else side.y_m
            yf = side.y_m - 1 if side.top else side.y_m + 3        # arm row behind the machines (away from the loop)
            ys = side.y_m - 4 if side.top else side.y_m + 4        # the spoilage assembler behind YP1 / NM1
            back, front = (S_, N) if side.top else (N, S_)         # pickup: the machine row / the assembler
            for k in range(pairs):
                xx = x + 16 * k
                if k: side.poles.append(b.add("small-electric-pole", xx, side.ya))
                # YP: an ASSEMBLER (no fuel - it runs in a cold start); mash goes straight into its NM, never a belt
                fruit_feed(xx, c.cap("nutrients"))
                p_mid = b.add("small-electric-pole", xx + 4, side.ya); side.poles.append(p_mid)
                b.add(c.arm, xx + 4, side.y_m + 1, W_, filters=["yumako-mash"],
                      override_stack_size=mash_batch if c.local_egg_fuel else None,
                      circuit=mash_gate(xx + 4, c.cap("nutrients")))
                # NM: fuel only from its partner / the spoilage assembler - never from the loop
                _machine(c, side, xx + 4, nm, inputs=[], loop_fuel=False)
                side.poles.append(b.add("small-electric-pole", xx + 8, side.ya))
                b.add("fast-inserter", xx + 8, r0, W_, filters=["nutrients"])       # NM1 -> NM2 fuel
                b.add("fast-inserter", xx + 8, r0 + 1, E_, filters=["nutrients"])   # NM2 -> NM1 fuel
                _machine(c, side, xx + 8, nm, inputs=[], loop_fuel=False)
                side.poles.append(b.add("small-electric-pole", xx + 12, side.ya))
                b.add(c.arm, xx + 12, side.y_m + 1, E_, filters=["yumako-mash"],
                      override_stack_size=mash_batch if c.local_egg_fuel else None,
                      circuit=mash_gate(xx + 12, c.cap("nutrients") // 2))
                fruit_feed(xx + 12, c.cap("nutrients") // 2)
                # cold start: YP1 also fills a 1-slot chest with mash; it spoils there and this assembler turns
                # the spoilage into nutrients straight into NM1's fuel slot. Not from YP1's output itself: it holds
                # only 8 mash (in-game) and its loop spoilage arm races for them - 10 are needed for one nutrient.
                yc = yf - 1 if side.top else yf + 1
                b.add(am, xx + 3, ys, N, recipe="nutrients-from-spoilage")
                b.add("fast-inserter", xx + 1, yf, back, filters=["yumako-mash"],
                      circuit=mash_gate(xx + 1, 1))    # YP1 -> chest
                b.add("wooden-chest", xx + 1, yc, N, bar=1)
                # Keep a reserve for a restart. Only feed the ignition assembler on an empty nutrient loop.
                b.add("fast-inserter", xx + 2, yc, W_, filters=["spoilage"],
                      circuit=c.gate(side, xx + 2, "nutrients", "<", 1))
                b.add("fast-inserter", xx + 5, yf, front, filters=["nutrients"])     # SA -> NM1 fuel
                # A stale nutrient in SA's output becomes spoilage. Even one blocks every future restart.
                b.add("fast-inserter", xx + 6, yc, W_, filters=["spoilage"])
                b.add(SINK, xx + 7, ys, N, duty='organic_overflow')
                rear = b.add("small-electric-pole", xx + 3, yf)
                b.wires.append((rear, p_mid))
                b.wires.append((rear, b.add("small-electric-pole", xx + 7, yf)))
        elif kind == "S":                   # cold start: assembler fruit -> chest (spoils) -> assembler nutrients
            fruit, recipe = data
            am = _assembler(c.tech)
            low = max(2, c.cap("nutrients") // 3)
            res = [q["name"] for q in P.R[recipe]["results"]]
            seeds = [q for q in res if q.endswith("-seed")]
            b.add(am, x + 1, side.y_m, N, recipe=recipe)
            b.add(c.arm, x + 1, side.ya, side.from_loop, filters=[fruit], circuit=c.gate(side, x + 1, "nutrients", "<", low))
            if seeds: b.add("fast-inserter", x + 3, side.ya, side.to_loop, filters=seeds)
            side.poles.append(b.add("small-electric-pole", x + 4, side.ya))
            b.add("fast-inserter", x + 4, side.y_m + 1, W_, filters=[q for q in res if q not in seeds] + ["spoilage"])
            b.add("wooden-chest", x + 5, side.y_m + 1, N)                          # here it spoils - wanted
            b.add("fast-inserter", x + 6, side.y_m + 1, W_, filters=["spoilage"])  # only what has spoiled, into A2
            side.poles.append(b.add("small-electric-pole", x + 8, side.ya))
            b.add(am, x + 7, side.y_m, N, recipe="nutrients-from-spoilage")
            b.add("fast-inserter", x + 7, side.ya, side.from_loop, filters=["spoilage"])
            b.add("fast-inserter", x + 9, side.ya, side.to_loop, filters=["nutrients"],
                  circuit=c.gate(side, x + 9, "nutrients", "<", c.cap("nutrients")))
        elif kind == "K":                   # bacteria cultivator with its spoil chest and the ore belt above
            st, ore, bact = data
            for k in range(w // 4):
                xx = x + 4 * k
                if k: side.poles.append(b.add("small-electric-pole", xx, side.ya))
                # input only while the loop is not backing up with ore; product (bacteria) onto the loop only while it
                # is short of them (gated at cap) - the cultivators' own seed
                _machine(c, side, xx, st, out_items=[bact], in_gate=c.gate(side, xx + 1, ore, "<", c.cap(ore)))
                # a small hand: a bulk arm grabs every bacterium on the loop at once and the starter thinks there are none
                next(e for e in b.ents if e["tx"] == xx + 1 and e["ty"] == side.ya)["name"] = "fast-inserter"
                # into the spoil chest only while the loop already has enough bacteria for the cultivators: the
                # loop (their own seed) comes first, else the starter from fruit has to keep running
                gate = c.gate(side, xx + 2, bact, ">=", c.seed_reserve)
                # A seed-count circuit controls timing, not what the arm takes. Spoiled
                # fuel in the maturation chest would block the ore-only exit indefinitely.
                b.add("fast-inserter", xx + 2, side.y_m - 1, S_, filters=[bact], circuit=gate)
                if c.export_live:
                    for dy in (2, 3):
                        b.add(c.belt, xx + 2, side.y_m - dy, N)
                else:
                    b.add("wooden-chest", xx + 2, side.y_m - 2, N, bar=c.bar)
                    b.add("fast-inserter", xx + 2, side.y_m - 3, S_, filters=[ore])
                side.poles.append(b.add("small-electric-pole", xx, side.y_m - 2))
        elif kind == "D":                   # turret by the egg loop
            b.add("gun-turret", x + 1, side.y_m, N)
        x += w
    side.poles.append(b.add("small-electric-pole", x, side.ya))
    return x


def _water(b, xs, fluid, y_stub, y_head, kind="input"):
    if not xs: return
    first = len(b.ents)
    for xx in range(0, max(xs) + 1): b.add("pipe", xx, y_head)
    for xx in xs:
        for yy in range(min(y_stub, y_head + 1), max(y_stub, y_head - 1) + 1): b.add("pipe", xx, yy)
    b.ports.append({"kind": kind, "item": fluid, "fluid": True, "belt_tile": [0, y_head], "feed_from": [-1, y_head],
                    "net": list(range(first, len(b.ents))),
                    "note": f"{fluid}: header pipe at y={y_head}, " + ("pipe it into the west end" if kind == "input"
                                                                      else "take it from the west end")})


def _chain(b, poles):
    poles = sorted(poles, key=lambda q: (b.ents[q]["ty"], b.ents[q]["tx"]))
    row = [q for q in poles]
    for a, c in zip(row, row[1:]):
        if b.ents[a]["ty"] == b.ents[c]["ty"]: b.wires.append((a, c))


def _cell_parts(stages):
    short_by = {}
    for st in stages:
        if st.get("planned_for", "").endswith("-seed"):
            continue
        if not any(short(i) for i in st["inputs"]):
            for q in st["products"]:
                if short(q): short_by.setdefault(q, st)
    procs = list(short_by.values())
    return procs, [st for st in stages if st not in procs], short_by


def _cells(st_list, short_by):
    """every machine that uses a short-lived item gets its own processor(s) beside it (left / right)"""
    slots, extra = [], []
    for st in st_list:
        sh = [i for i in st["inputs"] if short(i)]
        if not sh: continue
        need = {i: st["belt_load"].get(i, 0) / max(1, st["machines"]) for i in sh}
        procs = []
        for i in sh:
            pst = short_by.get(i)
            if not pst: continue
            k = max(1, math.ceil(need[i] / max(1e-9, _out_per_machine(pst["recipe"], i, pst["machine"]))))
            procs += [pst] * k
        if len(procs) > 2:
            extra.append(f"gleba: {st['recipe']} needs {len(procs)} processors per machine, only 2 fit beside it")
            procs = procs[:2]
        left, right = (procs + [None, None])[:2]
        for _ in range(st["machines"]):
            slots.append(("C", 4 * (1 + len([q for q in (left, right) if q])), (st, left, right)))
    return slots, extra


def _join_side(b, p, stages, belt, tech, route=True):
    """Put shelf-stable intermediates beside the loops and route them to the feed stubs."""
    import router
    side, groups = L.design(dict(p, stages=stages), belt=belt, gap=2, build_only=True)
    _append_module(b, side, groups, min(y for x, y in b.occ))
    if route:
        b.notes += router.connect(b, p, belt, tech=tech)
    return groups


def _append_module(b, side, groups, top):
    """Move a complete module including all circuit read points and connections."""
    # Leave a routing corridor between the loop and the first west-facing outlet.
    dx = max(x for x, y in b.occ) + 6 - min(x for x, y in side.occ)
    dy = top - min(y for x, y in side.occ)
    def shifted(pt):
        return [pt[0] + dx, pt[1] + dy]
    def poles():
        return [i for i, e in enumerate(b.ents) if geo.etype(e["name"]) == "electric-pole"]
    loop_poles = poles()
    index = []
    for e in side.ents:
        kw = {k: v for k, v in e.items() if k not in ("tx", "ty", "x", "y", "name", "d")}
        if "circuit" in kw:
            r = kw["circuit"]["read"]
            kw["circuit"] = dict(kw["circuit"], read=[shifted(q) for q in r] if isinstance(r[0], list) else shifted(r))
        index.append(b.add(e["name"], e["tx"] + dx, e["ty"] + dy, e["d"], **kw))
    b.wires.extend((index[a], index[c]) for a, c in side.wires)
    for q in side.ports:
        for k in ("feed_from", "belt_tile"):
            if k in q:
                q[k] = shifted(q[k])
        if "net" in q:
            q["net"] = [index[i] for i in q["net"]]
        b.ports.append(q)
    L.link(b, loop_poles, poles()[len(loop_poles):])
    b.notes += side.notes
    for g in groups:
        g["y"] += dy
    return groups


def _with_ore_lines(p, belt, tech, build_only):
    import router
    main = dict(p, stages=[st for st in p["stages"] if not st.get("ore_line")])
    main.pop("ore_lines")
    if wanted(main):
        b, groups, extra = design(main, belt, tech, build_only=True)
        dry = [st for st in main["stages"] if not fresh(st)]
        if dry:
            groups += _join_side(b, main, dry, belt, tech, route=False)
    else:
        b, groups = L.design(main, belt=belt, build_only=True, gap=2)
        extra = dict(why=list(p.get("why", [])), seed=[])
    for ore, loop in p["ore_lines"].items():
        side = design_bacteria(loop, belt, tech, build_only=True)
        for port in side.ports:
            if port['kind']=='input':port['ore_module']=ore
        row = min(q["belt_tile"][1] for q in b.ports if q["kind"] == "input" and q["item"] == ore)
        stages = [st["recipe"] for st in loop["stages"]]
        groups += _append_module(b, side, [dict(stages=stages, y=min(y for x,y in side.occ))], row-4)
    b.notes += router.connect(b, p, belt, tech=tech)
    if build_only:
        return b, groups, extra
    return dict(L.finish(b, p, groups), **extra)


def design(p, belt=None, tech=None, build_only=False):
    """build_only: (Build, groups, extra) before finish - terrain.packed / extend.py lay it into the ground"""
    import tech as TE
    tech = tech or TE.Tech(p.get("researched"))
    if p.get("ore_lines"):
        return _with_ore_lines(p, belt or p["belt"], tech, build_only)
    if p["target"] in BACTERIA or p["target"] in ORE_OF:
        return design_bacteria(p, belt, tech)
    belt = belt or next((b_ for b_ in reversed(list(BELT_SPEED)) if tech.entity(b_)), "transport-belt")
    why = list(p.get("why", []))
    b = L.Build()
    target = p["target"]
    core_st = [s for s in p["stages"] if s.get("role") == "core"]
    st_eg = next((s for s in p["stages"] if s.get("role") == "egg-fuel"), None)
    loop_st = [st for st in p["stages"] if fresh(st) and not st.get("role")]
    side_st = [st for st in p["stages"] if not fresh(st)]
    fl_kinds = {f for st in loop_st for f in st["fluids_in"]}
    out_kinds = {f for st in loop_st for f in st["fluids_out"]}
    if len(out_kinds) > 1 or len(fl_kinds) > 1 or (out_kinds and fl_kinds) or \
            any(st["fluids_out"] and st["fluids_in"] for st in loop_st):
        b.notes.append("gleba: loop steps with fluid products / several fluids are not in the loop layout yet")
        return {"blueprint": None, "place": [], "ports": [], "materials": {}, "size": [0, 0], "notes": b.notes, "why": why}
    water = next(iter(fl_kinds), None)
    # Making spoilage from mash or jelly also produces occasional bacteria.
    # The ore left after a minute cannot be burned in a heating tower.
    incidental_ore = sorted({BACTERIA[x][0] for st in loop_st for x in st["products"] if x in BACTERIA})
    if incidental_ore:
        b.notes.append("制取变质物时产生的少量细菌会变成矿石。请持续收走独立出口的副产矿石，避免堵住环带。")
    # ---- who goes where
    egg_st = [st for st in loop_st if _is_egg_stage(st)]
    main_st = [st for st in loop_st if st not in egg_st]
    proc_st, rest_st, short_by = _cell_parts(main_st)
    used = Counter(x for st in loop_st + side_st for x in st["inputs"])
    junk = sorted({x for st in loop_st for x in st["products"] if x not in used and x != target and not short(x)
                   and x != "spoilage"})
    seed_crops = {st["planned_for"] for st in main_st if st.get("planned_for", "").endswith("-seed")}
    junk = sorted(set(junk) | seed_crops)
    made_main = {x for st in main_st for x in st["products"]} | ({"nutrients"} if core_st else set())
    made_side = {x for st in side_st for x in st["products"]}
    egg_made = {q for s2 in egg_st for q in s2["products"]}
    egg_in = sorted({x for st in egg_st for x in st["inputs"] if x not in egg_made})
    transfer = [x for x in egg_in if x in made_main]
    if st_eg and "bioflux" in made_main:
        bf_e = sum(st.get("belt_load", {}).get("bioflux", 0) for st in egg_st) + st_eg["belt_load"].get("bioflux", 0)
        transfer = [x for x in transfer if x != "bioflux"] + ["bioflux"] * max(1, math.ceil(bf_e / 2.0))
    egg_feed = [x for x in egg_in if x not in made_main and x != "nutrients"]
    main_in = sorted({x for st in rest_st + proc_st for x in st["inputs"] if not short(x)})
    # nutrients: made in the line, or (an extension of a line that has spare) fed in like any other item
    feeds = [x for x in main_in if x not in made_main]
    if any(st["machine"] == "biochamber" for st in loop_st) and "nutrients" not in made_main and "nutrients" not in feeds:
        feeds.append("nutrients")
    target_on = "egg" if target in egg_made else "main"
    takeoff = sorted({x for s2 in side_st for x in s2["inputs"] if x in made_main})
    if target_on == "main" and target in made_main and target not in out_kinds:
        takeoff = [target] + [t for t in takeoff if t != target]
    # cold start: jellynut first - one nut gives 4 jelly (yumako only 2 mash), each spoils into 1 spoilage: twice the
    # spoilage (= nutrients) per fruit for the same waiting
    fruit = next((f for f in ("jellynut", "yumako") if f in feeds), None)
    if fruit:
        junk = sorted(set(junk) | {q["name"] for q in P.R[fruit + "-processing"]["results"] if q["name"].endswith("-seed")})
    if core_st:
        if "yumako" not in feeds: feeds.append("yumako")
        junk = sorted(set(junk) | {"yumako-seed"})
        st_yp, st_nm = core_st
        pairs = st_nm["machines"] // 2
        n_use = st_nm["crafts_per_s"] * _net_nutrients(st_nm["recipe"])
        per_nm = _out_per_machine(st_nm["recipe"], "nutrients")
    # ---- main loop slots
    cell_slots, notes_extra = _cells(rest_st, short_by)
    slots = [("F", 6, it) for it in feeds]   # 6: a feed belt with room on both sides
    if core_st:
        slots.append(("N", 16 * pairs, (st_yp, st_nm, pairs)))
    elif fruit and "nutrients" not in feeds:      # cold start only when the line makes its own nutrients
        slots.append(("S", 10, (fruit, fruit + "-processing")))
    slots += cell_slots
    for st in rest_st:
        if any(short(i) for i in st["inputs"]): continue
        if st.get("planned_for") in seed_crops:
            slots.extend(("seed", 8, st) for _ in range(st["machines"]))
            why.append(f"{st['planned_for']} 由专用加工机取种，果泥或果冻就地直送加热塔。种子先供土壤，余量从独立出口送回农场。")
        elif "nutrients" in st["products"] and st["machine"] == "biochamber":
            slots.append(("G", 4 * max(2, st["machines"]), st))
        else:
            slots.append(("M", 4 * st["machines"], (st, {})))
    seeds = [j for j in junk if j.endswith("-seed")]
    burn = ["spoilage"] + [j for j in junk if j not in seeds and j not in BACTERIA]
    n_sink = max(1 + sum(st["machines"] for st in main_st) // 8, len(seeds))
    slots += [("H", 4, (burn, None, seeds[i] if i < len(seeds) else None)) for i in range(n_sink)]
    slots += [("T", 4, (it, 2) if it in seed_crops and used[it] else it)
              for it in dict.fromkeys(takeoff + seeds + incidental_ore)]
    # ---- both lanes: an arm drops on the FAR lane, so machines outside the loop fill its inner lane and machines
    # inside the loop (the band between its two rows) fill its outer lane - producers are split between them
    top, inner, bot = [], [], []
    flex = []
    for s in slots:
        if s[0] in ("F", "T", "N") or (s[0] in ("C", "M") and (s[2][0]["fluids_in"] or s[2][0]["fluids_out"])):
            top.append(s)               # ports / pipes: outside, the pipe machines on top under their header
        else: flex.append(s)
    # balance by what each slot PUTS on the loop per second (not by width): outside -> inner lane, inside -> outer
    def put(sl):
        k, w, data = sl
        if k == "F": return use_pre.get(data, 0)
        if k in ("C", "M", "G"):
            st = data[0] if k in ("C", "M") else data
            n = 1 if k == "C" else max(1, st["machines"])
            return sum(st["crafts_per_s"] / max(1, st["machines"]) * n * P.net_out(P.R[st["recipe"]], q, P.BASE_PROD.get(st["machine"], 0))
                       for q in st["products"] if not short(q) and q not in junk)
        if k == "N": return n_use
        return 0.05 if k == "S" else 0
    use_pre = Counter()
    for st in main_st + egg_st:
        for it, r_ in st.get("belt_load", {}).items(): use_pre[it] += r_
    lane_out = sum(put(x) for x in top + bot); lane_in = 0.0
    for s in sorted(flex, key=lambda q: -put(q)):
        if s[0] == "S" or lane_in < lane_out or (lane_in == lane_out and sum(x[1] for x in inner) <= sum(x[1] for x in top + bot)):
            inner.append(s); lane_in += put(s)
        elif egg_st or sum(x[1] for x in top) <= sum(x[1] for x in bot): top.append(s); lane_out += put(s)
        else: bot.append(s); lane_out += put(s)
    # production order along the flow (row 0 runs east, top and inner sides both on it; the bottom row comes after):
    # feeds, the cold start, then the nutrient chain in the order it makes things (fruit processing -> bioflux ->
    # nutrient makers), then the other machines, the towers (they burn only spoilage / overflow, after everything
    # had its pass) and the take-offs last. Each item meets its users soon after it is made - not a lap later - and
    # the cold start's nutrients reach the processors / bioflux / nutrient makers before anything else
    depth, need_, d_ = {}, {"nutrients"}, 0
    while True:
        add = [st for st in main_st if st["recipe"] not in depth and any(q in need_ for q in st["products"])]
        if not add: break
        for st in add: depth[st["recipe"]] = d_
        need_ = {i for st in add for i in st["inputs"]}; d_ += 1
    def rank(sl):
        k, w, data = sl
        if k == "F": return (0, 0)
        if k in ("S", "N"): return (1, 0)
        if k == "seed": return (2, 0)
        if k in ("C", "M", "G"):
            st = data[0] if k in ("C", "M") else data
            if st["recipe"] in depth: return (2, -depth[st["recipe"]])
            return (3, 0)
        if k == "H": return (4, 0)
        return (5, 0)
    for sd in (inner, top, bot): sd.sort(key=rank)          # stable: equal ranks keep their order
    if not egg_st:           # outer slots evened out over top / bottom (water machines stay on top, under the header)
        for s in [q for q in top if q[0] in ("F", "T")]:
            if sum(x[1] for x in bot) + s[1] <= sum(x[1] for x in top) - s[1]:
                top.remove(s); bot.append(s)
    # ---- egg loop slots: breeders (water) and the ports outside, egg users and the sink inside
    egg_out, egg_in_s = [], []
    if egg_st:
        egg_out.append(("D", 4, None))
        egg_out += [("F", 4, it) for it in egg_feed]
        if st_eg: egg_in_s.append(("G", 4 * max(2, st_eg["machines"]), st_eg))
        for st in egg_st:
            (egg_out if st["fluids_in"] else egg_in_s).extend([("M", 4, (st, None))] * st["machines"])
        egg_in_s.append(("H", 4, (["spoilage"], None)))
        if target_on == "egg": egg_out.append(("T", 4, target))
        egg_out.append(("D", 4, None))
    W = lambda ss: sum(w for _, w, _ in ss)
    X = max(W(top), W(bot), W(inner) + 1, W(egg_out), W(egg_in_s) + 1, 2 * len(transfer) + 2) + 2
    # ---- loops and caps
    main_tiles = _loop(b, belt, 0, X, 0, 5)
    use = Counter()
    for st in main_st + core_st + egg_st + ([st_eg] if st_eg else []):
        for it, r in st.get("belt_load", {}).items():
            if not short(it) and not (st_eg and st not in main_st and it == "nutrients"): use[it] += r
        if not st_eg or st in main_st: use["nutrients"] += _nutrient_use(st)
    for it in takeoff: use[it] += 1.0
    seed_rate = _seed_rate(main_st + core_st)
    for it, r in seed_rate.items(): use[it] += r
    m_items = sorted((({x for st in main_st + core_st + ([st_eg] if st_eg else []) for x in st["products"] + st["inputs"] if not short(x)} | set(transfer))
                      - set(junk) - ({"spoilage"} - set(main_in))) | set(seeds))
    thr, short_loop = _caps(use, m_items, main_tiles, belt)
    batch_why = _batch_floor(thr, main_st + core_st)
    if core_st and st_eg and sum(st["machines"] for st in egg_st if st["recipe"] == meter.PACK) > 1:
        # Parallel fruit cells can draw fuel simultaneously. Keep three mash
        # batches in circulation while the two core arms stagger their pickups.
        batch = math.ceil(P.net_out(P.R[st_nm["recipe"]], "nutrients", P.BASE_PROD["biochamber"]))
        thr["nutrients"] = max(thr["nutrients"], 3 * batch)
        why.append(f"多台农业瓶设备共用主环，营养素库存上限至少覆盖三批果泥产出，共 {3 * batch} 个。")
    if short_loop: b.notes.append(f"gleba: the main loop ({main_tiles} {belt}) is short for this rate - a faster belt lets more ride")
    # nutrient chain: the nutrient makers and everything they need, back to the fruit (bioflux <- mash / jelly <-
    # processing). In a cold start the few nutrients from spoilage (half fresh) must reach these first; every other
    # biochamber waits until the loop holds hi nutrients - by then the line makes its own
    chain, need = set(), {"nutrients"}
    while True:
        add = {st["recipe"] for st in main_st if st["recipe"] not in chain and any(q in need for q in st["products"])}
        if not add: break
        chain |= add
        need |= {i for st in main_st if st["recipe"] in add for i in st["inputs"]}
    late = {st["recipe"] for st in main_st if st["machine"] == "biochamber" and st["recipe"] not in chain} \
        if chain and fruit and not core_st else set()
    low_n = max(2, thr.get("nutrients", 6) // 3)
    # the gate opens where the cold start stops: the nutrient makers then fuel each other (their own arms), the
    # spoilage nutrients are no longer needed by the chain. A higher gate starves the late machines (tried: cap / 2
    # halved agricultural science - the loop seldom holds that much)
    hi_n = 0 if core_st else low_n        # the core's first nutrients never touch the loop: nothing to stage
    g_in = next((i for st in main_st if "nutrients" in st["products"] and st["machine"] == "biochamber"
                 for i in st["inputs"] if not short(i) and i != "nutrients"), None)
    # further copies of the chain steps (and the egg loop's start-up nutrients) wait for NUTRIENTS, not for bioflux:
    # bioflux on the loop only says it was made - the nutrient makers further on also burn nutrients, and copies that
    # open on the first bioflux grab the few nutrients, so bioflux sits in them and never becomes nutrients (user,
    # in-game). The mark is above where the cold start stops (low_n): what the cold start makes goes to the first copy
    # of each chain step and the nutrient makers; the rest opens once the makers fill the loop
    hi_copy = max(low_n + 2, thr.get("nutrients", 6) // 2)
    egg_go = ["nutrients", ">=", hi_copy]
    c = Ctx(b, tech, belt, thr, junk, keep=incidental_ore, late=late, hi=hi_n, go=egg_go)
    c.local_egg_fuel = bool(st_eg)
    late_eggs = bool(egg_st) and bool(fruit) and "nutrients" in transfer
    s_top = Side("main", -1, 0, -4, True)
    s_in = Side("main", 1, 0, 2, False)          # inside the loop: arms under the top row, machines rows 2..4
    s_bot = Side("main", 6, 5, 7, False)
    _row(c, s_top, top)
    if inner: _row(c, s_in, inner)
    if bot: _row(c, s_bot, bot)
    sides = [s_top] + ([s_in] if inner else []) + ([s_bot] if bot else [])
    egg_thr, cap_e = {}, 0
    if egg_st:
        egg_tiles = _loop(b, belt, 0, X, 7, 12)
        e_items = sorted((set(egg_in) | egg_made) - {"spoilage"})
        use_e = Counter()          # the egg loop: only what ITS machines use (not the whole line's nutrients)
        for st in egg_st + ([st_eg] if st_eg else []):
            for it, r in st.get("belt_load", {}).items(): use_e[it] += r
            use_e["nutrients"] += _nutrient_use(st)
        if target_on == "egg": use_e[target] += 1.0
        egg_thr, _ = _caps(use_e, e_items, egg_tiles, belt)
        batch_why.update({"egg loop " + k: v for k, v in _batch_floor(egg_thr, egg_st + ([st_eg] if st_eg else [])).items()})
        users = sum(s["machines"] for s in egg_st if s["recipe"] == "agricultural-science-pack")
        reserve = SCIENCE_HAND * users if tech.entity("decider-combinator") and "pentapod-egg" in egg_made else 0
        if users and not reserve and "pentapod-egg" in egg_made:
            b.notes.append("gleba: decider combinators unavailable. Science arms have no seed reserve.")
        # Reserve enough for simultaneous science pickups and two breeder batches.
        minimum = reserve + 2 * EGG_BATCH if reserve else 4
        # Larger lines can feed several science arms in one lap. Size the
        # nutrient buffer for all breeders to start plus one refill in transit.
        per_user = SCIENCE_HAND + 2 * EGG_BATCH
        egg_thr["pentapod-egg"] = max(minimum, min(egg_thr.get("pentapod-egg", 6), max(12, users * per_user)))
        if st_eg:
            breeders = sum(s["machines"] for s in egg_st if s["recipe"] == "pentapod-egg")
            egg_thr["nutrients"] = max(egg_thr["nutrients"], (breeders + 1) * EGG_FOOD)
        cap_e = egg_thr["pentapod-egg"]
        ce = Ctx(b, tech, belt, egg_thr, [])
        s_tr = Side("egg", 6, 7, None, False)
        tx = 2                   # transfer arms: main loop (row 5) -> egg loop (row 7), gated on the egg loop
        buffered = late_eggs
        if buffered:
            # nutrients for the egg loop go through a short buffer belt west of the loops: the arm off the main loop
            # works only while the main loop holds >= hi (the nutrient chain is running), the arm onto the egg loop
            # only while the egg loop is short - one condition per arm, each on its own loop. What rots on the buffer
            # goes onto the egg loop too (its tower burns it)
            # the signal: the nutrient makers' own input (bioflux) on the main loop - none in a cold start, always some
            # once the chain runs. NOT the nutrients count: it dips under the cold start mark in normal running too,
            # and each dip would cut the breeders off - their eggs age and the egg loop dies (found in-game)
            b.add(ce.arm, -1, 5, E_, filters=["nutrients"],
                  circuit={"read": [0, 5], "mode": "entire_belt_hold", "enable_if": egg_go})
            for yy in (5, 6, 7): b.add(belt, -2, yy, S_)
            b.add(ce.arm, -1, 7, W_, filters=["nutrients", "spoilage"],      # bulk: breeders burn 30 a craft
                  circuit={"read": [0, 7], "mode": "entire_belt_hold",
                           "enable_if": ["nutrients", "<", 1 if st_eg else ce.cap("nutrients")]})
            s_tr.poles.append(b.add("small-electric-pole", -1, 6))
        for it in transfer:
            if buffered and it == "nutrients": continue
            s_tr.poles.append(b.add("small-electric-pole", tx - 1, 6))
            b.add(ce.arm, tx, 6, N, filters=[it], circuit=ce.gate(s_tr, tx, it, "<", ce.cap(it)))
            tx += 2
        s_tr.poles.append(b.add("small-electric-pole", tx - 1, 6))
        s_ein = Side("egg", 8, 7, 9, False)
        s_eout = Side("egg", 13, 12, 14, False)
        # Gate the input, leaving the product arm free to empty every completed batch.
        breeder_triggers = []

        def egg_opts(side, ss):
            x, es = 1, []
            for kind, w, data in ss:
                if kind == "M":
                    st = data[0]
                    prod = st["products"][0]
                    trigger = ce.cap(prod)
                    if st["recipe"] == "pentapod-egg":
                        if reserve:
                            trigger = _trigger(st, len(breeder_triggers), trigger, EGG_BATCH)
                            # Wake the spare before the consumer gates shut. Leave
                            # room for the other arms to swing during the refill.
                            refill = reserve + max(SCIENCE_HAND, 1 + (users - 1) * SCIENCE_HAND)
                            trigger = min(cap_e, max(trigger, refill))
                        breeder_triggers.append(trigger)
                    gate = ce.gate(side, x + 1, prod, "<", trigger)
                    opts = {"out_gate": False, "in_gate": gate}
                    if reserve and st["recipe"] == "agricultural-science-pack":
                        # Leave a seed even if every science arm picks up on the same tick.
                        gate["requires"] = ["pentapod-egg", ">", reserve]
                        opts["in_gate"] = ce.decide(side, x + 4, gate)
                        opts["input_stack"] = SCIENCE_HAND
                    es.append((kind, w, (st, opts)))
                elif kind == "H":
                    gate = ce.gate(side, x + 2, "pentapod-egg", ">=", cap_e)
                    if reserve:
                        # Allow one batch in transit. During backpressure keep replacing aging eggs.
                        gate["requires"] = ["agricultural-science-pack", ">=", ce.cap("agricultural-science-pack")]
                        gate["or_if"] = ["pentapod-egg", ">=", cap_e + EGG_BATCH]
                        gate = ce.decide(side, x + 4, gate)
                    es.append((kind, w, (data[0], gate)))
                else: es.append((kind, w, data))
                x += w
            return es
        _row(ce, s_ein, egg_opts(s_ein, egg_in_s))
        _row(ce, s_eout, egg_opts(s_eout, egg_out))
        _water(b, s_eout.water + s_ein.water, water, 17, 18)
        sides += [s_tr, s_ein, s_eout]
        if target_on == "egg" and target == "agricultural-science-pack":
            meter.install(b, p["per_min"], tech)
            if tech.entity("arithmetic-combinator"):
                why.append(f"农业瓶出口按 {p['per_min']:g} 瓶/分累计放行量，取瓶后扣除。堵塞时只保留短时余量，环上积瓶会暂停制瓶进料。")
    y_head = -10 if core_st else -6         # above the core's spoilage assembler
    _water(b, s_top.water, water, -5, y_head)
    if out_kinds:
        fo = next(iter(out_kinds))
        _water(b, s_top.fluid_out, fo, -5, y_head, kind="output")
    for sd in sides: _chain(b, sd.poles)
    for a_, c_ in zip(sides, sides[1:]): b.wires.append((a_.poles[0], c_.poles[0]))
    # ---- seed / notes / why
    g_rec = next((st["recipe"] for st in main_st if "nutrients" in st["products"] and st["machine"] == "biochamber"), None)
    if core_st: g_rec = st_eg["recipe"] if st_eg else st_nm["recipe"]
    seed = [{"recipe": "pentapod-egg", "item": "pentapod-egg", "count": 2}] if egg_st else []
    if seed and late_eggs and g_rec:
        # breeding eats 30 nutrients a craft: the eggs go in once the line makes its own nutrients - put in earlier they
        # wait for fuel the egg loop does not get yet, age, and hatch
        seed[0]["after"] = g_rec
    why.append(f"gleba: main (fruit) loop of {main_tiles} {belt} for {[st['recipe'] for st in main_st]}"
               + (f"; the usual layout on the side for {[st['recipe'] for st in side_st]}" if side_st else ""))
    if cell_slots:
        why.append(f"gleba: {sorted(short_by)} live only {[SPOIL[i]['ticks'] // 3600 for i in sorted(short_by)]} min - they never "
                   f"touch a belt: every machine that uses them ({len(cell_slots)} cells) has its own processor beside it and an "
                   f"arm puts them straight in, so they are used seconds after they are made (a product is only as fresh as its "
                   f"stalest ingredient); processors: {[st['recipe'] for st in proc_st]}")
    why.append(f"gleba: arms that put something on a loop read the whole loop and work only below that item's cap {thr} - "
               f"nothing floods the loop, nothing waits long enough to rot")
    if seeds:
        why.append(_seed_why(main_st + core_st, seeds, seed_rate))
    why.append(f"gleba: spoilage{' and ' + str([j for j in junk if j not in seeds]) if len(junk) > len(seeds) else ''} burn: out of every machine by its own arm (also what "
               f"spoiled inside - the game moves it to the output - or in a processor's output before it reached the consumer) "
               f"and off the loop into {n_sink} {SINK}(s) - spoiled food never blocks a machine or the loop")
    if "spoilage" in thr:
        why.append(f"gleba: this line USES spoilage ({[st['recipe'] for st in main_st if 'spoilage' in st['inputs']]}): here spoiling "
                   f"is wanted - the {SINK}s burn spoilage only while the loop holds >= {2 * thr['spoilage']}")
    if egg_st and fruit and "nutrients" in transfer:
        why.append(f"gleba: cold start order: the egg loop's machines are off the nutrient chain - its nutrients come over "
                   f"by a buffer belt west of the loops whose first arm works only while the main loop holds "
                   f"{egg_go[0]} >= {egg_go[2]} (the nutrient makers already fill the loop) - the eggs go in after its first nutrients; breeders "
                   f"then keep their fuel, as their eggs die without breeding" + ("" if core_st else f"; the spoilage nutrients of the cold start stay with {sorted(chain)}"))
    if late:
        why.append(f"gleba: cold start order: the nutrients from spoilage are only half fresh and few - they go to the "
                   f"nutrient chain first ({sorted(chain)}); {sorted(late)} take from the loop only while it holds "
                   f">= {hi_n} nutrients (the cold start runs below that), so they never take fuel the chain needs "
                   f"to get going")
    if core_st:
        why += _core_why(pairs, n_use, per_nm, thr.get('nutrients'))
        if st_eg:
            why.append("gleba: only fill the ignition chest on an empty main nutrient loop. Limit each core "
                       "feed to one craft in transit. The second pair of fruit and mash arms starts below half "
                       "the main limit. Only send backup nutrients to an empty egg loop.")
    if batch_why:
        why.append("gleba: caps hold one craft out + one craft in (else the rest of a batch waits in the machine and "
                   "rots): " + ", ".join(f"{k} {a}+{i}" for k, (a, i) in batch_why.items()))
    if fruit and not core_st:
        why.append(f"gleba: cold start with no running biochamber: an assembler processes {fruit} into a chest while the loop holds "
                   f"< {max(2, thr.get('nutrients', 6) // 3)} nutrients; it spoils there (wanted) and a second assembler makes "
                   f"nutrients from the spoilage - the first biochambers run on that, then the line makes its own")
    if egg_st:
        if reserve:
            why.append(f"gleba: science arms take up to {SCIENCE_HAND} items each only above {reserve} eggs and below "
                       f"the pack cap. The burner clears eggs at {cap_e + EGG_BATCH} in normal operation "
                       f"or {cap_e} while the pack output is backed up.")
        why.append(f"gleba: pentapod eggs hatch when they spoil, so they have their OWN loop ({2 * (X + 1)} {belt}) with only "
                   f"{[st['recipe'] for st in egg_st]}; {transfer} come over from the main loop by gated arms {egg_thr}")
        why.append(f"gleba: breeders take ingredients below their respective egg counts {breeder_triggers}. "
                   f"Egg users stop taking ingredients when their output reaches its cap. "
                   f"Surplus eggs go to the {SINK} one at a time. When "
                   f"nothing is used, breeding and burning keep turning the few eggs over (breeding is the only way to make an "
                   f"egg fresh again), so none gets old enough to hatch; 2 gun turrets guard the egg loop in case one does")
        b.notes.append("gleba: start: put a few pentapod eggs by hand into a breeder (never from an endless chest)"
                       + (f" - only AFTER {g_rec} has made its first nutrients (the cold start feeds the nutrient chain "
                          f"first; eggs put in earlier wait without fuel and hatch)" if seed and seed[0].get("after") else "")
                       + "; load the turrets with ammo")
    else:
        b.notes.append("gleba: no seed needed - the assemblers start the nutrients")
    for q in b.ports:
        if q["kind"] == "output" and q["item"] in incidental_ore:
            q["byproduct"] = True
            q["note"] = "少量细菌变质留下的矿石，需独立收走，不计入培养线的稳态产量。"
    b.notes += notes_extra
    recipes = [st["recipe"] for st in p["stages"] if fresh(st)]
    if build_only:
        return b, [{"y": min(e["ty"] for e in b.ents), "stages": recipes}], {"why": why, "seed": seed}
    groups = [{"stages": recipes}]
    if side_st:
        groups += _join_side(b, p, side_st, belt, tech)
    d = L.finish(b, p, groups)
    d["why"] = why
    d["seed"] = seed
    return d


def _limit_ore_core(c,side,pairs,ore,limit):
    """Use the loop signals to pause fruit intake when the core has enough fuel.
    A second condition preserves the stop on ore accumulation.
    """
    if not limit:return
    if not c.tech.entity("decider-combinator"):
        raise ValueError("培养线双条件限料需要判断运算器。")
    b=c.b
    for i in range(pairs):
        left=1+16*i
        for tile,x,threshold in ((left+1,left,limit),(left+13,left+16,max(2,limit//2))):
            if i>0 and x==left:
                # A multi-pair bank shares the boundary column. Only the
                # small, single-pair arrangement supports this control.
                raise ValueError("营养素库存控制仅支持单对核心的培养线。")
            arm=b.ents[b.occ[tile,side.ya]]
            assert arm.get("filters")==["yumako"]
            gate=c.gate(side,x,ore,"<",c.cap(ore))
            gate["requires"]=["nutrients","<",threshold]
            arm["circuit"]=c.decide(side,x,gate)
            arm["override_stack_size"]=2
            arm["duty"]="starter_fruit"
    b.notes.append(f"矿环营养素达到 {limit} 时暂停核心进果，余矿达到 {c.cap(ore)} 时也停止进料。")


def design_bacteria(p, belt=None, tech=None, build_only=False):
    """iron / copper ore from bacteria. Bacteria live 1 min and become ore - not burnable: their own loop.
      - from zero: a starter cell (fruit processor beside bacteria-from-fruit, 10 % per craft) whose fruit arm works
        only while the loop has no bacteria at all
      - kept and multiplied by cultivation (1 bacteria + bioflux -> 4, fresh again): cultivators put bacteria on the
        loop only while it is short of them, everything else goes into a chest over each cultivator where it spoils into
        ore (wanted) and a filter arm takes only the ore onto the ore belt
      - ore anywhere else (spoiled on the loop / in a machine) leaves by its own filter arm; the tower gets spoilage only"""
    belt = belt or next((b_ for b_ in reversed(list(BELT_SPEED)) if tech.entity(b_)), "transport-belt")
    bact = p["target"] if p["target"] in BACTERIA else ORE_OF[p["target"]]
    ore, cult, proc, mid = BACTERIA[bact]
    fruit = P.R[proc]["ingredients"][0]["name"]
    rate = (p.get("per_min") or 60) / 60          # ore per second
    b = L.Build()
    st_yp, st_nm, _, st_proc, st_start, st_cult, *flux = p["stages"]
    n_cult, cps = st_cult["machines"], st_cult["crafts_per_s"]
    pairs = st_nm["machines"] // 2
    per_nm = _out_per_machine(st_nm["recipe"], "nutrients")
    n_use = sum(_nutrient_use(st) for st in [st_cult, *flux])
    # Leave room for both starter machines to work at full speed when the loop is empty.
    peak = (n_cult + 2 + sum(st["machines"] for st in flux)) * NUTRIENT_PER_S
    use = Counter({bact: cps, "bioflux": cps, "nutrients": peak, fruit: 1})
    use["yumako"] += st_yp["belt_load"]["yumako"]
    for st in flux[1:]:
        use.update(st["belt_load"])
    junk = sorted({q for st in (st_proc, st_yp, *flux) for q in st["products"] if q.endswith("-seed")})
    feeds = ["yumako", "jellynut"] if flux else ["bioflux", fruit] + (["yumako"] if fruit != "yumako" else [])
    slots = [("F", 6, it) for it in feeds]   # 6: a feed belt with room on both sides
    slots.append(("C", 8, (st_start, st_proc, None)))
    if flux:
        slots.extend([("C", 12, tuple(flux))] * flux[0]["machines"])
    slots.append(("K", 4 * n_cult, (st_cult, ore, bact)))
    slots.append(("H", 4, (["spoilage"], None, junk[0] if junk else None)))
    slots += [("H", 4, (["spoilage"], None, sd)) for sd in junk[1:]]
    slots.append(("T", 4, ore))
    slots += [("T", 4, sd) for sd in junk]          # seeds: an output, never just burnt
    outer = [q for q in slots if q[0] in ("F", "K", "T")]       # (the seed take-offs too: ports stay outside)
    inner = [q for q in slots if q not in outer]        # inside the loop: their products ride the other lane
    X = max(sum(w for _, w, _ in outer), sum(w for _, w, _ in inner) + 1, 16 * pairs + 2) + 2
    tiles = _loop(b, belt, 0, X, 0, 5)
    thr, _ = _caps(use, sorted(set(use) | {ore}), tiles, belt)
    thr[bact] = max(4, math.ceil(2 * cps * tiles / BELT_SPEED.get(belt, 1.875)))
    batch_why = _batch_floor(thr, [st_cult, st_start, st_proc, st_yp, st_nm, *flux])
    # A full two circuits of seed on a large smelter feed spoils on the
    # belt. Leave ~1.3 circuits and let the rest spoil beside the ore exit.
    policy=p.get("ore_control",{})
    if policy.get("short_reserve",p.get("smelter_feed")):
        thr[bact] = max(4, math.ceil(.65 * thr[bact]))
    if policy:thr[ore]=policy["stop_at"]
    capB = thr[bact]
    c = Ctx(b, tech, belt, thr, junk, keep=[ore])
    c.seed_reserve = max(2, (capB + int(bool(p.get("smelter_feed")))) // 2)
    c.export_live = p["target"] == bact
    # spoil chest size: bacteria spoil in 1 min; per chest about (rate / cultivators) x 90 s of them, 50 a slot. A big
    # chest kept the cultivators running for many minutes after the ore exit was full (user, in-game)
    per_chest = rate / max(1, n_cult) * 90
    c.bar = max(1, math.ceil(per_chest / 50))
    s = Side("bacteria", -1, 0, -4, True)
    s_in = Side("bacteria", 1, 0, 2, False)
    n0 = len(b.ents)
    _row(c, s, outer)
    x_in_end = _row(c, s_in, inner)
    # the core below the loop (the top side's far side holds the ore belt): its nutrients ride west, then up and east
    s_bot = Side("bacteria", 6, 5, 7, False)
    _row(c, s_bot, [("N", 16 * pairs, (st_yp, st_nm, pairs))])
    for e in b.ents[n0:]:            # the starter's fruit arm: only while the loop has (almost) no bacteria
        if e.get("filters") == [fruit, "nutrients"] and e["ty"] == s_in.ya and e["tx"] <= 8:
            e["circuit"] = {"read": [e["tx"], 0], "mode": "entire_belt_hold", "enable_if": [bact, "<", 1]}
            e["name"] = "fast-inserter"      # a small hand: a bulk arm would push a whole stack of fruit per opening
    stop = {"mode": "entire_belt_hold", "enable_if": [ore, "<", c.cap(ore)]}
    for e in b.ents[n0:]:            # the starter's mid arm (processor -> consumer): not while the ore exit backs up
        if e.get("filters") == [mid] and e["name"].endswith("inserter") and e["ty"] == s_in.y_m + 1 and e["tx"] <= 8:
            e["circuit"] = dict(stop, read=[e["tx"], 0])
        if e.get("filters") == ["yumako"] and e["ty"] == s_bot.ya:
            e["circuit"] = dict(stop, read=[e["tx"], s_bot.yb])
    _limit_ore_core(c, s_bot, pairs, ore, policy.get("core_limit"))
    if policy.get("seed_flux"):
        # The first two inner slots are the starter and the bioflux bank.
        # Keep the low-bacteria trigger and the bioflux limit on their arms.
        arm=b.ents[b.occ[2,s_in.ya]]
        if arm["filters"]!=[fruit,"nutrients"] or not flux:
            raise ValueError("培养环缺少本地菌种启动入口。")
        gate=dict(arm["circuit"],read=[1,s_in.yb],requires=["bioflux",">=",policy["seed_flux"]])
        arm.update(circuit=c.decide(s_in,1,gate),duty="wait_for_bioflux",override_stack_size=1)
        arm=b.ents[b.occ[10,s_in.ya]]
        if arm["filters"]!=["yumako","nutrients"]:
            raise ValueError("培养环缺少生物通量制备入口。")
        gate=c.gate(s_in,9,"nutrients",">=",1)
        gate["requires"]=["bioflux","<",c.cap("bioflux")]
        arm.update(circuit=c.decide(s_in,9,gate),duty="reserve_ignition",override_stack_size=2)
    # what is still on its way when the exit is full (bacteria on the loop / in machines spoil into ore): a filter arm
    # puts the loop's ore into a buffer chest once the loop holds >= 2 x cap (the cultivators stop at 1 x cap) - the
    # loop never fills with ore; take the chest's ore out by hand / with the ore exit when it runs again
    xr = x_in_end + 1                # right after the inner row's last pole (it powers the arm)
    # A bulk hand can take all 12, briefly clearing the stop signal and restarting the line.
    b.add("fast-inserter", xr, s_in.ya, N, filters=[ore],
          circuit={"read": [xr, 0], "mode": "entire_belt_hold", "enable_if": [ore, ">=", 2 * c.cap(ore)]})
    b.add("wooden-chest", xr, s_in.ya + 1, N)
    for xx in range(0, X + 1): b.add(c.belt, xx, s.y_m - 4, W_)       # the ore belt over the spoil chests
    # ONE ore exit: the take-off arm's belt (ore of bacteria that spoiled on the loop / in a machine) runs on up and
    # side-loads onto the same ore belt as the spoil chests - one place collects all the ore
    if c.export_live:
        b.ports.append({"kind": "output", "item": bact, "belt_tile": [0, s.y_m - 4], "flow": W_,
                        "note": "优先为培养环保留菌种，剩余活菌直出。请就近使用，及时分离变质后的矿石。"})
    else:
        tk = next(x for x in b.ports if x["kind"] == "output" and x["item"] == ore)
        b.ports.remove(tk)
        for yy in range(tk["belt_tile"][1] - 1, s.y_m - 4, -1): b.add(c.belt, tk["belt_tile"][0], yy, N)
        b.ports.append({"kind": "output", "item": ore, "belt_tile": [0, s.y_m - 4], "flow": W_,
                        "note": f"all {ore}: from the spoil chests over the cultivators and (side-loaded) from the loop take-off"})
    row = [q for q in s.poles if b.ents[q]["ty"] == s.ya]
    _chain(b, row)
    _chain(b, s_in.poles)
    _chain(b, s_bot.poles)
    b.wires.append((row[0], s_in.poles[0]))
    b.wires.append((s_in.poles[0], min(s_bot.poles, key=lambda q: b.ents[q]["tx"])))
    for q in s.poles:
        if b.ents[q]["ty"] != s.ya:
            near = min(row, key=lambda r: abs(b.ents[r]["tx"] - b.ents[q]["tx"]))
            b.wires.append((near, q))
    why = [f"gleba: {bact} -> {ore}: their own loop of {tiles} {belt}, never in a fruit loop - spoiled bacteria are ore, which "
           f"cannot burn",
           f"gleba: from zero: {proc} beside {bact} (from {mid}, 10 % chance; {mid} goes straight in, never on a belt) - its fruit "
           f"arm works only while the loop holds < 1 {bact}",
           f"gleba: kept and multiplied: {n_cult} x {cult} (1 + bioflux -> 4, the only way bacteria get fresh again); they put "
           f"{bact} on the loop only below {capB}, the rest into the chest above each one where it spoils into {ore} - here "
           f"spoiling is wanted - and a filter arm takes only {ore} onto the ore belt; cultivators take no input while the "
           f"loop holds >= {c.cap(ore)} {ore}",
           f"gleba: {ore} anywhere else (spoiled on the loop / in a machine) leaves by a filter arm whose belt joins the same ore belt - one ore exit; the {SINK} gets spoilage only",
           f"gleba: when the {ore} exit is full everything stops: each spoil chest uses only {c.bar} slot(s) (~90 s of "
           f"bacteria), so it fills, the cultivator backs up, its ore reaches the loop and the cultivators take nothing "
           f"while the loop holds >= {c.cap(ore)} {ore}; core inputs and the starter's {mid} arm stop too. "
           f"Each raw feed stops at 4 ore on the outlet tile above it. What still spoils on the way "
           f"goes into a buffer chest at >= {2 * c.cap(ore)} - the loop never fills with ore",
           _seed_why([st_proc, st_yp, *flux], junk, _seed_rate([st_proc, st_yp, *flux]))] + _core_why(pairs, n_use, per_nm, c.cap("nutrients"))
    if batch_why:
        why.append("gleba: caps hold one craft out + one craft in: " + ", ".join(f"{k} {a}+{i}" for k, (a, i) in batch_why.items()))
    if c.export_live:
        why = list(p.get("why", [])) + ["活菌从培养机直接输出，优先保留繁殖菌种。环上变质的细菌作为矿石单独排出。"]
    b.notes.append("gleba: no seed needed - nutrients start from the assemblers, bacteria from fruit")
    if build_only:
        return b
    d = L.finish(b, p, [{"stages": [st["recipe"] for st in p["stages"]]}])
    d["why"] = why
    d["seed"] = []
    return d
