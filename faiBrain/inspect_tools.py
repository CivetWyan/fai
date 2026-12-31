"""Bounded inspection of player observations and the bundled game prototypes."""
import math
from collections import Counter
from functools import lru_cache

from faiBrain.model import compact, tokens
from faiBrain.state import age, look
from faiThink.config import prototypes


@lru_cache(maxsize=1)
def indexes():
    products, unlocks = {}, {}
    for name, recipe in prototypes()["recipes"].items():
        for row in recipe["results"]:
            products.setdefault(row["name"], []).append(name)
    for name, tech in prototypes()["technologies"].items():
        for recipe in tech.get("unlocks", ()):
            unlocks.setdefault(recipe, []).append(name)
    return products, unlocks


def technology(name):
    t = prototypes()["technologies"][name]
    return dict(tech=name, prerequisites=t["prerequisites"], trigger=t.get("trigger"), unit=t.get("unit"))


def ledger(items, stock, furnaces):
    """Consume each stack once, including excess from indivisible recipe batches."""
    db = prototypes()
    balance, excess = Counter(stock), Counter()
    used, made, raw, smelts = Counter(), Counter(), Counter(), Counter()

    def need(item, count, path):
        if item not in db["items"] or item in path:
            raise ValueError(f"未知物品或循环配方 {item}")
        spare = min(count, excess[item])
        excess[item] -= spare
        count -= spare
        take = min(count, balance[item])
        if take:
            used[item] += take
            balance[item] -= take
            count -= take
        if not count:
            return
        recipe = db["recipes"].get(item)
        if not recipe:
            raw[item] += count
            return
        products = recipe["results"]
        if (len(products) != 1 or products[0]["name"] != item or not products[0].get("amount")
                or products[0].get("probability", 1) != 1
                or any(i["type"] != "item" for i in recipe["ingredients"])):
            raise ValueError(f"{item} 需要流体、联产或概率配方，无法按固定固体配方核算")
        batch = products[0]["amount"]
        cycles = math.ceil(count / batch)
        made[item] += cycles * batch
        excess[item] += cycles * batch - count
        if recipe["category"] == "smelting":
            smelts[item] += cycles
        for i in recipe["ingredients"]:
            need(i["name"], i["amount"] * cycles, path | {item})

    for name, target in items.items():
        need(name, target, set())
    seconds = {name: round(math.ceil(count / furnaces) * db["recipes"][name]["energy"], 4)
               for name, count in smelts.items()}
    return dict(raw=dict(raw), make=dict(made), from_stock=dict(used), furnaces=furnaces,
                smelt_s=seconds, total_smelt_s=round(sum(seconds.values()), 4),
                basis="按同名固体配方，make 含成品和中间品；全部石炉逐种分批冶炼，不计燃料、搬运与加成")


def know(item=None, tech=None, per_min=None, *, items=None, stock=None, furnaces=1):
    if items is not None:
        return ledger(items, stock, furnaces)
    db = prototypes()
    if tech:
        if tech not in db["technologies"]:
            raise ValueError(f"本版 gamedata.json 中没有科技 {tech}")
        return dict(**technology(tech), unlocks=db["technologies"][tech]["unlocks"])
    products, unlocks = indexes()
    matches = products.get(item, [])
    alternatives = []
    if item in db["recipes"]:
        alternatives = [k for k in matches if k != item]
        matches = [item]
    if not matches and item not in db["items"] and item not in db["entities"]:
        raise ValueError(f"本版 gamedata.json 中没有物品或配方 {item}，请核对版本与英文 ID")
    recipes = []
    for name in sorted(matches, key=lambda n: n != item):
        r = db["recipes"][name]
        row = dict(recipe=name, ingredients=r["ingredients"], results=r["results"],
                   seconds=r["energy"], category=r["category"], hand=r["hand"],
                   initially_enabled=r["enabled"], unlocked_by=[technology(k) for k in unlocks.get(name, [])])
        amount = sum(p.get("amount", 0) * p.get("probability", 1) for p in r["results"] if p["name"] == item)
        if per_min and not amount:
            raise ValueError("请用产物 ID 指定 per_min，或省略 per_min 查询配方")
        cycles = per_min / amount if per_min else 60 / r["energy"] if r["energy"] else None
        if cycles is not None:
            row["inputs_per_min"] = {i["name"]: round(i["amount"] * cycles, 4) for i in r["ingredients"]}
            row["output_per_min"] = round(amount * cycles, 4)
        recipes.append(row)
    return dict(item=item, alternatives=alternatives[:4], other_count=max(0, len(alternatives)-4), basis="按目标产量" if per_min else "单机速度 1 连续运转，无加成",
                recipes=recipes or "无对应制作配方")


