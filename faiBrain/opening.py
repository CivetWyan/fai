"""Starter construction and servicing. Choose geometry, never the next job."""
import math
from collections import Counter
from typing import NamedTuple

from faiBrain.inspect_tools import indexes
from faiThink.config import prototypes
from faiThink.core.registry import contents, position
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, Step, footprint, part, research, transfer, walk
from faiThink.skills.build import build_list
from faiThink.skills.logistics_self import hand_bill
from faiThink.skills.power import steam_site


class Capability(NamedTuple):
    read_only: bool
    interruptible: bool
    resumable: bool


CAPABILITIES = {k: Capability(k in ("look", "know"), True, True)
                for k in ("look", "know", "build_line", "connect", "build_mine", "build_power", "research", "service")}
OUTPUTS = {"chest": "wooden-chest", "belt": "transport-belt", "furnace": "stone-furnace"}


def validate(tool, p):
    # Use the exact same field types and bounds for scripted and model calls.
    from faiBrain.prompt import TOOLS, validate as fields
    schema = next(t["function"]["parameters"] for t in TOOLS if t["function"]["name"] == tool)
    fields(dict(p, why="参数检查"), schema)
    if "why" in p or "next" in p:
        raise ValueError("工具参数不能重复包含 why 或 next")
    if tool == "look":
        what, target = p.get("what", "overview"), p.get("target")
        if "wait_s" in p:
            raise ValueError("wait_s 由决策层在查询前执行")
        if "ref" in p and "target" in p:
            raise ValueError("ref 是上一页返回的续页编号，请不要同时指定 target")
        if what not in ("overview", "area", "site", "resources", "enemies"):
            raise ValueError("what 只支持 overview、area、site、resources、enemies")
        if target is not None and what not in ("area", "site", "resources"):
            raise ValueError("仅 area、site、resources 支持 target")
        if what == "area" and target is not None and (not isinstance(target, list) or len(target) != 2):
            raise ValueError("area 的 target 为 [x,y]")
        if what == "resources" and target is not None and not isinstance(target, str):
            raise ValueError("资源名需要英文 ID")
    elif tool == "know":
        if "items" in p:
            if set(p) - {"items", "furnaces"}:
                raise ValueError("总账只接收 items 和可选的 furnaces")
        elif ("furnaces" in p or ("tech" in p) == ("item" in p)
              or ("per_min" in p and ("tech" in p or p["per_min"] <= 0))):
            raise ValueError("请单独指定 tech，或指定 item 和可选的正数 per_min")
    elif tool == "build_line":
        if p["per_min"] <= 0 or p["item"] not in prototypes()["recipes"]:
            raise ValueError("需要有效配方 item 和正数 per_min")
        if any(k not in prototypes()["items"] for k in p.get("inputs", ())):
            raise ValueError("inputs 需要有效的固体物品名")
    elif tool == "connect":
        if p.get("carry", "belt") != "belt":
            raise ValueError("当前只支持 carry=belt")
    elif tool == "build_mine":
        if p["output"] not in OUTPUTS or p["drills"] > 6 or len(p.get("near", [0, 0])) != 2:
            raise ValueError("每次 1..6 台，output 为 furnace/belt/chest，near 为 [x,y]")
        if p["ore"] not in ("iron-ore", "copper-ore", "coal", "stone"):
            raise ValueError("烧煤矿机只支持铁矿、铜矿、煤和石头，不支持需要流体的矿")
        if p["output"] == "furnace" and p["ore"] == "coal":
            raise ValueError("煤不能作为石炉的冶炼原料，请选择 chest 或 belt")
    elif tool == "build_power" and not 0 < p["mw"] <= 1.8:
        raise ValueError("每处岸边蒸汽机组额定容量 0 < mw ≤ 1.8，超出请分批")
    elif tool == "research":
        if ("tech" in p) == ("queue" in p):
            raise ValueError("请指定 tech 或 queue 其中一种")
    elif tool == "service":
        if p["do"] not in ("fuel", "feed", "empty", "repair"):
            raise ValueError("do 需要 fuel、feed、empty 或 repair")
        if p["do"] == "repair":
            if "item" in p or "count" in p:
                raise ValueError("repair 不接受物品与数量，使用背包中的 repair-pack")
        elif p.get("item") not in prototypes()["items"] or "count" not in p:
            raise ValueError("请提供有效物品 item 和每台转移的正整数 count")


