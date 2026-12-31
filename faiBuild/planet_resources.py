"""What can cross the boundary of a new line, and how it gets there.

Use the game's map-generation and recipe snapshot. Mines, offshore pumps,
agricultural towers and collectors are outside the blueprint. Only the first
pass of scrap recycling is treated as a shared sorting plant.
"""
import json
import math
from pathlib import Path

import geo


MAPS = geo.GD["planets"]
RECIPES = geo.GD["recipes"]
PROTOTYPES = json.loads(Path(__file__).with_name("data").joinpath("resource_prototypes.json").read_text(encoding="utf8"))
NAMES = dict(nauvis="新地星", vulcanus="祝融星", gleba="句芒星", fulgora="雷神星",
             aquilo="玄冥星", **{"space-platform": "太空平台"})
# Revisions in the local Wiki archive (kb/data/wiki.sqlite).
REVISIONS = dict(nauvis=221094, vulcanus=219039, gleba=219999, fulgora=220506,
                 aquilo=220504, **{"space-platform": 221049})
WATER = {
    "nauvis": ("临水泵从湖泊取水。", ()),
    "gleba": ("临水泵从深湖取水。", ()),
    "fulgora": ("重油海只能抽重油。废料回收提供冰，化工厂融冰供水。", ("ice-melting",)),
    "vulcanus": ("硫酸与方解石中和产生蒸汽，蒸汽冷凝供水。", ("acid-neutralisation", "steam-condensation")),
    "aquilo": ("氨海提供氨溶液，分离得到氨和冰，再融冰供水。", ("ammoniacal-solution-separation", "ice-melting")),
    "space-platform": ("采集氧化物星岩，破碎获得冰，再融冰供水。", ("oxide-asteroid-crushing", "ice-melting")),
}
DETAILS = {
    "nauvis": "金属板需要冶炼，石油产品需要炼油。铀矿开采另需硫酸。木材、鱼需自行采集或繁育。",
    "vulcanus": "铁、铜和石矿来自岩浆铸造链。煤液化可供油。钨矿需要大型采矿机。火山岩的零星掉落不计入稳态产能。",
    "gleba": "玉玛果和果冻果来自种植。铁矿和铜矿来自细菌培养及变质，有限的叠层石不作为持续矿源。",
    "fulgora": "废料的一次回收产物可直接进料。齿轮等物品的二次回收仍需设备。雷电可发电，需避雷设施和蓄电池。",
    "aquilo": "冰山采集量有限。缺少的金属需外运。热管需外接供热塔和燃料，请核对防冻覆盖。",
    "space-platform": "按常见的三种星岩碎块计算。钷素碎块需要特定航线，默认不供应。",
}
ABOUT = {key: WATER[key][0] + DETAILS[key] for key in NAMES}

# Only crops and conventional gathering enter the budget. Do not promote
# drops from dismantling ruins, stromatolites or icebergs to steady inputs.
HARVEST = {"nauvis": {"tree-01": "wood", "fish": "raw-fish"},
           "gleba": {"yumako-tree": "yumako", "jellystem": "jellynut", "funneltrunk": "wood"}}
METHODS = {"drill": "采矿", "pumpjack": "抽采", "offshore": "临水泵", "harvest": "采收",
           "collector": "星岩采集", "scrap": "废料一次回收", "import": "跨星球运入",
           "specified": "指定供料", "upstream": "本地上游", "missing": "缺少来源"}


def _native():
    fields = {}
    for key, world in MAPS.items():
        raw = {}
        actual = PROTOTYPES["planets"][key]
        for resource in world["resources"]:
            node = actual["resources"][resource]
            for item in node["products"]:
                raw[item] = "pumpjack" if node["category"] == "basic-fluid" else "drill"
        for tile, item in actual["tiles"].items():
            if tile in world["tiles"]:
                raw[item] = "offshore"
        for plant, item in HARVEST.get(key, {}).items():
            if item in PROTOTYPES["harvest"][plant]:
                raw[item] = "harvest"
        fields[key] = raw
    fields["space-platform"] = {name: "collector" for name in MAPS["nauvis"]["asteroids"]
                                if name.endswith("-asteroid-chunk")}
    return fields


