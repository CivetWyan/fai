"""A static reachability check on physical entities, separate from in-game measurements."""
from collections import defaultdict, deque
from math import dist

from faiThink.config import prototypes
from faiThink.planners.bus_blocks import GREEN, RED, tile
from faiThink.skills.base import DELTAS, footprint

BELTS={"transport-belt","underground-belt","splitter"}
# The compact player catalogue omits underground distances. Use the actual
# endpoints in base/space-age, and still allow a richer catalogue to override.
REACH={"underground-belt":5,"fast-underground-belt":7,"express-underground-belt":9,
       "turbo-underground-belt":11}


def furnace_outputs(graph,types,active):
    """Trace unbroken plate lanes. A second arm belongs to a different consumer."""
    reached=set()
    queue=deque(b for f in active if types[f]=="furnace" for arm in graph.get(f,())
                if types[arm]=="inserter" for b in graph.get(arm,()))
    while queue:
        i=queue.popleft()
        if i in reached or types[i] not in BELTS:
            continue
        reached.add(i)
        queue.extend(graph.get(i,()))
    return reached


def supply_lanes(graph,types,arms):
    """Walk backwards from the pickup, including turns, underground pairs and splitters."""
    previous=defaultdict(set)
    for i,targets in graph.items():
        if types[i] in BELTS:
            for j in targets:
                previous[j].add(i)
    reached=set()
    queue=deque(arms)
    while queue:
        for i in previous.get(queue.popleft(),()):
            if i not in reached:
                reached.add(i)
                queue.append(i)
    return reached


