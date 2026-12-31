"""Player-visible local detail and dated observations on the current surface."""
import math
from collections import Counter, defaultdict

from faiBrain.model import tokens
from faiThink.config import prototypes
from faiThink.social.ownership import may_salvage

UNKNOWN = "未知"
LIMIT = 1800


def age(wm, tick):
    return wm.tick - tick if tick is not None and tick <= wm.tick else UNKNOWN


def look(wm, *, full=False):
    """Summarize the current view, never the unexplored map."""
    nearby = sorted(wm.view.get("entities", ()), key=lambda e: math.dist(wm.pos, e["pos"]))
    buildings, ground = [], []
    for row in nearby:
        # The mirror sets force only when it differs from the player's.
        kind = row.get("type") or prototypes()["entities"].get(row["name"], {}).get("type")
        if kind == "item-entity" and row.get("item"):
            ground.append(dict(pos=row["pos"], **row["item"]))
        if row.get("ghost") or kind in ("character", "item-entity", "character-corpse", "entity-ghost", "tile-ghost"):
            continue
        container = kind in ("container", "logistic-container")
        salvage = container and may_salvage(wm, row)
        if row.get("force") and not salvage:
            continue
        facts = {k: row[k] for k in ("unit", "name", "pos", "force", "dir", "status", "recipe",
                                     "products_finished", "electric_net", "health", "max_health", "fuel", "input", "output", "items") if k in row}
        facts["registered"] = wm.registry.owns(wm.surface, row)
        if container:
            facts["take_allowed"] = bool(row.get("unit") and (facts["registered"] or salvage))
        buildings.append(facts)
    resources = {}
    for row in wm.view.get("resources", ()):
        tiles = row.get("tiles")
        if tiles:
            pos = min(tiles, key=lambda t: math.dist(wm.pos, t[:2]))[:2]
            resources[row["name"]] = dict(pos=pos, amount=row.get("amount", UNKNOWN))
    scene = dict(
        self={k: wm.me.get(k, UNKNOWN) for k in ("surface", "pos", "health", "max_health")},
        inventory=dict(wm.stock.most_common(20)), inventory_types=len(wm.stock),
        resources=resources,
        buildings=buildings,
    )
    if ground:
        scene["ground_items"] = ground[:20]
        if len(ground) > 20:
            scene["ground_items_omitted"] = len(ground) - 20
    if scene["inventory_types"] > len(scene["inventory"]):
        scene["inventory_omitted"] = scene["inventory_types"] - len(scene["inventory"])
    return scene if full else limit_scene(scene)


def manual_share(state, tick):
    start = max(tick - 36000, state.get("start_tick", 0))
    feed, craft = Counter(), Counter()
    last, streak = None, 0
    busy, end = 0, start
    for row in state.get("manual_history", ()):
        if not start < row["tick"] <= tick:
            continue
        busy += max(0, row["tick"] - max(end, row.get("start_tick", row["tick"])))
        end = row["tick"]
        item = row["item"]
        if row["name"] == "craft":
            if "crafted" in row:
                if row["crafted"]:
                    craft[row["product"]] += row["crafted"]
            else:
                for product in prototypes()["recipes"].get(item, {}).get("results", ()):
                    craft[product["name"]] += row["count"] * product.get("amount", 1)
        else:
            feed[item] += row["count"]
            streak = streak + 1 if item == last else 1
            last = item
    span = max(tick - start, 1)
    value = f"近{span / 60:.0f}秒 {busy / span:.1%}"
    if last:
        value += f" 连投{last}×{streak}次"
    entries = [f"{verb}{item}×{n}" for verb, items in (("投", feed), ("搓", craft))
               for item, n in items.most_common()]
    for i, entry in enumerate(entries):
        suffix = " …" if i < len(entries)-1 else ""
        if tokens({"手工占比": value + " " + entry + suffix}) > 80:
            return value + " …"
        value += " " + entry
    return value


