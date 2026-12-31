"""Split high-volume greenfield lines into independently supplied sections."""
from collections import Counter
from copy import deepcopy
import math

import geo
import integrity


def partition(p):
    """Route once at section scale. Leave external demands and limits at total scale."""
    count = p.get("required_sections", 1)
    if count <= 1:
        return p
    p["parallel_sections"] = count
    p["per_section_per_min"] = p["per_min"] / count
    p["notes"] = [n for n in p["notes"] if n not in p["capacity_warnings"]]
    p["capacity_warnings"] = []
    sizing = []
    for s in p["stages"]:
        before = s["machines"]
        each = math.ceil(before / count)
        s["machines_per_section"] = each
        s["machines"] = count * each
        s["load"] = round(s["load"] * before / s["machines"], 3)
        if before != s["machines"]:
            sizing.append(f"{s['recipe']} {before}→{s['machines']}")
    why = (f"单条 {p['belt']} 运力不足，分成 {count} 组并联，每组 {p['per_section_per_min']:.3f}/分。"
           "每组需独立接入原料和输出，总原料预算不变。")
    if sizing:
        why += "各组机器数分别向上取整，合计 " + "、".join(sizing) + "。"
    p["why"].append(why)
    part = deepcopy(p)
    for s in part["stages"]:
        s["machines"] = s["machines_per_section"]
        s["crafts_per_s"] /= count
        for key in ("fluid_load", "belt_load", "fuel_per_min"):
            if key in s:
                s[key] = {k: v / count for k, v in s[key].items()}
    for key in ("base_inputs", "recovered_per_min"):
        part[key] = {k: v / count for k, v in part.get(key, {}).items()}
    return part

def _shift(tile, dx):
    return [tile[0] + dx, tile[1]]


def _bridge(b, left, right, keep, degree):
    candidates = {i: (b.ents[i]["tx"], b.ents[i]["ty"], b.ents[i]["name"]) for i in left}
    ends = {(b.ents[i]["tx"], b.ents[i]["ty"]): i for i in right if degree[i] < 5}
    route = integrity._relay_path(candidates, degree, ends, lambda t: t not in b.occ and t not in keep)
    if not route:
        raise ValueError("并联的两组机器之间没有可用的电杆路径。")
    src, path = route
    for tile in path:
        dst = ends.get(tile)
        if dst is None:
            dst = b.add("small-electric-pole", *tile)
        b.wires.append((src, dst))
        degree[src] += 1
        degree[dst] += 1
        src = dst


def expand(b, p, groups):
    """Copy the already routed section, keeping all signal networks separate."""
    count = p["parallel_sections"]
    pitch = max(x for x, _ in b.occ) - min(x for x, _ in b.occ) + 13
    p["section_pitch"] = pitch
    ents, wires, ports = list(b.ents), list(b.wires), list(b.ports)
    occupied = dict(b.occ)
    poles = [i for i, e in enumerate(ents) if e["name"] in integrity.REACH]
    rows = list(groups)
    for row in rows + ports:
        row["section"] = 1
    for section in range(1, count):
        dx = pitch * section
        start = len(b.ents)
        for ent in ents:
            q = deepcopy(ent)
            q["x"] += dx
            q["tx"] += dx
            c = q.get("circuit")
            if c:
                key = "read" if c.get("read") else "read_belt"
                r = c[key]
                c[key] = ([_shift(t, dx) for t in r] if isinstance(r[0], (list, tuple)) else _shift(r, dx))
            b.ents.append(q)
        b.occ.update({(x + dx, y): i + start for (x, y), i in occupied.items()})
        b.wires.extend((i+start, j+start) for i, j in wires)
        for port in ports:
            q = dict(port, section=section+1)
            for key in ("belt_tile", "feed_from"):
                if key in q:
                    q[key] = _shift(q[key], dx)
            b.ports.append(q)
        groups.extend(dict(g, section=section+1) for g in rows)
    keep = set()
    for q in b.ports:
        x, y = q["belt_tile"]
        if "feed_from" in q:
            a, c = q["feed_from"]
            vx, vy = a-x, c-y
        else:
            vx, vy = geo.VEC[q["flow"]]
        keep.update((x + k*vx, y + k*vy) for k in range(1, 6))
    degree = Counter(i for w in b.wires for i in w)
    for section in range(1, count):
        left = [i + len(ents)*(section-1) for i in poles]
        right = [i + len(ents)*section for i in poles]
        if left:
            _bridge(b, left, right, keep, degree)
    b.notes.append(f"并联 {count} 组，每组单独接料并取货，电网已相连。")
