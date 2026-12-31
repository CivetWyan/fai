"""Supply, inspect and commission a platform through the ordinary remote view."""
from collections import Counter

from faiThink.core.registry import contents, position
from faiThink.planners.orbit import WHITE, digest, manifests, pilot, science, sections
from faiThink.skills.base import Step
from faiThink.skills.launch import load, opened, platform


def vessel(wm, p):
    silo = wm.registry.projects.get(p.get("silo_id"), {})
    ship = platform(wm, silo)
    if (ship and (ship.get("hub") or {}).get("unit") == p.get("hub") and
            ship.get("surface") == p["surface"] and ship.get("index") == p["index"]):
        return ship


def stage_project(wm, silo, ship, design):
    hub = ship["hub"]
    if hub["pos"] != [0,0] or not any(d.get("first") for d in silo.get("departures", [])):
        raise ValueError("无法复核本局起始平台")
    pid = "orbit-"+design["stage"]+"-"+str(ship["index"])
    fields = dict(index=ship["index"], silo_id=silo["id"], hub=hub["unit"], plan=design,
                  origin=wm.surface, tool=design["label"])
    if design["stage"] == "white":
        fields.update(product=WHITE, target=10, delivery_surface=wm.surface)
    return wm.registry.register(pid, ship["surface"], wm.tick, "orbital", design["rows"], **fields)


def close(wm, p):
    if wm.me.get("remote_view"):
        return Step("close_remote_view", {}, dict(kind="remote", active=False, surface=p["origin"]),
                    p["id"], "返回地面角色")


def remote(wm, p):
    x, y = p["plan"]["click"]["x"], p["plan"]["click"]["y"]
    return Step("remote_view", dict(platform=p["index"], x=x, y=y),
                dict(kind="remote", active=True, surface=p["surface"], pos=[x,y]), p["id"], "查看自建平台")


def installed(wm, row):
    pos, item = position(row), row["item"]
    return wm.at(pos, item) or next((e for e in wm.by_pos.get(tuple(pos), []) if e.get("ghost") == item), None)


def progress(wm, p):
    built = ghosts = 0
    absent = []
    for row in p["parts"]:
        e = installed(wm, row)
        if not e:
            absent.append(row)
        elif e.get("ghost"):
            ghosts += 1
        elif e.get("recipe") and e.get("recipe") != row.get("recipe"):
            raise ValueError("平台机器配方发生变化")
        else:
            built += 1
    p["progress"] = dict(built=built, ghosts=ghosts, missing=len(absent))
    return absent


def permission(wm, step):
    p = wm.registry.projects.get(step.project)
    if not p or p["kind"] != "orbital" or wm.players or wm.mem.get("shared") or not wm.fresh("world"):
        return "private platform only"
    ship = vessel(wm, p)
    if not ship or ship.get("location") != p["origin"] or not ship.get("paused"):
        return "unconfirmed or moving platform"
    if step.name == "close_remote_view":
        return None if wm.me.get("remote_view") and wm.surface == p["surface"] else "wrong surface"
    if step.name == "remote_view":
        if step.args == remote(wm, p).args and wm.surface in (p["origin"], p["surface"]):
            return None
        return "not this platform"
    if not wm.me.get("remote_view") or p["surface"] != wm.surface or not wm.complete:
        return "orbital construction requires full remote view"
    plan = p["plan"]
    held = wm.frames["inv"].get("cursor_bp") or {}
    if step.name == "import_blueprint":
        if (p.get("pasted") or held or wm.me.get("cursor") or wm.me.get("cursor_record")
                or wm.me.get("cursor_ghost") or digest(step.args["string"]) != plan["digest"]):
            return "changed plan or occupied cursor"
        return None
    if held.get("label") != p["tool"] or held.get("entity_count") != plan.get("entity_count",len(p["parts"])):
        return "unrelated blueprint in hand"
    if step.name == "stow_hand":
        return None
    if step.name != "place_blueprint" or p.get("pasted") or step.args != plan["click"]:
        return "duplicate or modified platform construction"
    if step.args["mode"] != "normal":
        return "platform placement may not remove other buildings"
    for d in p["parts"]:
        pos = position(d)
        if not wm.visible(pos):
            return "platform work site not visible"
        current = wm.at(pos, ghosts=True)
        if current and (current.get("ghost") or current["name"]) != d["item"]:
            return "different facility at platform target"
    return None


