"""Measure conveyor-fed science at identified crafters. Never count labs or buffers as production."""
from faiThink.core.registry import position
from faiThink.config import prototypes


def clear_sample(p):
    for key in ("started","baseline","windows","rates","meter_unit","meter_counts","meter_at"):
        p.pop(key,None)
    if p["status"]=="running":
        p["status"]="commissioning"


def sample(wm,p):
    if (not wm.complete or not wm.fresh("view") or p["surface"]!=wm.surface or
            p.get("owner")!="self" or p["status"] not in ("installed","commissioning","running")):
        return
    tick=wm.view["t"]
    if tick<=p.get("meter_at",-1):
        return
    identities,counts=[],[]
    for pos in p["meters"]:
        if not wm.visible(pos):
            return
        row=wm.at(pos)
        if (not wm.registry.owns(wm.surface,row) or not row.get("unit") or row.get("deconstruct")
                or row.get("recipe")!=p["product"]):
            clear_sample(p)
            return
        value=row.get("products_finished")
        if not isinstance(value,int) or value<0:
            return
        identities.append(row["unit"])
        counts.append(value)
    if not identities or len(set(identities))!=len(identities):
        return
    if (p.get("meter_unit",identities)!=identities
            or any(a<b for a,b in zip(counts,p.get("meter_counts",[])))):
        clear_sample(p)
    # Blue, purple and yellow recipes yield multiple packs per craft.
    recipe=prototypes()["recipes"].get(p["product"],{})
    results=[r for r in recipe.get("results",[]) if r["name"]==p["product"]]
    if not results or any(r.get("probability",1)!=1 or not r.get("amount") for r in results):
        return
    units=sum(r["amount"] for r in results)
    p.update(meter_counts=counts,meter_at=tick,meter_unit=identities)
    if sum(counts)>0:
        p.setdefault("started",tick)
        p.setdefault("produced_tick",tick)
        wm.registry.sample(p,wm.cfg["factory"],tick,sum(counts)*units,identities)


def observed_machines(wm,p):
    """The currently visible working drill/smelter must belong to this district."""
    for r in p["parts"]:
        e=wm.at(position(r),r["item"])
        if wm.registry.owns(wm.surface,e) and e.get("status")=="working":
            yield e
