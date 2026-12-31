"""Production planner: target item + rate -> recipe stages, machine counts, belt contents, arm choice.
Recipe-agnostic (works for items no blueprint in the corpus makes); the player conventions come from
data/knowledge.json (which items players put on one belt, which intermediates they feed machine-to-machine)."""
import json, math, os
import geo
from functools import lru_cache
from itertools import combinations
import planner_reference as ref
import planet_resources as resources

HERE = os.path.dirname(os.path.abspath(__file__))
R, I, ENT = geo.GD["recipes"], geo.GD["items"], geo.GD["entities"]
with open(os.path.join(HERE, "data", "knowledge.json"), encoding="utf-8") as knowledge_file:
    K = json.load(knowledge_file)

# A default line starts at the planet's real sources. A player can
# explicitly add a bus feed, but an absent material is never a generic ore.
PLANET_BASE = {key: (set(v), resources.ABOUT[key]) for key, v in resources.LOCAL.items()}
DEFAULT_BASE = set(PLANET_BASE["nauvis"][0])


def base_for(planet):
    planet = planet or "nauvis"
    if planet not in PLANET_BASE:
        raise ValueError(f"未知星球 {planet}，请指定有效地表。")
    return set(PLANET_BASE[planet][0])


def base_adjustments(text, resolve=ref.resolve):
    """Shared syntax for the API, command line and test stand."""
    tokens = []
    for part in text.replace("，", ",").split(","):
        raw = part.strip()
        if not raw:
            continue
        name = resolve(raw.removeprefix("-").strip())
        if name not in I and not is_fluid(name):
            raise ValueError(f"无法识别外供原料 {raw}")
        tokens.append(("-" if raw.startswith("-") else "") + name)
    return tokens


BELTS = {name: ref.fact(name, "belt-speed", speed) for name, speed in
         [("transport-belt", 15), ("fast-transport-belt", 30), ("express-transport-belt", 45), ("turbo-transport-belt", 60)]}
# items/s an arm moves from a belt into a machine, no stack bonus research (approximate, conservative)
ARMS = [("burner-inserter", 0.5), ("inserter", 0.8), ("long-handed-inserter", 1.1), ("fast-inserter", 2.2),
        ("bulk-inserter", 4.0)]
MACHINES = {"crafting": ["assembling-machine-1", "assembling-machine-2", "assembling-machine-3"],
            "advanced-crafting": ["assembling-machine-1", "assembling-machine-2", "assembling-machine-3"],
            "smelting": ["stone-furnace", "steel-furnace", "electric-furnace"],
            "chemistry": ["chemical-plant"], "crafting-with-fluid": ["assembling-machine-2", "assembling-machine-2", "assembling-machine-3"],
            "oil-processing": ["oil-refinery"], "centrifuging": ["centrifuge"],
            "organic": ["biochamber"]}       # yumako / jellynut processing: biochamber (+50% productivity), as the corpus does
with open(os.path.join(HERE, "data", "surface.json"), encoding="utf-8") as surface_file:
    SURF = json.load(surface_file)
# a space platform is its own kind of "planet": no gravity / pressure; raw input = asteroid chunks from collectors
SURF["planets"].setdefault("space-platform", {"gravity": 0, "pressure": 0, "magnetic-field": 0, "solar-power": 100})


def surface_ok(conds, planet):
    """recipe / building surface conditions (e.g. recycler: magnetic-field 99 = Fulgora only)"""
    props = dict(SURF["defaults"]); props.update(SURF["planets"].get(planet, {}))
    bad = []
    for c in conds or []:
        v = props.get(c["property"], 0)
        if v < c.get("min", -1e18) or v > c.get("max", 1e18):
            bad.append(f"{c['property']}={v} not in [{c.get('min')}, {c.get('max')}]")
    return bad


SKIP_CATEGORIES = {"recycling", "recycling-or-hand-crafting", "parameters"}
# Only dismantle useful direct scrap products. Including all reverse recipes
# would let a plate or a circuit "make" its own ingredients.
SALVAGE = {
    "iron-plate": ("iron-gear-wheel-recycling",),
    "copper-plate": ("low-density-structure-recycling", "copper-cable-recycling"),
    "plastic-bar": ("low-density-structure-recycling",),
    "iron-ore": ("concrete-recycling",),
}


def is_fluid(name):
    return name not in I and any(x.get("type") == "fluid" and x["name"] == name
                                 for r in R.values() for x in r.get("results", []) + r.get("ingredients", []))


@lru_cache(maxsize=2048)
def _sources(item):
    return tuple(n for n, r in R.items() if r.get("category") not in SKIP_CATEGORIES
                 and "barrel" not in n and not n.startswith("parameter")
                 and any(x["name"] == item for x in r["results"]) and net_out(r, item) > 0)


def recipes_for(item, base=None):
    def priority(n):
        probability = max(x.get("probability", 1) for x in R[n]["results"] if x["name"] == item)
        seen = (K["recipes"].get(n) or {}).get("blueprints", 0)
        return probability < 0.05, chain_cost(n, base), n != item, -seen, len(R[n]["ingredients"]), n
    return sorted(_sources(item), key=priority)


def chain_cost(rn, base=None, depth=0):
    return _cost(rn, frozenset(DEFAULT_BASE if base is None else base), 7 - depth)


@lru_cache(maxsize=16384)
def _cost(rn, base, remaining):
    """A depth-limited estimate. Cache by remaining depth so query order cannot affect it."""
    if remaining <= 0:
        return 50
    r = R[rn]
    cost = 1 + 2 * max(0, len(r["results"]) - 1)
    # A positive-net fluid loop still needs a priming delivery and a
    # protected draw-off. Prefer a locally feasible cold-start route.
    if any(x["type"] == "fluid" and net_in(r, x) == 0 for x in r["ingredients"]):
        cost += 2
    for x in r["ingredients"]:
        if x["name"] in base or net_in(r, x) <= 0:
            continue
        cost += min((_cost(n, base, remaining - 1) for n in _sources(x["name"]) if n != rn), default=20)
    return cost


BASE_PROD = {name: ref.fact(name, "base-productivity", 50) / 100
             for name in ("biochamber", "foundry", "electromagnetic-plant")}
BIOCHAMBER_W = ref.fact("biochamber", "power_kw", 500) * 1000
NUTRIENT_J = ref.fact("nutrients", "fuel_mj", 2) * 1e6


def machine_for(recipe, tier=None, tech=None, planet=None):
    """Respect research, terrain and explicit tiers before considering local alternatives."""
    r = R[recipe]
    if tech and recipe in getattr(tech,"machine_override",{}):
        return tech.machine_override[recipe]
    categories = [r.get("category", "crafting"), *(r.get("additional_categories") or [])]
    limit = tier or (9 if tech and tech.researched is not None else 2)
    choices = []
    for category in categories:
        machines = MACHINES.get(category)
        if machines is None:
            machines = [m for m, e in ENT.items() if e.get("type") in geo.MACHINE_TYPES
                        and category in (e.get("crafting_categories") or [])]
        # The normal automatic tier stops at steel furnaces. Platforms need an electric one.
        available = machines if planet == "space-platform" and category == "smelting" and tier is None else machines[:limit]
        for m in reversed(available):
            if category not in (ENT.get(m, {}).get("crafting_categories") or []) or (tech and not tech.entity(m)):
                continue
            if planet and surface_ok(geo.GD["surface_conditions"].get(m), planet):
                continue
            if planet == "space-platform" and category == "smelting" and m != "electric-furnace":
                continue
            if m not in choices:
                choices.append(m)
    if not choices:
        return None
    primary = choices[0]
    if tier is not None or not planet:
        return primary
    # An optional biochamber changes the fuel chain, so only the dedicated organic
    # planner can introduce one. Require both graph and game support for upgrades.
    candidates = [m for m in choices[1:] if m != "biochamber" and
                  (ref.local_candidate(recipe, m, planet) or ref.imported_candidate(recipe, m, planet))]
    def score(m):
        return BASE_PROD.get(m, 0), ENT[m].get("crafting_speed") or 1, ref.votes(recipe, m)
    return max([primary, *candidates], key=score)


