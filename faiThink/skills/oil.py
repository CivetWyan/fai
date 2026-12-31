"""Oil gathering is a mine-entity trigger, not a queued research."""
import math

from faiThink.core.registry import contents, position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.fluids import FACES, avoid_mixing, intake, link, near, pipe_at, tile
from faiThink.planners.power_poles import NoRelayPath, electrify, relay_span
from faiThink.planners.site_select import Site, spiral
from faiThink.skills.base import footprint, part, walk
from faiThink.skills.batch import available, refill
from faiThink.skills.build import build_list
from faiThink.skills.electric import nearest_pole
from faiThink.skills.gather import scout


def transmission(wm, target, pid):
    """Lay short verified spans from the known grid, keeping the direction of exploration."""
    link_id = pid + "-relay"
    for key, p in wm.registry.projects.items():
        if key.startswith(link_id) and p["status"] != "running":
            ready, action = build_list(wm, p)
            if not ready:
                return False, action
            row = wm.at(p["pole"])
            if not row:
                return False, walk(wm, p["pole"], "巡检输电线路", project=key)
            if not wm.registry.owns(wm.surface, row) or not row.get("electric_net"):
                return False, None
            p["status"] = "running"
    source = nearest_pole(wm, target)
    if not source:
        raise ValueError("没有可接入的输电网络")
    trail=[p["pole"] for key,p in wm.registry.projects.items()
           if key.startswith(link_id) and p.get("toward")==list(target) and p["status"]=="running"]
    # If the shoreline first takes us sideways, continue from that end
    # instead of repeatedly selecting the geographically closest pole.
    if trail and math.dist(source,target)>=49 and math.dist(trail[-1],target)<math.dist(source,target)+40:
        source=trail[-1]
    distance = math.dist(source, target)
    if distance < 49:
        if wm.visible(source) and wm.visible(target):
            return True, None
        anchor = [(a+b)/2 for a, b in zip(source, target)]
        return False, walk(wm, anchor, "复核采矿区电源", project=pid)
    from faiThink.planners.field_path import corridor
    via=corridor(wm,source,target,35)
    step=min(1,35/max(1,math.dist(source,via or target)))
    goal = [a+(b-a)*step for a,b in zip(source,via or target)]
    if not all(wm.visible(p) for p in (source, goal)):
        return False, walk(wm, source, "铺设远距离供电线", project=pid)
    site = Site(wm)
    # Keep the last pole or one of its intermediate spans out of a pump footprint.
    if pid == "well-1":
        for patch in wm.view.get("resources", []):
            if patch["name"] == "crude-oil":
                for x,y,_ in patch["tiles"]:
                    site.busy.update(footprint(part("pumpjack",x+.5,y+.5)))
    path=relay_span(site,source,target,wm.cfg["factory"]["pole_reach"],trail[-8:],via=via)
    last=position(path[-1])
    key = link_id + "-" + str(sum(k.startswith(link_id) for k in wm.registry.projects)+1)
    p = wm.registry.register(key, wm.surface, wm.tick, "relay", path, pole=list(last),
                             toward=list(target),source=list(source))
    return build_list(wm, p)


def cooldown(wm,pid,item,target):
    """Revisit an inaccessible patch later. Preserve every already built relay."""
    blocked=wm.local.setdefault("scouting",{}).setdefault(pid+":"+item,{}).setdefault("blocked",{})
    blocked[",".join(str(math.floor(v/32)) for v in target)]=wm.tick+18000
    wm.local.setdefault("targets",{}).pop(pid,None)


def deposit(wm, resource="crude-oil", *, safe=False, pid="well-1"):
    site = Site(wm)
    wells = []
    from faiThink.skills.gather import safe_route
    usable = safe_route(wm, resource) if safe else None
    blocked=wm.local.get("scouting",{}).get(pid+":"+resource,{}).get("blocked",{})
    for patch in wm.view.get("resources", []):
        if patch["name"] != resource:
            continue
        for x, y, n in patch["tiles"]:
            if blocked.get(f"{x//32},{y//32}",0)>wm.tick:
                continue
            pump = part("pumpjack", x+0.5, y+0.5)
            if (usable and not usable(position(pump))) or not site.fits([pump]):
                continue
            wells.append((math.dist(wm.local["base"], position(pump)), -n, position(pump)))
    return min(wells)[-1] if wells else None


def well(wm, source=None, pid="well-1", resource="crude-oil"):
    p = wm.registry.projects.get(pid)
    if not p:
        if not available(wm, "pumpjack"):
            return False, None
        cluster = (pid == "well-1" and resource == "crude-oil" and not source
                   and wm.surface == "nauvis" and wm.mem.get("factory_bus"))
        target = wm.local.setdefault("targets", {}).get(pid) or deposit(wm, resource, safe=cluster, pid=pid)
        if not target:
            return False, scout(wm, resource, pid)
        wm.local["targets"][pid] = list(target)
        if not source:
            try:
                ready, step = transmission(wm, target, pid)
            except NoRelayPath:
                if not cluster:
                    raise
                cooldown(wm,pid,resource,target)
                return False,scout(wm,resource,pid)
            if not ready:
                return False, step
            source = nearest_pole(wm, target)
        if not wm.visible(target):
            return False, walk(wm, target, "前往原油矿点", project=pid)
        site = Site(wm)
        fb = FaiBuild()
        if cluster:
            from faiThink.planners.oil_field import field
            proposal = field(wm, fb, source, target)
            if proposal:
                parts, info = proposal
                p = wm.registry.register(pid, wm.surface, wm.tick, "well", parts, resource=resource, **info)
        for k, facing in enumerate(FACES if not p else ()):
            port = fb._call("extraction", "connection", "pumpjack", tuple(target), k*4)
            parts = [part("pumpjack", *target, facing), pipe_at(tile(port), resource)]
            if not site.fits(parts):
                continue
            try:
                electrify(wm, parts, parts[:1], source)
            except ValueError:
                continue
            p = wm.registry.register(pid, wm.surface, wm.tick, "well", parts, resource=resource,
                                     drill=target, tap=list(port))
            break
        if not p:
            if cluster:
                cooldown(wm,pid,resource,target)
                return False,scout(wm,resource,pid)
            wm.local["targets"].pop(pid, None)
            raise ValueError("油井的管口被占用")
    if p["status"] == "running":
        return True, None
    if p.get("wells"):
        from faiThink.skills.district import construct
        action = construct(wm,p)
        if action or p["status"] != "installed":
            return False, action
    else:
        ready, action = build_list(wm, p)
        if not ready:
            return False, action
    for point in p.get("wells", [p["drill"]]):
        drill = wm.at(point)
        if not drill:
            return False, walk(wm, point, "核查抽油机", project=pid)
        if (not wm.registry.owns(wm.surface, drill) or drill.get("status") not in
                ("working", "full_output", "waiting_for_space_in_destination")):
            return False, None
    if resource == "crude-oil" and "oil-processing" not in wm.done:
        return False, None
    p.update(status="running", started=wm.tick)
    return True, None


