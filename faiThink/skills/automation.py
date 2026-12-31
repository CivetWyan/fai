"""Personal construction gear, solar power and transfer of mall outputs to the robot network."""
import math
from collections import Counter

from faiThink.config import prototypes
from faiThink.core.registry import contents, position, slot_key
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import Step, part, place, transfer, walk
from faiThink.skills.batch import available
from faiThink.skills.build import build_list
from faiThink.skills.electric import nearest_pole
from faiThink.skills.logistics_self import supply
from faiThink.skills.robots import network

PORT = "personal-roboport-equipment"
PANEL = "solar-panel-equipment"
BATTERY = "battery-equipment"
SUIT = "power-armor"
MODULAR = "modular-armor"
LEGS = "exoskeleton-equipment"
SHIELD = "energy-shield-equipment"
SIZE={PORT:(2,2),BATTERY:(1,2),PANEL:(1,1),LEGS:(2,4),SHIELD:(2,2)}


def grid_plan(wm):
    grid = wm.frames["inv"].get("armor_grid") or {}
    panels = [(PANEL, x, y) for y in range(grid.get("h", 0)) for x in range(grid.get("w", 0))
              if y >= 2 or x >= 3]
    return [(PORT, 0, 0), (BATTERY, 2, 0)] + panels[:8]


def cells(item,x,y):
    width,height=SIZE[item]
    return {(x+i,y+j) for i in range(width) for j in range(height)}


def assault_plan():
    # A 5 by 5 grid. Install a generator before asking for energy shields.
    return ([(PANEL,x,0) for x in range(5)]+[(BATTERY,4,1)]+
            [(SHIELD,0,1),(SHIELD,2,1),(SHIELD,0,3),(SHIELD,2,3)]+
            [(PANEL,4,3),(PANEL,4,4)])


def travel_plan(wm):
    """Leave room for the existing personal roboport layout on the observed grid."""
    grid=wm.frames["inv"].get("armor_grid") or {}
    width,height=grid.get("w",0),grid.get("h",0)
    if width<6 or height<7:
        return []
    existing=grid_plan(wm)
    major=[(LEGS,0,height-4),(SHIELD,width-2,height-2),(BATTERY,2,2),
           (LEGS,2,height-4),(SHIELD,width-2,height-4)]
    busy=set().union(*(cells(*row) for row in existing))
    modules=[]
    for row in major:
        used=cells(*row)
        if not busy & used:
            modules.append(row)
            busy.update(used)
    panels=[(PANEL,x,y) for y in range(height) for x in range(width) if (x,y) not in busy]
    # First establish daylight generation and storage. Stage the second
    # motor only when there is room for a second bank of panels.
    return ([existing[1],*existing[2:],*modules[:2],*panels[:8]]+
            [row for row in modules[2:] if row[0]!=LEGS or len(panels)>=6])


def devices(wm):
    grid = wm.frames["inv"].get("armor_grid") or {}
    return {(x, y): name for name, x, y, *state in grid.get("equipment", []) if "ghost" not in state}


def armor(wm):
    slots = wm.frames["inv"].get("armor", {}).get("slots", [])
    return slots[0][1] if slots else None


def equipped(wm):
    has = Counter(devices(wm).values())
    return bool(armor(wm) in (SUIT, "power-armor-mk2") and has[PORT] and has[PANEL] and
                has[BATTERY] and wm.stock["construction-robot"])


def allowed_cell(wm, args):
    grid = wm.frames["inv"].get("armor_grid") or {}
    x, y, item = args["x"], args["y"], args["item"]
    plan=grid_plan(wm)
    if wm.mem.get("goal")=="auto" and wm.mem.get("equipped_by_ai")==armor(wm)==SUIT:
        plan+=travel_plan(wm)
    if armor(wm)==MODULAR:
        if (wm.mem.get("goal")!="auto" or not wm.mem.get("modular_order")
                or wm.mem.get("equipped_by_ai")!=MODULAR or wm.mem.get("issued_suit")!=MODULAR
                or wm.surface!="nauvis" or wm.players or wm.mem.get("shared")):
            return False
        plan=assault_plan()
    elif armor(wm) not in (SUIT,"power-armor-mk2"):
        return False
    if (item,x,y) not in plan:
        return False
    desired=cells(item,x,y)
    if any(not (0<=i<grid.get("w",0) and 0<=j<grid.get("h",0)) for i,j in desired):
        return False
    return all(name in SIZE and not cells(name,a,b)&desired
               for name,a,b,*_ in grid.get("equipment",[]))


