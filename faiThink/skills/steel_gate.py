"""Fit isolated faiBuild controls on the two high-priority steel takeoffs."""
from math import dist, floor

from faiThink.core.registry import position, slot_key
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.orbit import decode, digest, pack
from faiThink.skills.base import DELTAS, Step, direction, footprint, walk

PID = "bus-flamethrower-ammo-take-steel-plate"
STEEL = "steel-plate"
LIMIT = 6


HULL = "bus-space-platform-foundation-take-steel-plate"
FEED = "bus-blue-link-steel-plate-steel-plate"


def layout(wm):
    p = wm.registry.projects.get(PID)
    if (not p or p.get("owner") != "self" or p.get("transport") != "belt" or p.get("kind") != "district"
            or p.get("surface") != wm.surface or p["status"] == "abandoned"
            or PID not in wm.mem.get("factory_bus", {}).get("jobs", ())):
        return
    arms = [r for r in p["parts"] if r["item"] == "fast-inserter"]
    belts = [r for r in p["parts"] if r["item"] == "transport-belt" and r.get("material") == STEEL]
    if len(arms) != 1 or len(belts) != 1:
        return
    arm, belt = arms[0], belts[0]
    offset = DELTAS.get(arm.get("direction"))
    if not offset or any(a-d != b for a,d,b in zip(position(arm), offset, position(belt))):
        return
    if all(p.get("confirmed", {}).get(slot_key(wm.surface, position(r))) == r["item"] for r in (arm, belt)):
        return arm, belt


def sensor(wm):
    """Find a straight bus through all three pickups and its first downstream tile."""
    projects=wm.registry.projects
    jobs=wm.mem.get("factory_bus",{}).get("jobs",())
    if any(not (p:=projects.get(k)) or p.get("owner")!="self" or p.get("surface")!=wm.surface
           or p.get("transport")!="belt" or k not in jobs or p["status"] not in ("running","installed")
           for k in (HULL,FEED)):
        return
    arms=[r for r in projects[HULL]["parts"] if r["item"]=="fast-inserter"]
    if len(arms)!=3 or len({a["direction"] for a in arms})!=1:
        return
    offset=DELTAS.get(arms[0]["direction"])
    if not offset or not all(projects[HULL].get("confirmed",{}).get(
            slot_key(wm.surface,position(a)))==a["item"] for a in arms):
        return
    taps={tuple(x+d for x,d in zip(position(r),offset)) for r in arms}
    main={tuple(position(r)):r for r in projects[FEED]["parts"]
          if r["item"]=="transport-belt" and r.get("material")==STEEL and
          projects[FEED].get("confirmed",{}).get(slot_key(wm.surface,position(r)))==r["item"]}
    if not taps<=main.keys() or len({main[t]["direction"] for t in taps})!=1:
        return
    dx,dy=DELTAS[main[next(iter(taps))]["direction"]]
    if dx*offset[0]+dy*offset[1]:
        return
    end={(x+dx,y+dy) for x,y in taps}-taps
    if len(end)==1 and (belt:=main.get(next(iter(end)))):
        return (*arms,belt)


def blueprint(rows):
    *arms,belt = rows
    mode,cmp,limit=("hold",">",0) if len(arms)==3 else ("entire_belt_hold","<",LIMIT)
    fb = FaiBuild()
    build = fb._call("layout", "Build")
    for r in (belt, *arms):
        options = {} if r is belt else dict(circuit=dict(read=list(map(floor, position(belt))),
            mode=mode, enable_if=[STEEL, cmp, limit]))
        build.add(r["item"], *map(floor, position(r)), direction(r["direction"]), **options)
    raw = fb._call("layout", "to_blueprint", build, dict(target=STEEL, per_min=LIMIT))
    bp = decode(raw)
    bp["label"] = "faiBuild · " + digest(raw)[:16]
    x, y = fb._call("foreman", "placement", dict(place=list(rows)))["click"]
    return bp["label"], pack(bp), dict(x=x, y=y, mode="normal", direction="north")


