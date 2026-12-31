"""Replace a group of verified lost tiles in reach without opening a supply trip."""
from collections import defaultdict
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.skills.base import place
from faiThink.skills.district import clear_of_fire
from faiThink.skills.placement import available,series


def patch(wm):
    from faiThink.plan.district import rebuilding
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.mem.get("cargo") or wm.mem.get("expedition") or wm.local.get("sortie")
            or wm.local.get("staging_raid") or wm.mode!="normal" or not bus.get("oil_connected")
            or not wm.complete or not wm.fresh("inv","view","world","self")
            or wm.me.get("remote_view") or wm.me.get("cursor") or wm.me.get("driving")
            or any(u[1]=="unit" and dist(wm.pos,u[2:4])<40 for u in wm.view.get("enemies",()))
            or wm.queued["gun-turret"] or wm.queued["flamethrower-turret"]):
        return
    items=("transport-belt","fast-transport-belt","inserter","fast-inserter",
           "long-handed-inserter","small-electric-pole","medium-electric-pole","pipe")
    stock=wm.stock
    best=None
    for pid in bus.get("jobs",()):
        p=wm.registry.projects[pid]
        if (p.get("owner")!="self" or not p.get("installed") or not rebuilding(p)
                or p["surface"]!=wm.surface or p.get("transport")!="belt" or p.get("freight")
                or not p.get("confirmed") or p.get("single_until",0)>wm.tick):
            continue
        groups=defaultdict(list)
        for r in p["parts"]:
            name=r["item"]
            if (name not in items or not stock[name] or dist(position(r),wm.pos)>10
                    or (key:=slot_key(wm.surface,position(r))) in wm.registry.owned
                    or p["confirmed"].get(key)!=name or r.get("type") or r.get("recipe")
                    or not available(wm,r,p)):
                continue
            fail=wm.mem["failures"].get(place(r,pid,"").key)
            if fail and wm.tick-fail["tick"]<wm.cfg["executor"]["avoid_ticks"]:
                continue
            groups[name].append(r)
        for name,rows in groups.items():
            candidates=clear_of_fire(wm,rows)
            if not candidates:
                continue
            # No walk, timber search, resupply, or blueprint changes allowed.
            # Underground ends and machines need the full paired/recipe checks.
            step=series(wm,p,candidates,candidates[0])
            if not step:
                if name not in ("pipe","medium-electric-pole","small-electric-pole","transport-belt"):
                    continue
                step=place(candidates[0],pid,"就近补回受损设施 "+name)
            score=len(step.args.get("marks",[None]))+(3 if name.endswith("-pole") else 0)
            if not best or score>best[0]:
                best=(score,step)
    return best[1] if best else None