def outfit(wm, pid="personal"):
    if not all(available(wm, name) for name in (SUIT, PORT, PANEL, BATTERY, "construction-robot")):
        return
    if armor(wm) not in (SUIT, "power-armor-mk2"):
        if armor(wm) and not wm.mem.get("equipped_by_ai"):
            raise ValueError("保留玩家原有护甲和装备")
        ready, step = supply(wm, {SUIT: 1}, pid)
        if not ready:
            if step and step.name == "craft" and step.args["recipe"] == SUIT and not armor(wm):
                step.effects["suit_queued"] = wm.tick
            return step
        return Step("equip_armor", dict(item=SUIT), dict(kind="equipped", slot="armor"),
                    pid, "穿戴动力护甲", effects={"equipped_by_ai": SUIT})
    if (armor(wm) == SUIT and not devices(wm) and "suit_queued" in wm.mem and
            0 <= wm.tick - wm.mem["suit_queued"] < 36000 and not wm.mem.get("shared")):
        # The game can equip a crafted suit into a previously empty armor slot.
        wm.mem["equipped_by_ai"] = SUIT
        wm.mem.pop("suit_queued", None)
    if not wm.mem.get("equipped_by_ai") and not equipped(wm):
        raise ValueError("保留玩家原有护甲布局")
    placed = devices(wm)
    for item, x, y in grid_plan(wm):
        if placed.get((x, y)) == item:
            continue
        args = dict(item=item, x=x, y=y)
        if not allowed_cell(wm, args):
            raise ValueError("需要空闲且尺寸足够的装备网格")
        ready, step = supply(wm, {item: 1}, pid)
        if not ready:
            return step
        return Step("put_equipment", args, dict(kind="grid", pos=[x, y]), pid, "安装个人建设装备")
    if wm.stock["construction-robot"] < wm.cfg["robots"]["fleet"]:
        return supply(wm, {"construction-robot": wm.cfg["robots"]["fleet"]}, pid)[1]
    wm.mem.setdefault("personal_ready", wm.tick)


def solar(wm, source=None, pid="solar-1"):
    if not all(available(wm, item) for item in ("solar-panel", "accumulator")):
        return
    p = wm.registry.projects.get(pid)
    if not p:
        anchor = source or wm.local["base"]
        if not wm.visible(anchor):
            return walk(wm, anchor, "勘察太阳能场", project=pid)
        layout = [part("solar-panel", i*3+0.5, y) for i in range(5) for y in (-2.5, 3.5)]
        layout += [part("accumulator", 2*i-1, 1) for i in range(8)]
        rows = Site(wm).locate(layout, anchor, radius=60, margin=1)
        if not rows:
            raise ValueError("太阳能场需要更多空地")
        src = source or nearest_pole(wm, position(rows[0]))
        if not src:
            raise ValueError("未找到太阳能并网点")
        electrify(wm, rows, rows[:], src)
        p = wm.registry.register(pid, wm.surface, wm.tick, "solar", rows, source=src)
    if p["status"] == "running":
        return
    ready, action = build_list(wm, p)
    if not ready:
        return action
    for d in p["parts"]:
        if d["item"] not in ("solar-panel", "accumulator"):
            continue
        row = wm.at(position(d))
        if not wm.registry.owns(wm.surface, row):
            return walk(wm, position(d), "复核太阳能并网", project=pid)
        if not row.get("electric_net") or row.get("status") == "not_connected_to_electric_network":
            return
        if row["name"] == "solar-panel" and row.get("status") == "working":
            p["sunlight"] = wm.tick
        if row["name"] == "accumulator" and (row.get("energy", 0) or row.get("status") in ("working", "charging", "fully_charged")):
            p["charged"] = wm.tick
    if p.get("sunlight") and p.get("charged"):
        p.update(status="running", started=wm.tick)


def covered(hub, pos):
    return bool(hub and hub.get("logistic_net") and
                max(abs(x-y) for x,y in zip(hub["pos"], pos)) < hub.get("logistic_radius", 0))


