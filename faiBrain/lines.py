"""Solid line layout, direct belt routing and observation. No automatic resupply."""
import json
import math
from collections import Counter, deque
from pathlib import Path
import subprocess
import sys

from faiBrain.flow import Flow, belt_stock, cycles, drill_drop, kind, squares, tile
from faiThink.config import prototypes
from faiThink.core.registry import position
from faiThink.skills.base import DELTAS, direction, footprint, part


def design(wm, p):
    item = p["item"]
    inputs = p.get("inputs") or [i["name"] for i in prototypes()["recipes"][item]["ingredients"]]
    request = dict(item=item, per_min=p["per_min"], planet=wm.surface, tier=1, base=",".join(inputs),
                   belt="transport-belt", researched=sorted(wm.done))
    # faiBuild uses top-level module names. Keep those imports out of the player.
    script = """import projects, json, sys
try:
    result = projects.line(**json.load(sys.stdin))
    print(json.dumps(dict(validation=result['validation'], design=result.get('design',{}))))
except (ValueError, KeyError) as exc:
    print(json.dumps(dict(error=str(exc))))
"""
    proc = subprocess.run([sys.executable, "-c", script], input=json.dumps(request), text=True,
                          cwd=Path(__file__).resolve().parents[1] / "faiBuild",
                          capture_output=True, timeout=15)
    if proc.returncode:
        raise ValueError(f"未能生成布局，请核对配方和供料 {proc.stderr[-140:]}")
    answer = json.loads(proc.stdout)
    if "error" in answer:
        raise ValueError(answer["error"])
    d = answer["design"]
    if not answer["validation"]["ok"] or not d.get("place"):
        raise ValueError(f"无可用产线，请核对科技、原料及产量 {answer['validation']['issues']}"[:240])
    offsets = [xy for spec in d["place"] for xy in footprint(spec)]
    for port in d["ports"]:
        if "belt" not in port or port.get("fluid"):
            raise ValueError("这一布局需要非固体接口")
        if port["kind"] == "input":
            offsets.append(tile(port["feed_from"]))
    x, y = tile(p.get("near", wm.pos))
    origins = [(x, y)] if "near" in p else sorted(
        ((x+i, y+j) for i in range(-18, 19) for j in range(-18, 19)), key=lambda q: math.dist(q, wm.pos))
    for a, b in origins:
        blocked = next(((a+i, b+j) for i, j in offsets if not free(wm, (a+i, b+j))), None)
        if not blocked:
            break
    else:
        raise ValueError(f"布局或进料位置 {blocked} 被占用、地形不合或视野不足，请用 look(area) 另选 near")
    parts = [dict(r, x=r["x"]+a, y=r["y"]+b) for r in d["place"]]
    feeds, outlets = [], []
    for port in d["ports"]:
        x, y = port["belt"]
        info = dict(item=port["item"], pos=[x+a, y+b])
        if port["kind"] == "input":
            fx, fy = port["feed_from"]
            feeds.append(dict(info, per_min=port["feed_per_min"], feed_from=[fx+a, fy+b]))
        else:
            outlets.append(info)
    if not feeds or not any(r["item"] == item for r in outlets):
        raise ValueError("未找到可直接接带的进出口，请核对 inputs")
    return parts, dict(product=item, requested=p["per_min"], inputs=feeds, outlets=outlets)


def free(wm, xy):
    center = [v + .5 for v in xy]
    return wm.tile(xy) == "." and not wm.at(center, ghosts=True)


def advance(xy, delta):
    return xy[0]+delta[0], xy[1]+delta[1]


def facing(start, end):
    return next(k for k, v in DELTAS.items() if advance(start, v) == end)


