"""Use surplus launch components for personal equipment between construction trips."""
from math import dist

from faiThink.core.registry import contents
from faiThink.skills.automation import (SUIT,LEGS,PANEL,BATTERY,SHIELD,armor,devices,travel_plan,allowed_cell)
from faiThink.skills.base import Step
from faiThink.skills.batch import available
from faiThink.skills.logistics_self import supply,workshop_bill


def funded(wm,item,count):
    """Only start a purchase if all dependencies exist in the pack or a known output."""
    from faiThink.config import prototypes
    from faiThink.skills.launch import STARTER
    target={item:count}
    silo=wm.registry.projects.get("silo-1",{})
    # Leave enough processors and steel for a first launch. Count these
    # in the affordability check only, never in the suit's shopping list.
    if (silo.get("transport")=="belt" and silo.get("installed")
            and not any(d.get("first") for d in silo.get("departures",()))
            and not (wm.stock[STARTER] or wm.queued[STARTER] or silo.get("staged_starter"))):
        needed={v["name"] for v in prototypes()["recipes"][item]["ingredients"]}
        for v in prototypes()["recipes"][STARTER]["ingredients"]:
            if v["name"] in needed:
                target[v["name"]]=v["amount"]
    bill=workshop_bill(wm,target)
    if bill.locked:
        return False
    for ingredient,n in bill.missing.items():
        have=0
        for e in wm.registry.sources(wm.surface,ingredient,wm.pos):
            p=wm.registry.projects.get(e["project"],{})
            if (p.get("owner")=="self" and p.get("transport")=="belt"
                    and p.get("bins",{}).get(ingredient,{}).get("pos")==e["pos"]
                    and 0<=wm.tick-e["last"]<36000):
                have+=contents(e)[ingredient]
        if have<n:
            return False
    return True


def workshop_range(wm):
    """Do not recall a shopper at the town boundary just before the depot."""
    home=wm.local["base"]
    if dist(wm.pos,home)<=125:
        return True
    job=wm.mem.get("active_job",{})
    if (job.get("name")!="mobility" or not 0<=wm.tick-job.get("at",0)<2700
            or dist(wm.pos,home)>170):
        return False
    return any(p.get("owner")=="self" and p.get("surface")==wm.surface and p.get("transport")=="belt"
               and p.get("status") in ("running","installed") and p.get("bins")
               and any(item in ("electric-engine-unit","processing-unit","steel-plate")
                       and dist(wm.pos,slot["pos"])<50 for item,slot in p["bins"].items())
               for p in wm.registry.projects.values())


def wear(wm):
    """Equip the paid armour even when the fitting bench is outside town."""
    if (wm.surface=="nauvis" and wm.mem.get("goal")=="auto" and not wm.players and not wm.mem.get("shared")
            and not wm.me.get("remote_view") and not wm.me.get("driving") and not wm.me.get("cursor")
            and wm.mode=="normal" and wm.complete and wm.fresh("inv","self","view")
            and not wm.mem.get("corpse") and not wm.mem.get("cargo") and not wm.mem.get("expedition")
            and not wm.frames.get("inv",{}).get("opened") and wm.mem.get("power_suit_order")
            and wm.stock[SUIT] and wm.frames["inv"]["main"].get("free",0)>1
            and armor(wm) in ("light-armor","heavy-armor","modular-armor")
            and armor(wm)==wm.mem.get("issued_suit")==wm.mem.get("equipped_by_ai")
            and not any(u[1]=="unit" and dist(wm.pos,u[2:4])<38 for u in wm.view.get("enemies",()))):
        return Step("equip_armor",dict(item=SUIT),dict(kind="equipped",slot="armor"),
                    "mobility","穿戴自制动力护甲",effects=dict(equipped_by_ai=SUIT,issued_suit=SUIT))


def prepare(wm):
    from faiThink.plan.progress import safe_shift,survey_in_progress
    bus=wm.mem.get("factory_bus",{})
    if (not bus.get("oil_connected") or wm.mem.get("goal")!="auto" or wm.me.get("cursor")
            or wm.queued or wm.mem.get("corpse") or wm.me.get("driving")
            or not safe_shift(wm,bus) or survey_in_progress(bus) or not workshop_range(wm)
            or wm.frames["inv"]["main"].get("free",0)<6 or not available(wm,SUIT)):
        return
    suit=armor(wm)
    pid="mobility"
    if suit and wm.mem.get("equipped_by_ai")!=suit:
        return
    if suit!=SUIT:
        if suit not in ("light-armor","heavy-armor","modular-armor") or wm.mem.get("issued_suit")!=suit:
            return
        if wm.stock[SUIT]:
            return wear(wm)
        if not funded(wm,SUIT,1):
            return
        action=supply(wm,{SUIT:1},pid)[1]
        if action and action.name=="craft" and action.args["recipe"]==SUIT:
            action.effects["power_suit_order"]=wm.tick
        return action
    if wm.mem.get("issued_suit")!=SUIT:
        return
    placed=devices(wm)
    plan=travel_plan(wm)
    for n,row in enumerate(plan):
        item,x,y=row
        args=dict(item=item,x=x,y=y)
        if placed.get((x,y))==item or not available(wm,item):
            continue
        if not allowed_cell(wm,args):
            continue
        if wm.stock[item]:
            return Step("put_equipment",args,dict(kind="grid",pos=[x,y]),pid,"安装远行装备 "+item)
        if item==LEGS and (BATTERY not in placed.values() or list(placed.values()).count(PANEL)<8):
            continue
        if item==SHIELD and PANEL not in placed.values():
            continue
        batch=2 if item==PANEL and n+1<len(plan) and plan[n+1][0]==PANEL else 1
        if funded(wm,item,batch):
            return supply(wm,{item:batch},pid)[1]
        if item==PANEL:
            return


def job(wm):
    from faiThink.plan.scheduler import Job
    sites=wm.registry.projects
    # Do not spend the 200 processors and motors committed to the launch silo.
    silo=sites.get("silo-1",{})
    if (not silo.get("installed") or silo.get("surface")!="nauvis" or silo.get("owner")!="self"
            or wm.mem.get("expedition") or wm.mem.get("parcel") or wm.mem.get("cargo")
            or wm.mem.get("shared") or wm.players or wm.mem.get("goal")!="auto" or wm.surface!="nauvis"
            or wm.mem.get("staging") or silo.get("packing") or wm.frames.get("inv",{}).get("opened")):
        return
    prev=wm.mem.get("active_job",{})
    ongoing=prev.get("name")=="mobility" and 0<=wm.tick-prev.get("at",0)<2700
    if not ongoing and (wm.tick-silo["installed"])%10800>=4200:
        return
    # After repeated losses finish the protection order in its bounded
    # window. Its bill still leaves a complete first launch in reserve.
    exposure=len(wm.mem.get("deaths",()))>=2 and "space-platform-foundation" in wm.mem.get("factory_bus",{}).get("stages",{})
    priority=(727 if ongoing else 726) if exposure else (725 if ongoing else 723)
    return Job("mobility",priority,lambda:prepare(wm))