def connect_mall(wm, source=None, mall_id="mall-1", pid="robot-port-1"):
    """Only change verified owned output bins. Keep each slot, its item and the original stock."""
    mall = wm.registry.projects[mall_id]
    if not {"logistic-robotics", "construction-robotics"} <= wm.done:
        return None
    if wm.players or wm.mem.get("shared"):
        return None
    if not wm.visible(mall["anchor"]):
        return walk(wm, mall["anchor"], "确认建材区物流覆盖", project=pid)
    center = [sum(c)/2 for c in zip(*mall["bbox"])]
    power = source or nearest_pole(wm, center)
    if not power:
        raise ValueError("物流平台缺电")
    ready, action = network(wm, power, pid, near=center)
    if not ready:
        return action
    port = wm.registry.projects[pid]
    hubs = []
    for i in range(1, 5):
        current = pid if i == 1 else f"{pid}-link-{i}"
        if i > 1:
            ready, action = network(wm, power, current, near=target)
            if not ready:
                return action
        node = wm.registry.projects[current]
        hub = wm.at(node["hub"])
        if not hub:
            return walk(wm, node["hub"], "确认物流平台覆盖", project=current)
        if not wm.registry.owns(wm.surface, hub) or not hub.get("logistic_net"):
            raise ValueError("物流平台不可用")
        if hubs and hubs[0]["logistic_net"] != hub["logistic_net"]:
            raise ValueError("建材区物流平台尚未连通")
        if not (contents(hub, "robots_in")["logistic-robot"] or
                wm.mem.get(f"provided-{current}-logistic-robot")):
            return None
        hubs.append(hub)
        uncovered = [b["pos"] for b in mall["bins"].values()
                     if not any(covered(h, b["pos"]) for h in hubs)]
        if not uncovered:
            break
        target = [sum(axis)/len(uncovered) for axis in zip(*uncovered)]
    else:
        raise ValueError("建材出货口超出物流平台范围")
    providers = port.setdefault("providers", {})
    item = "passive-provider-chest"
    for name, spec in mall["bins"].items():
        pos = spec["pos"]
        if not wm.visible(pos):
            return walk(wm, pos, "查看建材出货口", project=mall_id)
        key = slot_key(wm.surface, pos)
        row = wm.at(pos, ghosts=True)
        if row and not wm.registry.owns(wm.surface, row):
            raise ValueError("出货口归属已变化")
        d = mall["parts"][spec["index"]]
        if position(d) != pos:
            raise ValueError("建材出货口索引不符")
        if row and row["name"] == item:
            d["item"] = item
            providers[name] = row["unit"]
            if mall.get("replacing", {}).get("name") == name:
                saved = mall["replacing"]
                count = min(wm.stock[name], saved.get("amount", 0))
                if count and not contents(row)[name]:
                    return transfer(wm, "insert", row, name, count, mall_id, "把原有库存放入物流箱")
                mall.pop("replacing", None)
            continue
        if not row and mall.get("replacing", {}).get("name") != name:
            raise ValueError("建材出货箱丢失，需要先修复")
        ready, action = supply(wm, {item: 1}, mall_id)
        if not ready:
            return action
        if not row:
            return place(dict(d, item=item), mall_id, "安装物流供货箱")
        if row["name"] != "wooden-chest" or mall.get("confirmed", {}).get(key) != row["name"]:
            raise ValueError("只替换本工程建造的木箱")
        stock = contents(row)
        if set(stock) - {name}:
            raise ValueError("保留含有额外物品的箱子")
        slots = 1 + math.ceil(stock[name]/prototypes()["items"][name]["stack_size"])
        if wm.frames["inv"]["main"]["free"] < slots:
            return None
        mall["replacing"] = dict(name=name, amount=stock[name])
        return Step("pickup", dict(entity=row["unit"]), dict(kind="absent", pos=pos, name=row["name"]),
                    mall_id, "回收自建木箱并保留库存")
    if set(mall["bins"]) <= set(providers):
        port["connected_mall"] = mall_id
        mall["status"] = "running"
    return None


def trial(wm, source):
    if not wm.mem.get("personal_ready"):
        return outfit(wm)
    if wm.registry.projects.get("solar-1", {}).get("status") != "running":
        return solar(wm, source)
    if not wm.registry.projects.get("robot-port-1", {}).get("connected_mall"):
        return connect_mall(wm, source)
    if equipped(wm):
        wm.mem["goal_complete"] = True
