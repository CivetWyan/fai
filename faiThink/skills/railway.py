"""Rolling stock placement, legacy identification and dual-track commissioning."""
import asyncio
import math

from faiThink.core.registry import position
from faiThink.planners.railway import design
from faiThink.skills.base import Step, direction, footprint, walk
from faiThink.skills.logistics_self import supply


def cursor(wm):
    return (wm.me.get("cursor") or {}).get("name")


def train(wm, p):
    units = p.get("cars", [])
    if len(units) != 3:
        return None
    return next((tr for tr in wm.view.get("trains", [])
                 if sorted(tr.get("carriage_units", [])) == sorted(units) and
                 tr.get("front_movers") == tr.get("back_movers") == 1), None)


def car_near(wm, item, pos):
    candidates = [e for e in wm.view["entities"] if e["name"] == item and
                  e.get("unit") and math.dist(pos, e["pos"]) < 1.2]
    return candidates[0] if len(candidates) == 1 else None


def observed(wm, step):
    e = step.expect
    p = wm.registry.projects[step.project]
    if e["kind"] == "track":
        if p.get("freight"):
            from faiThink.skills.freight import laid
            return laid(wm,p,step)
        return all(wm.at(position(row), "straight-rail") for row in p["rails"])
    if e["kind"] == "car":
        row = car_near(wm, e["item"], e["pos"])
        return row and row["unit"] not in p.get("cars", [])
    tr = train(wm, p)
    if not tr or tr["id"] != step.args["ident"]:
        return False
    if step.name == "set_schedule_stopped":
        return tr["manual"] == step.args["stopped"]
    recs = tr.get("schedule", {}).get("records", [])
    if len(recs) <= e["index"]:
        return False
    rec = recs[e["index"]]
    if rec.get("station") != e["station"]:
        return False
    return step.name == "add_train_station" or any(r[0] == step.args["wtype"] for r in rec["wait"])


def acknowledge(wm, step):
    p = wm.registry.projects[step.project]
    if step.name == "hold":
        p["held"] = step.expect["value"]
    elif step.name == "stow_hand":
        p.pop("held", None)
    elif step.name == "lay_straight_track":
        if p.get("freight"):
            from faiThink.skills.freight import segment
            for d in segment(p,step.expect["first"],step.expect["count"]):
                wm.registry.installed(wm.surface,wm.at(position(d),"straight-rail"),p["id"],wm.tick)
            return
        for d in p["rails"]:
            wm.registry.installed(wm.surface, wm.at(position(d), "straight-rail"), p["id"], wm.tick)
        p["laid"] = wm.tick
    elif step.name == "build":
        row = car_near(wm, step.expect["item"], step.expect["pos"])
        p.setdefault("cars", []).append(row["unit"])
    elif step.name == "set_schedule_stopped":
        p["auto_tick"] = wm.tick


def permission(wm, step):
    from faiThink.social.ownership import may_build
    p = wm.registry.projects.get(step.project)
    if not p or wm.mem.get("shared") or wm.players or not wm.complete or not wm.fresh("world"):
        return "private railway only"
    from faiThink.skills import freight
    shuttle=freight.project(p)
    if (not shuttle and p.get("kind") != "rail") or p["surface"] != wm.surface:
        return "not this railway"
    args = step.args
    if shuttle:
        if wm.me.get("remote_view") or not wm.fresh("inv","self","view","world"):
            return "private local freight only"
        if step.name=="lay_straight_track":
            return None if freight.permitted(wm,p,step) else "outside the measured freight segment"
        if step.name=="hold":
            i=len(p.get("cars",()))
            wanted=("rail" if not p.get("laid") else
                    p["rolling"][i]["item"] if p.get("built") and i<3 else None)
            if step.expect.get("value")!=wanted:
                return "not the next item in this freight order"
        if step.name=="build" and not p.get("built"):
            return "check stations before rolling stock"
        if (step.name in ("set_schedule_stopped","add_train_station","change_train_wait_condition")
                and (not p.get("primed") or p.get("train_id")!=args.get("ident"))):
            return "fuel and train identity not confirmed"
    if step.name == "hold":
        slots = wm.frames["inv"]["main"]["slots"]
        if (not cursor(wm) and not wm.me.get("cursor_ghost") and any(
                i == args["slot"] and item == step.expect["value"] and
                item in ("rail","cargo-wagon","locomotive") for i,item,*_ in slots)):
            return None
    elif step.name == "stow_hand":
        if cursor(wm) and cursor(wm) == p.get("held"):
            return None
    elif step.name == "lay_straight_track":
        if (not p.get("laid") and args == p["track"] and cursor(wm) == p.get("held") == "rail" and
                all(not wm.at(position(d), ghosts=True) for d in p["rails"]) and
                may_build(wm, {t for d in p["rails"] for t in footprint(d)})):
            return None
    elif step.name == "build":
        i = len(p.get("cars", []))
        if i < len(p["rolling"]):
            car = p["rolling"][i]
            if (p.get("laid") and args == car_args(car) and car["item"] == cursor(wm) == p.get("held")
                    and not car_near(wm, car["item"], car["pos"]) and
                    all(wm.registry.owns(wm.surface, wm.at(position(d), "straight-rail"))
                        for d in freight.rails(p)[:11])):
                return None
    elif step.name in ("set_schedule_stopped", "add_train_station", "change_train_wait_condition"):
        tr = train(wm, p)
        if not tr or not tr.get("manual") or tr["id"] != args["ident"] or args["kind"] != 0:
            return "not an owned stationary train"
        recs = tr.get("schedule", {}).get("records", [])
        if step.name == "add_train_station" and len(recs) < 2 and args["station"] == p["names"][len(recs)]:
            return None
        if (step.name == "change_train_wait_condition" and args["op"] == 0 and args["wtype"] == "time"
                and 0 <= args["record"] < len(recs) and not recs[args["record"]].get("wait")):
            return None
        if (step.name == "set_schedule_stopped" and args["stopped"] is False and
                [r.get("station") for r in recs] == p["names"] and all(r.get("wait") for r in recs)):
            return None
    return "unreviewed railway operation"