def view(wm, progress=None):
    scene = look(wm, full=True)
    if progress is not None:
        scene["progress"] = progress
    if "brain_task" in wm.mem:
        scene["手工占比"] = manual_share(wm.mem["brain_task"], wm.tick)
    scene.update(tick=wm.tick, hours=round(wm.tick / 216000, 3), reach=wm.me.get("reach", UNKNOWN),
                 age_ticks={key: age(wm, wm.frames.get(key, {}).get("t")) for key in ("self", "view", "inv", "research")},
                 known_world=known_world(wm))
    overview(wm, scene)
    trees = sorted(wm.view.get("trees", []), key=lambda p: math.dist(wm.pos, p))
    scene["nearby_trees"] = trees[:4]
    if len(trees) > 4:
        scene["nearby_trees_omitted"] = len(trees) - 4
    items = prototypes()["items"]
    known = set(scene["inventory"]) | set(scene["resources"])
    if trees:
        known.add("wood")
    scene["fuel_value"] = {k: items[k]["fuel_value"] for k in sorted(known) if items.get(k, {}).get("fuel_value")}
    if wm.view.get("grid"):
        x, y = (math.floor(v)-7 for v in wm.pos)
        scene["terrain"] = dict(top_left=[x, y], legend="从北向南，每行从西向东，. 空地，? 未知，其余非空",
                                rows=["".join(wm.tile((i, j)) for i in range(x, x+15)) for j in range(y, y+15)])
    for resource in wm.view.get("resources", ()):
        tiles = resource.get("tiles")
        if tiles:
            center = [sum(p[i] for p in tiles)/len(tiles) for i in (0, 1)]
            scene["resources"][resource["name"]]["central_tile"] = min(
                tiles, key=lambda p: math.dist(center, p[:2]))[:2]
    return limit_scene(scene)


def known_world(wm):
    local = wm.local
    seen = set(map(tuple, local.get("explored", ()))) | set(map(tuple, wm.view.get("chunks", ())))
    result = dict(visited_bounds=local.get("visited_bounds", UNKNOWN), seen_chunks=len(seen))
    if seen and wm.me.get("pos"):
        x, y = (math.floor(v / 32) for v in wm.pos)
        frontier = {}
        for label, dx, dy in (("N", 0, -1), ("NE", 1, -1), ("E", 1, 0), ("SE", 1, 1),
                              ("S", 0, 1), ("SW", -1, 1), ("W", -1, 0), ("NW", -1, -1)):
            i, j = x + dx, y + dy
            while (i, j) in seen:
                i, j = i + dx, j + dy
            frontier[label] = [32*i+16, 32*j+16]
        result["first_unseen_chunk_centers"] = frontier
    else:
        result["first_unseen_chunk_centers"] = UNKNOWN

    # Each amount covers a single view. Overlapping samples must never be added.
    samples = []
    for name, patches in local.get("resources", {}).items():
        ordered = sorted((p for p in patches.values() if p.get("pos") and p.get("tick", 0) <= wm.tick),
                         key=lambda p: -p.get("tick", 0))
        for rank, row in enumerate(ordered):
            samples.append((rank, name, row))
    samples.sort(key=lambda t: (t[0], -t[2].get("tick", 0), t[1]))
    result["resource_views"] = [
        dict(name=name, pos=p["pos"], amount=p.get("amount", UNKNOWN), age_ticks=age(wm, p.get("tick")))
        for _, name, p in samples[:8]]
    if len(samples) > 8:
        result["omitted"] = len(samples) - 8
    return result


def machine_summary(wm):
    # Replace dated registry rows by the current observation of the same unit.
    db = prototypes()
    rows = {e.get("unit") or tuple(e["pos"]): e for e in wm.registry.local(wm.surface)}
    for e in wm.view.get("entities", ()):
        if not e.get("force") and not e.get("ghost") and e.get("type") not in ("character", "item-entity"):
            rows[e.get("unit") or tuple(e["pos"])] = dict(e, last=wm.view.get("t"))
    groups = defaultdict(Counter)
    times, networks, full, needs = [], set(), Counter(), Counter()
    group_ages = defaultdict(list)
    damage = 0
    for e in rows.values():
        kind = e.get("type") or db["entities"].get(e["name"], {}).get("type")
        recipe = db["recipes"].get(e.get("recipe"), {})
        products = [p["name"] for p in recipe.get("results", ())]
        status = e.get("status") or UNKNOWN
        if e.get("electric_net") is not None:
            networks.add(e["electric_net"])
        if e.get("health", 0) < e.get("max_health", 0):
            damage += 1
        if e.get("last") is not None:
            times.append(e["last"])
        if any(k.endswith("-science-pack") for k in products):
            kind = "瓶机"
        if kind in ("lab", "furnace", "瓶机", "assembling-machine", "mining-drill"):
            groups[kind][status] += 1
            group_ages[kind].append(age(wm, e.get("last")))
        if e.get("last") is None or e["last"] != wm.view.get("t"):
            continue
        if status == "full_output":
            full.update(products)
        if status == "no_ingredients":
            needs.update(i["name"] for i in recipe.get("ingredients", ()))
    labels = {"lab": "实验室", "furnace": "炉子", "assembling-machine": "组装机", "mining-drill": "矿机"}
    issues = []
    for kind, counts in groups.items():
        for status, label in (("no_ingredients", "缺原料"), ("missing_science_packs", "缺瓶"),
                              ("full_output", "输出满"), ("no_power", "无电"), ("no_fuel", "缺燃料")):
            if counts[status]:
                issues.append(f"{labels.get(kind, kind)}{label} {counts[status]}/{sum(counts.values())}")
    for name in sorted(full.keys() & needs.keys()):
        issues.append(f"{name} 输出满，使用它的机器缺原料")
    if len(networks) > 1:
        issues.append(f"记录到 {len(networks)} 个独立电网")
    ranges = {}
    for group, ages in group_ages.items():
        dated = [n for n in ages if n != UNKNOWN]
        ranges[group] = dict(recent_1200t=sum(n <= 1200 for n in dated), unknown=len(ages)-len(dated),
                             age_ticks=[min(dated), max(dated)] if dated else UNKNOWN)
    facts = dict(group_observations=ranges, last_seen_age_ticks=[age(wm, max(times)), age(wm, min(times))] if times else UNKNOWN,
                 groups=dict(groups), electric_networks=len(networks) or UNKNOWN,
                 damaged=damage if rows else UNKNOWN, observed=len(rows))
    return facts, issues