def endpoint(wm, value, incoming, item):
    key = "inputs" if incoming else "outlets"
    if isinstance(value, str):
        site = wm.registry.projects.get(value, {})
        ports = [p for p in site.get(key, ()) if not item or item == p["item"]]
        if len(ports) != 1 or site.get("surface") != wm.surface:
            raise ValueError(f"请指定唯一 {key} 的物品或 unit")
        row = wm.at(ports[0]["pos"])
    else:
        row = wm.find(value)
    if not wm.registry.owns(wm.surface, row):
        raise ValueError(f"视野内无法确认自有端点 {value}")
    port = next((p for site in wm.registry.projects.values() if site["surface"] == wm.surface
                 for p in site.get(key, ()) if p["pos"] == row["pos"] and p.get("unit") == row["unit"]), {})
    if port and item and port["item"] != item:
        raise ValueError(f"端点需要 {port['item']}，与 {item} 不匹配")
    return row, port


def route(wm, p):
    target, inlet = endpoint(wm, p["to"], True, p.get("item"))
    item = inlet.get("item", p.get("item"))
    source, outlet = endpoint(wm, p["from"], False, item)
    item = item or outlet.get("item")
    if not item or item not in prototypes()["items"] or kind(target) != "transport-belt":
        raise ValueError("to 必须是进料带，普通带请指定有效 item")
    if target.get("belt_in"):
        raise ValueError(f"进料带 #{target['unit']} 已有上游，无法区分新来源的到货，请先核对")
    if source["unit"] == target["unit"]:
        raise ValueError("起点和终点不能相同")
    end = tile(target["pos"])
    behind = next(v for k, v in DELTAS.items() if direction(k) == direction(target["dir"]))
    goal = tile(inlet["feed_from"]) if inlet else (end[0]-behind[0], end[1]-behind[1])
    starts = {}
    if kind(source) == "transport-belt":
        step = next(v for k, v in DELTAS.items() if direction(k) == direction(source["dir"]))
        starts[advance(tile(source["pos"]), step)] = []
    elif kind(source) == "mining-drill":
        starts[drill_drop(source)] = []
    elif kind(source) in ("furnace", "assembling-machine", "container"):
        if source.get("recipe") and not cycles(source, item):
            raise ValueError(f"上游配方 {source['recipe']} 不产出 {item}")
        cells = squares(source)
        for cell in sorted(cells):
            for delta in DELTAS.values():
                arm = advance(cell, delta)
                start = advance(arm, delta)
                if arm not in cells and start not in cells and free(wm, arm):
                    starts[start] = [part("inserter", arm[0]+.5, arm[1]+.5, facing(arm, cell))]
    else:
        raise ValueError("from 请指定采矿机、炉子、组装机、箱或出料带")
    # A single turn belt must not silently take a neighbouring line's cargo.
    occupied_inputs = {advance(tile(e["pos"]), delta) for e in wm.view["entities"]
                       if kind(e) == "transport-belt" and e.get("unit") != source["unit"]
                       for k, delta in DELTAS.items() if direction(k) == e.get("dir")}
    if not free(wm, goal):
        raise ValueError(f"进料带前方 {goal} 已有设施或地形不通，请检查进料端")
    todo = deque((start, [start], arms) for start, arms in starts.items())
    seen = set()
    while todo:
        xy, path, arms = todo.popleft()
        if xy in seen or xy in occupied_inputs or not free(wm, xy):
            continue
        if arms and xy == tile(position(arms[0])):
            continue
        seen.add(xy)
        if xy == goal:
            parts = arms + [part("transport-belt", x+.5, y+.5, facing((x,y), dest))
                            for (x,y), dest in zip(path, path[1:] + [end])]
            return parts, dict(source=source["unit"], target=target["unit"], product=item)
        for v in DELTAS.values():
            nxt = advance(xy, v)
            if nxt not in seen:
                todo.append((nxt, path + [nxt], arms))
    raise ValueError(f"从 #{source['unit']} 到 {goal} 无可见空地铺带，请核对出口朝向、占用和地形")


