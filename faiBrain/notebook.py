"""Task-local records. Only observations and validated lookups can write facts."""
import re
from itertools import zip_longest

from faiBrain.model import BadFormat, compact, tokens
from faiThink.core.registry import contents


def _fit(lines):
    """Keep complete entries, with an explicit omission marker."""
    kept = []
    for line in lines:
        if tokens("\n".join([*kept, line, "…"])) <= 300:
            kept.append(line)
    if len(kept) < len(lines):
        kept.append("…")
    return "\n".join(kept)


def _amounts(items):
    return "+".join(f"{k}×{n}" for k, n in items.items())


def _condition(tech):
    text = tech["tech"]
    if tech.get("prerequisites"):
        text += " 前置" + "+".join(tech["prerequisites"])
    trigger = tech.get("trigger")
    unit = tech.get("unit")
    if trigger:
        text += " 触发" + compact(trigger)
    if unit:
        text += f" {_amounts(dict(unit['ingredients']))}×{unit.get('count') or unit.get('count_formula')}"
    return text


def reference(data, params):
    if "tech" in data:
        return _condition(data) + " 解锁" + (",".join(data["unlocks"]) or "无配方")
    if not isinstance(data["recipes"], list):
        return data["item"] + " " + data["recipes"]
    entries = []
    for r in data["recipes"]:
        ingredients = _amounts({i["name"]: i["amount"] for i in r["ingredients"]})
        results = "+".join(f"{i['name']}×{i.get('amount', '?')}" +
                           (f"概率{i['probability']}" if i.get("probability", 1) != 1 else "")
                           for i in r["results"])
        unlock = "初始" if r["initially_enabled"] else "或".join(map(_condition, r["unlocked_by"])) or "解锁未知"
        line = f"{r['recipe']} {ingredients}→{results} {r['seconds']}s {'可手搓' if r['hand'] else r['category']} {unlock}"
        if "per_min" in params:
            line += f" {params['per_min']}/分需" + _amounts(r["inputs_per_min"])
        entries.append(line)
    return "\n".join(entries)


def lookup_key(params):
    if "tech" in params:
        return compact(["tech", params["tech"]])
    return compact(["item", params["item"], float(params.get("per_min", 0))])


def remember(task, params, data):
    # The index survives history compaction. Expose only a bounded recent selection.
    key = lookup_key(params)
    book = task.setdefault("references", {})
    book[key] = book.pop(key) if data is None else reference(data, params)
    task["已查到"] = _fit([line for value in reversed(book.values()) for line in value.splitlines()])


def check_note(state, params):
    if ("text" in params) == ("delete" in params):
        raise BadFormat("便签需提供 text 或 delete 编号，二选一")
    if "delete" in params:
        if len(params) != 1 or not any(n["id"] == params["delete"] for n in state.get("notes", ())):
            raise BadFormat("删除时只传已有便签的 delete 编号")
    elif len(state.get("notes", ())) >= 5:
        raise BadFormat("已有 5 条便签，请先用 delete 删一条")


def note(state, params, tick):
    check_note(state, params)
    notes = state.setdefault("notes", [])
    if "delete" in params:
        notes[:] = [n for n in notes if n["id"] != params["delete"]]
        return dict(deleted=params["delete"])
    state["note_id"] = state.get("note_id", 0) + 1
    notes.append(dict(id=state["note_id"], tick=tick, **params))
    return dict(added=state["note_id"])


def _changes(state, tick, name, event, unit=None):
    for n in state.get("notes", ()):
        related = (name in n.get("techs", ()) if unit is None else
                   unit in n.get("units", ()) or re.search(rf"(?<!\d){unit}(?!\d)", n["text"]))
        if tick > n["tick"] and (related or re.search(rf"(?<![a-z0-9-]){re.escape(name)}(?![a-z0-9-])", n["text"])):
            n.setdefault("changes", {})[str(unit or name)] = event


def unlocks(state, names, tick):
    """First confirmation is an upper bound on unlock time, even for trigger technologies."""
    known = state.setdefault("unlocked", {})
    for name in sorted(set(names) - known.keys()):
        known[name] = tick
        _changes(state, tick, name, f"{name} 已解锁")


def _machine(state, row):
    key = str(row["unit"])
    output = contents(row, "output")
    output.update(state.get("taken", {}).get(key, {}))
    output.subtract(state.get("initial", {}).get(key, {}))
    made = _amounts(+output)
    cycles = row.get("products_finished")
    production = (f"{cycles}次" if cycles is not None else "") + (f" ≥{made}" if made else "")
    return dict(name=row["name"], pos=row["pos"], status=row.get("status") or "?",
                production=production or "?", **{k: row[k] for k in
                ("recipe", "fuel", "input", "output", "items", "electric_net", "health", "dir") if k in row})


def observe(wm, state):
    tick = wm.tick
    unlocks(state, wm.research.get("researched", wm.mem.get("research", ())) or (),
            wm.research.get("t", tick))
    machines = state.setdefault("machines", {})
    visible = {e["unit"]: e for e in wm.view.get("entities", ()) if e.get("unit")}
    present = set()
    for row in wm.registry.local(wm.surface):
        unit = row.get("unit")
        if not unit:
            continue
        key = str(unit)
        present.add(key)
        old = machines.get(key)
        seen = visible.get(unit)
        if seen and wm.registry.owns(wm.surface, seen):
            facts = _machine(state, seen)
            last = wm.view.get("t", tick)
        else:
            last = row["last"]
            if old and last <= old["tick"]:
                continue
            facts = _machine(state, row)
        if not old or old["facts"] != facts:
            changes = ["新建"] if not old else [f"{k}={facts.get(k, '未知')}" for k in
                       ("pos", "status", "recipe", "fuel", "input", "output", "items", "electric_net",
                        "health", "dir", "production") if old["facts"].get(k) != facts.get(k)]
            _changes(state, last, facts["name"], f"#{unit} {','.join(changes)[:100]}", unit)
        machines[key] = dict(facts=facts, tick=last, surface=wm.surface)
    for key, old in list(machines.items()):
        if old["surface"] == wm.surface and key not in present:
            _changes(state, tick, old["facts"]["name"], f"#{key} 已移除", int(key))
            del machines[key]
    techs = [f"{k} 已解锁 ≤t{v}" for k, v in reversed(state["unlocked"].items())]
    facilities = []
    for key, old in sorted(machines.items(), key=lambda pair: -pair[1]["tick"]):
        r = old["facts"]
        location = "" if old["surface"] == wm.surface else old["surface"]
        facilities.append(f"{r['name']}#{key}@{location}{compact(r['pos'])} {r['status']} 累产{r['production']} t{old['tick']}")
    state["已办到"] = _fit([line for pair in zip_longest(techs, facilities) for line in pair if line])
    for n in state.get("notes", ()):
        if n.get("changes"):
            age = (tick - n["tick"]) / 3600
            n["update"] = f"写于 {age:.1f} 分钟前，之后发生了" + "，".join(n["changes"].values())[:240]
