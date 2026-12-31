"""Read-only, offline production facts from build_reference.py. No runtime graph server needed."""
import json
from pathlib import Path

import geo

_PATH = Path(__file__).with_name("data") / "planner_reference.json"
DATA = json.loads(_PATH.read_text(encoding="utf-8"))
WIKI, PLAYERS = DATA["wiki"], DATA["players"]


def _aliases():
    result = {}
    for key, rec in WIKI.items():
        for word in (rec["zh"], rec["title"]):
            for name in (word, word.partition("（")[0], word.partition("（")[2].rstrip("）")):
                if not name:
                    continue
                name = name.casefold()
                if name in result and result[name] != key:
                    result[name] = None
                else:
                    result[name] = key
    return result


ALIASES = _aliases()
ALIASES.update({
    "农业瓶": "agricultural-science-pack", "营养素": "nutrients", "生物舱": "biochamber",
    "电磁瓶": "electromagnetic-science-pack", "电磁科技瓶": "electromagnetic-science-pack",
    "废料": "scrap", "冰": "ice", "氨溶液": "ammoniacal-solution", "锂盐水": "lithium-brine",
    "岩浆": "lava", "石矿": "stone", "重油": "heavy-oil", "煤矿": "coal",
    "熔岩": "lava", "石头": "stone", "煤炭": "coal", "硫酸喷口": "sulfuric-acid",
    "重油海": "heavy-oil", "氨海": "ammoniacal-solution", "锂盐矿": "lithium-brine",
    "锂卤水": "lithium-brine", "氟": "fluorine", "氟气": "fluorine",
    "钢板": "steel-plate", "混凝土": "concrete", "铜线": "copper-cable",
    "低密度结构": "low-density-structure", "生物通量": "bioflux",
    "金属小行星碎块": "metallic-asteroid-chunk", "碳质小行星碎块": "carbonic-asteroid-chunk",
    "氧化小行星碎块": "oxide-asteroid-chunk", "氧化物小行星碎块": "oxide-asteroid-chunk",
    "金属星岩碎块": "metallic-asteroid-chunk", "碳质星岩碎块": "carbonic-asteroid-chunk",
    "氧化物星岩碎块": "oxide-asteroid-chunk", "钷素碎块": "promethium-asteroid-chunk",
    "铁矿石": "iron-ore", "铜矿石": "copper-ore",
    "绿电路": "electronic-circuit", "绿电路板": "electronic-circuit",
    "红电路": "advanced-circuit", "红电路板": "advanced-circuit",
    "蓝电路": "processing-unit", "蓝电路板": "processing-unit",
})


def resolve(name):
    return ALIASES.get(name.strip().casefold()) or name.strip()


def fact(key, attr, default):
    value = WIKI.get(key, {}).get(attr)
    return value if isinstance(value, (float, int)) and value > 0 else default


def votes(recipe, machine):
    return PLAYERS.get(recipe, {}).get(machine, {}).get("count", 0)


def direct_votes(recipe, dest, machine=None):
    choices = PLAYERS.get(recipe, {})
    return max((v.get("direct_to", {}).get(dest, 0) for name, v in choices.items()
                if machine is None or machine == name), default=0)


def local_candidate(recipe, machine, planet):
    """Made on this planet is a preference, never a restriction on where a machine runs."""
    rec = WIKI.get(recipe, {})
    if WIKI.get(machine, {}).get("crafted_on") != planet or machine not in rec.get("producers", []):
        return False
    ingredients = {x["name"] for x in geo.GD["recipes"][recipe]["ingredients"]}
    return set(rec.get("ingredients", [])) == ingredients and votes(recipe, machine) > 0


def imported_candidate(recipe, machine, planet):
    """An alternate producer must be unanimous across independent local designs."""
    uses = PLAYERS.get(recipe, {})
    if not planet or planet == "space-platform" or set(uses) != {machine} or votes(recipe, machine) < 3:
        return False
    home = WIKI.get(machine, {}).get("crafted_on")
    # A machine can operate away from its manufacturing planet. The caller
    # also checks research, prototype categories and surface conditions.
    return bool(home and home != planet and local_candidate(recipe, machine, home))


def describe(stage):
    rn, m = stage["recipe"], stage["machine"]
    entry = WIKI.get(rn, {})
    evidence = {"recipe": rn, "machine": m}
    if entry:
        ingredients = {x["name"] for x in geo.GD["recipes"][rn]["ingredients"]}
        evidence.update(title=entry["title"], zh=entry["zh"], source=entry["source"],
                        producer_match=m in entry.get("producers", []))
        if "ingredients" in entry:
            # Graph edges exclude self-loops, e.g. the egg required by breeding.
            evidence["ingredient_match"] = set(entry["ingredients"]) == ingredients - {rn}
    if m in WIKI:
        evidence["machine_source"] = WIKI[m]["source"]
    if rn in PLAYERS:
        evidence["designs"] = {name: obj["count"] for name, obj in PLAYERS[rn].items()}
        if links := PLAYERS[rn].get(m, {}).get("direct_to"):
            evidence["direct_to"] = links
        if sample := PLAYERS[rn].get(m, {}).get("example"):
            evidence["example"] = sample
    return evidence