def gross_out(x, prod):
    """Physical output transported by an arm, including returned ingredients."""
    n = amount(x)
    return n + prod * max(0.0, n - x.get("ignored_by_productivity", 0) * x.get("probability", 1))


def net_out(r, item, prod=0.0):
    """what one craft of r adds of item: products (+ the machine's productivity on the part not ignored by it) minus
    what it eats of the same item (kovarex: 41 - 40 = 1 U-235; pentapod egg in a biochamber: 2 + 0.5*1 - 1 = 1.5)"""
    made = sum(gross_out(x, prod) for x in r["results"] if x["name"] == item)
    return made - sum(x["amount"] for x in r.get("ingredients", []) if x["name"] == item)


def line_surplus(stages, item):
    """Net output per second, computed before rounding individual belt and pipe loads."""
    net = sum(st["crafts_per_s"] * net_out(R[st["recipe"]], item, BASE_PROD.get(st["machine"], 0))
              for st in stages)
    return 0.0 if abs(net) < 1e-5 else net


def net_in(r, x):
    """what one craft of r really uses of ingredient x: a crusher gets 30% of its chunk back, kovarex all its U-235"""
    return max(0.0, x["amount"] - sum(amount(y) for y in r["results"] if y["name"] == x["name"]))


@lru_cache(maxsize=256)
def _reachable(planet, base, tier, research):
    """Close the set of real inputs under unlocked surface-compatible recipes.

    Check the entire chain before ranking by cost. A cheap recipe that requires
    a foreign ocean or an asteroid crusher must not displace a viable one.
    """
    import tech as TE
    tech = TE.Tech(research)
    have = set(base)
    salvage = {rn for routes in SALVAGE.values() for rn in routes
               if R[rn]["ingredients"][0]["name"] in base} if planet == "fulgora" else set()
    jobs = {}
    for rn, recipe in R.items():
        if rn not in salvage and (recipe.get("category") in SKIP_CATEGORIES or "barrel" in rn or rn.startswith("parameter")):
            continue
        if not tech.recipe(rn) or surface_ok(SURF["recipes"].get(rn), planet):
            continue
        requires = {x["name"] for x in recipe["ingredients"] if net_in(recipe, x) > 0}
        products = {x["name"] for x in recipe["results"] if net_out(recipe, x["name"]) > 0}
        if rn in salvage:
            products = {item for item in products if rn in SALVAGE.get(item, ())}
        if products:
            jobs[rn] = requires, products
    possible = set()
    while True:
        before = len(have)
        for rn, (requires, products) in list(jobs.items()):
            if requires <= have:
                del jobs[rn]
                if machine_for(rn, tier, tech, planet):
                    possible.add(rn)
                    have.update(products)
        if len(have) == before:
            return frozenset(possible)


def amount(x):
    a = x["amount"] if "amount" in x else (x.get("amount_min", 0) + x.get("amount_max", 0)) / 2
    return (a + x.get("extra_count_fraction", 0)) * x.get("probability", 1)        # expected count per craft


def pick_arm(per_s, long=False, tech=None):
    for n, cap in ARMS:
        if (n == "long-handed-inserter") != long: continue
        if n == "burner-inserter": continue
        if tech is not None and not tech.entity(n): continue
        if per_s <= cap * 0.9: return n, cap
    if long: return ("long-handed-inserter", 1.1)
    best = [(n, c) for n, c in ARMS if n not in ("burner-inserter", "long-handed-inserter") and (tech is None or tech.entity(n))]
    return best[-1] if best else ("inserter", 0.8)


def pair_score(a, b):
    return next((v for key, v in K["rules"]["mixed_belts_common"]
                 if set(key.split("+")) >= {a, b}), 0)


BURNER_FURNACES = {"stone-furnace", "steel-furnace"}


def furnace_coal(recipe, machine):
    """Fuel per craft at normal quality. Standby and restart buffers are separate."""
    if machine not in BURNER_FURNACES:
        return 0.0
    seconds = R[recipe].get("energy", 0.5) / ENT[machine]["crafting_speed"]
    return seconds * ref.fact(machine, "power_kw", 90) / (1000 * ref.fact("coal", "fuel_mj", 4))


def _shared_fluid_capacity(p):
    """Reserve one producer when unequal fluid demands compete during filling."""
    if p["planet"] in ("gleba", "space-platform"):
        return
    sinks = {}
    for st in p["stages"]:
        for name in st["fluids_in"]:
            sinks.setdefault(name, set()).add(st["recipe"])
    for st in p["stages"]:
        if len(st["fluids_out"]) != 1 or st.get("coolant") or st["products"]:
            continue
        fluid = st["fluids_out"][0]
        n = len(sinks.get(fluid, ()))
        if n < 2 or fluid in p.get("recovered_per_min", {}):
            continue
        # Trial data: a shared solution tank can feed the fastest consumer
        # first for many minutes. A third competing recipe requires more margin.
        threshold = 0.9 if n == 2 else 0.75
        installed = st["machines"]
        load = st["crafts_per_s"] / (installed * st["max_crafts_per_machine"])
        if load + 1e-6 < threshold:
            continue
        st["machines"] += 1
        st["load"] = round(st["load"] * installed / st["machines"], 3)
        st["reserve_machines"] = 1
        p["why"].append(f"{fluid} 同时供给 {n} 道工序，理论负荷 {load:.1%}。"
                        f"为减少启动时的抢料，{st['recipe']} 从 {installed} 台增至 {installed+1} 台。"
                        "原料净耗按目标产量计算，冷启动时可能需要更多。")


def _shared_oil_control(p, tech):
    """Keep cracking from using up the electrolyte feed to fill an idle pipeline."""
    if (p["planet"] != "fulgora" or "heavy-oil" not in p["supply_limits"]
            or p["target"] == "light-oil" or p.get("required_sections", 1) != 1
            or not tech.entity("storage-tank") or not tech.entity("decider-combinator")):
        return
    stages = p["stages"]
    if not any(s["recipe"] == "electrolyte" for s in stages):
        return
    for st in stages:
        if (st["recipe"] == "heavy-oil-cracking" and st["machine"] == "chemical-plant"
                and st["machines"] == 1 and any("light-oil" in s["fluids_in"] for s in stages)):
            # Three batches fill a short header and leave about 80 in the tank.
            st["light_oil_limit"] = 80
            p["why"].append("重油限供时，裂解和电解液共用重油。储罐内轻油达到 80 时暂停裂解，"
                            "降到 80 以下自动恢复，减少启动时占用的重油。")


