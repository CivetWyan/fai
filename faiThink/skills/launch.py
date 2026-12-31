"""A silo, three independent input buffers and a journalled trip to a named platform."""
from faiThink.config import prototypes
from faiThink.core.registry import contents, position
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import Step, part, transfer, walk
from faiThink.skills.batch import refill
from faiThink.skills.build import build_list
from faiThink.skills.electric import nearest_pole
from faiThink.skills.logistics_self import supply

STARTER = "space-platform-starter-pack"


def fleets(wm):
    return wm.frames.get("world", {}).get("platforms", [])


def platform(wm, project):
    plan = project.get("platform") or {}
    return next((p for p in fleets(wm) if p.get("index") == plan.get("index")
                 and p.get("name") == plan.get("name") and not p.get("deletion")), None)


def opened(wm):
    return wm.frames["inv"].get("opened") or {}


def check_event(wm, step):
    e = step.expect
    kind = e["kind"]
    if kind == "gui_closed":
        return not opened(wm)
    if kind == "new_platform":
        return (wm.frames.get("world", {}).get("t", 0) > e["tick"] and
                len([p for p in fleets(wm) if p["name"] == e["name"] and
                     p.get("location") == e["planet"] and p["index"] not in e["existing"]]) == 1)
    if kind == "silo_auto":
        return opened(wm).get("unit") == e["unit"] and opened(wm).get("silo", {}).get("auto") == e["on"]
    if kind == "launched":
        silo = wm.find(e["unit"])
        ship = platform(wm, wm.registry.projects[step.project])
        return bool(ship and ((e["first"] and ship.get("hub")) or (silo and wm.view["t"] > e["tick"]
                    and silo.get("silo_status") and silo["silo_status"] != "rocket_ready")))
    return False


def permission(wm, step):
    if wm.players or wm.mem.get("shared") or not wm.fresh("world"):
        return "solo orbital operation only"
    p = wm.registry.projects.get(step.project)
    if not p or p.get("kind") != "silo" or p["surface"] != wm.surface:
        return "unregistered launch site"
    row = wm.at(p["silo"], "rocket-silo")
    if not wm.registry.owns(wm.surface, row):
        return "silo is not owned"
    if step.name == "create_named_platform":
        name = step.args.get("name")
        if (not name or name != p["platform"]["name"] or step.args["planet"] != wm.surface
                or p["platform"].get("index") is not None or any(f["name"] == name for f in fleets(wm))):
            return "duplicate or unreviewed platform"
        return None
    ship = platform(wm, p)
    gui = opened(wm)
    state = gui.get("silo", {})
    if not ship or step.args.get("platform_index") != ship["index"] or ship.get("location") != wm.surface:
        return "wrong platform or orbit"
    if (gui.get("unit") != row.get("unit") or not state.get("rocket_ready") or state.get("auto") or
            not contents(state, "rocket_cargo") or dict(contents(state, "rocket_cargo")) != step.expect["cargo"]):
        return "launch conditions changed"
    if bool(ship.get("hub")) == step.expect["first"]:
        return "starter state changed"
    if step.name == "send_cargo_to_orbit" and (not ship.get("hub") or
            step.args.get("platform_surface_index0") != ship["surface_index"]-1):
        return "platform surface changed"
    return None


def acknowledge(wm, step):
    p = wm.registry.projects[step.project]
    if step.name == "create_named_platform":
        f = next(f for f in fleets(wm) if f["name"] == step.args["name"])
        p["platform"].update(index=f["index"], created=wm.tick)
        return
    if step.name == "insert":
        p["staged_starter"] = wm.tick
        return
    p.pop("packing",None)
    p.setdefault("departures", []).append(dict(tick=wm.tick, index=step.args["platform_index"],
                                              cargo=step.expect["cargo"], first=step.expect["first"]))