def queue_step(wm, params):
    queue = params.get("queue") or [params["tech"]]
    data = prototypes()["technologies"]
    queued = wm.research.get("queue") or []
    known = wm.done.union(queued, [wm.research.get("current")])
    todo = []
    for name in queue:
        if name not in data:
            raise ValueError(f"本版没有科技 {name}")
        if name in known:
            continue
        tech = data[name]
        missing = set(tech["prerequisites"]) - known
        if missing:
            raise ValueError(f"{name} 缺前置科技 {sorted(missing)}，可用 know 查条件")
        if tech.get("trigger"):
            raise ValueError(f"{name} 由游戏事件触发，不能排队：{tech['trigger']}")
        todo.append(name)
        known.add(name)
    if len(queued) + len(todo) > 7 and todo:
        raise ValueError("研究队列空间不足，请等现有研究完成")
    if todo:
        return research(todo[0])


def mine_parts(wm, ore, drills, output, near=None, **_):
    """Align each receiver with the rotated drop tile, excluding mixed deposits."""
    site = Site(wm)
    tiles, other = set(), set()
    for row in wm.view.get("resources", []):
        target = tiles if row["name"] == ore else other
        target.update((x, y) for x, y, _ in row.get("tiles", []))
    if not tiles:
        raise ValueError(f"视野中未见 {ore} 矿格，请靠近矿区后再建")
    if near and not wm.visible(near):
        raise ValueError("near 超出视野，走近才能核实占地")
    vx, vy = prototypes()["entities"]["burner-mining-drill"]["vector_to_place_result"]
    parts = []
    centers = {(x+i, y+j) for x, y in tiles for i in (0, 1) for j in (0, 1)}
    for x, y in sorted(centers, key=lambda q: (math.dist(q, near or wm.pos), q)):
        cells = {(x+i, y+j) for i in (-1, 0) for j in (-1, 0)}
        if other & cells or not all(site.free(c) for c in cells):
            continue
        for facing, (dx, dy) in DELTAS.items():
            if output == "furnace":
                receiver = part(OUTPUTS[output], x+2*dx, y+2*dy)
            else:
                rx, ry = -dy*vx-dx*vy, dx*vx-dy*vy
                receiver = part(OUTPUTS[output], x+math.floor(rx)+.5, y+math.floor(ry)+.5,
                                facing if output == "belt" else "north")
            pair = [part("burner-mining-drill", x, y, facing), receiver]
            if site.fits(pair):
                parts.extend(pair)
                site.busy.update(cells | footprint(receiver))
                break
        if len(parts) == 2*drills:
            return parts
    raise ValueError(f"只能容纳 {len(parts)//2}/{drills} 组，需同种矿石与相邻空地，请减少数量或换位置")


def project(wm, state):
    p = state["params"]
    if "site" in state:
        return wm.registry.projects[state["site"]]
    if state["tool"] in ("build_line", "connect"):
        from faiBrain.lines import register
        return register(wm, state)
    power = state["tool"] == "build_power"
    parts = steam_site(wm, math.ceil(p["mw"]/.9)) if power else mine_parts(wm, **p)
    if not parts:
        raise ValueError(f"视野内无可用直岸，需连续三格水和岸边空地，已见水位 {wm.local.get('water') or '未知'}")
    burners = [position(r) for r in parts if r["item"] in ("boiler", "stone-furnace", "burner-mining-drill")]
    need = Counter(r["item"] for r in parts)
    if p.get("fuel"):
        need["coal"] += p["fuel"] * len(burners)
    bill = hand_bill(need, wm.stock, wm.done)
    if bill.locked or bill.missing:
        locks = {k: indexes()[1].get(k, []) for k in sorted(bill.locked)}
        reason = f"配方未解锁 {locks}" if locks else f"背包还缺 {dict(bill.missing)}"
        state["needs"] = dict(parts=dict(need), missing=dict(bill.missing), locked=sorted(bill.locked))
        raise ValueError(reason + "，可用 know 查询配方和解锁条件")
    pid = "brain-" + state["id"][:10]
    state["site"] = pid
    return wm.registry.register(pid, wm.surface, wm.tick, "steam" if power else "burner",
                                parts, burners=burners)