def acknowledged(wm, p):
    if wm.surface != p["surface"] or not wm.complete:
        return False
    return any(installed(wm, d) for d in p["parts"] if position(d) not in p.get("retained", []))


def site(wm, p, leave_open=False):
    if not wm.me.get("remote_view") or wm.surface != p["surface"]:
        return remote(wm, p)
    if not wm.complete or not wm.fresh("view", "self", "inv"):
        return None
    if not all(wm.visible(position(r)) for r in p["parts"]):
        from math import dist
        step = remote(wm, p)
        if dist(step.expect["pos"], wm.pos) > 2:
            return step
        raise ValueError("平台工程超出当前远程视野")
    held = wm.frames["inv"].get("cursor_bp") or {}
    plan, pid = p["plan"], p["id"]
    if held and held.get("label") != p["tool"]:
        raise ValueError("保留其他手持蓝图")
    missing = progress(wm, p)
    if p.get("pasted") or not missing:
        if held:
            return Step("stow_hand", {}, dict(kind="cursor", value=None), pid, "收起已施工的平台蓝图")
        if missing:
            if wm.tick-p["pasted"]["at"] > 7200:
                raise ValueError("部分平台实体缺失，需核对落点与地基")
            return None
        if not p["progress"]["ghosts"] and p.get("pasted"):
            for d in p["parts"]:
                entity = wm.at(position(d), d["item"])
                if entity and not wm.registry.owns(wm.surface, entity):
                    wm.registry.installed(wm.surface, entity, pid, wm.tick)
            p.setdefault("started", wm.view["t"])
            if p["status"] != "running":
                p["status"] = "commissioning" if p.get("target") else "running"
            return None if leave_open else close(wm, p)
        return None
    if not held:
        return Step("import_blueprint", {"string": plan["string"]},
                    dict(kind="imported",label=p["tool"],size=plan.get("entity_count",len(p["parts"]))),
                    pid, "导入核对过的平台蓝图")
    p["retained"] = [position(d) for d in p["parts"] if installed(wm,d)]
    return Step("place_blueprint", plan["click"].copy(), dict(kind="orbital_paste"), pid, "平台按原点施工")


def assemble(wm, p):
    """Use separate, resumable pastes when the outer tiles have not been revealed yet."""
    if p.get("pasted") or p["plan"]["stage"] != "white":
        return site(wm, p)
    if "sections" not in p:
        designs = sections(p["plan"])
        if len(designs) == 1:
            return site(wm, p)
        names = []
        for plan in designs:
            pid = p["id"]+"-"+plan["stage"].split("-")[-1]
            wm.registry.register(pid, p["surface"], wm.tick, "orbital", plan["rows"],
                                 index=p["index"], silo_id=p["silo_id"], hub=p["hub"], plan=plan,
                                 origin=p["origin"], tool=plan["label"], parent=p["id"])
            names.append(pid)
        p["sections"] = names
    parts = [wm.registry.projects[key] for key in p["sections"]]
    for section in parts:
        if not section.get("started"):
            action = site(wm, section, leave_open=True)
            if action or not section.get("started"):
                return action
    p["progress"] = dict(built=sum(s["progress"]["built"] for s in parts), ghosts=0, missing=0)
    p.setdefault("started", wm.view["t"])
    p["status"] = "commissioning"
    return close(wm, p)