def _shared_solid_capacity(p, tech, auto):
    """Protect short, busy rows feeding more branches than they have machines.

    A shared upstream ingredient needs the same headroom. Sizing just the
    downstream row can leave it waiting on its own feed. Use full conveyor
    speed only for the transient check, keeping net resource usage unchanged.
    """
    if p["planet"] in ("gleba", "space-platform") or p.get("required_sections") != 1:
        return

    def single_output(st):
        return (len(st["products"]) == 1 and not st["fluids_out"]
                and st.get("max_crafts_per_machine") and not st.get("reserve_machines")
                and st.get("load", 0) > 0)

    def utilization(st):
        # Direct casting often saturates the output arm well before the
        # foundry reaches its nominal crafting speed.
        return st["crafts_per_s"] / (st["machines"] * st["max_crafts_per_machine"])

    def tight(stage):
        # A limit above the added machine's peak demand need not restrict us.
        inputs = {**stage["belt_load"], **{k: stage["fluid_load"][k] for k in stage["fluids_in"]}}
        for key, rate in inputs.items():
            if key not in p["supply_limits"]:
                continue
            maximum = rate * (stage["machines"] + 1) / (stage["machines"] * stage["load"])
            burst = p["input_budget"].get(key, {}).get("net", 0) + (maximum - rate) * 60
            if p["supply_limits"][key] + 1e-5 < burst:
                return True
        return False

    for user in p["stages"]:
        count = len(set(user.get("consumers", [])))
        if (count < 4 or count <= user["machines"] or user["load"] < .90 or not single_output(user)):
            continue
        candidates = [s for s in p["stages"] if single_output(s) and s["products"][0] in user["inputs"]
                      and utilization(s) >= .80 and len(set(s.get("consumers", []))) >= 2]
        if not candidates:
            continue
        feed = max(candidates, key=lambda s: user["belt_load"].get(s["products"][0], 0))
        label = feed["products"][0]
        if tight(user) or tight(feed):
            p["notes"].append(f"{user['recipe']} 同时供应 {count} 道工序，原料有限。"
                              "共享支线冷启动时可能抢料，请检查后半程实收。")
            continue
        result = next(x for x in R[feed["recipe"]]["results"] if x["name"] == label)
        peak = ((feed["machines"] + 1) * feed["max_crafts_per_machine"]
                * gross_out(result, BASE_PROD.get(feed["machine"], 0)))
        # A busy casting line and its consumers can use the same lane.
        # Size the lane for the added user's burst plus other consumers.
        if feed["fluids_in"]:
            user_rate = user["belt_load"][label]
            other = sum(s["belt_load"].get(label, 0) for s in p["stages"] if s is not user)
            peak = max(peak, other + user_rate * (user["machines"]+1) / (user["machines"] * utilization(user)))
        # A packed lane (15 cable/s on a red belt) cannot absorb bursts.
        if peak >= BELTS[p["belt"]] / 2 - 1e-5:
            belt = next((k for k, v in BELTS.items() if v / 2 > peak + 1e-5 and tech.entity(k)), None)
            if (not auto or not belt) and peak > BELTS[p["belt"]] / 2 + 1e-5:
                p["notes"].append(f"{label} 多路分流的启动余量受单侧带速限制，建议检查分段产量。")
                continue
            if auto and belt:
                p["belt"] = belt
                p["why"].append(f"补充产能后 {label} 峰值每秒 {peak:g} 个，自动选用 {belt}，"
                                f"单侧每秒可送 {BELTS[belt]/2:g} 个。")
        p["why"].append(f"{user['recipe']} 负荷 {user['load']:.1%}，同时供应 {count} 道工序，"
                        f"{label} 也由多道工序共用。为减少冷启动抢料，两道工序各留一台余量，净耗不变。")
        for stage in (feed, user):
            stage["machines"] += 1
            stage["reserve_machines"] = 1
            stage["load"] = round(stage["crafts_per_s"] * R[stage["recipe"]].get("energy", .5) /
                                  (stage["machines"] * (ENT[stage["machine"]].get("crafting_speed") or 1)), 3)


def _belt_size(p, tech, auto, why):
    """Budget one side per ingredient and per product row. Raw trunks can use both sides."""
    if p["planet"] == "space-platform":
        # A loop needs short laps as well as peak capacity. Bunched ore
        # otherwise passes a furnace before it can accept a second batch.
        counts = ref.DATA["counts"]
        if auto:
            belts = [k for k in BELTS if tech.entity(k)]
            if belts:
                chosen = max(belts, key=lambda k: counts.get("platform_belt:" + k, 0))
                votes = counts.get("platform_belt:" + chosen, 0)
                if votes:
                    p["belt"] = chosen
                    why.append(f"平台环带选用 {chosen}，缩短原料绕行时间。"
                               f"{counts['platforms']} 份带枢纽的玩家蓝图中有 {votes} 份主要使用该带速。")
        p["capacity_warnings"] = []
        return
    import gleba
    fresh = p["planet"] == "gleba" and gleba.wanted(p)
    loads = []
    for st in p["stages"]:
        for material, rate in st["belt_load"].items():
            if not (fresh and gleba.short(material)):
                loads.append((rate, material, st["recipe"], "进料"))
        if not fresh:
            bonus = BASE_PROD.get(st["machine"], 0)
            for x in R[st["recipe"]]["results"]:
                if x["type"] != "fluid":
                    rate = st["crafts_per_s"] * gross_out(x, bonus)
                    loads.append((rate, x["name"], st["recipe"], "出料"))
    for k, net in p["base_inputs"].items():
        if not is_fluid(k) and not fresh:
            loads.append((net / 120, k, k, "汇总进料（折算单侧）"))
    if auto and loads:
        peak, material, recipe, how = max(loads)
        available = [name for name in BELTS if tech.entity(name)]
        name = next((b for b in available if BELTS[b] / 2 >= peak - 1e-5),
                    available[-1] if available else p["belt"])
        if BELTS[name] > BELTS[p["belt"]]:
            p["belt"] = name
            why.append(f"{recipe} 的 {material} {how}需要每秒 {peak:.2f} 个，自动选用 {name}，"
                       f"单侧每秒可送 {BELTS[name]/2:g} 个。")
    cap = BELTS.get(p["belt"], 15) / 2
    p["capacity_warnings"] = []
    p["required_sections"] = max(1, math.ceil((max((q[0] for q in loads), default=0) - 1e-5) / cap))
    for rate, material, recipe, how in loads:
        if rate <= cap + 1e-5:
            continue
        warning = (f"{recipe} 的 {material} {how}每秒需要 {rate:g} 个，超过 {p['belt']} "
                   f"单侧每秒 {cap:g} 个的运力。请核对直插或分线。")
        p["capacity_warnings"].append(warning)
        p["notes"].append(warning)


def _row_capacity(recipe, machine, tech):
    """Choose a feasible lane assignment before breaking ties by player belt pairings."""
    r = R[recipe]
    amounts = {x["name"]: x["amount"] for x in r["ingredients"] if x["type"] != "fluid"}
    if machine in BURNER_FURNACES:
        amounts["coal"] = amounts.get("coal", 0) + furnace_coal(recipe, machine)
    has_pipe = any(x["type"] == "fluid" for x in r["ingredients"] + r["results"])
    primary = pick_arm(1e9, tech=tech)[1] * 0.9
    secondary = pick_arm(1e9, long=True, tech=tech)[1] * 0.9
    # Fluid rows have only one near arm. Gleba direct feeds use their own geometry.
    special = machine in ("biochamber", "crusher")
    hands = 1 if not special and (has_pipe or geo.size(machine)[0] < 3) else 2
    if not special and len(amounts) in (5, 6) and geo.size(machine)[0] >= 3:
        # Two long arms, one on each side, leave one near arm. Check all lane
        # assignments and put the single ingredient on the upper belt when possible.
        def candidates():
            for near in combinations(amounts, 2):
                rest = [x for x in amounts if x not in near]
                for lower in combinations(rest, 2):
                    upper = [x for x in rest if x not in lower]
                    rate = min(cap / sum(amounts[x] for x in lane)
                               for cap, lane in [(primary, near), (secondary, lower), (secondary, upper)])
                    score = sum(pair_score(*lane) for lane in (near, lower, upper) if len(lane) == 2)
                    yield rate, score, [*near, *lower, *upper]
        rate, _, order = max(candidates(), key=lambda v: v[:2])
        return rate, order
    if special or len(amounts) not in (3, 4):
        return hands * primary / sum(amounts.values()) if amounts else math.inf, None
    def option(pair):
        far = [name for name in amounts if name not in pair]
        rate = min(hands * primary / sum(amounts[x] for x in pair),
                   secondary / sum(amounts[x] for x in far))
        popularity = pair_score(*pair) + (pair_score(*far) if len(far) == 2 else 0)
        return rate, popularity, [*pair, *far]
    best = max((option(pair) for pair in combinations(amounts, 2)), key=lambda q: q[:2])
    return best[0], best[2]


def platform_chemistry_supported(p):
    """Only switch to recipes the platform's pipe layout can actually build."""
    wet = [s for s in p["stages"] if s["fluids_in"] or s["fluids_out"]]
    return not wet or (p["target"] in ("water", "thruster-fuel", "thruster-oxidizer")
                       and all(s["recipe"] in ("ice-melting", "thruster-fuel", "thruster-oxidizer")
                               and s["machine"] == "chemical-plant" for s in wet))


