"""Positive evidence only. Plans, estimated rates and ghosts cannot unlock progression."""
import json

from faiThink.config import ROOT
from faiThink.core.registry import contents

PLAYBOOK = {m["id"]: m for m in json.loads((ROOT / "knowledge/playbook.json").read_text(encoding="utf-8"))}


EDGE = "solar-system-edge"


def winning_arrival(wm):
    """Match the victory screen with this player's ship and its recorded departure."""
    frame = wm.frames.get("world", {})
    if (frame.get("victory") is not True or not wm.fresh("world") or wm.players
            or wm.mem.get("shared") or not isinstance(frame.get("finish_tick"), int)):
        return None
    from faiThink.skills.orbit import vessel
    for project in wm.registry.projects.values():
        if project.get("kind") != "orbital" or project.get("owner") != "self":
            continue
        legs = project.get("plan", {}).get("legs", [])
        leg = project.get("leg", 0)
        if not 1 <= leg <= len(legs) or legs[leg-1].get("end") != EDGE:
            continue
        if not 0 < project.get("depart_tick", 0) < frame["finish_tick"] <= frame["t"]:
            continue
        ship = vessel(wm, project)
        if ship and ship.get("location") == EDGE and not ship.get("connection"):
            return dict(project=project["id"], platform=ship["index"], hub=project["hub"],
                        departure=project["depart_tick"], victory=frame["finish_tick"],
                        observed=frame["t"], location=EDGE)
    return None


def finish_campaign(wm, store):
    if receipt := winning_arrival(wm):
        wm.mem.update(victory_receipt=receipt, milestone="M8.4", goal_complete=True)
        record(wm, store, "M8.4")
        store.commit(wm.tick, "victory", receipt, wm.mem)
        return True
    return False


