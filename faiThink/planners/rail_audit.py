"""Project a complete directed railway into the solid logistics audit, per wagon."""
from collections import defaultdict
from math import dist

from faiThink.core.registry import position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.rail_network import equipment
from faiThink.skills.base import part


def reproduce(p):
    """Validate the whole route, including curves well outside either station."""
    services=p.get("services") or [p["service"]]
    trains=[dict(id=s["id"],wagons=[r["item"] for r in s["manifest"]]) for s in services]
    rule=services[0]["schedule"]["interrupts"][0]
    threshold=rule["conditions"][0]["condition"]["constant"]
    if p.get("shared_with"):
        from faiThink.planners.rail_dispatch import from_seed
        base,q,removed=from_seed(p["shared_seed"],p["shared_order"])
        if (removed!=p["remove_signals"] or any(p[k]!=base[k] for k in
                ("origin","heading","length","spacing"))):
            raise ValueError("共线站台与原正线不符")
    else:
        q=FaiBuild()._call("rail_network","design",p["origin"],p["heading"],p["length"],trains,
                           spacing=p["spacing"],name=services[0]["fuel"].removesuffix("-fuel"),
                           threshold=threshold,bypass=p.get("bypass"),through=p.get("through",False),
                           exit_length=p.get("exit_length",0))
        if p.get("retired_signals"):
            from faiThink.planners.rail_dispatch import from_seed
            original,_,obsolete=from_seed(p["extension"]["seed"],p["extension"]["order"])
            if (q["rail"]!=original["rail"] or any(r not in obsolete for r in p["retired_signals"])):
                raise ValueError("正线仅可移除已复核的旧信号")
            q["signals"]=[r for r in q["signals"] if r not in p["retired_signals"]]
    if (p["traffic"]!="right" or p["rails"]!=q["rail"] or services!=q["services"]
            or any(p[k]!=q[k] for k in ("sections","stops","signals"))):
        raise ValueError("双线铁路的车站、时刻表、信号或轨段已变动")
    by_pos={tuple(position(r)):r for r in p["parts"]}
    if any(by_pos.get(tuple(position(r)))!=r for r in equipment(q)):
        raise ValueError("铁路站台缺少对应车厢的设备")
    return q


def projection(p):
    """Only straight platform rails participate in the item graph. Bends have no belt ports."""
    q=reproduce(p)
    station={s["title"]:s for s in q["stops"]}
    slots={(s[role],c["slot"]):(s["id"],role,c["item"]) for s in q["services"]
           for role in ("load","drop") for c in s["manifest"]}
    for r in p["parts"]:
        d=dict(r)
        if d.get("platform"):
            service,role,good=slots[d["platform"],d["wagon_slot"]]
            port=station[d["platform"]]["ports"][d["wagon_slot"]-1]
            d.update(rail_service=(p["id"],service,d["wagon_slot"]),terminal=role,
                     coupling=position(d) in port["marks"],assigned=good)
        yield d
    for r in [*q["rail"],*q.get("platform_tracks",())]:
        if r["item"]!="straight-rail":
            continue
        if any(dist(position(r),pt)<=4 for stop in q["stops"]
               for pt in [stop["engine"],*(port["center"] for port in stop["ports"])]):
            yield part("straight-rail",*position(r),platform_rail=p["id"])


def links(rows,graph,issues):
    """Only couple matching loading and unloading arms at the same wagon index."""
    incoming=defaultdict(set)
    for i,targets in graph.items():
        for j in targets:
            incoming[j].add(i)
    groups=defaultdict(lambda:defaultdict(list))
    buffers=set()
    for i,d in enumerate(rows):
        if not d.get("rail_service") or d["item"] not in ("fast-inserter","iron-chest"):
            continue
        service=tuple(d["rail_service"])
        role=d["terminal"]
        def mismatch():
            issues.append(f"车厢装卸工位不符 {position(d)}")
        if (d["material"]!=d.get("assigned") or role not in ("load","drop")
                or len(incoming[i])!=1 or len(graph[i])!=1):
            mismatch()
            continue
        before,after=next(iter(incoming[i])),next(iter(graph[i]))
        if d["item"]=="iron-chest":
            if any(rows[j]["item"]!="fast-inserter" or rows[j].get("rail_service")!=d["rail_service"]
                   or rows[j].get("terminal")!=role for j in (before,after)):
                mismatch()
                continue
            buffers.add(i)
            continue
        if d["coupling"]:
            track,buffer=(after,before) if role=="load" else (before,after)
            if (rows[track].get("platform_rail")!=service[0] or rows[buffer]["item"]!="iron-chest"
                    or rows[buffer].get("rail_service")!=d["rail_service"]):
                mismatch()
                continue
            groups[service][role].append((track,d["material"]))
    for key,ends in groups.items():
        if (any(len(ends[role])!=6 for role in ("load","drop"))
                or len({m for arms in ends.values() for _,m in arms})!=1):
            issues.append(f"铁路车厢缺少独立装卸位 {key}")
            continue
        for track,_ in ends["load"]:
            graph[track].update(dest for dest,_ in ends["drop"])
    return buffers
