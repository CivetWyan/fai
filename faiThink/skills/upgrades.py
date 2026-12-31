"""Same-footprint fast replacement at verified builder-owned bus machines."""
from math import dist

from faiThink.core.registry import position, slot_key
from faiThink.skills.base import approach, footprint, place, walk
from faiThink.skills.batch import available
from faiThink.skills.logistics_self import supply
from faiThink.social.ownership import may_build

UPGRADES={"stone-furnace":"steel-furnace","assembling-machine-1":"assembling-machine-2"}
GREEN="bus-logistic-science-pack"
REGIONAL_STEEL="bus-regional-steel-plate"
TOOLS={"iron-gear-wheel","inserter","electronic-circuit","transport-belt","copper-cable"}


def candidate(wm,p,r):
    old=r["item"]
    if (old not in UPGRADES or p.get("owner")!="self" or p["surface"]!=wm.surface or
            p.get("transport")!="belt" or p["id"] not in wm.mem.get("factory_bus",{}).get("jobs",())):
        return False
    if old=="stone-furnace":
        return p["kind"]=="belt-smelt"
    return p["id"]==GREEN and r.get("recipe") in TOOLS


def proposal(wm,p,r,unit):
    new=UPGRADES[r["item"]]
    action=place(dict(r,item=new),p["id"],"原位升级 "+new)
    action.args.update(from_here=True,replace_unit=unit)
    action.expect.update(replaces=r["item"],old_unit=unit)
    return action


def permission(wm,step):
    args=step.args
    unit=args.get("replace_unit")
    p=wm.registry.projects.get(step.project,{})
    pos=step.expect.get("pos")
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or not wm.complete or not wm.fresh("self","inv","view","world") or wm.me.get("cursor")
            or type(unit) is not int or not p or step.channel!="do" or not pos
            or wm.frames["inv"]["main"]["free"]<=1 or not wm.stock[args.get("item")]
            or dist(wm.pos,pos)>min(8.5,(wm.me.get("build_distance") or 7)-.5)):
        return "fast replacement requires a private, visible, reachable machine and stock"
    e=wm.at(pos)
    key=slot_key(wm.surface,pos)
    r=next((row for row in p["parts"] if position(row)==pos),None)
    if (not r or not candidate(wm,p,r) or not wm.registry.owns(wm.surface,e)
            or e.get("unit")!=unit or e.get("name")!=r["item"] or wm.registry.owned[key]["project"]!=p["id"]
            or e.get("force") or e.get("deconstruct") or e.get("upgrade_to") or e.get("ghost")
            or e.get("quality") not in (None,"normal") or not may_build(wm,footprint(r))
            or p.get("confirmed",{}).get(key)!=r["item"]):
        return "replacement must match the live unit and the original placement"
    intended=proposal(wm,p,r,unit)
    if (args!=intended.args or step.expect!=intended.expect
            or footprint(r)!=footprint(dict(r,item=args["item"]))):
        return "unexpected fast replacement"


def acknowledge(wm,step,row):
    """Change future repairs only after reading the replacement from the game."""
    p=wm.registry.projects[step.project]
    for r in p["parts"]:
        if position(r)==row["pos"] and r["item"]==step.expect["replaces"]:
            r["item"]=row["name"]
            p.setdefault("upgrades",[]).append(dict(pos=row["pos"],tick=wm.tick,
                     old=step.expect["old_unit"],new=row["unit"],item=row["name"]))
            break


def pending(wm,p):
    for r in p["parts"]:
        if candidate(wm,p,r):
            key=slot_key(wm.surface,position(r))
            source=wm.registry.owned.get(key)
            if source and source["name"]==r["item"] and source["project"]==p["id"]:
                yield r,source


