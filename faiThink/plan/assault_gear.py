"""A shielded combat loadout while blue circuits or electric motors are offline."""
from collections import Counter
from math import dist

from faiThink.core.registry import contents
from faiThink.skills.automation import (MODULAR,SUIT,PANEL,BATTERY,SHIELD,
    armor,devices,assault_plan,allowed_cell)
from faiThink.skills.base import Step
from faiThink.skills.batch import available
from faiThink.skills.logistics_self import supply,workshop_bill

PID="assault-gear"


def reserve(wm,*,start):
    return wm.stock["raw-fish"]>=(5 if start else 1) or charged(wm,start=start)


def charged(wm,*,start):
    """Check the actual buffer, never infer charge from the recipe or the icon."""
    grid=wm.frames.get("inv",{}).get("armor_grid") or {}
    hp=wm.me.get("health",0)/max(1,wm.me.get("max_health",250))
    return bool(wm.complete and wm.fresh("inv","self","view") and not wm.players and not wm.mem.get("shared")
                and wm.surface=="nauvis" and armor(wm) in (MODULAR,SUIT,"power-armor-mk2")
                and armor(wm)==wm.mem.get("equipped_by_ai")==wm.mem.get("issued_suit")
                and grid.get("max_shield",0)>=150 and grid.get("shield",0)>=(149 if start else 95)
                and hp>=(.98 if start else .94))


def fitting(wm):
    """Distinguish an accepted order, an item in hand, and a worn suit."""
    if not wm.mem.get("modular_order"):
        return
    if wm.queued[MODULAR]:
        return "制甲中"
    if wm.stock[MODULAR] and armor(wm)!=MODULAR and armor(wm) in ("light-armor","heavy-armor"):
        return "甲待穿"
    if armor(wm)==MODULAR:
        grid=wm.frames["inv"].get("armor_grid") or {}
        n=sum(requirements(wm).values())
        return ("余"+str(n)+"件" if n else "充电")+"盾"+str(int(grid.get("shield",0)))


def requirements(wm):
    fitted=devices(wm) if armor(wm)==MODULAR else {}
    bill=Counter(item for item,x,y in assault_plan() if fitted.get((x,y))!=item)
    if armor(wm)!=MODULAR:
        bill={MODULAR:1,**bill}
    return bill


def possible(wm):
    from faiThink.plan.fortification import resident
    if (not resident(wm) or wm.mem.get("corpse") or not wm.local.get("nests")
            or not wm.mem.get("factory_bus",{}).get("oil_connected") or not wm.complete
            or wm.frames["inv"]["main"].get("free",0)<4 or not wm.fresh("world","view","inv","self")
            or armor(wm) not in ("light-armor","heavy-armor",MODULAR)
            or armor(wm)!=wm.mem.get("equipped_by_ai") or armor(wm)!=wm.mem.get("issued_suit")
            or not all(available(wm,item) for item in (MODULAR,PANEL,SHIELD,BATTERY))):
        return False
    if armor(wm)==MODULAR:
        return bool(wm.mem.get("modular_order") and requirements(wm))
    if wm.stock[MODULAR] or wm.queued[MODULAR]:
        return bool(wm.mem.get("modular_order"))
    if wm.stock[SUIT] or wm.queued[SUIT]:
        return False
    # Only offer this alternative when it can actually be paid for.
    bill=workshop_bill(wm,requirements(wm))
    if bill.locked:
        return False
    for item,qty in bill.missing.items():
        have=sum(contents(e)[item] for e in wm.registry.sources(wm.surface,item,wm.pos)
                 if 0<=wm.tick-e["last"]<36000)
        if have<qty:
            return False
    return True


def prepare(wm):
    from faiThink.plan.director import observed_shift
    if (not possible(wm) or not observed_shift(wm)
            or any(e[1]=="unit" and dist(e[2:4],wm.pos)<42 for e in wm.view.get("enemies",()))):
        return
    if armor(wm)!=MODULAR:
        if wm.stock[MODULAR]:
            if not wm.frames["inv"].get("opened") and wm.stock[MODULAR]==1 and wm.mem.get("modular_order"):
                return Step("equip_armor",dict(item=MODULAR),dict(kind="equipped",slot="armor"),
                            PID,"穿戴自制模块装甲",effects=dict(equipped_by_ai=MODULAR,issued_suit=MODULAR))
            return
    else:
        placed=devices(wm)
        for item,x,y in assault_plan():
            args=dict(item=item,x=x,y=y)
            if (wm.stock[item] and (x,y) not in placed and allowed_cell(wm,args)
                    and (item!=SHIELD or PANEL in placed.values())):
                return Step("put_equipment",args,dict(kind="grid",pos=[x,y]),PID,"安装护盾或便携供电")
    if wm.queued:
        return
    bill=requirements(wm)
    # Pick up the batch together but craft only one generator at a time.
    # The next decision can spend this time on a different order.
    _,action=supply(wm,bill,PID)
    if action and action.name=="craft":
        recipe=action.args["recipe"]
        if recipe==MODULAR:
            action.effects["modular_order"]=wm.tick
        elif action.args["count"]>1:
            from faiThink.skills.base import craft
            action=craft(wm,recipe,1,PID,"分批制作护盾或供电装置")
    return action
