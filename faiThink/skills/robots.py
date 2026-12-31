"""Place exactly one reviewed blueprint and provision the local construction network."""
import hashlib
import math
from collections import Counter

from faiThink.config import prototypes
from faiThink.core.registry import contents, position
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import Step, part, transfer, walk
from faiThink.skills.build import build_list
from faiThink.skills.logistics_self import supply


def network(wm, source, pid="robot-port-1", near=None):
    p = wm.registry.projects.get(pid)
    cfg = wm.cfg["robots"]
    if not p:
        if "construction-robotics" not in wm.done:
            return False, None
        if not wm.visible(source):
            return False, walk(wm, source, "勘察机器人网络", project=pid)
        layout = [part("roboport", 0, 0), part("passive-provider-chest", -2.5, 0.5),
                  part("storage-chest", -2.5, -0.5)]
        parts = Site(wm).locate(layout, near or source, margin=1)
        if not parts:
            raise ValueError("机器人平台周围没有空地")
        electrify(wm, parts, parts[:1], source)
        p = wm.registry.register(pid, wm.surface, wm.tick, "logistics", parts,
                                 hub=position(parts[0]), provider=position(parts[1]), storage=position(parts[2]))
    if p["status"] == "running" and (p.get("repairs_only") or "logistic-robotics" not in wm.done or not cfg["couriers"]
                                       or wm.mem.get(f"provided-{pid}-logistic-robot")):
        return True, None
    # A checked port may be outside the view when the builder gets to
    # the frame bin. Finish collecting this one order before returning.
    if (trip:=p.get("port_delivery")):
        if (not wm.visible(p["hub"]) and 0<=wm.tick-trip["tick"]<7200
                and p.get("owner")=="self" and p["surface"]==wm.surface and not wm.players
                and not wm.mem.get("shared") and not wm.mem.get(f'provided-{pid}-{trip["item"]}')):
            ready,action=supply(wm,{trip["item"]:trip["count"]},pid)
            if not ready and action:
                return False,action
        p.pop("port_delivery",None)
    built, action = build_list(wm, p)
    if not built:
        return False, action
    hub = wm.at(p["hub"])
    if not wm.registry.owns(wm.surface, hub):
        return False, walk(wm, p["hub"], "复核机器人平台", project=pid)
    if not hub.get("logistic_net") or hub.get("status") in ("no_power", "not_connected_to_electric_network"):
        return False, None
    for item, field, count in [("construction-robot", "robots_in", cfg["fleet"]),
                               ("repair-pack", "repair_in", cfg["repair_packs"]),
                               ("logistic-robot", "robots_in", cfg["couriers"])]:
        if item == "logistic-robot" and ("logistic-robotics" not in wm.done or p.get("repairs_only")):
            continue
        if item == "repair-pack" and "repair-pack" not in wm.done:
            continue
        key = f"provided-{pid}-{item}"
        if contents(hub, field)[item] >= count > 0:
            wm.mem[key] = True
        if not count or wm.mem.get(key):
            continue
        ready, action = supply(wm, {item: count}, pid)
        if not ready:
            if action:
                p["port_delivery"]=dict(tick=wm.tick,item=item,count=count)
            return False, action
        step = transfer(wm, "insert", hub, item, count, pid, "投放机器人及维修包")
        if wm.mem["failures"].get(step.key, {}).get("error", "") and item.endswith("-robot"):
            # A partial-slot click can address the wrong roboport inventory. A half
            # stack goes through the game's automatic inventory selection.
            first_stack = next(n for _, name, n, *q in wm.frames["inv"]["main"]["slots"] if name == item)
            step.args["count"] = max(count, (first_stack+1)//2)
        step.effects[key] = True
        return False, step
    if not wm.mem.get(f"provided-{pid}-construction-robot") and not contents(hub, "robots_in")["construction-robot"]:
        return False, None
    p.update(status="running", network=hub.get("logistic_net"), started=wm.tick)
    return True, None


def targets(parts):
    return [[position(d), prototypes()["items"][d["item"]].get("place_result") or d["item"]] for d in parts]


def in_radius(hub, parts):
    radius = hub.get("construction_radius", 0)
    return all(max(abs(x-y) for x, y in zip(position(d), hub["pos"])) <= radius-1 for d in parts)


def schedule_blueprint(wm, p, answer):
    if answer.get("writes_to_game") is not False:
        raise ValueError("规划器回执不符")
    cmd = answer.get("command") or {}
    body = cmd.get("args", {})
    args = body.get("args", {})
    pid, bp = p["id"], p["blueprint_sha256"]
    cp = answer.get("checkpoint") or {}
    initial = p["checkpoint"]
    if any(cp.get(key) != initial.get(key) or not cp.get(key)
           for key in ("goal_sha256", "request_sha256", "blueprint_sha256")):
        raise ValueError("施工前规划指纹已变化")
    if answer["stage"] == "import" and cmd.get("cmd") == "do" and body.get("name") == "import_blueprint":
        if not cp.get("pending_import") or not args.get("string") or wm.me.get("cursor"):
            raise ValueError("蓝图导入条件未满足")
        p["checkpoint"] = cp
        p["import_digest"] = hashlib.sha256(args["string"].encode()).hexdigest()
        return Step("import_blueprint", {"string": args["string"]},
                    dict(kind="imported", label="faiBuild · "+bp[:16], size=p["original_count"]),
                    pid, "导入已核对的蓝图")
    if answer["stage"] == "place" and cmd.get("cmd") == "do" and body.get("name") == "place_blueprint":
        if (not initial.get("pending_import") or args.get("mode") != "normal"
                or args.get("direction") != "north" or set(args) != {"x", "y", "mode", "direction"}):
            raise ValueError("蓝图落点或方向异常")
        p["click"] = args.copy()
        return Step("place_blueprint", dict(args), dict(kind="blueprint",
                    targets=targets(p["parts"][:p["original_count"]])), pid, "放置已复核的蓝图")
    if answer["stage"] in ("observe", "supply", "review"):
        return None
    raise ValueError(f"蓝图施工等待复核 {answer.get('stage')} {answer.get('reason')}")


def approved_rows(p):
    """One missing gun may use its exact registered row, keeping surviving pipes untouched."""
    patch=p.get("robot_gun")
    if not patch:
        return p["parts"][:p["original_count"]]
    i=patch.get("index")
    if (p.get("kind")=="flame" and p.get("owner")=="self" and p.get("front") and p.get("workshop_spur")
            and p.get("transport")=="pipe" and p.get("original_count")==1 and type(i) is int
            and 0<=i<len(p["parts"]) and p["parts"][i]==patch.get("row")
            and p["parts"][i]["item"]=="flamethrower-turret"):
        return [p["parts"][i]]
    return []


def belt_blueprint(wm,p,fb):
    """Encode only the already registered rows of this permanent workshop."""
    from faiThink.skills.base import direction
    rows=approved_rows(p) if p.get("robot_gun") else p["parts"]
    pid=p["id"]
    place=fb._call("foreman","placement",dict(place=rows))
    if not place:
        raise ValueError("工地含不支持整图施工的部件")
    entities=[]
    for i,r in enumerate(rows,1):
        e=dict(entity_number=i,name=r["item"],position=dict(x=r["x"],y=r["y"]),
               direction=direction(r["direction"]))
        for k in ("recipe","type"):
            if r.get(k):
                e[k]=r[k]
        entities.append(e)
    bp=dict(item="blueprint",version=562954249306113,entities=entities)
    from faiThink.planners.pole_wires import wires
    # Reviving bare blueprint poles does not connect them to one another.
    # Keep any already imported design immutable until its next observation.
    if p.get("wired_design") or not p.get("blueprint_sha256"):
        if links:=wires(rows):
            bp["wires"]=links
            p["wired_design"]=True
    digest=hashlib.sha256(fb._call("yard","encode",bp).encode()).hexdigest()
    if p.get("blueprint_sha256",digest)!=digest:
        raise ValueError("工地自导入后已变化")
    p["blueprint_sha256"]=digest
    label=bp["label"]="faiBuild · "+digest[:16]
    held=wm.frames["inv"].get("cursor_bp")
    if not held:
        encoded=fb._call("yard","encode",bp)
        p["import_digest"]=hashlib.sha256(encoded.encode()).hexdigest()
        return Step("import_blueprint",dict(string=encoded),
                    dict(kind="imported",label=label,size=len(rows)),pid,"导入总线车间蓝图")
    if held.get("label")!=label or not p.get("import_digest"):
        raise ValueError("保留现有手持蓝图")
    x,y=place["click"]
    p["click"]=dict(x=x,y=y,direction="north",mode="normal")
    return Step("place_blueprint",dict(p["click"]),dict(kind="blueprint",targets=targets(rows)),
                pid,"派遣机器人建设总线车间")


def sheltered_port(wm,work,port):
    """Move an untouched port plan behind the front while the workshop still fits."""
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.me.get("remote_view") or wm.mode!="normal" or not wm.complete
            or not wm.fresh("view","world","self") or port.get("owner")!="self"
            or port.get("surface")!=wm.surface or port.get("confirmed") or port.get("relocated")
            or port.get("kind")!="logistics" or port.get("status") not in ("planned","building")
            or work.get("transport")!="belt" or work.get("owner")!="self" or work.get("pasted")
            or not wm.visible(port["hub"]) or any(e["project"]==port["id"] for e in wm.registry.local(wm.surface))):
        return
    old=port["hub"]
    nests=[r["pos"] for r in wm.local.get("nests",{}).values()]
    threats=[e[2:4] for e in wm.view.get("enemies",()) if e[1]=="unit"]
    danger=[e["pos"] for e in wm.local.get("dangers",()) if 0<=wm.tick-e["tick"]<72000]
    if (not any(math.dist(old,q)<65 for q in nests) and not any(math.dist(old,q)<48 for q in threats)
            and not any(math.dist(old,q)<28 for q in danger)):
        return
    poles=[e["pos"] for e in wm.registry.local(wm.surface,"small-electric-pole") if
           e.get("electric_net") and wm.visible(e["pos"]) and wm.tick-e["last"]<300]
    if not poles:
        return
    base=wm.local["base"]
    low,high=work["bbox"]
    # Start the search four tiles inside a standard 55-tile radius.
    # Recheck the actual construction radius before import.
    near=[max(h-51,min(l+51,x)) for l,h,x in zip(low,high,base)]
    site=Site(wm)
    layout=[part("roboport",0,0),part("passive-provider-chest",-2.5,.5),part("storage-chest",-2.5,-.5)]
    options=[]
    x,y=near
    for a,b in ((x,y),(x,y+18),(x,y-18),(x+18,y),(x+18,y+18),(x+18,y-18),
                (x,y+36),(x,y-36),(x,y+51),(x+18,y+42),(x+18,y+54),(x-18,y+42),
                (x+18,y-42),(x-18,y-42),(x+42,y+18),(x-42,y+18),(x+42,y-18),(x-42,y-18)):
        rows=site.locate(layout,[a,b],radius=16,margin=1,land_only=False)
        if not rows:
            continue
        anchor=position(rows[0])
        if (not in_radius(dict(pos=anchor,construction_radius=55),work["parts"])
                or any(math.dist(anchor,q)<72 for q in nests)
                or any(math.dist(anchor,q)<54 for q in threats)
                or any(math.dist(anchor,q)<25 for q in danger)
                or math.dist(anchor,base)>math.dist(old,base)-12):
            continue
        source=min(poles,key=lambda q:math.dist(anchor,q))
        options.append((math.dist(anchor,base)+math.dist(anchor,source),rows,source))
    for _,rows,source in sorted(options,key=lambda z:z[0]):
        try:
            electrify(wm,rows,rows[:1],source)
        except ValueError:
            continue
        if len(rows)>len(port["parts"])+2:
            continue
        points=[position(r) for r in rows]
        port.update(parts=rows,hub=points[0],provider=points[1],storage=points[2],
                    bbox=[[fn(a) for a in zip(*points)] for fn in (min,max)],
                    relocated=dict(tick=wm.tick,previous=old))
        return True