def refit(wm, *, opportunistic=False):
    """Accelerate construction supplies and smelting where the original belts are proven."""
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or "blue" not in bus.get("stages",{}) or wm.players or
            wm.mem.get("shared") or wm.me.get("remote_view") or not wm.complete or
            not wm.fresh("self","view","world","inv") or wm.frames["inv"]["main"]["free"]<6
            or wm.tick-wm.mem.get("under_attack",-10000)<1200):
        return
    for key in (GREEN,REGIONAL_STEEL,"bus-steel-plate","bus-stone-brick","bus-copper-plate","bus-second-copper-plate",
                "bus-iron-plate","bus-second-iron-plate"):
        p=wm.registry.projects.get(key)
        if not p or p["status"] not in ("installed","running","commissioning"):
            continue
        targets=list(pending(wm,p))
        if not targets:
            continue
        item=UPGRADES[targets[0][0]["item"]]
        if not available(wm,item):
            continue
        if item=="steel-furnace":
            from faiThink.planners.furnace_start import pending as unfinished
            if unfinished(wm):
                continue
        if (item=="assembling-machine-2" and
                any(e.get("status")=="low_power" for e in wm.registry.local(wm.surface))):
            continue
        # Upgrade the two 1:1 furnace banks in pairs, without starting
        # another buying trip or using the last steel needed at the front.
        if key==REGIONAL_STEEL:
            iron=sum(r["item"]=="steel-furnace" and r.get("section")=="iron-plate" for r in p["parts"])
            steel=sum(r["item"]=="steel-furnace" and r.get("section")=="steel-plate" for r in p["parts"])
            section="iron-plate" if iron<=steel else "steel-plate"
            preferred=[q for q in targets if q[0].get("section")==section]
            targets=preferred or targets
        if not wm.stock[item] and (opportunistic or key==REGIONAL_STEEL):
            from faiThink.plan.economy import hand_bill
            from faiThink.skills.base import craft
            if (wm.queued or key not in (GREEN,REGIONAL_STEEL,"bus-steel-plate","bus-stone-brick")
                    or (key==REGIONAL_STEEL and wm.stock["steel-plate"]<48)
                    or wm.stock["steel-plate"]<24 or wm.stock["iron-plate"]<60
                    or min(dist(wm.pos,position(q)) for q,_ in targets)>14):
                continue
            count=min(2,len(targets))
            bill=hand_bill({item:count},wm.stock,wm.done)
            if not bill.missing and bill.seconds<=12:
                return craft(wm,item,count,key,"路过工区预制升级设备")
            continue
        if not opportunistic and key not in (GREEN,REGIONAL_STEEL,"bus-steel-plate","bus-stone-brick"):
            from faiThink.plan.regional import furnace_capacity,ore_limits
            product=p.get("product")
            cap=ore_limits(wm,product).get(key)
            if cap is not None and furnace_capacity(p,product)>=cap:
                continue
            if not any(e.get("status")=="working" and not e.get("output") for _,e in targets):
                continue
        r,source=min(targets,key=lambda t:dist(wm.pos,position(t[0])))
        pos=position(r)
        action=proposal(wm,p,r,source.get("unit"))
        failure=wm.mem.get("failures",{}).get(action.key)
        if failure and wm.tick-failure["tick"]<10800:
            continue
        if not wm.stock[item]:
            if wm.queued[item]:
                if not wm.visible(pos):
                    return walk(wm,pos,"前往待升级的原料线",project=key)
                move=approach(wm,action)
                if move.name=="walk_to":
                    return move
                return
            if wm.queued:
                return
            _,step=supply(wm,{item:min(4,len(targets))},key)
            return step
        if (not wm.visible(pos) or dist(wm.pos,pos)>min(8.5,(wm.me.get("build_distance") or 7)-.5)):
            if opportunistic:
                continue
            if not wm.visible(pos):
                return walk(wm,pos,"核对待升级的工位",tol=4,project=key)
            move=approach(wm,action)
            if move.name=="walk_to":
                return move
            continue
        if not permission(wm,action):
            return action