def _supply_score(p, supply):
    shares = [max(0, supply[k]) / v for k, v in p["base_inputs"].items() if k in supply and v > 0]
    return min([1, *shares]), -sum(max(0, 1 - v) for v in shares)


def _supply_routes(p, supply, overrides, base, make, why):
    """Try one substitution at a time, re-planning upstream demand and fuel for each."""
    allowed = base | set(p["base_inputs"])
    fixed = dict(overrides or {})
    while _supply_score(p, supply)[0] < 1:
        best, chosen = _supply_score(p, supply), None
        for st in p["stages"]:
            product = st.get("planned_for")
            if not product or product in fixed or product == "nutrients":
                continue
            for recipe in recipes_for(product, base):
                if recipe == st["recipe"]:
                    continue
                q = make({**fixed, product: recipe})
                if q is None or not set(q["base_inputs"]) <= allowed:
                    continue
                if not any(t["recipe"] == recipe and t.get("planned_for") == product for t in q["stages"]):
                    continue
                score = _supply_score(q, supply)
                if score > best:
                    best, chosen = score, (product, st["recipe"], recipe, q)
        if chosen is None:
            break
        product, old, new, p = chosen
        fixed[product] = new
        why.append(f"supply: {product} switched from {old} to {new}, reaching {best[0]:.1%} of the target "
                   "with the available inputs")
    return p, fixed