def reconcile_starter(wm, p, store=None):
    """In 2.1.26 inserting the requested starter can cause immediate automatic launch."""
    if p.get("kind") != "silo" or not p.get("platform", {}).get("created"):
        return
    if not p.get("staged_starter") and store:
        key = f"{p['id']}:insert:{STARTER}:{p['silo']}"
        for result in store.recent("result", 120):
            if (result.get("verified") and result.get("key") == key and
                    result.get("sent_tick", 0) >= p["platform"]["created"]):
                p["staged_starter"] = result["sent_tick"]
                break
    ship = platform(wm, p)
    if (not p.get("staged_starter") or not ship or wm.players or wm.mem.get("shared")
            or not wm.fresh("world") or any(d["first"] for d in p.get("departures", []))):
        return
    if ship.get("state") == "starter_pack_on_the_way" or ship.get("hub"):
        p.setdefault("departures", []).append(dict(tick=p["staged_starter"], observed=wm.tick,
                index=ship["index"], cargo={STARTER: 1}, first=True, automatic=True))


def design(wm, source, pid):
    near = list(source or wm.local["base"])
    near[0] -= 10
    near[1] += 14
    rows = [part("rocket-silo", 0.5, 0.5)]
    inputs = []
    for dx, ingredient in zip((-3, 0, 3), prototypes()["recipes"]["rocket-part"]["ingredients"], strict=True):
        rows += [part("fast-inserter", 0.5+dx, 5.5, "south"), part("steel-chest", 0.5+dx, 6.5)]
        inputs.append(dict(index=len(rows)-1, item=ingredient["name"], low=5, batch=50*ingredient["amount"]))
    parts = Site(wm).locate(rows, near, radius=45, margin=1)
    if not parts:
        raise ValueError("缺少发射井及其上料区所需空地")
    source = source or nearest_pole(wm, position(parts[0]))
    if not source:
        raise ValueError("缺少发射井电源")
    electrify(wm, parts, [parts[i] for i in (0,1,3,5)], source)
    for feed in inputs:
        feed["pos"] = position(parts[feed["index"]])
    platform_name = "faiThink-" + wm.me["name"] + "-" + str(wm.tick)
    return wm.registry.register(pid, wm.surface, wm.tick, "silo", parts,
                                silo=position(parts[0]), inputs=inputs, product="rocket-part",
                                platform=dict(name=platform_name))


def operate(wm, p):
    if p["status"] not in ("commissioning", "running"):
        ready, action = build_list(wm, p)
        if not ready:
            return None, action
        p.update(status="commissioning", started=wm.tick)
    silo = wm.at(p["silo"], "rocket-silo")
    if not wm.registry.owns(wm.surface, silo):
        if p.get("transport")=="belt" and p.get("departures") and not wm.visible(p["silo"]):
            from faiThink.core.registry import slot_key
            known=wm.registry.owned.get(slot_key(wm.surface,p["silo"]),{})
            saved=known.get("rocket_observation",{})
            if (known.get("project")==p.get("site",p["id"]) and saved.get("state")=="building_rocket"
                    and saved.get("parts",50)<50 and 0<=wm.tick-saved["tick"]<3600):
                wm.mem["waiting"]=f"等候传送带补料 · 上次火箭部件 {saved['parts']}/50"
                return None,None
        return None, walk(wm, p["silo"], "查看发射井", project=p["id"])
    if silo.get("silo_status") != "rocket_ready":
        if silo.get("status") in ("preparing_rocket_for_launch","waiting_to_launch_rocket"):
            return None,None
        if (silo.get("parts", 0) > 0 or silo.get("status") == "working"):
            p["manufacturing"] = wm.tick
        if p.get("transport")!="belt" and (step := refill(wm, p, manufacture=True)):
            return None, step
        if p.get("transport")=="belt":
            wm.mem["waiting"]=f"发射井传送带供料 · 火箭部件 {silo.get('parts',0)}/50"
        return None, None
    p["status"] = "running"
    wm.mem.pop("shortage",None)
    return silo, None