def detail(wm, what="overview", target=None, ref=None):
    if ref:
        page = wm.mem.get("brain_pages", {}).get(ref)
        if not page:
            raise ValueError("详情编号不存在或已过期，请重新查询")
        return page
    if what == "overview":
        return look(wm)
    if what == "site":
        if isinstance(target, str) and target.isdecimal():
            target = int(target)
        if not isinstance(target, int):
            buildings = look(wm, full=True)["buildings"]
            if isinstance(target, str):
                job = wm.registry.projects.get(target)
                if not job or job["surface"] != wm.surface:
                    raise ValueError("没有该工地，请使用 build 返回的 site 或建筑 unit")
                if job["kind"] == "line":
                    from faiBrain.lines import line_report
                    return line_report(wm, job)
                positions = [[p["x"], p["y"]] for p in job["parts"]]
                buildings = [b for b in buildings if b["pos"] in positions]
                if not buildings:
                    raise ValueError("工地设备不在当前视野内，请走近复核")
            elif target is not None:
                if len(target) != 2 or not wm.visible(target):
                    raise ValueError("请用视野内的 [x,y] 查看周围建筑")
                buildings = sorted((b for b in buildings if math.dist(b["pos"], target) <= 10),
                                   key=lambda b: math.dist(b["pos"], target))
            return dict(buildings=buildings, tick=wm.view.get("t"))
        row = wm.find(target)
        if not row or row.get("ghost") or row.get("force"):
            raise ValueError(f"当前视野看不到本方建筑 {target}，请走近再查")
        return dict(building=row, registered=wm.registry.owns(wm.surface, row), tick=wm.view.get("t"))
    if what == "enemies":
        return dict(visible=wm.view.get("enemies", []), tick=wm.view.get("t"),
                    last_seen=[dict(pos=n["pos"], name=n.get("name"), age_ticks=age(wm, n.get("tick")))
                               for n in wm.local.get("nests", {}).values()])
    if what == "resources":
        rows = []
        for r in wm.view.get("resources", []):
            if target and r["name"] != target:
                continue
            tiles = sorted(r.get("tiles", []), key=lambda p: math.dist(p[:2], wm.pos))
            rows.append(dict(name=r["name"], amount=r.get("amount"), nearest=tiles[:16],
                             omitted=max(len(tiles), r.get("count", 0))-len(tiles[:16])))
        return dict(visible=rows, last_water=wm.local.get("water") or "未知", tick=wm.view.get("t"))
    x, y = map(math.floor, target or wm.pos)
    if not wm.visible([x, y]):
        raise ValueError("中心不在当前视野中，走近后才能查看地形")
    def inside(p):
        return abs(math.floor(p[0])-x) <= 7 and abs(math.floor(p[1])-y) <= 7
    nearby = [r for r in wm.view.get("entities", []) if inside(r["pos"])]
    return dict(top_left=[x-7, y-7], tick=wm.view.get("t"),
                ground_items=[dict(pos=r["pos"], **r["item"]) for r in nearby
                              if r.get("type") == "item-entity" and r.get("item")],
                legend="北到南，. 空地，? 未知，其余非空",
                rows=["".join(wm.tile((i, j)) for i in range(x-7, x+8)) for j in range(y-7, y+8)],
                buildings=[{k: r[k] for k in ("name", "unit", "pos", "electric_net", "status") if k in r}
                           for r in nearby if r.get("unit") and not r.get("force") and not r.get("ghost")])


def bounded(wm, state, data, *, summary=False):
    """Return a bounded series of JSON text fragments for large detail requests."""
    if not summary and tokens(data) <= 470:
        return data
    pages = wm.mem.setdefault("brain_pages", {})
    while len(pages) >= 64:
        del pages[next(iter(pages))]
    source = compact(data)
    chunks = []
    while source:
        n = min(680, len(source))
        while tokens(source[:n]) > 410:
            n = n * 3 // 4
        chunks.append(source[:n])
        source = source[n:]
    key = state["id"][:10]
    for i, chunk in enumerate(chunks):
        page = dict(json_fragment=chunk, page=i+1, total=len(chunks))
        if i+1 < len(chunks):
            page["ref"] = f"{key}-{i+2}"
        pages[f"{key}-{i+1}"] = page
    if summary:
        return dict(detail="完整结果可用 look(ref) 查询", ref=f"{key}-1")
    preview = dict(ref=f"{key}-1", detail="完整结果分为多页，传 ref 查看")
    for k, value in data.items():
        field = [] if isinstance(value, list) else {} if isinstance(value, dict) else value
        if tokens(dict(preview, **{k: value})) <= 430:
            preview[k] = value
        elif isinstance(field, (list, dict)):
            for entry in value:
                if isinstance(field, dict):
                    field[entry] = value[entry]
                else:
                    field.append(entry)
                if tokens(dict(preview, **{k: field})) > 405:
                    break
                preview[k] = field.copy()
    return preview