async def workshop(wm,p):
    """Keep manual placement available outside a confirmed construction network."""
    from faiThink.io.faibuild import FaiBuild
    from faiThink.skills.district import construct as by_hand
    from faiThink.skills.base import footprint
    if p.get("robot_done") or p.get("manual") or wm.players or wm.mem.get("shared"):
        return by_hand(wm,p)
    rows=p["parts"]
    mid=[(a+b)/2 for a,b in zip(*p["bbox"])]
    pid="robot-port-1"
    port=wm.registry.projects.get(pid)
    if port and wm.mem.get("factory_bus"):
        from faiThink.skills.grid_repair import isolated_port,reconnect
        if isolated_port(wm,port):
            # This project sits outside the bus bill. Its own live grid
            # must be checked even while a separate factory belt is broken.
            if step:=reconnect(wm,port=port):
                return step
    if not p.get("use_robots"):
        # The port plan already fixes the site. Let its material run
        # reach a distant store before checking the whole footprint again.
        project=port
        if project and project.get("owner")=="self" and project["surface"]==wm.surface:
            sheltered_port(wm,p,project)
            ready,step=network(wm,None,pid)
            if not ready:
                return step
        if not all(wm.visible(position(r)) for r in rows):
            return walk(wm,mid,"查看机器人施工范围",project=p["id"])
        sources=[e["pos"] for e in wm.registry.local(wm.surface,"small-electric-pole") if e.get("electric_net")]
        if ("construction-robotics" not in wm.done or not sources or
                any(wm.at(position(r),ghosts=True) for r in rows) or
                any(wm.tile(t)!="." for r in rows for t in footprint(r))):
            p["manual"]=True
            return by_hand(wm,p)
        source=min(sources,key=lambda a:math.dist(a,mid))
        try:
            if not project:
                ready,step=network(wm,source,pid,near=mid)
            elif project.get("owner")!="self" or project["surface"]!=wm.surface:
                p["manual"]=True
                return by_hand(wm,p)
        except ValueError:
            if pid in wm.registry.projects:
                raise
            p["manual"]=True
            return by_hand(wm,p)
        if not ready:
            return step
        hub_pos=wm.registry.projects[pid]["hub"]
        if not wm.visible(hub_pos):
            return walk(wm,hub_pos,"查看机器人平台",project=pid)
        hub=wm.at(hub_pos)
        if not wm.registry.owns(wm.surface,hub) or not in_radius(hub,rows):
            p["manual"]=True
            return by_hand(wm,p)
        p.update(use_robots=pid,original_count=len(rows),status="building")
    ready,step=await construct(wm,p,FaiBuild())
    return by_hand(wm,p) if ready else step


