"""Stage a starter collector and then use the verified faiBuild orbital production layout."""
import base64
import hashlib
import json
import zlib
from collections import Counter

from faiThink.core.registry import position
from faiThink.io.faibuild import FaiBuild
from faiThink.skills.base import footprint, part

FLOOR = "space-platform-foundation"
WHITE = "space-science-pack"
HUB = "space-platform-hub"
COLLECTOR = "asteroid-collector"
STARTER = {(x, y) for y in range(-5, 5) for x in range(-5, 5)}


def pack(data):
    raw = json.dumps(dict(blueprint=data), separators=(",", ":"), ensure_ascii=False).encode()
    return "0"+base64.b64encode(zlib.compress(raw, 9)).decode()


def decode(code):
    if not code or code[0] != "0":
        raise ValueError("未识别的蓝图编码")
    return json.loads(zlib.decompress(base64.b64decode(code[1:], validate=True)))["blueprint"]


def digest(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def materials(bp, built=(), tiles=()):
    owned = {(d["item"], d["x"], d["y"]) for d in built}
    bill = Counter(e["name"] for e in bp["entities"] if e["name"] != HUB and
                   (e["name"], e["position"]["x"], e["position"]["y"]) not in owned)
    floor = {(t["position"]["x"], t["position"]["y"]) for t in bp.get("tiles", []) if t["name"] == FLOOR}
    bill[FLOOR] = len(floor - STARTER - set(map(tuple, tiles)))
    return +bill


def stage(bp, key, source, built=(), tiles=()):
    """Store a labelled, immutable normal-mode paste and its expected footprint relative to the hub."""
    cells = [part(r["name"], r["position"]["x"], r["position"]["y"], r.get("direction", 0),
                  **({"recipe":r["recipe"]} if r.get("recipe") else {}))
             for r in bp["entities"] if r["name"] != HUB]
    if not cells or any(d.get("quality", "normal") != "normal" for d in bp["entities"]):
        raise ValueError("平台阶段需要普通品质实体")
    tile_rows = [[q["position"]["x"],q["position"]["y"]] for q in bp.get("tiles", [])]
    coords = {t for d in cells for t in footprint(d)} | set(map(tuple,tile_rows))
    if any(-4 <= x < 4 and -4 <= y < 4 for d in cells for x,y in footprint(d)):
        raise ValueError("平台计划会占用枢纽")
    bounds = [[min(a), max(a)+1] for a in zip(*coords)]
    x, y = [sum(axis)//2 for axis in bounds]
    blueprint = dict(bp, label="faiThink "+key+" "+source[:12])
    code = pack(blueprint)
    return dict(stage=key, source_hash=source, string=code, digest=digest(code), label=blueprint["label"],
                entity_count=len(blueprint["entities"]),
                rows=cells, tiles=tile_rows, material=dict(materials(bp, built, tiles)),
                click=dict(x=x,y=y,mode="normal",direction="north"), bounds=bounds)


def pilot():
    """A collector on a short extension at the eventual metallic-chunk input."""
    bp = dict(item="blueprint", version=(2<<48)+(1<<32)+(26<<16), entities=[
        {"entity_number": 1, "name": COLLECTOR, "position": {"x": 8.5,"y": 0.5}, "direction": 4,
         "chunk-filter": [{"index":1,"name":"metallic-asteroid-chunk"}]}],
        tiles=[dict(name=FLOOR,position=dict(x=x,y=y)) for x in range(5,9) for y in range(-1,2)])
    return stage(bp, "collector", digest(pack(bp)))


def sections(plan):
    """Reveal the next strip of space by actually building the previous one."""
    if plan["stage"] != "white" or plan["bounds"][1][1] <= 64:
        return [plan]
    bp = decode(plan["string"])
    # These boundaries run between rows of panels in the faiBuild solar field.
    # Preserve all circuit wires. The game auto-connects adjacent power poles.
    result = []
    end = plan["bounds"][1][1]
    cuts = [plan["bounds"][1][0], *range(48, end, 32), end]
    for lo, hi in zip(cuts, cuts[1:]):
        rows, ids, wires = [], {}, []
        for r, cell in zip((r for r in bp["entities"] if r["name"] != HUB), plan["rows"], strict=True):
            if not lo <= cell["y"] < hi:
                continue
            if any(y < lo or y >= hi for x,y in footprint(cell)):
                raise ValueError("平台施工分段会切断设备")
            ids[r["entity_number"]] = len(rows)+1
            rows.append(dict(r, entity_number=len(rows)+1))
        for a,i,b,j in bp.get("wires", []):
            if a in ids and b in ids:
                wires.append([ids[a],i,ids[b],j])
            elif (a in ids or b in ids) and (i,j) != (5,5):
                raise ValueError("平台分段需要保留跨段信号线")
        tiles = [r for r in bp["tiles"] if lo <= r["position"]["y"] < hi]
        sub = dict(bp, entities=rows, wires=wires, tiles=tiles)
        result.append(stage(sub, f"white-{len(result)+1}", plan["source_hash"]))
    return result


async def science(tech, first=None, *, orbit=None):
    """Compare the whole build after deducting the installed pilot and starter."""
    basic = await science_layout(tech,first,orbit,12)
    if orbit!="nauvis" or not first:
        return basic
    # Pay at most one extra launch when the second assembler at least
    # doubles capacity within the same footprint and collection budget.
    try:
        expanded = await science_layout(tech,first,orbit,30)
        if (expanded["forecast_rate"]>=2*basic["forecast_rate"]
                and expanded["material"][FLOOR]<=basic["material"][FLOOR]+50
                and expanded["material"][COLLECTOR]<=basic["material"][COLLECTOR]
                and expanded["bounds"]==basic["bounds"]
                and len(manifests(expanded["material"]))<=len(manifests(basic["material"]))+1):
            return expanded
    except ValueError:
        # An incompatible second layout must not invalidate a usable first one.
        pass
    return basic


async def science_layout(tech,first,orbit,rate):
    if WHITE not in tech:
        raise ValueError("等待小行星采集器触发太空科学")
    request = dict(kind="line", planet="space-platform", item=WHITE, per_min=rate, researched=sorted(tech))
    if orbit:
        request["orbit"]=orbit
    q = await FaiBuild().plan(request)
    if (q.get("schema") != "faibuild.project/1" or q.get("status") == "blocked" or
            not q.get("validation", {}).get("ok") or q.get("per_min", 0) < rate):
        raise ValueError(q.get("error") or "太空科研平台未通过可行性检查")
    d = q["design"]
    power=d.get("platform",{})
    if orbit and (power.get("orbit")!=orbit or power.get("capacity_kw",0)<power.get("estimated_kw",1)):
        raise ValueError("驻留平台没有足够的轨道供电")
    code = d["blueprint"]
    bp = decode(code)
    if len(bp["entities"]) != len(d["place"]) or not any(e.get("recipe") == WHITE for e in bp["entities"]):
        raise ValueError("平台配方或实体数量与规划不符")
    if not any(e["name"] == COLLECTOR for e in bp["entities"]):
        raise ValueError("平台缺少星岩来源")
    old = first or {}
    result = stage(bp, "white", q["blueprint_sha256"], old.get("rows", []), old.get("tiles", []))
    if any(not any(e["item"] == d["item"] and position(e) == position(d) for e in result["rows"])
           for d in old.get("rows", [])):
        raise ValueError("新计划与已安装的采集器位置不兼容")
    if orbit:
        result["power"]={k:power[k] for k in ("orbit","solar_panels","panel_kw","estimated_kw","capacity_kw")}
    result["forecast_rate"] = q["per_min"]
    result["request_hash"] = q["request_sha256"]
    return result


def manifests(items):
    if not items:
        return []
    packed = FaiBuild()._call("cargo", "pack", dict(items), mode="mixed")
    loads = []
    for row in packed.get("loads", []):
        if row["kg"] > packed["kg_per_launch"] or row["slots"] > packed["slots_per_launch"]:
            raise ValueError("运载舱超出质量或槽位限制")
        load = {x["item"]:x["count"] for x in row["items"]}
        for _ in range(row["copies"]):
            loads.append(load.copy())
    total = Counter()
    for load in loads:
        total.update(load)
    if total != Counter(items):
        raise ValueError("未能为全部平台组件生成运单")
    return loads
