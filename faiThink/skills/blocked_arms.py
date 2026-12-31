"""Release an incompatible item caught during destruction of a downstream assembler."""
from math import dist,floor

from faiThink.config import prototypes
from faiThink.core.registry import position,slot_key
from faiThink.skills.base import Step,direction,footprint,place

ARMS=("inserter","fast-inserter","long-handed-inserter")


def site(wm,pos,name):
    slot=slot_key(wm.surface,pos)
    owner=wm.registry.owned.get(slot,{})
    p=wm.registry.projects.get(owner.get("project"),{})
    if (p.get("surface")==wm.surface and p.get("owner")=="self" and p.get("transport")=="belt"
            and p.get("confirmed",{}).get(slot)==name and p.get("installed") is not None
            and p.get("status")!="abandoned"):
        return p


def incompatible(wm,arm):
    """Require current evidence of both owned units, the fixed recipe, and the hand."""
    if (not arm or arm.get("name") not in ARMS or not arm.get("unit") or not arm.get("hand")
            or arm.get("status")!="waiting_for_space_in_destination" or not arm.get("drop")
            or arm.get("deconstruct") or arm.get("upgrade_to") or arm.get("quality") not in (None,"normal")
            or not wm.registry.owns(wm.surface,arm)):
        return
    p=site(wm,arm["pos"],arm["name"])
    if not p or not any(r["item"]==arm["name"] and position(r)==arm["pos"] and
                        direction(r.get("direction"))==arm.get("dir") for r in p["parts"]):
        return
    tile=tuple(map(floor,arm["drop"]))
    for e in wm.view["entities"]:
        if (e.get("type")!="assembling-machine" or not e.get("recipe") or e.get("deconstruct")
                or e.get("upgrade_to") or e.get("status")!="item_ingredient_shortage"
                or dist(e["pos"],arm["drop"])>3 or not wm.registry.owns(wm.surface,e)):
            continue
        q=site(wm,e["pos"],e["name"])
        if not q or not any(r.get("recipe")==e["recipe"] and r["item"]==e["name"]
                            and position(r)==e["pos"] and tile in footprint(r) for r in q["parts"]):
            continue
        recipe=prototypes()["recipes"].get(e["recipe"],{})
        inputs={r["name"] for r in recipe.get("ingredients",()) if r["type"]=="item"}
        if inputs and arm["hand"][0] not in inputs:
            return p,e


def release(wm):
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or "blue" not in bus.get("stages",{}) or wm.mem.get("shared")
            or wm.players or wm.me.get("remote_view") or wm.mem.get("expedition") or wm.mem.get("cargo")
            or not wm.complete or wm.mode!="normal" or not wm.fresh("view","world","inv")
            or any(e[1]=="unit" and dist(e[2:4],wm.pos)<36 for e in wm.view.get("enemies",()))):
        return
    pending=wm.mem.get("reinstall_arm")
    if pending:
        p=wm.registry.projects.get(pending["project"],{})
        pos,name=pending["pos"],pending["item"]
        key=slot_key(wm.surface,pos)
        if (key not in wm.registry.owned and p.get("owner")=="self" and p.get("transport")=="belt"
                and p.get("surface")==wm.surface and p.get("confirmed",{}).get(key)==name
                and 0<=wm.tick-pending["tick"]<3600 and wm.stock[name] and wm.visible(pos)
                and not wm.at(pos,ghosts=True)):
            row=next((r for r in p["parts"] if r["item"]==name and position(r)==pos),None)
            if row:
                return place(row,p["id"],"原位装回机械臂，重新取料")
        wm.mem.pop("reinstall_arm",None)
    if wm.frames["inv"]["main"]["free"]<3:
        return
    from faiThink.plan.district import power_damage
    if power_damage(wm):
        return
    observed=bus.setdefault("blocked_arms",{})
    alarms={}
    candidates=[]
    for arm in wm.view["entities"]:
        if not arm.get("hand") or not (match:=incompatible(wm,arm)):
            continue
        p,e=match
        key=str(arm["unit"])+":"+str(e["unit"])+":"+arm["hand"][0]
        since=observed.get(key,wm.view["t"])
        alarms[key]=since
        if wm.view["t"]-since>=150:
            candidates.append((dist(wm.pos,arm["pos"]),arm["unit"],p,arm,e))
    bus["blocked_arms"]=alarms
    if candidates:
        _,unit,p,arm,e=min(candidates,key=lambda x:x[:2])
        ticket=dict(project=p["id"],pos=arm["pos"],item=arm["name"],tick=wm.tick)
        return Step("pickup",dict(entity=unit),dict(kind="absent",pos=arm["pos"],name=arm["name"],
                    obstructed_by=arm["hand"][0],destination=e["unit"]),p["id"],
                    "疏通"+e["recipe"]+"进料，收回误抓"+arm["hand"][0]+"的机械臂",
                    effects=dict(reinstall_arm=ticket))