def set_aside(wm, p, item, count):
    """Dynamic rocket inventories have no empty slot for a partial-stack click."""
    from faiThink.skills.storage import capacity
    pid = p["id"]+"-cargo"
    hold = wm.registry.projects.get(pid)
    if not hold:
        x, y = p["silo"]
        rows = Site(wm).locate([part("steel-chest", 0.5, 0.5)], [x-2, y+8], radius=12, margin=1)
        if not rows:
            raise ValueError("发射井附近没有存放多余装载物的空位")
        hold = wm.registry.register(pid, wm.surface, wm.tick, "storage", rows)
    ready, step = build_list(wm, hold)
    if not ready:
        return step
    hold["status"] = "running"
    for d in hold["parts"]:
        row = wm.at(position(d))
        if wm.registry.owns(wm.surface, row) and capacity(row, 48) > 0:
            return transfer(wm, "insert", row, item, count, pid, "暂存超出运单的物品")
    raise ValueError("装船周转箱没有可用空间")


def prepare_manifest(wm,p,ship,cargo,first):
    """Carry the outstanding bill past the silo's view boundary.

    The saved list is only a shopping aid. Every insertion and departure
    still requires a fresh look at the rocket's actual cargo.
    """
    from collections import Counter
    from faiThink.core.registry import slot_key
    if (p.get("transport")!="belt" or p.get("surface")!=wm.surface or wm.surface!="nauvis"
            or wm.me.get("remote_view") or wm.players or wm.mem.get("shared") or not wm.complete
            or not wm.fresh("self","world","view","inv") or ship.get("location")!=wm.surface
            or p.get("status") not in ("commissioning","running") or not cargo):
        return False,None
    owner=p.get("site",p["id"])
    site=wm.registry.owned.get(slot_key(wm.surface,p["silo"]))
    actual=platform(wm,p)
    if (not actual or actual["index"]!=ship.get("index") or not site or not site.get("unit")
            or site["name"]!="rocket-silo" or site["project"]!=owner):
        p.pop("packing",None)
        return False,None
    stamp=dict(unit=site["unit"],platform=ship["index"],first=first,
               before=len(p.get("departures",())),cargo=dict(cargo))
    previous=p.get("packing",{})
    if previous.get("stamp")!=stamp:
        p.pop("packing",None)
        previous={}
    row=wm.at(p["silo"],"rocket-silo")
    if wm.visible(p["silo"]) and not wm.registry.owns(wm.surface,row):
        p.pop("packing",None)
        return False,None
    gui=opened(wm)
    if gui.get("unit")==site["unit"] and gui.get("silo"):
        state=gui["silo"]
        if not state.get("rocket_ready") or state.get("auto"):
            p.pop("packing",None)
            return False,None
        loaded=contents(state,"rocket_cargo")
        if loaded-Counter(cargo):
            raise ValueError("运载舱含清单以外的物品")
        remaining=Counter(cargo)-loaded
    elif previous:
        remaining=Counter(previous["remaining"])
    elif (row and row.get("silo_status")!="rocket_ready" and row.get("status")=="working"
          and not (first and p.get("staged_starter")) and not gui):
        # While the rocket is being assembled its payload bay is empty.
        remaining=Counter(cargo)
    else:
        return False,None
    if not remaining or not remaining-wm.stock:
        p.pop("packing",None)
        return False,None
    p["packing"]=dict(stamp=stamp,remaining=dict(remaining))
    if gui and gui.get("unit")==site["unit"]:
        return True,Step("close_gui",{},dict(kind="gui_closed"),p["id"],"记下未装货物，离开发射井备料")
    # Approach only after the manifest, ship and silo have been reconciled.
    # Walking does not count the crafting queue as delivered inventory.
    if ("launch" in getattr(wm,"commanded",()) and not wm.mem.get("decision_stop")
            and not gui and wm.queued and not remaining-(wm.stock+wm.queued)):
        from math import dist
        if (dist(wm.pos,p["silo"])>15 and wm.mode=="normal"
                and not any(e[1]=="unit" and dist(wm.pos,e[2:4])<42 for e in wm.view.get("enemies",()))):
            return True,walk(wm,p["silo"],"在途制作清单尾件并前往发射井",tol=7,project=p["id"])
    from faiThink.plan.flight_supply import portable
    if not first and p.get("departures") and (make:=portable(wm,remaining)):
        ready,action=supply(wm,dict(remaining),p["id"],portable=make)
    else:
        ready,action=supply(wm,dict(remaining),p["id"])
    return not ready,action