async def construct(wm, p, fb):
    hub_project = wm.registry.projects[p["use_robots"]]
    pid = p["id"]
    core = p["parts"][:p["original_count"]]
    if wm.mem.get("shared") or wm.players:
        raise ValueError("不在共享厂区自动认领蓝图设施")
    if (errand:=p.pop("robot_errand",None)) and p.get("pasted") and p.get("owner")=="self" and (
            p["surface"]==wm.surface and not wm.frames["inv"].get("cursor_bp")
            and 0<=wm.tick-errand["tick"]<7200):
        # A supply trip can pass beyond the blueprint's visible area.
        # Refresh the ghosts and box *after* collecting, before inserting.
        ready, action=supply(wm,{errand["item"]:errand["count"]},pid)
        if not ready:
            p["robot_errand"]=errand
            return False,action
    if (p.get("provisioning") and not p.get("pasted") and not wm.frames["inv"].get("cursor_bp")
            and p.get("owner")=="self" and p["surface"]==wm.surface):
        # An imported blueprint is still subject to the full site and
        # coverage check below. No cargo run needs line of sight to the hub.
        ready, action = supply(wm, Counter(row["item"] for row in core), pid)
        if not ready:
            return False, action
        p.pop("provisioning",None)
    if not wm.visible(hub_project["hub"]):
        return False, walk(wm, hub_project["hub"], "前往机器人覆盖区", project=pid)
    hub = wm.at(hub_project["hub"])
    if not wm.registry.owns(wm.surface, hub) or not in_radius(hub, core):
        raise ValueError("工程有部分位于建设范围外")
    if not all(wm.visible(position(r)) for r in core):
        return False, walk(wm, hub_project["hub"], "检查蓝图工地", project=pid)
    if not p.get("pasted"):
        if (p.get("transport")=="belt" and not p.get("blueprint_sha256") and not p.get("import_digest")
                and not p.get("confirmed") and not wm.frames["inv"].get("cursor_bp")):
            # Apply a locally funded pole substitution only before import.
            # Once imported, the design and its delivery bill must agree.
            from faiThink.skills.district import substitute_poles
            if step:=substitute_poles(wm,p,core):
                return False,step
        ready, action = supply(wm, Counter(row["item"] for row in core), pid)
        if not ready:
            p["provisioning"]=True
            return False, action
        if p.get("transport")=="belt" or p.get("robot_wall"):
            return False,belt_blueprint(wm,p,fb)
        answer = await fb.next(p["request"], fb.state_from_wm(wm), p["checkpoint"], observe_only=False)
        return False, schedule_blueprint(wm, p, answer)
    if wm.frames["inv"].get("cursor_bp"):
        if not (wm.frames["inv"]["cursor_bp"].get("label") or "").startswith("faiBuild · "+p["blueprint_sha256"][:16]):
            raise ValueError("保留非本工程的手持蓝图")
        return False, Step("stow_hand", {}, dict(kind="cursor", value=None), pid, "收起已放置的蓝图")
    missing, ghosts, built = [], [], []
    for d, (pos, name) in zip(core, p["pasted"]["targets"], strict=True):
        row = wm.at(pos, ghosts=True)
        if not row:
            missing.append(d)
        elif (row.get("ghost") or row["name"]) != name or row.get("force") not in (None, "player"):
            raise ValueError(f"蓝图施工时出现其他设施 {pos}")
        elif row.get("ghost"):
            ghosts.append(d)
        else:
            if not wm.registry.owns(wm.surface, row):
                wm.registry.installed(wm.surface, row, pid, wm.tick)
            built.append(row)
    p["robot_progress"] = dict(missing=len(missing), ghosts=len(ghosts), built=len(built))
    if not ghosts and not missing:
        if p.get("robot_wall"):
            p.update(robot_done=wm.tick,robot_count=len(built),status="running",started=wm.tick)
            return True,None
        if p.get("transport")=="belt":
            from faiThink.skills.district import survey
            missing,fix=survey(wm,p)
            if missing or fix:
                return False,fix
            p.update(robot_done=wm.tick,robot_count=len(built))
            return True,None
        checked = await fb.next(p["request"], fb.state_from_wm(wm), p["checkpoint"])
        if checked["stage"] not in ("connect", "measure", "diagnose", "satisfied"):
            raise ValueError("完工复核 " + str(checked.get("reason")))
        p.update(robot_done=wm.tick, robot_count=len(built), advice=checked["stage"])
        return True, None
    if not ghosts and missing and wm.tick-p["pasted"]["at"] > 600:
        if p.get("robot_wall"):
            # Do not dispatch the character into a flamethrower's firing arc.
            return False,None
        # Repair only the missing positions; never paste again over surviving equipment.
        ready, action = build_list(wm, dict(p, parts=missing))
        return False, action
    box = wm.at(hub_project["provider"])
    if not wm.registry.owns(wm.surface, box):
        raise ValueError("施工材料箱无法复核")
    sent = Counter(p.get("robot_delivery", {}))
    bill = Counter(d["item"] for d in core)
    for item, count in (bill-sent).items():
        ready, action = supply(wm, {item: count}, pid)
        if not ready:
            p["robot_errand"]=dict(tick=wm.tick,item=item,count=count)
            return False, action
        step = transfer(wm, "insert", box, item, count, pid, "向供货箱投放施工材料")
        step.expect["construction_material"] = True
        return False, step
    if built and len(built) > p.get("previous_built", 0):
        p.update(previous_built=len(built), last_construction=wm.tick)
    if wm.tick - p.get("last_construction", p["pasted"]["at"]) > wm.cfg["robots"]["wait_ticks"]:
        # A robot may be waiting on power or a missing item. Re-evaluate missing
        # material per item instead of reissuing the blueprint.
        need = Counter(d["item"] for d in ghosts) - contents(box)
        for item, count in sorted(need.items(),key=lambda pair:wm.stock[pair[0]]<pair[1]):
            if p.get("resupplied", {}).get(item, 0)+3600 > wm.tick:
                continue
            ready, action = supply(wm, {item: count}, pid)
            if not ready:
                p["robot_errand"]=dict(tick=wm.tick,item=item,count=count)
                return False, action
            step=transfer(wm,"insert",box,item,count,pid,"补齐施工缺件")
            step.expect.update(construction_material=True,robot_topoff=True)
            return False,step
    return False, None