def met(wm, condition):
    if not isinstance(condition, dict) or len(condition) != 1:
        raise ValueError("里程碑条件必须是单项判断")
    k, value = next(iter(condition.items()))
    reg = wm.registry
    projects = reg.projects.values()
    if k in ("all", "any"):
        return (all if k == "all" else any)(met(wm, c) for c in value)
    if k == "researched":
        return value in wm.done
    if k == "researching":
        return value == wm.research.get("current")
    if k == "has_item":
        item = value["item"]
        return wm.stock[item] + sum(contents(e)[item] for e in reg.local(wm.surface)) >= value["count"]
    if k == "entity_count":
        return len(reg.local(value.get("surface", wm.surface), value["name"])) >= value["count"]
    if k == "produced":
        return any(p["surface"] == wm.surface and p["status"] == "running" and
                   (p.get("produced", {}).get(value) or
                    (p.get("product") == value and (p.get("produced_tick") or p.get("rates", {}).get("measured"))))
                   for p in projects)
    if k in ("working", "working_recipe"):
        field = "name" if k == "working" else "recipe"
        if k == "working_recipe" and met(wm, {"produced": value}):
            return True
        if k == "working_recipe" and value in ("plastic-bar", "sulfur", "advanced-circuit"):
            # Those recipes often block on a full belt at different times.
            # Count actual completed cycles of the designated machines only.
            from faiThink.core.registry import position, slot_key
            for p in projects:
                if p["surface"] != wm.surface or p.get("stage") != "blue":
                    continue
                for part in p["parts"]:
                    if part.get("recipe") != value:
                        continue
                    e = reg.owned.get(slot_key(wm.surface,position(part)), {})
                    if e.get("project")==p["id"] and e.get("recipe")==value and e.get("products_finished",0)>0:
                        return True
        return any(e.get(field) == value and e.get("status") == "working"
                   and wm.tick-e["last"] <= wm.cfg["executor"]["fresh_ticks"] for e in reg.local(wm.surface))
    if k == "on_surface":
        return any(p["surface"] == value and p["status"] == "running" for p in projects)
    if k == "mines":
        return sum(p.get("resource") == value["ore"] and p["status"] == "running" and
                   p["surface"] == wm.surface and any(e["item"] == value.get("type", "burner-mining-drill")
                   for e in p["parts"]) for p in projects) >= value["count"]
    if k == "produced_rate":
        total = 0
        for p in projects:
            rates = p.get("rates", {})
            if (wm.mem.get("factory_bus") and wm.surface=="nauvis" and
                    p.get("product") in ("automation-science-pack","logistic-science-pack","chemical-science-pack")
                    and p.get("transport")!="belt"):
                continue
            if (p.get("product") == value["item"] and p.get("delivery_surface",p["surface"]) == value.get("surface", wm.surface)
                    and p["owner"] == "self" and p["status"] == "running"
                    and rates.get("window_s", 0) >= value["window_s"]
                    and 0 <= wm.tick-rates.get("at_tick", -1) <= value["window_s"] * 60):
                total += rates["measured"]
        return total >= value["per_min"]
    if k == "platform_at":
        return any(r.get("location") == value for r in wm.frames.get("world", {}).get("platforms", []))
    if k == "facility":
        if value == "roundtrip":
            return any(t.get("completed") and
                       [r.get("location") for r in t.get("visits",[])]==[wm.mem.get("destination","vulcanus"),"nauvis"]
                       and all(r.get("stage")=="arrived" and r["tick"]>r["from_tick"] for r in t["visits"])
                       for p in projects if p["kind"]=="orbital" for t in [p,*p.get("roundtrips",[])])
        if value == "personal":
            from faiThink.skills.automation import equipped
            return equipped(wm)
        if value == "mall-logistics":
            return any(p.get("connected_mall") and p["surface"] == wm.surface and
                       p["status"] == "running" and p.get("network") and
                       set(reg.projects[p["connected_mall"]]["bins"]) <= set(p.get("providers", {}))
                       for p in projects)
        if value == "robot-built":
            return any(p.get("robot_done") and p.get("robot_count", 0) > 0 and p["surface"] == wm.surface
                       and p["status"] in ("commissioning", "running") for p in projects)
        if value=="mall" and wm.mem.get("factory_bus"):
            p=reg.projects.get("bus-tools",{})
            return p.get("status")=="running" and {"iron-gear-wheel","transport-belt","inserter"}<=p.get("produced",{}).keys()
        if value == "trunk":
            if wm.mem.get("factory_bus"):
                from faiThink.planners.bus_blocks import IRON, COPPER
                return all(reg.projects.get("bus-"+k,{}).get("status") in ("installed","running")
                           for k in ("smelting","production","link-smelting-iron-plate","link-smelting-copper-plate")) and all(
                    reg.projects.get("bus-"+k,{}).get("status")=="running" for k in (IRON,COPPER))
            return any(p["surface"] == wm.surface and p["kind"] == "mall" and
                       {"iron-plate", "copper-plate", "iron-gear-wheel"} <= p.get("trunk", {}).keys()
                       and p["status"] in ("commissioning", "running") for p in projects)
        if value == "defense":
            from faiThink.planners.defense import vulnerable
            return (any(p["kind"] == "defense" and p["status"] == "running"
                        and p["surface"] == wm.surface for p in projects) and not vulnerable(wm))
        return any(p["kind"] == value and p["status"] == "running" for p in projects)
    if k == "power_margin":
        power = wm.mem.get("power", {})
        return power.get("load_kw", 0) > 0 and power.get("capacity_kw", 0) >= power["load_kw"] * value
    if k == "launched":
        return wm.mem.get("launched", 0) >= value
    if k == "victory":
        return winning_arrival(wm) is not None
    if k == "ongoing":
        return False
    raise ValueError(f"未知里程碑判断 {k}")


def record(wm, store, milestone):
    if milestone in wm.mem["finished"]:
        return True
    if not met(wm, PLAYBOOK[milestone]["done_when"]):
        return False
    wm.mem["finished"].append(milestone)
    wm.mem["plan_version"] += 1
    store.commit(wm.tick, "milestone", dict(milestone=milestone, name=PLAYBOOK[milestone]["name"]), wm.mem)
    return True