def register(wm, state):
    line = state["tool"] == "build_line"
    parts, info = (design if line else route)(wm, state["params"])
    bill = Counter(p["item"] for p in parts)
    missing = bill - wm.stock
    if missing:
        state["needs"] = dict(parts=dict(bill), missing=dict(missing))
        raise ValueError(f"背包缺建材 {dict(missing)}，请先备齐")
    state["site"] = "brain-" + state["id"][:10]
    return wm.registry.register(state["site"], wm.surface, wm.tick, "line" if line else "connection",
                                parts, **info)


def line_report(wm, job):
    flow = Flow(wm)
    inputs, outlets = [], []
    for port in job["inputs"] + job["outlets"]:
        row = wm.at(port["pos"])
        if not wm.registry.owns(wm.surface, row) or row["unit"] != port.get("unit", row["unit"]):
            raise ValueError(f"无法核对原端口 {port['pos']}，请走近或复核拆改")
        port["unit"] = row["unit"]
        if "per_min" not in port:
            outlets.append(dict(port))
            continue
        try:
            chain = flow.upstream(row["unit"], terminals=True) - {row["unit"]}
            origins = [u for u in chain if kind(flow.rows[u]) not in ("transport-belt", "inserter")]
            if not origins:
                origins = [u for u in chain if not flow.parents[u]]
            source = ("未接通，只能手投" if not chain else
                      [dict(unit=u, name=flow.rows[u]["name"]) for u in sorted(origins)] or "未找到源头")
        except ValueError as exc:
            source = f"无法核验，{exc}"
        inputs.append(dict(port, source=source, on_belt=belt_stock(row)[port["item"]]
                           if row.get("lanes_read") else None))
    machines = [wm.at(position(p)) for p in job["parts"] if p.get("recipe") == job["product"]]
    if not machines or any(not wm.registry.owns(wm.surface, m) or not cycles(m, job["product"])
                           or "products_finished" not in m for m in machines):
        raise ValueError("无法核验成品机器、配方或完工次数")
    tick = wm.view["t"]
    counts = {str(m["unit"]): m["products_finished"] * cycles(m, job["product"]) for m in machines}
    prev = job.get("sample")
    elapsed, rate = 0, None
    if prev and counts.keys() == prev["counts"].keys():
        elapsed = tick - prev["tick"]
        delta = sum(counts.values()) - sum(prev["counts"].values())
        if elapsed > 0 and delta >= 0:
            rate = round(delta * 3600 / elapsed, 3)
    if not prev or elapsed >= 180 or counts.keys() != prev["counts"].keys():
        job["sample"] = dict(tick=tick, counts=counts)
    return dict(item=job["product"], requested_per_min=job["requested"], actual_per_min=rate,
                ticks=elapsed, machines=[m["unit"] for m in machines], inputs=inputs, outlets=outlets,
                note="采样期未见产出，请核对供料、供电和出口" if rate == 0 else "按完工次数差，未满采样窗时为未知")


def readback(wm, job, state):
    if job["kind"] == "line":
        data = line_report(wm, job)
        if data["ticks"] < 180:
            return None
        state["metric"][job["product"] + "/min"] = data["actual_per_min"]
        return data
    flow = Flow(wm)
    end, item = job["target"], job["product"]
    row = flow.rows.get(end)
    if not row or not row.get("lanes_read"):
        raise ValueError(f"已铺带，无法核验 #{end} 带上物品，请走近检查")
    if job["source"] not in flow.upstream(end, terminals=True):
        raise ValueError(f"已铺带，但 #{end} 上游未见指定源头，请核对朝向")
    tick = wm.view["t"]
    start = state.setdefault("waiting_since", tick)
    now = belt_stock(row)[item]
    before = state.setdefault("before", now)
    state["before"] = now
    if now > before:
        return dict(source=job["source"], target=end, item=item, arrived=True, received=[before, now], tick=tick)
    if tick - start >= 1800:
        return dict(source=job["source"], target=end, item=item, arrived=False, tick=tick,
                    note=f"带已接通，30 游戏秒未见 #{end} 上 {item} 增加，请核对上游产出、供电和堵塞")
    return None
