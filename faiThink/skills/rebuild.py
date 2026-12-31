"""Load one repair kit for several damaged districts during a visit to town."""
from collections import Counter
from math import dist

from faiThink.core.registry import contents,position,slot_key
from faiThink.plan.economy import hand_bill
from faiThink.skills.base import transfer
from faiThink.skills.logistics_self import builder_stack,pending_materials


def losses(wm):
    from faiThink.plan.district import rebuilding
    jobs=wm.mem["factory_bus"]["jobs"]
    return Counter(r["item"] for pid in jobs if (p:=wm.registry.projects.get(pid)) and rebuilding(p)
                   and p.get("owner")=="self" and p.get("transport")=="belt" and p["surface"]==wm.surface
                   for r in p["parts"] if (key:=slot_key(wm.surface,position(r))) in p.get("confirmed",{})
                   and key not in wm.registry.owned and key not in p.get("dry_slots",{}))


def requirements(wm,lost):
    # Include the gears and plates to hand-craft the balance if one of
    # the pickup belts was severed. No assumed deliveries from empty bins.
    orders=pending_materials(wm,lost)
    wanted=Counter()
    stock=wm.stock.copy()
    for item in ("transport-belt","inserter","electronic-circuit","iron-gear-wheel"):
        missing=hand_bill(orders,stock,wm.done,factory=(item,)).missing[item]
        ready=sum(contents(e)[item] for e in wm.registry.sources(wm.surface,item,wm.pos)
                  if wm.visible(e["pos"]) and e["project"] in ("bus-tools","builder-circuits"))
        if missing>=5 and ready:
            wanted[item]=min(ready,missing)
            stock[item]+=wanted[item]
    normal=hand_bill(orders,stock,wm.done)
    if normal.missing["wood"] and "electric-energy-distribution-1" in wm.done:
        poles=max(0,orders["small-electric-pole"]-stock["small-electric-pole"]-2*stock["wood"])
        orders["small-electric-pole"]-=poles
        orders["medium-electric-pole"]+=poles
        normal=hand_bill(orders,stock,wm.done)
    for item in ("iron-plate","copper-plate","steel-plate"):
        if n:=normal.missing[item]:
            wanted[item]=min(300,n)
    return wanted


def collect(wm,p):
    """During severe damage, take useful stock en route, never wait for it."""
    bus=wm.mem.get("factory_bus",{})
    if (not bus or "blue" not in bus.get("stages",{}) or wm.surface!="nauvis"
            or wm.players or wm.mem.get("shared") or wm.me.get("remote_view") or wm.mem.get("cargo")
            or wm.mem.get("expedition") or wm.queued or not wm.complete
            or not wm.fresh("self","inv","world","view") or dist(wm.pos,wm.local["base"])>96
            or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]+8
            or wm.tick<bus.get("repair_loaded",0) or wm.tick<bus.get("kit_check",0)
            or any(e[1]=="unit" and dist(e[2:4],wm.pos)<36 for e in wm.view.get("enemies",()))):
        return
    need=losses(wm)
    if sum(need.values())<35:
        return
    start=bus.get("repair_loading",wm.tick)
    if 0<=wm.tick-start<3600:
        options=[]
        for item,n in requirements(wm,need).items():
            for e in wm.registry.sources(wm.surface,item,wm.pos):
                gap=dist(wm.pos,e["pos"])
                if gap>36 or not wm.visible(e["pos"]):
                    continue
                row=wm.at(e["pos"],e["name"])
                if not wm.registry.owns(wm.surface,row):
                    continue
                volume=contents(row)[item]+contents(row,"output")[item]
                if volume<min(n,20) or n<5:
                    continue
                amount=min(volume,max(n,100))
                # A repair kit can use the tail of the stack. Avoid dozens
                # of one-item return clicks at a capped builder chest.
                amount=builder_stack(wm,p["id"],e,item,amount)
                step=transfer(wm,"take",row,item,amount,p["id"],"合并领取多处抢修材料 "+item)
                if wm.tick-wm.mem.get("failures",{}).get(step.key,{}).get("tick",-99999)<3600:
                    continue
                options.append((gap-.12*min(amount,n,100),row["unit"],step))
        if options:
            bus.setdefault("repair_loading",wm.tick)
            return min(options,key=lambda x:x[:2])[2]
        if "repair_loading" not in bus:
            # Outside the workshop there was nothing to collect. Look
            # again the next time a stocked bin is actually in reach.
            bus["kit_check"]=wm.tick+240
            return
    bus.pop("repair_loading",None)
    bus["repair_loaded"]=wm.tick+7200


def quarry_order(wm,project,need):
    """Mine the stone for other broken furnaces on this same visit."""
    bus=wm.mem.get("factory_bus",{})
    if ("blue" not in bus.get("stages",{}) or project not in bus["jobs"]
            or wm.surface!="nauvis" or wm.players or wm.mem.get("shared")):
        return need
    lot=losses(wm)
    extra=hand_bill(pending_materials(wm,lot),wm.stock,wm.done).missing["stone"]
    return max(need,min(extra,30))