def floor_pickup(wm,silo,p,ship,action):
    """Combine trips to a distant foundation bin, keeping each rocket manifest separate."""
    from math import dist
    from faiThink.core.registry import slot_key
    from faiThink.planners.orbit import FLOOR
    from faiThink.skills.base import transfer
    from faiThink.skills.storage import capacity
    if (not action or action.name!="take" or action.args.get("item")!=FLOOR
            or action.project!=silo.get("id") or silo.get("transport")!="belt" or not silo.get("silo")
            or wm.mem.get("goal")!="auto" or wm.surface!="nauvis" or wm.players or wm.mem.get("shared")
            or wm.me.get("remote_view") or wm.mem.get("expedition") or wm.mem.get("cargo")
            or wm.stock[FLOOR] or wm.queued[FLOOR] or not wm.complete or opened(wm)
            or wm.frames["inv"]["main"]["free"]<wm.cfg["executor"]["free_slots"]+4
            or not wm.fresh("view","inv","world","self")):
        return action
    order=p.get("order",{})
    shipment=order.get("cargo",{})
    unit=shipment.get(FLOOR,0)
    if (unit!=50 or len(shipment)!=1 or action.args.get("count")!=unit
            or order.get("before")!=len(silo.get("departures",())) or order.get("trips",1)<2
            or p.get("silo_id")!=silo["id"] or p.get("hub")!=ship["hub"].get("unit")
            or ship.get("location")!=wm.surface or ship["hub"].get("contents_truncated")):
        return action
    projects=wm.registry.projects
    source=projects.get("bus-pickup-"+FLOOR,{})
    hold=projects.get(silo["id"]+"-cargo",{})
    if (source.get("transport")!="belt" or hold.get("kind")!="storage"
            or any(site.get("owner")!="self" or site.get("surface")!=wm.surface
                   or site.get("status") not in ("running","installed") for site in (source,hold))
            or len(hold.get("parts",()))!=1):
        return action
    pos=source.get("bins",{}).get(FLOOR,{}).get("pos")
    row=pos and wm.at(pos)
    if (not row or dist(pos,silo["silo"])<90 or row.get("type")!="container"
            or not wm.registry.owns(wm.surface,row) or row.get("unit")!=action.args.get("entity")
            or wm.registry.owned[slot_key(wm.surface,pos)]["project"]!=source["id"]):
        return action
    cache=wm.registry.owned.get(slot_key(wm.surface,position(hold["parts"][0])),{})
    if (cache.get("project")!=hold["id"] or cache.get("name")!="steel-chest"
            or dist(cache["pos"],silo["silo"])>20 or not 0<=wm.tick-cache.get("last",-36000)<36000
            or contents(cache)[FLOOR] or capacity(cache,cache.get("usable_slots",0))<2):
        return action
    needed=p["plan"]["material"][FLOOR]-contents(ship["hub"],"contents")[FLOOR]
    n=min(3,order["trips"],needed//unit,contents(row)[FLOOR]//unit)
    if n>=2:
        return transfer(wm,"take",row,FLOOR,n*unit,silo["id"],f"合并领取 {n} 趟地基，按运单在井旁分装")
    return action


def supplies(wm, silo, p, ship):
    hub = ship["hub"]
    stock = contents(hub,"contents")
    if p.get("pasted") or p.get("provisioned"):
        return True, None
    need = Counter(p["plan"]["material"])-stock
    if not need:
        p["provisioned"] = wm.tick
        p.pop("order",None)
        wm.mem.pop("shortage",None)
        return True, None
    if wm.me.get("remote_view"):
        return False, close(wm, p)
    pending = p.get("order")
    receipts = silo.get("departures", [])
    if pending and len(receipts) > pending["before"]:
        reached = all(stock[item] >= n + pending["stock"].get(item,0) for item,n in pending["cargo"].items())
        if not reached:
            if opened(wm):
                return False, Step("close_gui", {}, dict(kind="gui_closed"), silo["id"], "等候货物到站")
            if wm.tick-receipts[-1]["tick"] > 10800:
                raise ValueError("已发射的货物尚未在枢纽确认")
            return False, None
        pending = None
        p.pop("order", None)
    from faiThink.planners.orbit import FLOOR
    loads=None
    if not pending:
        loads = manifests(need)
        if not loads:
            return False, None
        pending = p["order"] = dict(before=len(receipts), cargo=loads[0], stock=dict(stock))
    if pending["cargo"]=={FLOOR:50} and "trips" not in pending and silo.get("transport")=="belt":
        loads=loads or manifests(need)
        pending["trips"]=0
        for cargo in loads[:3]:
            if cargo!=pending["cargo"]:
                break
            pending["trips"]+=1
    action=load(wm, silo, ship, pending["cargo"])
    if pending.get("trips",1)>1:
        action=floor_pickup(wm,silo,p,ship,action)
    # Record a final withdrawal only when the executor verifies the transfer.
    # The scheduler also rechecks the bag, current order and silo identity.
    if (action and action.name=="take" and action.project==silo.get("id")=="silo-1"
            and silo.get("transport")=="belt" and p.get("id") and silo.get("silo")
            and pending.get("before")==len(receipts) and action.args.get("item") in pending["cargo"]):
        from faiThink.core.registry import slot_key
        site=wm.registry.owned.get(slot_key(wm.surface,silo["silo"]),{})
        if site.get("unit") and site.get("project")==silo["id"]:
            action.effects["orbit_pickup"]=dict(at=wm.tick,site=silo["id"],unit=site["unit"],
                before=len(receipts),order=p["id"],hub=p["hub"],cargo=dict(pending["cargo"]))
    return False,action


def measure(wm, p, ship):
    if not p.get("target") or "started" not in p or not wm.fresh("world"):
        return
    row = ship.get("hub")
    if not row or row["unit"] != p["hub"] or row.get("contents_truncated"):
        return
    total = contents(row,"contents")[p["product"]] + p.get("withdrawn",0)
    wm.registry.sample(p, wm.cfg["factory"], wm.frames["world"]["t"], total, row["unit"])


async def orbital(wm, goal=None, silo_id="silo-1"):
    if wm.players or wm.mem.get("shared") or not wm.fresh("world"):
        return
    silo = wm.registry.projects.get(silo_id)
    if not silo or not (ship := platform(wm, silo)) or not ship.get("hub"):
        raise ValueError("需要可追溯的发射井和首个平台")
    n = str(ship["index"])
    first = wm.registry.projects.get("orbit-collector-"+n)
    if not first:
        first = stage_project(wm, silo, ship, pilot())
    p = first
    if first.get("started") and not wm.me.get("remote_view"):
        if WHITE not in wm.done:
            return None
        if goal == "collector":
            wm.mem["goal_complete"] = True
            return
        p = wm.registry.projects.get("orbit-white-"+n)
        if not p:
            orbit="nauvis" if (ship.get("location")=="nauvis" and not ship.get("connection")
                                 and not ship.get("speed")) else None
            plan = await science(wm.done, first["plan"],orbit=orbit)
            p = stage_project(wm, silo, ship, plan)
    elif wm.me.get("remote_view") and (white := wm.registry.projects.get("orbit-white-"+n)):
        p = white
    if not vessel(wm, p):
        raise ValueError("轨道平台身份发生变化")
    if p.get("started") and not wm.me.get("remote_view"):
        measure(wm,p,ship)
        if goal == "platform" and p.get("rates",{}).get("measured",0) >= 10 and p["status"] == "running":
            wm.mem["goal_complete"] = True
        return
    ready, action = supplies(wm, silo, p, ship)
    if not ready:
        return action
    if opened(wm):
        return Step("close_gui", {}, dict(kind="gui_closed"), silo["id"], "关闭发射界面")
    return assemble(wm,p)