def plan(item, per_min=None, base=None, tier=None, belt=None, recipe_override=None, planet="nauvis",
         researched=None, supply=None, reserve_pct=None, layout="rows",machine_override=None,ore_window_s=None):
    """item at per_min/min. per_min None = as much as ONE machine of the last step makes (the smallest line that
    works). researched: completed technologies (None = everything) - only researched recipes, machines, arms.
    supply: {raw item: per_min the factory can spare} - the rate is cut to fit. Every number gets a reason in 'why'."""
    import tech as TE
    tech = TE.Tech(researched)
    planet = planet or "nauvis"
    # This Tech object is local to one calculation. Reachability remains
    # cacheable by researched set, while the chosen machine is request-local.
    tech.machine_override=dict(machine_override or {})
    for recipe,m in tech.machine_override.items():
        r=R.get(recipe)
        e=ENT.get(m)
        if not r or not e or m not in ("electromagnetic-plant","cryogenic-plant","foundry"):
            raise ValueError(f"不支持为 {recipe} 指定 {m}。")
        categories={r.get('category','crafting'),*(r.get('additional_categories') or [])}
        if not categories.intersection(e.get("crafting_categories")or []) or not tech.entity(m) or not tech.recipe(recipe):
            raise ValueError(f"{recipe} 与 {m} 的制作类别或当前科技不兼容。")
        if surface_ok(geo.GD['surface_conditions'].get(m),planet) or surface_ok(SURF['recipes'].get(recipe),planet):
            raise ValueError(f"{planet} 的环境不支持 {m} 制作 {recipe}。")
    standard = base_for(planet)
    item = ref.resolve(item)
    default_sources = base is None or base == ""
    excluded = set()
    if isinstance(base, str):
        tokens = base_adjustments(base)
        excluded = {k[1:] for k in tokens if k.startswith("-")}
        provided = {k for k in tokens if not k.startswith("-")}
        if planet == "fulgora" and "scrap" in excluded:
            # Losing the sorter also cuts off its derivatives. Individually
            # specified stocks remain usable without claiming local recycling.
            standard -= resources.SCRAP.keys()
        supplied = (standard | provided) - excluded
    else:
        supplied = standard if default_sources else {ref.resolve(k) for k in base}
    for product, rn in (recipe_override or {}).items():
        if rn not in R or net_out(R[rn], product) <= 0:
            raise ValueError(f"{rn} 不是 {product} 的可用生产配方。")
    pmsg = resources.ABOUT[planet]
    imports = resources.imports_for(planet) if isinstance(base, str) or standard <= supplied else {}
    imports = {k: v for k, v in imports.items() if k not in excluded}
    upstream = {}
    if (planet == "gleba" and {"yumako", "jellynut"} <= supplied and tech.entity("biochamber")
            and all(tech.recipe(r) for r in ("yumako-processing", "jellynut-processing",
                                            "nutrients-from-yumako-mash", "nutrients-from-spoilage"))
            and ("bioflux" in supplied or tech.recipe("bioflux"))):
        # Plan the short-lived culture separately from the smelting row.
        upstream = {ore: ore.replace("-ore", "-bacteria-cultivation") for ore in ("iron-ore", "copper-ore")
                    if ore not in supplied and tech.recipe(ore.replace("-ore", "-bacteria"))
                    and tech.recipe(ore.replace("-ore", "-bacteria-cultivation"))}
    base = supplied | set(imports) | set(upstream)
    if per_min is not None and (not math.isfinite(per_min) or per_min <= 0):
        raise ValueError("每分钟产量必须是正数")
    if reserve_pct not in (None, ""):
        reserve_pct = float(reserve_pct)
        if not 0 <= reserve_pct <= 100:
            raise ValueError("供料余量须在 0 到 100% 之间")
    else:
        reserve_pct = None
    def margin(k):
        # Allow for spoilage and restarts. This is extra supply relative to net use.
        if reserve_pct is not None:
            return reserve_pct
        return 15 if planet == "gleba" and k in ("yumako", "jellynut") else 0
    # The small egg loop must keep breeding even at a light load. Calibrate
    # complete lines at 10/min (HANDOFF section 10). Keep this allowance flat
    # until ordinary throughput demand overtakes it, without a cliff at 10.
    sample = {"yumako": 28, "jellynut": 11, "water": 320}
    # One complete fruit -> bioflux -> culture line needs enough throughput
    # to keep its nutrient cycle alive, even with a single smelter. Separate
    # the metered allowance from recipe stoichiometry and imported feeds.
    culture_sample = {"yumako": 20, "jellynut": 7}
    culture_start = {"yumako": 16, "jellynut": 6}
    def local_culture(q):
        return (planet == "gleba" and item in ("copper-plate","iron-plate","copper-ore","iron-ore")
                and culture_sample.keys() <= q["base_inputs"].keys()
                and any(s.get("role") == "ore-flux" and s["recipe"] == "bioflux" for s in q["stages"]))
    def required(k, net, q):
        steady = net * (1 + margin(k) / 100)
        if reserve_pct is None and k in culture_sample and net and local_culture(q):
            # The first bioflux and nutrients must finish before their
            # ingredients spoil, even if a consumer requests only one plate.
            if item.endswith("-plate"):
                # Metered 75--120/min lines regularly starved with only 15%.
                # Cap the additional allowance at the consumption of a
                # 150/min line, then let normal demand take over smoothly.
                steady=max(steady,1.5*net*min(1,150/q["per_min"]))
            return max(steady, culture_sample[k] * min(1, q["per_min"] / 30), culture_start[k])
        if (reserve_pct is not None or planet != "gleba" or item != "agricultural-science-pack"
                or k not in sample or not net or not sample.keys() <= q["base_inputs"].keys()
                or not any(st.get("role") == "egg-fuel" for st in q["stages"])):
            return steady
        return max(steady, sample[k] * min(1, q["per_min"] / 10))

    limits = {}
    for name, value in (supply or {}).items():
        key = ref.resolve(name)
        if key not in I and not is_fluid(key) and key not in base:
            raise ValueError(f"无法识别原料 {name}")
        value = float(value)
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{name} 的原料上限须为非负有限数")
        if key in limits:
            raise ValueError(f"{name} 重复设置了上限")
        limits[key] = value
    scrap_limit = None
    supply_names = set(limits)
    # A stated stock of solid intermediates is an explicit feed. A fluid
    # limit alone never creates a new offshore source on another planet.
    if default_sources and planet != "space-platform":
        stocks = (supply_names & {"iron-plate", "copper-plate", "steel-plate"}) - base - {item}
        supplied = supplied | stocks
        base.update(stocks)
    if planet == "fulgora" and "scrap" in supplied and "scrap" in limits:
        scrap_limit = limits["scrap"]
        for k, ratio in resources.SCRAP.items():
            if k in supplied:
                limits[k] = min(limits.get(k, math.inf), scrap_limit * ratio)
    supply = {k: v / (1 + margin(k) / 100) for k, v in limits.items()}
    native_target = item in supplied and item in resources.NATIVE[planet] and not (recipe_override or {}).get(item)
    if (planet == "fulgora" and "scrap" in supplied and item in supplied and item in resources.SCRAP
            and not (recipe_override or {}).get(item)):
        # The first-pass sorter already supplies these. Do not recycle
        # gears to make gears or pull ice from an imaginary ammonia ocean.
        pool = _reachable(planet, frozenset(base - {item}), tier,
                          None if tech.researched is None else frozenset(tech.researched))
        native_target = item == "iron-gear-wheel" or not any(rn in pool for rn in _sources(item))
    if not native_target and (item in upstream or recipes_for(item) or item in (recipe_override or {})):
        base.discard(item)
    electric = "coal" in limits or "coal" not in base or planet in ("aquilo", "gleba", "fulgora")
    auto_belt = not belt
    if auto_belt or not tech.entity(belt):
        belt = "transport-belt"
    why = [tech.summary()] + ([pmsg] if pmsg else [])

    def calculate(rate, overrides):
        result = _fuel_plan(item, rate, base, tier, belt, overrides, planet, tech, electric)
        if upstream and result["stages"]:
            import gleba
            gleba.add_ore_lines(result, upstream, belt, tech, base)
        return result

    if per_min is None:
        p1 = calculate(60, recipe_override)
        last = next((st for st in reversed(p1["stages"])
                     if item in st["products"] and st.get("role") not in ("ignition", "starter")), None)
        if last:
            m = last["machine"]; spd = (ENT.get(m) or {}).get("crafting_speed") or 1
            r = R[last["recipe"]]
            out = net_out(r, item, BASE_PROD.get(m, 0.0))
            capacity = last.get("planned_capacity", last["max_crafts_per_machine"])
            per_min = round(capacity * out * 60, 3)
            lim = "its arms" if last["max_crafts_per_machine"] < spd / r.get("energy", 0.5) - 1e-9 else f"{r.get('energy', 0.5)}s per craft, speed {spd}"
            if capacity < last["max_crafts_per_machine"]:
                lim = "time reserved for input delivery"
            why.append(f"rate: not given -> one {m} on {last['recipe']} makes {per_min}/min (limited by {lim}); "
                       f"the rest of the line is sized for that")
        else: per_min = 60
    requested = per_min
    constrained = {}
    p = calculate(per_min, recipe_override)
    if supply:
        def alternative(ro):
            candidate = calculate(per_min, ro)
            if planet == "space-platform" and not platform_chemistry_supported(candidate):
                return None
            return candidate
        p, recipe_override = _supply_routes(p, supply, recipe_override, base, alternative, why)
        needed = {k: required(k, v, p) for k, v in p["base_inputs"].items() if k in limits}
        shortages = {k: v for k, v in needed.items() if v > limits[k] + 1e-9}
        if shortages:
            below_start = (reserve_pct is None and local_culture(p) and
                           any(limits.get(k, math.inf) + 1e-9 < flow for k,flow in culture_start.items()))
            cut = min(limits[k] / v for k, v in shortages.items())
            constrained = {k: round(v, 4) for k, v in shortages.items()}
            short = {k: f"{v:g}/min with reserve, {limits[k]:g} available" for k, v in constrained.items()}
            # Round the rate down: a rounded-up third decimal can exceed supply.
            per_min = max(0, math.floor(per_min * cut * 1000 + 1e-9) / 1000)
            def scaled(rate):
                if rate <= 0:
                    return dict(target=item, stages=[], base_inputs={}, belt=belt, why_stages=[],
                                notes=["可用原料不足，无法形成正产量。请提高供料上限。"])
                return calculate(rate, recipe_override)
            p = scaled(per_min)
            def fits(q):
                return all(required(k, v, q) <= limits[k] + 1e-9 for k, v in q["base_inputs"].items() if k in limits)
            if not fits(p):
                lo, hi = 0, round(per_min * 1000)
                while lo + 1 < hi:
                    mid = (lo + hi) // 2
                    if fits(scaled(mid / 1000)): lo = mid
                    else: hi = mid
                per_min = lo / 1000
                p = scaled(per_min)
            if below_start and not per_min:
                p["notes"].append(f"本地培养环冷启动建议每分钟至少供应 {culture_start['yumako']} 个玉玛果和 {culture_start['jellynut']} 个果冻果。"
                                 "当前上限不足。若有启动库存或稳定外供，可自定义余量并复测。")
            why.append(f"supply: {short} -> rate cut from {requested} to {per_min}/min")
    p["requested_per_min"] = requested
    p["per_min"] = per_min
    if scrap_limit is not None:
        limits = {k: v for k, v in limits.items() if k in p["base_inputs"] or k not in resources.SCRAP
                  or k in supply_names}
    p["supply_limits"] = limits
    p["constrained_inputs"] = constrained
    p["input_budget"] = {}
    for k, net in p["base_inputs"].items():
        gross = required(k, net, p)
        pct = round(100 * (gross / net - 1), 3) if net else margin(k)
        p["input_budget"][k] = dict(net=round(net, 5), reserve_pct=pct, recommended=round(gross, 5),
                                    limit=limits.get(k), spare=round(limits[k] - gross, 5) if k in limits else None)
    raised = any(q["reserve_pct"] > margin(k) + 0.001 for k, q in p["input_budget"].items())
    if local_culture(p):
        if raised:
            why.append("小型菌种培养线需要持续供给营养素和生物合剂。按冷启动和持续收货试验预留果实，配方净耗不变。")
        if item.endswith("-plate") and 30 <= per_min <= 150:
            for stage in p["stages"]:
                if (stage["recipe"] == item and stage["machine"] == "electric-furnace"
                        and stage["load"] >= .92 and not stage.get("reserve_machines")):
                    n=stage["machines"]
                    stage.update(machines=n+1,reserve_machines=1,load=round(stage["load"]*n/(n+1),3))
                    why.append("培养出矿有间隔，原配比的电炉接近满载。预留一座电炉消化恢复供矿后的积压。")
        if per_min < 10 and reserve_pct is None:
            p["notes"].append("少量持续取货仍需维持培养环。产量会随出口积压而起停，按实时取货量核对。")
        elif reserve_pct is not None and per_min < 30:
            p["notes"].append("已自定义供料余量，未采用培养环的建议启动流量。请核对营养素供给和分段收货，留意间歇性停产。")
    elif raised:
        why.append("小规模农业瓶仍需维持繁殖和供燃料，已按 10 瓶/分的限量冷启动实测提高供料建议。")
        if per_min < 10:
            p["notes"].append("农业瓶低于 10 瓶/分，供料按比例估算。低负载下维持虫卵繁殖可能额外耗料，请实测。")
    if any(b["reserve_pct"] for b in p["input_budget"].values()):
        why.append("供料建议在净用量上加余量，补偿变质、启停和来料波动。上限按含余量的需求核算。")
    # Both loops can draw the same raw material. Round once, after combining
    # their demands and testing the unrounded supply limit.
    p["input_sources"] = {k: resources.classify(planet, k, supplied, imports, upstream) for k in p["base_inputs"]}
    p["scrap_budget"] = resources.scrap_budget(p["base_inputs"], p["input_sources"])
    # Suggest editable test limits before rounding the ingredients for display.
    # Leave existing caps intact. A shared scrap source follows its bottleneck.
    if not supply_names and p["stages"] and p["base_inputs"] and all(
            v["kind"]!="missing" for v in p["input_sources"].values()):
        caps = {}
        for k,net in p["base_inputs"].items():
            needed = required(k,net,p)
            if p["input_sources"][k]["kind"]=="scrap":
                caps["scrap"] = max(caps.get("scrap",0),needed/resources.SCRAP[k])
            else:
                caps[k] = max(caps.get(k,0),needed)
        p["test_limits"] = {k: math.ceil(v*1000 - 1e-8)/1000 for k,v in caps.items()}
    if p["scrap_budget"]:
        p["scrap_budget"]["limit"] = scrap_limit
        if p.get("test_limits"):
            p["scrap_budget"]["test_limits"] = dict(p["test_limits"])
        why.append(f"废料一次回收共用一股来料，按普通品质、无回收生产力加成，平均至少需要 "
                   f"{p['scrap_budget']['per_min']:g} 废料/分。按各产物需求的最大值计算，随机产出需留缓冲。")
    p["base_inputs"] = {k: round(v, 2) for k, v in p["base_inputs"].items()}
    p["why"] = why + p.pop("why_stages")
    p["researched"] = researched
    p["planet"] = planet
    p["imported_machines"] = {st["machine"]: ref.WIKI[st["machine"]]["crafted_on"]
                              for st in p["stages"] if ref.WIKI.get(st["machine"],{}).get("crafted_on")
                              and ref.WIKI[st["machine"]]["crafted_on"]!=planet}
    if tech.machine_override:
        p["machine_override"]={s["recipe"]:s["machine"]for s in p["stages"] if s["recipe"]in tech.machine_override}
    p["imports"] = {k: imports[k] for k, v in p["input_sources"].items() if v["kind"] == "import"}
    p["upstream_inputs"] = {k: upstream[k] for k, v in p["input_sources"].items() if v["kind"] == "upstream"}
    p["source_only"] = bool(not p["stages"] and per_min > 0 and
                            (native_target or item in p["imports"]))
    if p["source_only"]:
        if item in p["imports"]:
            p["notes"].append("目标物资需要跨星球运入，本地没有对应合成线。")
        else:
            p["notes"].append(f"{resources.NAMES[planet]}通过{p['input_sources'][item]['label']}提供此物资，"
                              "无需另建合成线。采集或分拣设施需在上游提供。")
    if "biter-egg" in p["base_inputs"]:
        p["notes"].append("异虫卵需从孵化器及时配送，留意变质时间，避免长距离囤积。")
    if p["imports"]:
        p["notes"].append("需另行安排跨星球运输，建议来源为 " + "、".join(f"{k}（{resources.NAMES[v]}）" for k, v in p["imports"].items()))
    if p["upstream_inputs"]:
        p["notes"].append("需先建细菌培养线，细菌变质取得矿石，再接入本线。")
    p["extra_inputs"] = sorted(k for k, src in p["input_sources"].items() if src["kind"] == "missing")
    if p["extra_inputs"]:
        # An unfulfilled demand is diagnostic only, never a feed or a budget.
        p["unresolved_demand"] = {k: p["base_inputs"].pop(k) for k in p["extra_inputs"]}
        for k in p["extra_inputs"]:
            p["input_budget"].pop(k)
            p["input_sources"].pop(k)
        removed = (standard - supplied) | excluded
        if removed:
            p["notes"].append("已从可用来源移除 " + "、".join(sorted(removed)))
        p["notes"].append("找不到可用来源，暂不生成建造方案。请检查科技、星球或显式指定外供物料 " + "、".join(p["extra_inputs"]))
    used = set(p["input_budget"]) | set(p["constrained_inputs"])
    if p["scrap_budget"] or (scrap_limit is not None and resources.SCRAP.keys() & used):
        used.add("scrap")
    p["unused_limits"] = sorted(supply_names - used)
    if p["unused_limits"]:
        p["why"].append("当前路线没有使用这些物料的供料上限 " + "、".join(p["unused_limits"]) +
                        "。如果要接入现成物料，请在外部供料中指定。")
    if any(k in ("wood", "raw-fish") and v["kind"] == "harvest" for k, v in p["input_sources"].items()):
        p["notes"].append("野外采集物存量有限，按可持续采集或培育能力填写供料上限。")
    if planet=="gleba" or ore_window_s is not None:
        import gleba
        gleba.set_ore_window(p,ore_window_s,tech)
    if planet == "gleba" and auto_belt:
        import gleba
        if gleba.wanted(p):
            p["belt"] = tech.first(reversed(BELTS)) or "transport-belt"
    _shared_fluid_capacity(p)
    _belt_size(p, tech, auto_belt, p["why"])
    if layout == "rows":
        _shared_oil_control(p, tech)
        _shared_solid_capacity(p, tech, auto_belt)
    if p["scrap_budget"]:
        scrap = p["scrap_budget"]
        belt_rate = 60 * BELTS[p["belt"]]
        scrap["sorting"].update(belt=p["belt"], belt_per_min=belt_rate,
                                belts=max(1, math.ceil(scrap["per_min"] / belt_rate - 1e-9)))
        scrap["per_min"] = round(scrap["per_min"], 4)
        sorting = scrap["sorting"]
        p["why"].append(f"上游按无插件普通回收机 {sorting['machine_per_min']:g} 废料/分估算，"
                        f"至少 {sorting['recyclers']} 台。使用同级传送带满载输送废料至少需 {sorting['belts']} 条。"
                        "分拣设备不在本线蓝图内，剩余产物需另接存储或消纳。")
    p["startup_fluids"] = {}
    for st in p["stages"]:
        recipe = R[st["recipe"]]
        for x in recipe["ingredients"]:
            if x["type"] == "fluid" and net_in(recipe, x) == 0:
                p["startup_fluids"][x["name"]] = p["startup_fluids"].get(x["name"],0)+x["amount"]*st["machines"]
                p["notes"].append(f"{st['recipe']} 冷启动时须先加入 {x['amount']} 单位 {x['name']}/台，"
                                  "保留循环所需的底液。启动用量未计入稳态净耗。")
    if p["startup_fluids"].get("heavy-oil"):
        # Even disabled plants fill their inlet boxes. One refinery and one
        # cracking plant each took half of a 25-unit seed in the engine.
        machine_batches=sum(v["amount"]*st["machines"]for st in p["stages"]
                            for v in R[st["recipe"]]["ingredients"] if v["name"]=="heavy-oil")
        charge=50*math.ceil((4*machine_batches+100)/50)
        p["startup_fluids"]["heavy-oil"]=charge
        p["notes"].append(f"按整条循环的设备进液缓存预充 {charge} 重油。关闭的裂解厂仍会接收进液，单次配方用量不足以冷启动。")
    p["evidence"] = [ref.describe(st) for st in p["stages"]]
    return p