def assets(wm, sample):
    """Saved achievements and recent output have different time semantics."""
    world = wm.frames.get("world", {})
    ships = world.get("platforms")
    research = wm.research.get("researched", wm.mem.get("research"))
    techs = prototypes()["technologies"]
    # Highlight unlocked research tiers and broad unlocks, without prescribing a goal.
    def key(name):
        t = techs.get(name, {})
        return (not name.endswith("-science-pack"), not t.get("trigger"), -len(t.get("unlocks", [])), name)

    known = sorted(research or [], key=key)
    rates = sample.get("items_per_minute", {}) if sample.get("fresh") else {}
    made = sorted((k for k, row in rates.items() if (row.get("produced_1m") or 0) > 0),
                  key=lambda k: (-rates[k]["produced_1m"], k))
    finished = wm.mem.get("finished", [])
    result = dict(milestones=" ".join(finished), tech_count=len(known) if research is not None else UNKNOWN,
                  key_tech=known[:12] if research is not None else UNKNOWN,
                  launches=wm.mem.get("launched", UNKNOWN),
                  platforms=len(ships) if ships is not None else UNKNOWN,
                  observed_output_1m=made[:6] if rates else UNKNOWN)
    if ships:
        result.update(platform_locations=[r.get("location") or r.get("connection") or UNKNOWN for r in ships[:3]],
                      platform_age_ticks=age(wm, world.get("t")))
    if made:
        result["output_age_ticks"] = sample["age_ticks"]
    while tokens(result) > 250:
        if len(result["key_tech"]) > 3:
            result["key_tech"].pop()
        elif len(result["observed_output_1m"]) > 1 and made:
            result["observed_output_1m"].pop()
        elif "platform_locations" in result:
            del result["platform_locations"]
        else:
            result["milestones"] = dict(count=len(finished), latest=finished[-1:])
            break
    return result