def equipment(wm, rows):
    pair = []
    for r in rows:
        owner = PID if len(rows)==2 else FEED if r is rows[-1] else HULL
        pos = position(r)
        e = wm.at(pos, r["item"])
        slot = wm.registry.owned.get(slot_key(wm.surface, pos), {})
        if (not e or not e.get("unit") or not wm.registry.owns(wm.surface, e) or slot.get("project") != owner
                or e.get("dir", 0) != direction(r["direction"]) or e.get("deconstruct") or e.get("upgrade_to")
                or any(g.get("ghost") for g in wm.by_pos.get(tuple(pos), ()))):
            return
        pair.append(e)
    return pair


def verified(wm, units):
    rows = sensor(wm) if len(units)==4 else layout(wm)
    pair = rows and equipment(wm, rows)
    if not pair or [e["unit"] for e in pair] != units:
        return False
    for e in pair:
        networks = e.get("circuit_wires") or {}
        wires = networks.get("red", {}).get("wires") or []
        needed = units[:-1] if e is pair[-1] else units[-1:]
        if (set(networks) != {"red"} or len(wires)!=len(needed)
                or {w.get("unit") for w in wires}!=set(needed)):
            return False
    mode,cmp,limit=(1,">",0) if len(units)==4 else (2,"<",LIMIT)
    for e in pair[:-1]:
        arm=e.get("circuit") or {}
        test=arm.get("condition") or {}
        if (not arm.get("enable_disable") or arm.get("logistic") or arm.get("set_filters")
                or test.get("first")!=["item",STEEL] or test.get("cmp")!=cmp
                or test.get("constant")!=limit or test.get("second")):
            return False
    belt=pair[-1].get("circuit") or {}
    return bool(belt.get("read_contents") and belt.get("read_contents_mode")==mode)


def inspection(wm):
    """A running foundation takeoff can drain the shared belt before any engines are made."""
    from faiThink.core.registry import contents
    from faiThink.plan.progress import safe_shift,survey_in_progress
    sites=wm.registry.projects
    post=sites.get(HULL,{})
    gate=post.get("steel_gate",{})
    bus=wm.mem.get("factory_bus",{})
    if (not post or gate.get("verified") or wm.tick<gate.get("retry",0)
            or not sites.get("silo-1",{}).get("departures") or wm.queued or wm.me.get("cursor")
            or wm.frames["inv"].get("opened") or wm.frames["inv"].get("cursor_bp")
            or "circuit-network" not in wm.done or wm.mem.get("goal")!="auto"
            or not safe_shift(wm,bus,transit=True) or survey_in_progress(bus)
            or any(p.get("switch_hold") for p in sites.values() if p.get("kind")=="rail-network")
            or dist(wm.local["base"],wm.pos)>136 or not (rows:=sensor(wm))
            or dist(position(rows[0]),wm.pos)>155):
        return
    starved=0
    for e in wm.registry.local(wm.surface):
        if (e.get("project")=="bus-chemical-science-pack" and e.get("recipe")=="engine-unit"
                and e.get("status")=="item_ingredient_shortage" and 0<=wm.tick-e["last"]<72000
                and not contents(e,"input")[STEEL] and contents(e,"input")["pipe"]
                and contents(e,"input")["iron-gear-wheel"]):
            starved+=1
    if starved>=3:
        age=wm.tick-post.get("inspect_steel",-10800)
        if not 3000<=age<10800:
            return position(rows[0])