def _fuel_plan(item, per_min, base, tier, belt, recipe_override, planet, tech, electric=False):
    """Plan Gleba's dedicated loops first. Other layouts use the generic fuel fixed point."""
    ro = dict(recipe_override or {})
    if planet == "gleba":
        import gleba
        if (item in gleba.ORE_OF or item in gleba.BACTERIA) and item not in base:
            bact = gleba.ORE_OF.get(item, item)
            needed = [bact, gleba.BACTERIA[bact][1], gleba.BACTERIA[bact][2], "yumako-processing",
                      "nutrients-from-yumako-mash", "nutrients-from-spoilage"]
            if not tech.entity("biochamber") or not all(tech.recipe(rn) for rn in needed):
                return dict(target=item, per_min=per_min, belt=belt, stages=[], base_inputs={item: per_min},
                            notes=["当前科技无法启动细菌培养线。"], why_stages=[])
            return gleba.bacteria_plan(item, per_min, belt, tech, base)
        if ("nutrients" not in base and "nutrients" not in ro
                and tech.recipe("nutrients-from-yumako-mash") and tech.recipe("yumako-processing")):
            q = gleba.core_plan(item, per_min, base, tier, belt, ro, tech)
            if q is not None:
                return q
    p = _plan(item, per_min, base, tier, belt, ro, planet, tech, electric=electric)
    if not any(st["machine"] == "biochamber" for st in p["stages"]) or "nutrients" in (base or ()):
        return p
    if "nutrients" not in ro:
        ro["nutrients"] = "nutrients-from-bioflux" if any(st["recipe"] == "bioflux" for st in p["stages"]) else "nutrients-from-yumako-mash"
    fuel = 0
    for _ in range(4):
        q = _plan(item, per_min, base, tier, belt, ro, planet, tech, extra={"nutrients": fuel} if fuel else None, electric=electric)
        w = BIOCHAMBER_W
        f2 = sum(st["crafts_per_s"] * R[st["recipe"]].get("energy", 0.5) / ((ENT.get("biochamber") or {}).get("crafting_speed") or 1)
                 for st in q["stages"] if st["machine"] == "biochamber") * w / NUTRIENT_J
        if abs(f2 - fuel) < 1e-3: break
        fuel = f2
    q["why_stages"].append(f"nutrients: the biochambers burn ~{fuel * 60:.1f}/min ({w / 1e3:.0f} kW each while working, "
                           f"{NUTRIENT_J / 1e6:g} MJ a nutrient) - made in the line by {ro['nutrients']}")
    return q