def overview(wm, scene):
    facts, issues = machine_summary(wm)
    if facts["observed"]:
        scene["machines_last_seen"] = facts
    research = wm.research
    tech = research.get("current")
    if research:
        summary = dict(current=tech or "无", progress=research.get("progress", UNKNOWN))
        if tech and wm.research_since is not None:
            elapsed = research["t"] - wm.research_since
            summary["unchanged_ticks"] = elapsed
            if elapsed >= 1800:
                issues.insert(0, f"科研连续 {elapsed} tick 无进展")
        if tech and wm.research_samples and research.get("progress") is not None:
            then, value = wm.research_samples[0]
            summary.update(sample_ticks=research["t"] - then, progress_delta=round(research["progress"] - value, 5))
        summary["queue"] = research.get("queue", UNKNOWN)
        scene["research"] = summary
    else:
        scene["research"] = UNKNOWN
    sample = wm.production()
    scene["assets"] = assets(wm, sample)
    rates = sample.get("items_per_minute", {})
    ingredients = (prototypes()["technologies"].get(tech, {}).get("unit") or {}).get("ingredients", ())
    if sample:
        pairs = {}
        for item, row in rates.items():
            made, used = row.get("produced_1m"), row.get("consumed_1m")
            if made is not None and used is not None and used > made:
                issues.append(f"{item} 观测消耗 {used}/分 > 产出 {made}/分")
        for item in dict.fromkeys([k for k, _ in ingredients] + sorted(rates)):
            row = rates.get(item, {})
            pairs[item] = dict(produced=row.get("produced_1m", UNKNOWN), consumed=row.get("consumed_1m", UNKNOWN))
        scene["per_minute"] = dict(age_ticks=sample["age_ticks"], fresh=sample["fresh"],
                                   coverage=sample.get("coverage", UNKNOWN),
                                   observed_ticks=sample.get("observed_ticks", UNKNOWN), items=pairs)
    else:
        scene["per_minute"] = UNKNOWN
    grid = sample.get("networks", [])
    power = {}
    for key in ("generated_w_1m", "consumed_w_1m"):
        if grid and all(key in g for g in grid):
            power[key] = sum(g[key] for g in grid)
            power["age_ticks"] = sample["age_ticks"]
    if wm.surface == "nauvis" and wm.mem.get("power"):
        data = wm.mem["power"]
        power.update(nominal_kw=data.get("capacity_kw", UNKNOWN), nominal_load_kw=data.get("load_kw", UNKNOWN),
                     nominal_age_ticks=age(wm, wm.mem.get("power_sample")))
    scene["power"] = power or UNKNOWN
    local = wm.local
    attacks = [a for a in local.get("attacks", ()) if 0 <= wm.tick - a["tick"] <= 36000]
    safety = dict(attack_records_10m=len(attacks) if "attacks" in local else UNKNOWN)
    if attacks:
        last = max(attacks, key=lambda a: a["tick"])
        safety.update(last_attack=last["pos"], age_ticks=age(wm, last["tick"]))
    base = local.get("base") or wm.pos
    nests = [n for n in local.get("nests", {}).values() if n.get("name", "").endswith("-spawner")]
    if nests:
        nest = min(nests, key=lambda n: math.dist(base, n["pos"]))
        safety.update(nearest_known_nest=nest["pos"], from_base=round(math.dist(base, nest["pos"])),
                      nest_age_ticks=age(wm, nest.get("tick")))
    else:
        safety["nearest_known_nest"] = UNKNOWN
    scene["safety"] = safety
    scene["standing_orders"] = UNKNOWN
    scene["maintenance_share"] = UNKNOWN
    scene["anomalies"] = issues
    if len(issues) > 12:
        scene["anomalies_omitted"] = len(issues) - 12
        scene["anomalies"] = issues[:12]
    task = wm.mem.get("brain_task") or {}
    if "start_tick" in task:
        scene["task_ticks"] = age(wm, task["start_tick"])


def limit_scene(scene):
    """Budget all fields together. Reserve room for nearby and abnormal buildings."""
    if len(scene["buildings"]) <= 40 and tokens(scene) <= LIMIT:
        return scene
    rows = scene["buildings"]
    scene["buildings"] = []
    scene["buildings_omitted"] = len(rows)
    reserve = min(450, sum(tokens(r) for r in rows[:3]))
    target = LIMIT - reserve
    if tokens(scene) > target and "progress" in scene:
        # The immutable goal already contains the full checks, in this order.
        scene["progress"] = [{k: c[k] for k in ("actual", "met", "working_actual", "excess") if k in c}
                             for c in scene["progress"]]

    def trim(parent, field, keep=0, key=None):
        data = parent.get(field)
        if not data:
            return
        key = key or field + "_omitted"
        while len(data) > keep and tokens(scene) > target:
            if isinstance(data, dict):
                data.popitem()
            else:
                data.pop()
            parent[key] = parent.get(key, 0) + 1

    rates = scene.get("per_minute")
    world = scene.get("known_world", {})
    if isinstance(rates, dict):
        trim(rates, "items", 4)
    trim(scene, "ground_items", 3)
    trim(world, "resource_views", 3, "omitted")
    trim(scene, "anomalies", 4)
    for key in ("terrain", "nearby_trees", "fuel_value"):
        if key in scene and tokens(scene) > target:
            scene.pop(key)
            scene.setdefault("omitted_fields", []).append(key)
    for key in ("inventory", "resources"):
        trim(scene, key, 3)
    if isinstance(rates, dict):
        trim(rates, "items")
    trim(scene, "ground_items")
    trim(world, "resource_views", key="omitted")
    trim(scene, "anomalies", 1)
    target = LIMIT
    for key in ("inventory", "resources"):
        trim(scene, key)
    for key in ("machines_last_seen", "per_minute", "known_world", "power", "safety", "anomalies"):
        if key in scene and tokens(scene) > LIMIT:
            scene.pop(key)
            scene.setdefault("omitted_fields", []).append(key)
    abnormal = [i for i, e in enumerate(rows) if e.get("status") not in (None, "working", "normal")]
    rank = dict.fromkeys(i for pair in zip(range(len(rows)), abnormal) for i in pair)
    rank.update(dict.fromkeys(range(len(rows))))
    for i in rank:
        scene["buildings"].append(rows[i])
        scene["buildings_omitted"] -= 1
        if tokens(scene) > LIMIT:
            scene["buildings"].pop()
            scene["buildings_omitted"] += 1
            if len(scene["buildings"]) >= 2:
                break
    return scene
