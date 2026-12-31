"""Material paths in one player observation. Never substitute old registry stock."""
import math
from collections import Counter, defaultdict

from faiThink.config import prototypes
from faiThink.core.registry import contents
from faiThink.skills.base import direction, footprint, part


def tile(pos):
    return tuple(map(math.floor, pos))


def drill_drop(row):
    x, y = row["pos"]
    dx, dy = prototypes()["entities"][row["name"]]["vector_to_place_result"]
    for _ in range(direction(row.get("dir")) // 4):
        dx, dy = -dy, dx
    return tile((x + dx, y + dy))


def kind(row):
    return row.get("type") or prototypes()["entities"].get(row["name"], {}).get("type")


def squares(row):
    return footprint(part(row["name"], *row["pos"], row.get("dir")))


def belt_stock(row):
    stock = Counter()
    for lane in (row.get("belt") or {}).values():
        for name, count in lane:
            stock[name] += count
    return stock


class Flow:
    """Reverse edges from observed belt neighbours, inserter hands and drill drops."""
    def __init__(self, wm):
        self.rows = {e["unit"]: e for e in wm.view.get("entities", ())
                     if e.get("unit") and not e.get("ghost") and not e.get("force")}
        self.parents = defaultdict(set)
        self.gaps = {}
        cells = {}
        for unit, row in self.rows.items():
            if kind(row) in ("transport-belt", "furnace", "assembling-machine", "mining-drill",
                             "container", "logistic-container", "splitter", "underground-belt"):
                for xy in squares(row):
                    cells[xy] = unit
        for unit, row in self.rows.items():
            t = kind(row)
            if t == "transport-belt":
                if "belt_in" not in row:
                    self.gaps[unit] = "缺上游连接读数"
                for src in row.get("belt_in") or ():
                    if src.get("unit") in self.rows:
                        self.parents[unit].add(src["unit"])
                    else:
                        self.gaps[unit] = "上游带不在视野内"
            elif t == "inserter":
                if not row.get("drop") or not row.get("pickup"):
                    continue
                dest = cells.get(tile(row["drop"]))
                src = cells.get(tile(row["pickup"]))
                if dest:
                    self.parents[dest].add(unit)
                    if src:
                        self.parents[unit].add(src)
                    else:
                        self.gaps[unit] = "看不到取料端"
            elif t == "mining-drill":
                dest = cells.get(drill_drop(row))
                if dest:
                    self.parents[dest].add(unit)

    def upstream(self, end, *, terminals=False):
        seen, todo = set(), [end]
        while todo:
            unit = todo.pop()
            if unit in seen:
                continue
            if unit not in self.rows or unit in self.gaps:
                raise ValueError(f"#{unit} {self.gaps.get(unit, '不在视野内')}")
            seen.add(unit)
            t = kind(self.rows[unit])
            if t not in ("transport-belt", "inserter", "container", "assembling-machine",
                         "furnace", "mining-drill"):
                raise ValueError(f"#{unit} 无法追踪 {t}")
            if terminals and t not in ("transport-belt", "inserter"):
                continue
            todo.extend(self.parents[unit] - seen)
        return seen

    def inventory(self, chain):
        stock = Counter()
        for unit in chain:
            row = self.rows[unit]
            if row.get("summary"):
                raise ValueError(f"#{unit} 只有摘要")
            if kind(row) == "transport-belt":
                if not row.get("lanes_read"):
                    raise ValueError(f"#{unit} 带上物品未读到")
                stock.update(belt_stock(row))
            elif kind(row) == "container":
                if "items" not in row or len(row["items"]) >= 6:
                    raise ValueError(f"#{unit} 箱内物品可能不完整")
                stock.update(contents(row))
        return stock


def record_manual(state, event):
    """Independent of the current goal. A queued craft can span several decisions."""
    if event.get("count") and event.get("tick") is not None:
        history = state.setdefault("manual_history", [])
        history.append(event)
        history[:] = [row for row in history if row["tick"] > event["tick"] - 36000]
    if event["name"] in ("insert", "fuel") and event.get("count", 0):
        state["last_feed"] = event
    elif event["name"] == "craft":
        recipe = prototypes()["recipes"].get(event["item"], {})
        for product in recipe.get("results", [{"name": event["item"]}]):
            state.setdefault("last_crafts", {})[product["name"]] = event


def cycles(row, item):
    recipe = prototypes()["recipes"].get(row.get("recipe"), {})
    results = recipe.get("results", ())
    return sum(p.get("amount", 0) for p in results if p["name"] == item and p.get("probability", 1) == 1)


def _sample(flow, machines, chain, tick):
    stock = flow.inventory(chain)
    # Exclude a craft that was already underway at the left boundary from
    # arrival evidence. A later completed craft must have taken fresh inputs.
    counts, inputs = {}, {}
    for m in machines:
        recipe = prototypes()["recipes"][m["recipe"]]
        if any(i["type"] != "item" for i in recipe["ingredients"]) or len(recipe["ingredients"]) > 4:
            raise ValueError("无法核对全部配料")
        if m.get("products_finished") is None:
            raise ValueError("缺完工计数")
        key = str(m["unit"])
        counts[key] = m["products_finished"]
        inputs[key] = dict(contents(m, "input"))
        if not flow.parents[m["unit"]]:
            raise ValueError(f"#{key} 无可见供料端")
    return dict(tick=tick, stock=dict(stock), counts=counts, inputs=inputs)


def _window(old, now, machines, check):
    delta = now["tick"] - old["tick"]
    produced, arrivals = 0, Counter()
    for m in machines:
        key = str(m["unit"])
        n = now["counts"][key] - old["counts"][key]
        if n < 0:
            raise ValueError("完工计数回退")
        produced += n * cycles(m, check["item"])
        for ingredient in prototypes()["recipes"][m["recipe"]]["ingredients"]:
            name = ingredient["name"]
            arrivals[name] += (now["inputs"][key].get(name, 0) - old["inputs"][key].get(name, 0)
                               + max(0, n - 1) * ingredient["amount"])
    losses = Counter(old["stock"]) - Counter(now["stock"])
    rate = produced * 3600 / delta if delta > 0 else 0
    proof = dict(units=sorted(m["unit"] for m in machines), start=old, end=now, produced=produced,
                 arrivals_lower_bound=dict(arrivals), decrease=dict(losses))
    if len(machines) == 1:
        proof["unit"] = machines[0]["unit"]
    if delta < check["minutes"] * 3600:
        reason = f"计时 {delta / 3600:.3f}/{check['minutes']} 分钟"
    elif losses:
        reason = f"供料链库存净减少 {dict(losses)}"
    elif not arrivals or min(arrivals.values()) <= 0:
        reason = "无法核验窗口内全部原料到货"
    elif rate < check["per_min"]:
        reason = f"产量不足，每分钟 {rate:.3f}"
    else:
        reason = ""
    return rate, reason, proof


def hands_off(wm, state, check, units, *, individual=False):
    """Return independent candidates. Only machines on a common feed can pool output."""
    flow = Flow(wm)
    key = str(sorted(check.items()))
    store = state.setdefault("windows", {})
    previous, current = store.get(key, {}), {}
    store[key] = current
    tick = wm.view.get("t", wm.tick)
    item = check["item"]
    incident = max((e for e in [state.get("last_feed"), state.get("last_crafts", {}).get(item)] if e),
                   key=lambda e: e.get("tick", tick), default=None)
    groups = defaultdict(list)
    error = "无法核验，未见匹配的自有设备和配方"
    if wm.queued[item]:
        return [], f"手搓队列仍有 {item}，完成后重新计时"
    for m in units:
        if m["name"] != check["name"] or not cycles(m, item) or m["unit"] != check.get("unit", m["unit"]):
            continue
        try:
            chain = flow.upstream(m["unit"])
            # Distinct pickup arms on a shared input belt are part of one line.
            sources = tuple(sorted(u for u in chain if not flow.parents[u] and kind(flow.rows[u]) != "inserter"))
            groups[(sources, m["unit"] if individual else None)].append((m, chain))
        except ValueError as exc:
            error = f"无法核验，{exc}"
    results = []
    for group in groups.values():
        machines = [m for m, _ in group]
        chain = set.union(*(s for _, s in group))
        # A furnace can briefly have no recipe between batches. Only the
        # measured counters need a stable recipe; upstream identity is physical.
        targets = sorted((m["unit"], m["recipe"]) for m in machines)
        links = [(u, tile(flow.rows[u]["pos"]), sorted(flow.parents[u])) for u in sorted(chain)]
        signature = str((targets, links))
        try:
            sample = _sample(flow, machines, chain, tick)
            old = previous.get(signature, sample)
            if incident:
                sample["incident"] = incident
                if incident != old.get("incident"):
                    old = sample
            rate, reason, proof = _window(old, sample, machines, check)
            if incident:
                proof["last_reset"] = incident
                if reason:
                    action = {"craft": "手搓", "insert": "投料", "fuel": "加燃料"}[incident["name"]]
                    dest = f" → #{incident['unit']}" if incident.get("unit") else ""
                    reason += (f"，上次重新计时 t{incident.get('tick', '?')} {action} "
                               f"{incident['item']} ×{incident.get('count', '?')}{dest}")
            current[signature] = sample if reason and tick - old["tick"] >= check["minutes"] * 3600 else old
            results.append((rate, reason, proof))
        except ValueError as exc:
            error = f"无法核验，{exc}"
    return results, error