def _balance_outputs(order, planned, machine, need, target, rate, extra):
    """Recompute upstream rates jointly. A craft supplies all its products at once.

    Each demanded item has one selected recipe. Other sources of a fluid share
    the same pipe network, so their return flow offsets fresh production.
    Multiple solid sources need explicit merging, so never assume they meet.
    """
    from collections import defaultdict
    by_recipe = defaultdict(list)
    for material, rn in planned.items():
        by_recipe[rn].append(material)
    net = {rn: {k: net_out(R[rn], k, BASE_PROD.get(machine(rn), 0))
                for k in {x["name"] for x in R[rn]["results"]}} for rn in order}
    returns = [(rn, k, v) for rn in order for k, v in net[rn].items()
               if v > 0 and k in planned and planned[k] != rn and is_fluid(k)]
    if not returns and all(len(outputs) == 1 for outputs in by_recipe.values()):
        return {}
    inputs = {rn: [(x["name"], net_in(R[rn], x)) for x in R[rn]["ingredients"]
                   if net_in(R[rn], x) > 0] for rn in order}
    previous = {rn: need["recipe", rn] for rn in order}
    cyclic_oil=any(k in ("petroleum-gas","light-oil","heavy-oil") for _,k,_ in returns)
    for _ in range(500 if cyclic_oil else 100):
        demand = defaultdict(float, extra or {})
        demand[target] += rate
        for rn, xs in inputs.items():
            for k, n in xs:
                demand[k] += n * previous[rn]
        credit = defaultdict(float)
        for rn, k, n in returns:
            credit[k] += n * previous[rn]
        current = {rn: max(max(0, demand[k] - credit[k]) / net[rn][k]
                           for k in by_recipe[rn]) for rn in order}
        if max(abs(current[r] - previous[r]) for r in order) <= 1e-12:
            # Avoid deleting the startup source of a self-sustaining loop.
            if any(n <= 0 for n in current.values()):
                return {}
            for rn, n in current.items():
                need["recipe", rn] = n
            for kind, k in need:
                if kind == "base":
                    need[kind, k] = demand[k]
            return {k: round(60 * v, 6) for k, v in credit.items() if v}
        # A refinery supplies both the crackable oil and the goal fluid.
        # A full fixed-point step can oscillate, double-counting co-products.
        previous = ({k:.7*previous[k]+.3*v for k,v in current.items()} if cyclic_oil else current)
    # Keep the original conservative rates for a nonconvergent cycle.
    return {}