def settings(wm,pid):
    if (wm.mem.get("goal") != "auto" or wm.surface != "nauvis" or wm.me.get("remote_view")
            or wm.players or wm.mem.get("shared") or not wm.complete or not wm.fresh("view","world","self","inv")):
        return
    rows = sensor(wm) if pid==HULL else layout(wm)
    state = wm.registry.projects[pid].get("steel_gate", {})
    held = wm.frames["inv"].get("cursor_bp")
    if not rows:
        if (held and state.get("label") and held.get("label")==state["label"]
                and held.get("entity_count")==len(state.get("units",()))):
            return Step("stow_hand", {}, dict(kind="cursor",value=None,steel_gate=True),pid,"收起钢材限流蓝图")
        return
    if held and (not state.get("label") or held.get("label") != state["label"] or held.get("entity_count") != len(rows)):
        return
    if not held and (wm.me.get("cursor") or wm.me.get("cursor_ghost") or wm.me.get("cursor_record")
                     or wm.tick < state.get("retry", 0)):
        return
    pair = equipment(wm, rows)
    units = pair and [e["unit"] for e in pair]
    if held:
        # Clean up only our own imported blueprint, even on a failed paste
        # or if an attack removed a machine between import and placement.
        stow = Step("stow_hand", {}, dict(kind="cursor", value=None, steel_gate=True), pid, "收起钢材限流蓝图")
    else:
        stow = None
    if (not pair or state.get("verified") == units or wm.mode != "normal" or "circuit-network" not in wm.done
            or wm.queued or wm.mem.get("cargo") or wm.mem.get("expedition") or wm.mem.get("pending")
            or any(e[1] == "unit" and min(dist(e[2:4], wm.pos), dist(e[2:4], pair[0]["pos"])) <= 42
                   for e in wm.view.get("enemies", ()))
            or any(e.get("circuit_wires") or e.get("circuit") or e.get("use_filters") for e in pair)):
        return stow
    if held and (state.get("attempt") or state.get("units") != units):
        return stow
    if any(not e.get("wires_checked") for e in pair) or any(e.get("use_filters") is not False for e in pair[:-1]):
        if not held and 6 < dist(wm.pos, pair[0]["pos"]) <= 28:
            return walk(wm, pair[0]["pos"], "核查钢材支线接线与朝向", tol=4, project=pid)
        return stow
    from faiThink.social.ownership import may_build
    if not may_build(wm, set().union(*(footprint(r) for r in rows))):
        return stow
    label, encoded, click = blueprint(rows)
    if not held:
        return Step("import_blueprint", dict(string=encoded),
                    dict(kind="imported", label=label, size=len(rows), units=units, steel_gate=True),
                    pid, "导入 faiBuild 钢材支线限流电路")
    if held["label"] == label:
        return Step("place_blueprint", click, dict(kind="steel_gate", units=units, steel_gate=True),
                    pid, "保障发动机用钢，检测到钢板通过后才允许地基支线取钢" if pid==HULL else "限制喷火燃料支线存钢，优先供应发动机")
    return stow


def propose(wm):
    if pos:=inspection(wm):
        post=wm.registry.projects[HULL]
        if wm.tick-post.get("inspect_steel",-10800)>=10800:
            post["inspect_steel"]=wm.tick
        if dist(wm.pos,pos)>5:
            return walk(wm,pos,"检查地基支线截流和发动机断钢",tol=3,project=HULL)
    for pid in (PID,HULL):
        if pid in wm.registry.projects and (step:=settings(wm,pid)):
            return step


def permission(wm, step):
    expected = propose(wm)
    if (step.channel != "do" or step.project not in (PID,HULL) or not expected or expected.project!=step.project or step.name != expected.name
            or step.args != expected.args or step.expect != expected.expect):
        return "steel circuit needs the original devices and the exact reviewed blueprint"


def dispatched(wm, step):
    p = wm.registry.projects[step.project]
    if step.name == "import_blueprint":
        p["steel_gate"] = dict(label=step.expect["label"], units=step.expect["units"], retry=wm.tick+3600)
    elif step.name == "place_blueprint":
        p["steel_gate"].update(attempt=wm.tick, retry=wm.tick+10800)
