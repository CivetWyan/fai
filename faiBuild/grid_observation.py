"""Use the observed grid of each planned entity. Never credit neighbouring industry."""
from collections import Counter,defaultdict

import industry as I


def direction_mismatch(name,planned,actual):
    if actual is None:return False
    p=I.DIR.get(planned,planned)
    a=I.DIR.get(actual,actual)
    if p==a:return False
    # Factorio 2.1.26 two_direction_only prototypes. A placed south-facing
    # generator reports north. Other machinery may have asymmetric ports.
    if name in {"steam-turbine","steam-engine","storage-tank"} and a in I.DIR.values() and p in I.DIR.values():
        return (a-p)%8!=0
    return True


def filter_check(spec, actual):
    """Planned whitelist compared to explicit, player-visible inserter settings."""
    expected = spec.get("filters")
    if not expected or not actual or actual.get("ghost"):
        return None
    enabled, mode = actual.get("use_filters"), actual.get("filter_mode")
    filters = actual.get("filters")
    if filters == {}:  # helpers.table_to_json encodes an empty Lua table this way
        filters = []
    if not isinstance(filters, list) or not all(isinstance(item, str) for item in filters):
        filters = None
    if enabled is False:
        match = False
    elif enabled is True and mode in ("blacklist", "whitelist"):
        if mode == "whitelist" and filters is None:
            return None
        match = mode == "whitelist" and set(filters) == set(expected)
    else:
        return None
    return dict(match=match, expected=list(expected), actual=filters, enabled=enabled, mode=mode)


def standby(spec,status):
    if spec["item"]=="heating-tower" and status=="no_fuel" and spec.get("duty")=="organic_overflow":
        return "overflow_idle"
    if (spec.get("recipe")=="acid-neutralisation" and status in ("full_output","fluid_output_full","output_full")
            and spec.get("block","").split("#")[0]=="plant"):
        return "steam_reserve"
    if spec["item"]=="solar-panel" and status=="no_power":
        return "solar_idle"


def inspect(design,built):
    devices=defaultdict(Counter)
    by_time=defaultdict(set)
    poles=[]
    measured=0
    accumulators=[]
    for spec in design["place"]:
        point=spec["x"],spec["y"]
        observed=built.get(point)
        name=spec["item"]
        if not observed:
            if I.geo.etype(name)=="electric-pole":poles.append(None)
            continue
        if name=="accumulator" and isinstance(observed.get("energy"),(float,int)):
            accumulators.append(observed["energy"]/1e6)
        connected=observed.get("electric_net")
        is_pole=I.geo.etype(name)=="electric-pole"
        if is_pole:poles.append(connected)
        if type(connected)is not int or connected<=0:continue
        measured+=1
        devices[connected][spec.get("block")or "line"]+=1
        by_time[observed.get("observed_tick")].add(connected)
    # Numeric identities may change between captures as poles are added.
    # Separate ids are conclusive only within a common observation tick.
    different=any(len(parts)>1 for parts in by_time.values())
    seen=sum(type(k)is int and k>0 for k in poles)
    complete=bool(poles) and seen==len(poles) and len(by_time)==1
    if not devices:return {}
    state="separate" if different else "connected" if complete and len(devices)==1 else "partial"
    return dict(state=state,grids=[dict(id=k,counts=dict(d))for k,d in sorted(devices.items())],
                observed=measured,poles=len(poles),poles_with_id=seen,window_count=len(by_time),
                stored_mj=round(sum(accumulators),6)if accumulators else None,
                accumulators=len(accumulators))