def audit(blocks,source=None,*,plate_lanes=None,feeders=()):
    data=prototypes()
    rows=[r for block in blocks for r in block.rows]
    # Wire routing may use the existing starter pole as an articulation
    # point. Include it in the connectivity proof, never in the build bill.
    if source:
        from faiThink.skills.base import part
        rows.append(part("small-electric-pole",*source))
    types=[data["entities"][r["item"]]["type"] for r in rows]
    positions=[(r["x"],r["y"]) for r in rows]
    cells=[footprint(r) for r in rows]
    occupied={}
    issues=[]
    for i,area in enumerate(cells):
        for p in area:
            if p in occupied:
                raise ValueError(f"总线实体占位重叠 {p}")
            occupied[p]=i

    def face(i):
        d=rows[i]["direction"]
        return DELTAS[d] if isinstance(d,str) else ((0,-1),(1,0),(0,1),(-1,0))[d//4]

    def adjacent(i,p,n=1):
        u,v=face(i)
        return occupied.get((p[0]+n*u,p[1]+n*v))

    graph=defaultdict(set)
    needs={}
    makes={}
    pairs={}
    for i,(r,kind) in enumerate(zip(rows,types)):
        pos=tile(positions[i])
        if kind in BELTS:
            if kind=="underground-belt" and r.get("type")=="input":
                reach=data["entities"][r["item"]].get("max_distance",REACH.get(r["item"],5))
                for k in range(1,reach+1):
                    j=adjacent(i,pos,k)
                    if j is None or rows[j]["item"]!=r["item"] or face(j)!=face(i):
                        continue
                    if rows[j].get("type")=="output" and j not in pairs:
                        pairs[i],pairs[j]=j,i
                        graph[i].add(j)
                    break
                continue
            for p in cells[i]:
                j=adjacent(i,p)
                if j is None or types[j] not in BELTS:
                    continue
                if types[j]=="splitter" and face(j)!=face(i):
                    continue
                if types[j]=="underground-belt" and face(i)==face(j) and rows[j]["type"]=="output":
                    continue
                if face(i)!=tuple(-d for d in face(j)):
                    graph[i].add(j)
        elif kind=="inserter":
            k=2 if r["item"]=="long-handed-inserter" else 1
            take,drop=adjacent(i,pos,k),adjacent(i,pos,-k)
            if take is None or drop is None:
                issues.append(f"悬空机械臂 {pos}")
                continue
            graph[take].add(i)
            graph[i].add(drop)
        elif kind=="mining-drill" and r["item"]!="pumpjack":
            j=adjacent(i,pos,2)
            if j is None or types[j] not in BELTS:
                issues.append(f"采矿机未出矿到传送带 {pos}")
                continue
            graph[i].add(j)
            makes[i]=r["section"]
            needs[i]=set()
        elif kind in ("assembling-machine","furnace"):
            item=r.get("recipe") or r["section"]
            output=next((r["name"] for r in data["recipes"][item]["results"] if r["type"]=="item"),item)
            makes[i]=output
            # This graph proves solid logistics. The separate pipe planner and
            # in-game product counters verify fluids.
            needs[i]={f["name"] for f in data["recipes"][item]["ingredients"] if f["type"]!="fluid"}
            if kind=="furnace":
                needs[i].add("coal")
        elif kind=="boiler":
            needs[i]={"coal"}
        elif r["item"]=="cargo-landing-pad" and r.get("request"):
            makes[i]=r["request"]
            needs[i]=set()
        elif kind=="rocket-silo":
            needs[i]={r["name"] for r in data["recipes"]["rocket-part"]["ingredients"]}
        elif kind=="lab":
            needs[i]={RED,GREEN,*r.get("packs",[])}
    for i,kind in enumerate(types):
        if kind=="underground-belt" and i not in pairs:
            issues.append(f"地下带没有配对 {positions[i]}")
    buffers=set()
    if any(r.get("platform_rail") for r in rows):
        from faiThink.planners.rail_audit import links
        buffers=links(rows,graph,issues)
    if "straight-rail" in types:
        from faiThink.planners.rail_freight import freight_links
        freight_links(rows,graph,issues)
    # Do not invent products from a recipe. Only a connected input of every
    # ingredient activates the outputs of the corresponding real machine.
    cargo=defaultdict(set)
    incoming=defaultdict(set)
    active=set()
    queue=deque(i for i in makes if not needs[i])
    while queue:
        i=queue.popleft()
        if i in makes:
            if i in active or not needs[i]<=incoming[i]:
                continue
            active.add(i)
            cargo[i].add(makes[i])
        else:
            cargo[i]|=incoming[i]
        for j in graph[i]:
            delta=cargo[i]-incoming[j]
            if delta:
                incoming[j]|=delta
                queue.append(j)
    for i,r in enumerate(rows):
        if r.get("feeds"):
            target=adjacent(i,tile(positions[i]),-2)
            if target is None or types[target]!="lab" or r["feeds"] not in incoming[i]:
                issues.append(f"军事科技包未接入实验室 {positions[i]}")
    products=set(makes.values())
    for i,wants in needs.items():
        if types[i]=="lab":
            # Reserve lanes while their lines are locked. The moment a new
            # factory is proposed, every intended lab must actually receive it.
            wants.update(products.intersection(rows[i].get("future_packs",())))
        if missing:=wants-incoming[i]:
            issues.append(f"{makes.get(i,types[i])} {positions[i]} 缺 {sorted(missing)}")
    for i,(r,kind) in enumerate(zip(rows,types)):
        material=r.get("material")
        if kind in BELTS and material and material!="packs" and cargo[i]-{material}:
            issues.append(f"{material} 专线串料 {positions[i]} {sorted(cargo[i])}")
        if kind in BELTS and len(cargo[i])>2:
            issues.append(f"传送带有三种以上物料 {positions[i]}")
        if r.get("rail_service") and cargo[i]!={r.get("assigned")} and kind in ("inserter","container"):
            issues.append(f"专用车厢装卸空带或串料 {positions[i]} {sorted(cargo[i])}")
        if kind=="container" and i not in buffers:
            issues.append(f"主线内含箱子 {positions[i]}")
    for b in blocks:
        for lane in b.lanes:
            for point in ("start","end"):
                i=occupied[tile(lane[point])]
                if cargo[i]!={lane["item"]}:
                    issues.append(f"{lane['item']} 主干混料或空带 {positions[i]}")
    poles={i for i,t in enumerate(types) if t=="electric-pole"}
    medium={i for i in poles if rows[i]["item"]=="medium-electric-pole"}
    reached=set()
    queue=deque([min(poles)] if poles else [])
    while queue:
        i=queue.popleft()
        if i in reached:
            continue
        reached.add(i)
        queue.extend(j for j in poles-reached if dist(positions[i],positions[j])<=(9 if i in medium and j in medium else 7.5))
    if poles!=reached:
        issues.append(f"有 {len(poles-reached)} 根电杆无法接入电网")
    powered={"lab","mining-drill","assembling-machine","inserter","generator","pump","train-stop"}
    for i,kind in enumerate(types):
        if kind not in powered or rows[i]["item"]=="burner-inserter":
            continue
        if not any(max(abs(x+.5-positions[j][0]),abs(y+.5-positions[j][1]))<(3.5 if j in medium else 2.5)
                   for j in reached for x,y in cells[i]):
            issues.append(f"供电未覆盖 {positions[i]}")
    upstream=set()
    if feeders:
        pins={i for i,q in enumerate(positions) if q in feeders and types[i]=="inserter"}
        upstream={tile(positions[i]) for i in supply_lanes(graph,types,pins)
                  if types[i]=="transport-belt" and len(cargo[i])==1}
    if plate_lanes is not None:
        plate_lanes.update(tile(positions[i]) for i in furnace_outputs(graph,types,active)
                           if types[i]=="transport-belt" and len(cargo[i])==1)
    return dict(issues=issues,**({"upstream":sorted(upstream)} if feeders else {}),materials=[sorted(cargo[i]) for i in range(len(rows))],
                underground=[[i,j] for i,j in pairs.items() if rows[i]["type"]=="input"],
                machines=len(active),labs=sum(types[i]=="lab" and wants<=incoming[i] for i,wants in needs.items()))
