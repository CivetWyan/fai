"""Build the planner's portable reference from the trusted local Wiki graph and blueprint corpus.

Validate the bundled reference: python build_reference.py --kb ../faiWiki --check-wiki
Full rebuilding also requires the original local blueprint sources.
"""
import argparse
import collections
import json
from pathlib import Path
import re
import sys
import zlib

import corpus
import geo

ROOT = Path(__file__).resolve().parent


def load_graph(path):
    packaged = path / "graph/knowledge.json.gz" if path.is_dir() else path
    if packaged.name.endswith(".json.gz") and packaged.is_file():
        import gzip
        with gzip.open(packaged, "rt", encoding="utf8") as stream:
            graph = json.load(stream)
        return graph["nodes"], graph["edges"]
    if path.is_file():  # export from the graph project's build_bundle.py
        nodes, edges, _ = json.loads(path.read_text(encoding="utf-8"))
        return nodes, edges
    if not (path / "graph/server.py").is_file() or not (path / "data/wiki.sqlite").is_file():
        raise ValueError("Expected a trusted kb checkout or a graph snapshot.json file")
    old_flag = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(path.resolve()))
    try:
        from graph.server import NODES, EDGES
        return NODES, EDGES
    finally:
        sys.path.pop(0)
        sys.dont_write_bytecode = old_flag


def normal(value):
    match = re.match(r"^(?:\{\{Quality\|)?(\d+(?:\.\d+)?)", value)
    return float(match[1]) if match else None


def energy(value, units):
    """A normal-quality amount with an explicit unit, including Wiki translation tags."""
    n = normal(value)
    if n is None:
        return None
    unit = re.search(r"(?<![a-zA-Z])([kMG]?[WJ])\b", value)
    if unit and unit[1] in units:
        return n * units[unit[1]]


def graph_index(nodes, edges):
    """Keep normal quality. Match canonical prototype IDs before inferring recipe IDs."""
    valid = set(geo.GD["recipes"]) | set(geo.GD["items"]) | set(geo.ENT)
    valid.update(i["name"] for r in geo.GD["recipes"].values() for i in r["results"])
    names, records = {}, {}
    for title, node in sorted(nodes.items()):
        if node["type"] == "technology":
            continue  # some technologies have the same ID as an item or machine
        attrs = {f["key"]: f["value"] for f in node["fields"]}
        key = attrs.get("internal-name") or title.lower().replace(" ", "-")
        if key not in valid or not node.get("source", "").startswith("https://wiki.factorio.com/"):
            continue
        names[title] = key
        if key in records and "internal-name" not in attrs:
            continue
        rec = records[key] = dict(title=title, zh=node["label"], source=node["source"])
        for attr in ("base-productivity", "crafting-speed", "belt-speed", "stack-size"):
            value = normal(attrs.get(attr, ""))
            if value is not None:
                rec[attr] = value
        if geo.etype(key) in geo.MACHINE_TYPES:
            power = energy(attrs.get("energy", ""), {"W": 0.001, "kW": 1, "MW": 1000})
            if power:
                rec["power_kw"] = power
        heat = energy(attrs.get("heat-output", ""), {"kW": 1, "MW": 1000})
        if heat:
            rec["heat_output_kw"] = heat
        fuel = energy(attrs.get("fuel-value", ""), {"kJ": 0.001, "MJ": 1, "GJ": 1000})
        if fuel:
            rec["fuel_mj"] = fuel
    relations = collections.defaultdict(lambda: collections.defaultdict(set))
    for edge in edges:
        a, b = names.get(edge["source"]), names.get(edge["target"])
        if a and edge["type"] == "限定制造于":
            records[a]["crafted_on"] = edge["target"].lower()
        kind = {"生产设备": "producers", "需要原料": "ingredients"}.get(edge["type"])
        if not a or not b or not kind:
            continue
        if kind == "producers" and geo.etype(b) not in geo.MACHINE_TYPES:
            continue
        variant = "sa" if edge.get("variant") == "space-age" else "base"
        relations[a, kind][variant].add(b)
    for (key, kind), choices in relations.items():
        records[key][kind] = sorted(choices.get("sa") or choices["base"])
    return records


def heating_facts(kb):
    """Extract normal-quality heat demand from the local rendered Aquilo page.

    A single table cell can cover multiple building names, followed by their
    common kW value. Only keep industrial prototypes supported by the planner.
    """
    import sqlite3
    from contextlib import closing
    source = kb / "data" / "wiki.sqlite"
    if not source.exists():
        # A graph-only snapshot has no page tables. Keep the last separately
        # sourced table and its own revision instead of guessing at consumption.
        ref = ROOT / "data/planner_reference.json"
        return json.loads(ref.read_text(encoding="utf8")).get("heating") if ref.exists() else None
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as sql:
        text, rev = sql.execute("SELECT text, revision_id FROM pages WHERE title='Aquilo'").fetchone()
        ids = {name.casefold(): key for name, key in sql.execute(
            "SELECT canonical_title, internal_name FROM entities WHERE internal_name IS NOT NULL AND is_archive=0")}
    table = text.split("Entity heat consumption", 1)[1].split("Kilowatts", 1)[1].split("The following entities", 1)[0]
    kind = set(geo.MACHINE_TYPES) | set(geo.BELT_TYPES) | {
        "pump", "inserter", "pipe", "pipe-to-ground", "storage-tank", "arithmetic-combinator", "decider-combinator"}
    names, kw = [], {}
    for value in map(str.strip, table.splitlines()):
        if value.isdigit():
            for key in names:
                kw[key] = int(value)
            names.clear()
        elif value and (key := ids.get(value.casefold())) and geo.etype(key) in kind:
            names.append(key)
    temperature = re.search(r"heat source above (\d+)°C", text)
    if not temperature or "orthogonally or diagonally" not in text or not {"pipe", "transport-belt", "cryogenic-plant"} <= kw.keys():
        raise ValueError("Aquilo heating data changed. Check the table before refreshing.")
    return dict(source=f"https://wiki.factorio.com/index.php?oldid={rev}#Freezing",
                threshold_c=int(temperature[1]), diagonal=True, kw=kw)