def load(wm, p, ship, cargo, first=False):
    """Do not send a partial manifest, send twice, or merge unrelated cargo."""
    pid = p["id"]
    packing,step=prepare_manifest(wm,p,ship,cargo,first)
    if packing:
        return step
    silo, step = operate(wm, p)
    if not silo:
        return step
    if ship.get("location") != wm.surface:
        return None
    unit = silo["unit"]
    if opened(wm).get("unit") != unit:
        return Step("open_gui", dict(entity=unit), dict(kind="gui", unit=unit), pid, "检查运载舱")
    state = opened(wm).get("silo") or {}
    if not state.get("rocket_ready"):
        return None
    if state.get("auto"):
        return Step("set_silo_auto_send", dict(entity=unit, on=False),
                    dict(kind="silo_auto", unit=unit, on=False), pid, "切换到清单发射")
    loaded = contents(state, "rocket_cargo")
    if any(qty > cargo.get(item, 0) for item, qty in loaded.items()):
        raise ValueError("运载舱含清单以外的物品")
    for item, n in cargo.items():
        need = n-loaded[item]
        if need <= 0:
            continue
        ready, action = supply(wm, {item: need}, pid)
        if not ready:
            return action
        if wm.stock[item] > need:
            return set_aside(wm, p, item, wm.stock[item]-need)
        action = transfer(wm, "insert", silo, item, need, pid, "装入发射货物")
        action.expect["manifest_load"] = True
        if first:
            action.expect["starter"] = True
        elif pid=="silo-1" and p.get("transport")=="belt":
            action.effects["manifest_receipt"]=dict(at=wm.tick,site=pid,unit=unit,
                                                    before=len(p.get("departures",())))
        return action
    args = dict(platform_index=ship["index"])
    if not first:
        args["platform_surface_index0"] = ship["surface_index"]-1
    return Step("send_rocket_to_platform" if first else "send_cargo_to_orbit", args,
                dict(kind="launched", unit=unit, tick=wm.tick, cargo=cargo, first=first),
                pid, "向已核对的平台发射", channel="act")


def launch(wm, source=None, trial=False, pid="silo-1"):
    if "rocket-silo" not in wm.done or wm.players or wm.mem.get("shared"):
        return None
    p = wm.registry.projects.get(pid)
    if not p:
        if not source and not wm.visible(wm.local["base"]):
            return walk(wm, wm.local["base"], "返回地面航天基地", project=pid)
        p = design(wm, source, pid)
    if p["surface"] != wm.surface:
        return None
    if p["status"] not in ("commissioning", "running"):
        return operate(wm, p)[1]
    plan = p["platform"]
    if plan.get("index") is None:
        if any(f["name"] == plan["name"] for f in fleets(wm)):
            raise ValueError("已存在同名平台，拒绝认领")
        if not wm.visible(p["silo"]):
            return walk(wm, p["silo"], "回到发射中心", project=pid)
        return Step("create_named_platform", dict(name=plan["name"], planet=wm.surface),
                    dict(kind="new_platform", tick=wm.tick, name=plan["name"], planet=wm.surface,
                         existing=[q["index"] for q in fleets(wm)]), pid, "创建轨道平台", channel="act")
    ship = platform(wm, p)
    if not ship:
        raise ValueError("等待平台清单同步")
    reconcile_starter(wm, p)
    if ship.get("hub"):
        if not any(d["first"] for d in p.get("departures", [])):
            raise ValueError("平台已经出现，但没有对应发射记录")
        plan.update(hub=ship["hub"]["unit"], surface=ship["surface"])
        wm.mem["launched"] = sum(len(q.get("departures", [])) for q in wm.registry.projects.values())
        if opened(wm):
            return Step("close_gui", {}, dict(kind="gui_closed"), pid, "关闭发射界面")
        if trial:
            wm.mem["goal_complete"] = True
        return None
    if any(d["first"] for d in p.get("departures", [])):
        return None
    return load(wm, p, ship, {STARTER: 1}, first=True)