def construction(wm, state):
    job = project(wm, state)
    if job["surface"] != wm.surface:
        raise ValueError("施工地点在其他地表")
    ready, step = build_list(wm, job)
    if not ready:
        if step or wm.queued:
            return step, None
        raise ValueError(f"工地被占用或缺料 {job.get('conflict') or wm.mem.get('shortage') or job['bbox']}")
    rows = []
    for spec in job["parts"]:
        pos = position(spec)
        if not wm.visible(pos):
            return walk(wm, pos, "核实安装", project=job["id"]), None
        row = wm.at(pos)
        if not wm.registry.owns(wm.surface, row) or row["name"] != spec["item"]:
            raise ValueError(f"{pos} 未能核实自有的 {spec['item']}")
        rows.append(row)
    if state["tool"] in ("build_line", "connect"):
        from faiBrain.lines import readback
        return None, readback(wm, job, state)
    if state["params"].get("fuel") and "steps" not in state:
        state["steps"] = service_steps(wm, [r["unit"] for r in rows if r["pos"] in job["burners"]],
                                       "fuel", "coal", state["params"]["fuel"])
    data = dict(installed=[{k: r[k] for k in ("name", "pos", "unit", "status", "electric_net") if k in r}
                           for r in rows], note="已安装，产出和实际功率须另行核实")
    if state["tool"] == "build_power":
        data["rated_mw"] = .9 * sum(r["name"] == "steam-engine" for r in rows)
    return None, data


def service_steps(wm, sites, do, item=None, count=None):
    targets = [sites] if type(sites) is int else sites
    if len(set(targets)) != len(targets):
        raise ValueError("同一设备请只指定一次")
    if do == "fuel" and not prototypes()["items"][item].get("fuel_value"):
        raise ValueError(f"{item} 不是燃料")
    if do in ("fuel", "feed") and wm.stock[item] < count * len(targets):
        raise ValueError(f"背包缺 {item} × {count * len(targets) - wm.stock[item]}")
    if do == "repair" and not wm.stock["repair-pack"]:
        raise ValueError("缺 repair-pack，无法维修")
    steps = []
    rows = [wm.find(unit) for unit in targets]
    if not all(wm.registry.owns(wm.surface, r) for r in rows):
        raise ValueError("当前视野找不到已登记的自有建筑，请用 look 核对 unit")
    for row in sorted(rows, key=lambda r: math.dist(wm.pos, r["pos"])):
        if do == "repair":
            if not row.get("health") or row["health"] >= row.get("max_health", math.inf):
                raise ValueError(f"未观察到 {row['unit']} 的损伤")
            step = Step("repair", dict(entity=row["unit"]),
                        dict(kind="repaired", pos=row["pos"], before=row["health"]), "brain")
        else:
            if do == "empty" and max(contents(row, "output")[item], contents(row)[item]) < count:
                raise ValueError(f"{row['unit']} 可见成品或库存不足 {item} × {count}")
            name = {"empty": "take", "feed": "insert", "fuel": "fuel"}[do]
            step = transfer(wm, name, row, item, count, "brain", "维护")
            step.expect["before"] = None
        steps.append(dict(name=step.name, args=step.args, expect=step.expect))
    return steps
