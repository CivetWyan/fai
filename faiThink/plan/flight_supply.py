"""Locate verified launch takeoffs independently of the health of the entire bus."""
from math import dist
from faiThink.plan.economy import hand_bill
from faiThink.plan.supply_chain import missing
from faiThink.planners.industry_bus import CPU,LDS,ELECTRIC,FLOOR,FRAME

LABEL={LDS:"低密度",ELECTRIC:"电动机",CPU:"蓝板",FLOOR:"地基",FRAME:"机器人框架"}


def outages(wm,cargo=None):
    """Bound repairs to previously built and confirmed private takeoffs.
    A small residual order can finish by hand while its parent line is repaired."""
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.me.get("remote_view") or wm.players
            or wm.mem.get("shared") or wm.mem.get("cargo") or wm.mem.get("expedition")
            or not wm.complete or not wm.fresh("self","view","world","inv")):
        return []
    needs=None
    if cargo is not None:
        from faiThink.skills.logistics_self import pending_materials
        rest=pending_materials(wm,cargo) if wm.queued else cargo
        needs=hand_bill(rest,wm.stock,wm.done,factory=set(LABEL)).missing
    choices=[]
    for item in LABEL:
        if needs is not None and (not needs[item] or item==FLOOR and needs[item]<6):
            continue
        p=wm.registry.projects.get("bus-pickup-"+item,{})
        if (p.get("surface")!=wm.surface or p.get("owner")!="self" or p.get("kind")!="pickup"
                or p.get("transport")!="belt" or not p.get("installed") or not p.get("bins",{}).get(item)
                or p.get("status") in ("retired","abandoned") or wm.tick<p.get("takeoff_retry",0)):
            continue
        q=p["bins"][item]["pos"]
        if (not q or any(dist(q,n["pos"])<55 for n in wm.local.get("nests",{}).values())
                or any(e[1]=="unit" and dist(q,e[2:4])<35 for e in wm.view.get("enemies",()))):
            continue
        n=len(missing(wm,p))
        if not n and p.get("status") in ("installed","running"):
            continue
        choices.append((dist(wm.pos,q),item,n))
    return sorted(choices)


def for_manifest(wm,cargo):
    """Show the model which of the damaged outlets block this specific load."""
    if not cargo:
        return []
    from faiThink.skills.logistics_self import pending_materials
    left=pending_materials(wm,cargo) if wm.queued else cargo
    bill=hand_bill(left,wm.stock,wm.done,factory=set(LABEL))
    need=bill.missing
    on_foot=portable(wm,cargo)
    # For this load there is no alternative to the lubricant recipe.
    return [(d,item,n,need[item]) for d,item,n in sorted(outages(wm,cargo),
            key=lambda a:(a[1]!=ELECTRIC,a[1]==FLOOR,a[0])) if item not in on_foot]


def restore(wm,item):
    from faiThink.plan.director import observed_shift
    from faiThink.plan.space_program import materials
    if (item not in LABEL or not observed_shift(wm) or wm.me.get("health",0)<.8*wm.me.get("max_health",250)
            or wm.me.get("cursor") or wm.frames["inv"].get("cursor_bp") or wm.frames["inv"].get("opened")
            or wm.local.get("sortie") or wm.local.get("staging_raid") or wm.me.get("driving") or not wm.alive
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<38 for e in wm.view.get("enemies",()))):
        return
    p=wm.registry.projects.get("bus-pickup-"+item,{})
    if not any(k==item for _,k,_ in outages(wm)):
        return
    ok,action=materials(wm,item)
    if not action and not ok and not wm.queued and p.get("status") not in ("installed","running"):
        p["takeoff_retry"]=wm.tick+1800
    return action


def selected(wm):
    target=getattr(wm,"takeoff_target",None)
    if target and "stores" in getattr(wm,"commanded",()) and not wm.mem.get("decision_stop"):
        return restore(wm,target)


def portable(wm,remaining):
    """Skip a dry outlet only for a small, hand-craftable balance.
    An old mark of a destroyed assembler by itself does not prove a dry line.
    """
    if ("launch" not in getattr(wm,"commanded",()) or wm.mem.get("decision_stop")
            or wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or wm.mem.get("goal")!="auto" or not wm.complete or not wm.fresh("self","world","view","inv")):
        return set()
    from faiThink.config import prototypes
    from faiThink.core.registry import contents,slot_key,position
    from faiThink.plan.economy import by_hand
    from faiThink.skills.logistics_self import pending_materials
    items=set()
    for item,n in (pending_materials(wm,remaining)-wm.stock).items():
        if (n>20 or not by_hand(prototypes()["recipes"].get(item))
                or not (p:=wm.registry.projects.get("bus-"+item))
                or p.get("owner")!="self" or p.get("surface")!=wm.surface or not p.get("installed")
                or p.get("transport")!="belt" or not p.get("missing_units")):
            continue
        line=[r for r in p["parts"] if r["item"].startswith("assembling-machine-")]
        if not line or any(slot_key(wm.surface,position(r)) not in p["missing_units"] for r in line):
            continue
        if any(contents(e)[item] or contents(e,"output")[item]
               for e in wm.registry.sources(wm.surface,item,wm.pos)):
            continue
        items.add(item)
    return items
