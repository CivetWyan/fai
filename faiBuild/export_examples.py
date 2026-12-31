"""Rebuild the individual examples and the importable Factorio blueprint book offline."""
import base64
import json
from pathlib import Path
import zlib

import fb
from layout import V21

OUT = Path(__file__).resolve().parent / "exports"
PACK = "agricultural-science-pack"


def unpack(code):
    return json.loads(zlib.decompress(base64.b64decode(code[1:])))


def pack(data):
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    return "0" + base64.b64encode(zlib.compress(raw, 9)).decode("ascii")


def examples():
    for rate in (20, 40, 60):
        yield "gleba", PACK, rate, {}, "句芒星 · 农业瓶", (
            "接水、玉玛果和果冻果，接走两种种子。等虫卵环首次用生物通量产出营养素，"
            "再给每台繁殖机各放 2 颗新鲜五足虫卵。出口按目标限速，缺料或变质会影响实收。")
    yield "fulgora", "advanced-circuit", 60, {}, "雷神星 · 红电路", (
        "供铁板、铜线和塑料。接入有蓄电池的电网。")
    yield "vulcanus", "iron-gear-wheel", 60, {"supply": {"iron-plate": 20}}, "祝融星 · 铸造铁齿轮", (
        "供熔岩和方解石。运走石头，保留熔融铁供下游铸造。")
    yield "nauvis", "oil-refinery", 4, {}, "新地星 · 炼油厂制造", (
        "供铁板、铜板、钢板、石砖。齿轮、管道和电路板在产线内制造。")


def main():
    OUT.mkdir(exist_ok=True)
    pages = []
    for planet, name, rate, options, title, description in examples():
        design = fb.design(name, rate, planet=planet, **options)
        if not design["validation"]["ok"]:
            raise ValueError(design["validation"]["issues"])
        code = design["blueprint"]
        bp = unpack(code)["blueprint"]
        ids = {e["entity_number"] for e in bp["entities"]}
        if len(ids) != len(design["place"]) or any(a not in ids or b not in ids for a, _, b, _ in bp["wires"]):
            raise ValueError(f"Invalid entity references in {name}")
        if any(p["kind"] == "connect" for p in design["ports"]):
            raise ValueError(f"Unconnected ports in {name}")
        filename = f"{planet}-{name.removesuffix('-pack')}-{rate}-v3.txt"
        (OUT / filename).write_text(code + "\n", encoding="ascii")
        bp.update(label=f"{title} {rate}/分", description=description)
        pages.append({"index": len(pages), "blueprint": bp})
        print(filename, len(ids))
    book = dict(item="blueprint-book", version=V21, label="faibuild · 产线示例 v3", active_index=0, blueprints=pages)
    (OUT / "faibuild-v3-book.txt").write_text(pack({"blueprint_book": book}) + "\n", encoding="ascii")


if __name__ == "__main__":
    main()