def direct_links(entities):
    """Count a design once per direct recipe pair, even for a repeated row of machines."""
    machines = {tile: e for e in entities if e.get("r") in geo.GD["recipes"]
                and geo.etype(e["n"]) in geo.MACHINE_TYPES for tile in geo.tiles(e)}
    links = set()
    for arm in entities:
        if geo.etype(arm["n"]) != "inserter":
            continue
        a, b = (machines.get(tile) for tile in geo.inserter_ends(arm))
        if not a or not b or a is b:
            continue
        source, dest = geo.GD["recipes"][a["r"]], geo.GD["recipes"][b["r"]]
        outputs = {x["name"] for x in source["results"] if x.get("type") != "fluid"}
        if outputs.intersection(x["name"] for x in dest["ingredients"]):
            links.add((a["r"], a["n"], b["r"]))
    return links


def furnace_pairs(entities):
    """Furnaces auto-select their recipe, so detect direct transfers geometrically."""
    found = {tile: e for e in entities if e["n"] == "electric-furnace" for tile in geo.tiles(e)}
    if not found:
        return False
    for e in entities:
        if geo.etype(e["n"]) != "inserter":
            continue
        a, b = (found.get(t) for t in geo.inserter_ends(e))
        if a and b and a is not b:
            return True
    return False


def blueprints(folder):
    """One vote per design/recipe/machine, including valid local books missing from the corpus."""
    known = {s.strip() for _, s in corpus.sources()}
    extra = []
    stats = collections.Counter()
    for f in sorted(folder.iterdir()):
        if f.suffix.lower() not in (".txt", ".md"):
            continue
        for code in re.findall(r"0eN[A-Za-z0-9+/]{40,}={0,2}", f.read_text(encoding="utf-8")):
            if code in known:
                stats["local_indexed"] += 1
                continue
            try:
                obj = corpus.dec(code)
            except (ValueError, zlib.error):
                stats["local_invalid"] += 1
                continue
            corpus.walk(obj, [], f.name, extra, 1)
            stats["local_extra"] += 1
    votes = {}
    seen = set()

    def visit(b):
        if b["key"] in seen:
            return
        seen.add(b["key"])
        stats["blueprints"] += 1
        if b["major"] < 2:
            return
        stats["version2"] += 1
        names = collections.Counter(e["n"] for e in b["entities"])
        if names["cryogenic-plant"]:
            stats["cryogenic_plant_designs"] += 1
            if names["heat-pipe"]:
                stats["cryogenic_with_heat_pipes"] += 1
        if names["electric-furnace"]:
            kind = "platform" if names["space-platform-hub"] else "ground"
            stats[f"{kind}_electric_furnace"] += 1
            if furnace_pairs(b["entities"]):
                stats[f"{kind}_furnace_direct"] += 1
        if names["space-platform-hub"]:
            stats["platforms"] += 1
            belts = sorted(n for n in names if geo.etype(n) == "transport-belt")
            if belts:
                stats["platform_belt:" + max(belts, key=names.get)] += 1
            if any(e.get("r") == "ice-melting" for e in b["entities"]):
                stats["platform_ice_melting"] += 1
        pairs = {(e["r"], e["n"]) for e in b["entities"] if e.get("r") in geo.GD["recipes"]
                 and geo.etype(e["n"]) in geo.MACHINE_TYPES}
        for recipe, machine in sorted(pairs):
            uses = votes.setdefault(recipe, {}).setdefault(machine, {"count": 0})
            uses["count"] += 1
            if b["label"] and "example" not in uses:
                uses["example"] = [b["src"], *b["path"], b["label"]]
        links = direct_links(b["entities"])
        stats["direct_links"] += len(links)
        for recipe, machine, dest in sorted(links):
            consumers = votes[recipe][machine].setdefault("direct_to", {})
            consumers[dest] = consumers.get(dest, 0) + 1
    with open(corpus.OUT, encoding="utf-8") as stream:
        for line in stream:
            visit(json.loads(line))
    for b in extra:
        visit(b)
    return votes, stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kb", type=Path, required=True)
    parser.add_argument("--check-wiki", action="store_true",
                        help="Validate Wiki mappings without reloading blueprints or writing files")
    parser.add_argument("--blueprints", type=Path, default=ROOT.parent / "蓝图")
    args = parser.parse_args()
    nodes, edges = load_graph(args.kb)
    wiki = graph_index(nodes, edges)
    for required in ("biochamber", "electronic-circuit", "transport-belt"):
        if required not in wiki:
            raise ValueError(f"Graph missing {required}, leaving the old reference intact")
    if args.check_wiki:
        print(json.dumps(dict(nodes=len(nodes), edges=len(edges), mapped=len(wiki))))
        return
    votes, stats = blueprints(args.blueprints)
    stats.update(nodes=len(nodes), edges=len(edges), mapped=len(wiki), recipes=len(votes))
    result = dict(credit="Factorio Wiki contributors, CC BY-NC-SA 3.0, https://wiki.factorio.com/ "
                         "(normal quality facts, IDs and selected relationships from the offline graph)",
                  counts=stats, wiki=wiki, players=votes, heating=heating_facts(args.kb))
    out = ROOT / "data/planner_reference.json"
    temp = out.with_suffix(".tmp")
    temp.write_text(json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    temp.replace(out)
    print(dict(stats))


if __name__ == "__main__":
    main()