def basic_block(x, y):
    """Coordinates are centres. Basic refining uses crude inlet 2 and gas outlet 3."""
    def add(item, dx, dy, face="north", **extras):
        return part(item, x+dx, y+dy, face, **extras)
    rows = [add("oil-refinery", 0, 0, recipe="basic-oil-processing"),
            add("chemical-plant", -1, -6, "south", recipe="plastic-bar"),
            add("chemical-plant", 5, -6, "south", recipe="sulfur"),
            add("wooden-chest", -4, -6), add("inserter", -3, -6, "west"),
            add("wooden-chest", -1, -9), add("inserter", -1, -8, "south"),
            add("wooden-chest", 5, -9), add("inserter", 5, -8, "south")]
    for dx, dy in [(2, -3), *[(i, -4) for i in range(5)]]:
        rows.append(add("pipe", dx, dy, fluid="petroleum-gas"))
    return rows, tile([x+1, y+3]), tile([x+6, y-4])


def feed_oil(wm, rows, source_tap, target, *, allow=()):
    start = tile(source_tap)
    if start == target:
        return []
    site = Site(wm)
    blocked, tunnels = avoid_mixing(site, rows, allow={start,*allow})
    for first in sorted(near(start), key=lambda p: math.dist(target, p)):
        if not site.free(first) or first in blocked:
            continue
        route = link(site, first, target, "crude-oil", blocked, tunnels, available(wm, "pipe-to-ground"))
        if route:
            return route
    return None


def refinery(wm, tap, source, anchor=None):
    site = Site(wm)
    x, y = anchor or [tap[0]-1, tap[1]-3]
    options = 0
    for i, j in spiral(40):
        rows, crude, water = basic_block(x+i, y+j)
        if not site.free(water) or (crude != tile(tap) and not site.free(crude)) or not site.fits(rows):
            continue
        options += 1
        if options > 20:
            break
        supply = feed_oil(wm, rows, tap, crude)
        if supply is None:
            continue
        rows += supply
        water_run = intake(wm, water, rows, buried=available(wm, "pipe-to-ground"))
        if not water_run:
            continue
        rows.extend(water_run)
        powered = [rows[k] for k in (0, 1, 2, 4, 6, 8)]
        electrify(wm, rows, powered, source)
        if site.fits(rows):
            return rows
    return []


def observe_products(wm, p):
    for item, spec in p["bins"].items():
        row = wm.at(spec["pos"])
        if wm.registry.owns(wm.surface, row) and contents(row)[item]:
            p.setdefault("produced", {}).setdefault(item, wm.view["t"])
        machine = wm.at(spec["machine"])
        if wm.registry.owns(wm.surface, machine) and machine.get("status") == "working":
            spec["working_tick"] = wm.view["t"]
    if all(name in p.get("produced", {}) for name in p["bins"]):
        p["status"] = "running"
        return True
    return False


def oil(wm, source=None, trial=False):
    ready, step = well(wm, source)
    if not ready:
        return step
    if not {"plastics", "sulfur-processing"} <= wm.done:
        return None
    pid = "refinery-1"
    p = wm.registry.projects.get(pid)
    if not p:
        tap = wm.registry.projects["well-1"]["tap"]
        if not wm.visible(tap):
            return walk(wm, tap, "勘察炼油厂", project=pid)
        source = source or nearest_pole(wm, tap)
        if not source:
            raise ValueError("炼油厂缺少电力")
        parts = refinery(wm, tap, source)
        if not parts:
            raise ValueError("需要有水岸和独立管路的炼油厂空地")
        p = wm.registry.register(pid, wm.surface, wm.tick, "refinery", parts, product="plastic-bar",
                                 inputs=[dict(item="coal", pos=position(parts[3]), batch=100, low=12)],
                                 bins={item: dict(pos=position(parts[k]), machine=position(parts[j]))
                                       for item, k, j in (("plastic-bar", 5, 1), ("sulfur", 7, 2))})
    if p["status"] not in ("running", "commissioning"):
        ready, step = build_list(wm, p)
        if not ready:
            return step
        p.update(status="commissioning", started=wm.tick)
    if observe_products(wm, p):
        if trial:
            wm.mem["goal_complete"] = True
            return None
    if not wm.visible(position(p["parts"][0])):
        return walk(wm, position(p["parts"][0]), "核对化工生产", project=pid)
    return refill(wm, p, manufacture=False)