def _plan(item, per_min, base, tier, belt, recipe_override, planet, tech, extra=None, electric=False):
    base = set(base_for(planet) if base is None else base)
    reachable = _reachable(planet, frozenset(base), tier,
                           None if tech.researched is None else frozenset(tech.researched))
    recipe_override = recipe_override or {}
    need, order, notes, it_of, planned = {}, [], [], {}, {}

    @lru_cache(maxsize=None)
    def machine(rn):
        m = machine_for(rn, tier, tech, planet)
        if m in BURNER_FURNACES and electric and tier is None:
            return machine_for(rn, 3, tech, planet) or m
        return m

    def visit(it, rate, stack):
        if it in base or rate <= 0:
            need.setdefault(("base", it), 0); need[("base", it)] += rate; return
        rs = [recipe_override[it]] if it in recipe_override else recipes_for(it, base)
        if planet == "fulgora" and it not in recipe_override:
            rs = [rn for rn in SALVAGE.get(it, ()) if rn in reachable] + rs
        if (it=="solid-fuel" and it not in recipe_override and planet in ("vulcanus","nauvis")
                and "solid-fuel-from-light-oil" in reachable
                and ("light-oil" in base or ("rocket-fuel" in stack and
                     not {"heavy-oil","petroleum-gas"}.intersection(base)))):
            # Rocket fuel already needs a light oil supply. Avoid building
            # an entire second refining line just for the solid fuel feed.
            rs=["solid-fuel-from-light-oil",*(rn for rn in rs if rn!="solid-fuel-from-light-oil")]
        if (it=="light-oil" and it not in recipe_override and planet=="nauvis"
                and "rocket-fuel" in stack and {"advanced-oil-processing","heavy-oil-cracking"}<=reachable
                and not {"heavy-oil","petroleum-gas"}.intersection(base)):
            rs=["heavy-oil-cracking",*(rn for rn in rs if rn!="heavy-oil-cracking")]
        if (planet == "aquilo" and it == "solid-fuel" and it not in recipe_override
                and "solid-fuel-from-ammonia" in reachable
                and not {"light-oil","heavy-oil","petroleum-gas"}.intersection(base)):
            # Each fuel needs 6 crude instead of 44.44 via basic refining.
            # The separator's ice also displaces the line's other water feed.
            rs = ["solid-fuel-from-ammonia", *(rn for rn in rs if rn != "solid-fuel-from-ammonia")]
        if planet != "gleba" and "spoilage" not in base and it not in recipe_override:
            # Do not bootstrap fruit processing just to make carbon for coal.
            # If mining / imported coal is absent, ask for the missing carbon.
            rs = [n for n in rs if n != "burnt-spoilage" and not (
                n == "carbon" and "coal" not in base and "coal-synthesis" in stack)]
        if it not in recipe_override and rs:
            ok_t = [n for n in rs if tech.recipe(n)]
            if not ok_t:
                import tech as TE
                notes.append(f"{it}: no researched recipe makes it (research {TE.techs_unlocking(rs[0])}) - bring it in")
                need.setdefault(("base", it), 0); need[("base", it)] += rate; return
            rs = ok_t
        ok = [n for n in rs if tech.recipe(n) and not surface_ok(SURF["recipes"].get(n), planet)
              and machine_for(n, tier, tech, planet)]
        if rs and not ok:
            reason = surface_ok(SURF["recipes"].get(rs[0]), planet) or "no unlocked compatible machine or recipe"
            notes.append(f"{it}: unavailable on {planet} ({rs[0]}: {reason}) - bring it in")
            need.setdefault(("base", it), 0); need[("base", it)] += rate; return
        # A compatible end recipe alone is insufficient. In particular, never
        # invent an ammonia ocean or imported steam when the ice feed is absent.
        rs = [rn for rn in ok if rn in reachable and rn not in stack]
        if not rs:
            notes.append(f"{resources.NAMES[planet]}当前供料和科技无法完成 {it} 的生产链。")
            need.setdefault(("base", it), 0)
            need[("base", it)] += rate; return
        rn = rs[0]
        it_of.setdefault(rn, it)
        planned[it] = rn
        r = R[rn]
        out_amt = net_out(r, it, BASE_PROD.get(machine(rn), 0.0))
        crafts = rate / out_amt
        need.setdefault(("recipe", rn), 0); need[("recipe", rn)] += crafts
        for x in r.get("ingredients", []):
            if net_in(r, x) > 0: visit(x["name"], crafts * net_in(r, x), stack + [rn])
        if rn not in order: order.append(rn)

    visit(item, per_min / 60.0, [])
    for it, rate in (extra or {}).items():      # what the machines burn (biochambers: nutrients) - made in the line too
        visit(it, rate, [])
    stages, why_st = [], []
    recovered = _balance_outputs(order, planned, machine, need, item, per_min / 60, extra)
    for k, v in recovered.items():
        why_st.append(f"每分钟回收 {v:g} {k}，已扣减新制用量。")
    consumers = {}
    for rn in order:
        for x in R[rn].get("ingredients", []):
            consumers.setdefault(x["name"], []).append(rn)
    for rn in order:
        r = R[rn]; crafts = need[("recipe", rn)]
        m = machine(rn)
        if rn in getattr(tech,"machine_override",{}):
            why_st.append(f"{rn} 按指定设备 {m} 计算，内置生产力 {BASE_PROD.get(m,0):.0%}。")
        if tier is None and ref.local_candidate(rn, m, planet) and m != "biochamber":
            why_st.append(f"{rn}: {m} can be made locally on {planet}, confirmed in "
                          f"{ref.votes(rn, m)} player designs. Built-in productivity {BASE_PROD.get(m, 0):.0%}.")
        if tier is None and ref.imported_candidate(rn, m, planet):
            origin = ref.WIKI[m]["crafted_on"]
            why_st.append(f"{rn} 的 {ref.votes(rn, m)} 份玩家设计均使用 {m}，"
                          f"内置生产力 {BASE_PROD.get(m, 0):.0%}，设备需从 {origin} 运来。")
        speed = (ENT.get(m) or {}).get("crafting_speed") or 1
        n = max(1, math.ceil(crafts * r.get("energy", 0.5) / speed - 1e-9))
        # arms: what one machine can be fed / emptied with the best researched arm (no stack bonus assumed):
        # Count the near and long arms separately. One arm takes the products away.
        arm_n, arm_cap = pick_arm(1e9, tech=tech)
        n_in = sum(x["amount"] for x in r.get("ingredients", []) if x.get("type") != "fluid")
        n_out = sum(gross_out(x, BASE_PROD.get(m, 0.0)) for x in r["results"] if x.get("type") != "fluid")
        arm_crafts, order_in = _row_capacity(rn, m, tech)
        arm_crafts = min(arm_crafts, arm_cap * 0.9 / n_out if n_out else 1e9)
        max_pm = min(speed / r.get("energy", 0.5), arm_crafts)        # crafts/s one machine really reaches
        n_arm = max(1, math.ceil(crafts / max_pm - 1e-9))
        arm_note = None
        if n_arm > n:
            arm_note = (f"{arm_n} moves ~{arm_cap}/s and one craft takes {n_in:g} in / {n_out:g} out, so one machine only "
                        f"reaches {round(max_pm * 60, 2)}/min -> {n_arm} machines instead of {n}")
            n = n_arm
        per_machine = crafts / n
        solids = [x for x in r.get("ingredients", []) if x.get("type") != "fluid"]
        if order_in:
            solids.sort(key=lambda x: order_in.index(x["name"]))
            if not tech.entity("long-handed-inserter"):
                notes.append(f"{rn}: row layout requires long-handed-inserter for belt B")
        fluids = [x["name"] for x in r.get("ingredients", []) if x.get("type") == "fluid"]
        prod = [x["name"] for x in r["results"] if x.get("type") != "fluid"]
        fprod = [x["name"] for x in r["results"] if x.get("type") == "fluid"]
        coal = furnace_coal(rn, m)
        if coal:
            solids = solids + [{"name": "coal", "amount": coal}]
            need["base", "coal"] = need.get(("base", "coal"), 0) + crafts * coal
            why_st.append(f"{rn} 使用 {m}，每分钟另需 {60 * crafts * coal:.3f} 煤作燃料，已计入供料。")
        if m == "captive-biter-spawner":
            # A spawner consumes bioflux continuously, including while its
            # output is blocked. Budget a full minute for every installed unit.
            upkeep = n * ref.WIKI[m]["power_kw"] * 60 / (1000 * ref.WIKI["bioflux"]["fuel_mj"])
            solids = solids + [{"name": "bioflux", "amount": upkeep / (60 * crafts)}]
            need["base", "bioflux"] = need.get(("base", "bioflux"), 0) + upkeep / 60
            why_st.append(f"每分钟持续供应 {upkeep:g} 个生物结晶维持 {n} 座虫巢孵化器，停产时仍需供给。")
        if m == "biochamber" and not any(x["name"] == "nutrients" for x in solids):     # burns nutrients
            solids = solids + [{"name": "nutrients", "amount": 0}]
            notes.append(f"{rn}: the biochambers burn nutrients - keep them on the belt with the ingredients")
        arms = {}
        for x in solids:
            per_s = per_machine * x["amount"] if x["amount"] else 0.05
            arms[x["name"]] = pick_arm(per_s, tech=tech)[0]
        out_s = per_machine * n_out
        joint = [k for k, source in planned.items() if source == rn]
        if len(joint) > 1:
            why_st.append(f"{rn} 同时供应 {', '.join(joint)}，产能按各产品需求中较高的合成次数计算。")
        byp = [x["name"] for x in r["results"] if x["name"] not in joint and x["name"] not in recovered]
        if byp: notes.append(f"{rn}: also makes {byp} - take them away at the output ports or the machines stop")
        st = {"recipe": rn, "planned_for": it_of[rn], "machine": m, "machines": n, "crafts_per_s": round(crafts, 8),
              "fluid_load": {x["name"]: round(crafts * gross_out(x, bonus), 2)
                             for entries, bonus in [(r["ingredients"], 0), (r["results"], BASE_PROD.get(m, 0))]
                             for x in entries if x["type"] == "fluid"},
              "inputs": [x["name"] for x in solids], "fluids_in": fluids, "products": prod, "fluids_out": fprod,
              "arm_in": arms, "arm_out": pick_arm(out_s, tech=tech)[0],
              "belt_load": {x["name"]: round(crafts * (x["amount"] or 0), 3) for x in solids},
              "consumers": [c for p in prod for c in consumers.get(p, [])],
              "corpus": corpus_hint(rn)}
        if ("fluoroketone-hot" in recovered and rn in ("fluoroketone", "fluoroketone-cooling")
                and tech.entity("storage-tank")):
            st["coolant"] = fprod[0]
        if m == "captive-biter-spawner":
            st["fuel_per_min"] = {"bioflux": upkeep}
        if coal:
            st["fuel_per_min"] = {"coal": round(coal * crafts * 60, 6)}
        if order_in:
            st["input_lanes"] = [order_in[i:i + 2] for i in range(0, len(order_in), 2)]
            why_st.append(f"{rn}: near belt {order_in[:2]}, long arm feeds {st['input_lanes'][1:]}, "
                          f"up to {max_pm * 60:.2f} crafts/min per machine including arm limits")
        one = speed / r.get("energy", 0.5) * 60
        st["load"] = round(crafts * 60 / (one * n), 3)
        st["max_crafts_per_machine"] = max_pm
        why_st.append(f"{rn}: {round(crafts * 60, 3)} crafts/min needed, one {m} does {round(one, 2)}/min -> {n} "
                      f"({round(st['load'] * 100)}% busy)" + (f"; {arm_note}" if arm_note else ""))
        stages.append(st)
    base_in = {k[1]: v * 60 for k, v in need.items() if k[0] == "base"}
    return {"target": item, "per_min": per_min, "stages": stages, "base_inputs": base_in, "recovered_per_min": recovered,
            "notes": notes, "why_stages": why_st,
            "belt": belt}


def corpus_hint(rn):
    k = K["recipes"].get(rn)
    if not k:
        return None
    return {"seen_machines": k["machines"], "in_blueprints": k["blueprints"], "feed": {e: v["count"] for e, v in k["feed"].items()},
            "direct_from": k["direct_from"][:3], "row_pitch": k["row_pitch"][:1], "examples": k["examples"][:3]}