NATIVE = _native()
SCRAP = {x["name"]: x["amount"] * x.get("probability", 1) for x in RECIPES["scrap-recycling"]["results"]}
LOCAL = {key: {**items, **(dict.fromkeys(SCRAP, "scrap") if key == "fulgora" else {})}
         for key, items in NATIVE.items()}

# Ship finished goods where the intermediate source is absent. Do not make
# them part of the native pool, and never substitute an arbitrary fluid.
EXPORTS = {"carbon-fiber": "gleba", "bioflux": "gleba", "tungsten-carbide": "vulcanus",
           "tungsten-plate": "vulcanus", "holmium-plate": "fulgora", "lithium-plate": "aquilo",
           "quantum-processor": "aquilo", "biter-egg": "nauvis"}
IMPORTS = {"aquilo": {item: "nauvis" for item in
                       ("iron-plate", "copper-plate", "steel-plate", "stone", "coal", "iron-ore")}}


def imports_for(planet):
    if planet == "space-platform":
        return {}
    return {**{k: source for k, source in EXPORTS.items() if source != planet}, **IMPORTS.get(planet, {})}


def describe(key):
    return {"name": NAMES[key], "base": sorted(LOCAL[key]), "native": NATIVE[key],
            "game_version": PROTOTYPES["version"],
            "scrap": SCRAP if key == "fulgora" else {}, "about": ABOUT[key],
            "water": list(WATER[key][1]), "water_note": WATER[key][0],
            "source": f"https://wiki.factorio.com/index.php?oldid={REVISIONS[key]}"}


def classify(planet, item, supplied, imports, upstream):
    if planet == "fulgora" and "scrap" not in supplied and item in supplied and item in SCRAP:
        method = "specified"
    elif item in LOCAL[planet] and item in supplied:
        method = LOCAL[planet][item]
    elif item in supplied:
        method = "specified"
    elif item in upstream:
        method = "upstream"
    elif item in imports:
        method = "import"
    else:
        method = "missing"
    info = {"kind": method, "label": METHODS[method]}
    if method == "import":
        info.update(planet=imports[item], label=METHODS[method] + " · " + NAMES[imports[item]])
    if method == "scrap":
        info.update(recipe="scrap-recycling", yield_per_scrap=SCRAP[item])
    return info


def valid_source(plan, item):
    """Verify the named supply again at the blueprint boundary."""
    planet = plan["planet"]
    source = plan["input_sources"].get(item, {})
    kind = source.get("kind")
    if kind == "specified":
        return True
    if kind == "import":
        origin = source.get("planet")
        return origin in NAMES and origin != planet and origin == plan["imports"].get(item) == imports_for(planet).get(item)
    return bool(kind) and kind == LOCAL[planet].get(item)


def scrap_budget(inputs, sources):
    """A single stream supplies all sorted products at once, in expectation."""
    minimum = {name: amount / SCRAP[name] for name, amount in inputs.items()
               if sources[name]["kind"] == "scrap"}
    if not minimum:
        return None
    peak = max(minimum.values())
    per_machine = 60 * geo.ENT["recycler"]["crafting_speed"] / RECIPES["scrap-recycling"]["energy"]
    # Preserve the exact rate through belt sizing. Round only for the API.
    return {"per_min": peak,
            "bottlenecks": sorted(k for k, v in minimum.items() if abs(v-peak) < 1e-6),
            "products": {name: round(rate * peak, 4) for name, rate in SCRAP.items()},
            "surplus": {name: round(max(0, rate * peak - inputs.get(name, 0)), 4)
                        for name, rate in SCRAP.items()},
            "sorting": {"machine_per_min": per_machine,
                        "recyclers": max(1, math.ceil(peak / per_machine - 1e-9))}}