def car_args(car):
    return dict(x=car["pos"][0], y=car["pos"][1], direction=direction(car["direction"]))


def stow(p):
    return Step("stow_hand", {}, dict(kind="cursor", value=None), p["id"], "收起铁路施工物品")


def prepare(wm, p, item, count, pos):
    pid = p["id"]
    held = cursor(wm)
    if held and held != p.get("held"):
        raise ValueError("保留当前手持物品")
    if held and held != item:
        return stow(p)
    if not held:
        ready, step = supply(wm, {item: count}, pid)
        if not ready:
            return step
    if math.dist(wm.pos, pos) > 7:
        return walk(wm, pos, "靠近铁路施工点", tol=4, project=pid)
    if not held:
        slot = next(i for i,name,*_ in wm.frames["inv"]["main"]["slots"] if name == item)
        return Step("hold", dict(slot=slot), dict(kind="cursor", value=item), pid, "拿取铁路施工物品")
    if item == "rail":
        return Step("lay_straight_track", p["track"].copy(), dict(kind="track"), pid, "铺设专用轨道", "act")
    car = p["rolling"][len(p.get("cars", []))]
    return Step("build", car_args(car), dict(kind="car", item=item, pos=pos), pid, "放置列车车辆", "act")


def dispatch(wm, p, tr):
    pid = p["id"]
    if not tr["manual"]:
        return
    names = p["names"]
    records = tr.get("schedule", {}).get("records", [])
    args = dict(kind=0, ident=tr["id"])
    for i,name in enumerate(names):
        expect = dict(kind="rail_schedule", index=i, station=name)
        if i >= len(records):
            return Step("add_train_station", dict(args, station=name), expect, pid, "添加货运车站", "act")
        if records[i]["station"] != name:
            raise ValueError("保留已有的其他时刻表")
        if not records[i].get("wait"):
            return Step("change_train_wait_condition", dict(args, op=0, wtype="time", record=i),
                        expect, pid, "预留装卸时间", "act")
    return Step("set_schedule_stopped", dict(args, stopped=False), dict(kind="rail_schedule"),
                pid, "启用列车自动往返", "act")


async def railway(wm, source=None, pid="rail-1", trial=False):
    from faiThink.skills import rail_network,train_order
    if (wm.players or wm.mem.get("shared") or wm.me.get("remote_view") or wm.surface!="nauvis"
            or not wm.complete or not wm.fresh("inv","self","view","world")):
        return
    p=wm.registry.projects.get(pid)
    if not p:
        if not trial:
            # The campaign builds only surveyed services attached to a real demand.
            return
        if not {"automated-rail-transportation","electric-mining-drill","electric-energy-distribution-1"}<=wm.done:
            raise ValueError("双线试车需要自动铁路、电力采矿与中型电杆科技")
        center=source or wm.local["base"]
        if math.dist(wm.pos,center)>35:
            return walk(wm,center,"勘察双线站场和矿脉",project=pid)
        plan=await asyncio.to_thread(design,wm,source)
        p=wm.registry.register(pid,wm.surface,wm.tick,"rail-network",plan.pop("rows"),**plan)
    if p.get("kind")!="rail-network" or p.get("traffic")!="right":
        raise ValueError("旧试车线保留现场，请重新勘察双线")
    if wm.tick<p.get("retry",0):
        return
    if not p.get("auto_tick") or p["status"]=="degraded":
        return rail_network.construct(wm,p)
    step=train_order.monitor(wm,p)
    if p.get("produced_tick") and trial:
        wm.mem["goal_complete"]=True
    elif not step and not wm.visible(p["outlet"]):
        return walk(wm,p["outlet"],"检查双线试车的卸矿带",5,pid)
    return step
