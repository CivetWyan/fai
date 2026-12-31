"""Use the observed wells together and keep an exit open toward home."""
from math import dist

from faiThink.core.registry import position
from faiThink.planners.branches import tech_for
from faiThink.planners.bus_blocks import simplify
from faiThink.planners.fluids import avoid_mixing, tile
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, footprint, part
from faiThink.skills.gather import safe_route


def field(wm, fb, source, target, demand=3600, *, minimum=2):
    """Return a feasible cluster. Capacity is a forecast, never proof of flow."""
    site = Site(wm)
    blocked, _ = avoid_mixing(site, [])
    area = fb._call("resource_site", "site", wm.view)
    wells = next((p for p in area["resources"] if p["name"] == "crude-oil"), None)
    if not wells:
        return
    safe = safe_route(wm, "crude-oil")
    wells["tiles"] = [[x,y,n] for x,y,n in wells["tiles"]
                      if dist((x+.5,y+.5),target) <= 30
                      and safe([x+.5,y+.5]) and site.fits([part("pumpjack", x+.5, y+.5)])]
    if len(wells["tiles"]) < minimum:
        return
    from faiThink.planners.fields import oil_rating
    # Size the common header for the whole safe cluster. Compare delivery
    # against the actual refinery load separately, including oil decline.
    whole=max(demand,oil_rating(fb,wells["tiles"]))
    ox, oy = area["origin"]
    area["rows"] = ["".join("#" if c == "." and
                    ((ox+i,oy+j) in blocked or not site.free((ox+i,oy+j))) else c
                    for i,c in enumerate(row)) for j,row in enumerate(area["rows"])]
    home = wm.local["base"]
    flows=sorted(DELTAS, key=lambda k:dist(home, [a+b for a,b in zip(target,DELTAS[k])]))
    options=[(rate,flow) for rate in dict.fromkeys((whole,demand)) for flow in flows]
    for rate,flow in options:
        try:
            plan = fb._call("extraction", "design", planet=wm.surface, item="crude-oil",
                            per_min=rate, area=area, researched=tech_for(wm),
                            horizon_min=60, flow=flow)
            if not plan["validation"]["ok"] or plan["extraction"]["machine_count"] < minimum:
                continue
            port = plan["design"]["ports"][0]
            rows = [simplify(r,"oil-field") for r in plan["design"]["place"]]
            if not site.fits(rows) or not site.free(tile(port["feed_from"])):
                continue
            for row in rows:
                if row["item"] == "pipe":
                    row["fluid"] = "crude-oil"
            pumps = [r for r in rows if r["item"] == "pumpjack"]
            electrify(wm, rows, pumps, source)
            if any(tile(port["feed_from"]) in footprint(r) for r in rows) or not site.fits(rows):
                continue
            points = sorted(map(position,pumps),key=lambda q:dist(q,target))
            rates = {k:plan["extraction"][k] for k in ("peak_per_min","floor_per_min",
                     "horizon_per_min","horizon_min","machine_count","capacity_ok","horizon_ok")}
            rates.update(capacity_ok=rates["peak_per_min"]>=demand,
                         horizon_ok=rates["horizon_per_min"]>=demand,
                         surveyed_wells=len(wells["tiles"]),requested_per_min=demand)
            return rows, dict(drill=points[0], wells=points, tap=list(port["pipe"]),
                              forecast=rates, transport="pipe", label="联合采油站")
        except ValueError:
            continue


def inlet(wm):
    """All passive pipe segments up to the first booster share one extent limit."""
    from faiThink.planners.oil_route import PIPES
    old=wm.registry.projects["well-1"]
    rows=list(old["parts"])
    for pid in wm.mem["factory_bus"].get("oil_segments",()):
        segment=wm.registry.projects[pid]
        if segment.get("booster"):
            break
        rows.extend(segment["parts"])
    return [r for r in rows if r["item"] in PIPES]


def infill(wm, demand):
    """Add a second cluster on an existing field without changing any live pipe."""
    from faiThink.io.faibuild import FaiBuild
    from faiThink.planners.fluids import link
    from faiThink.planners.oil_route import audit, OIL, PIPES
    from faiThink.skills.electric import nearest_pole
    old=wm.registry.projects["well-1"]
    source=nearest_pole(wm,old["drill"])
    if not source or not wm.visible(source):
        return
    proposal=field(wm,FaiBuild(),source,old["drill"],demand=demand,minimum=1)
    if not proposal:
        return
    rows,info=proposal
    original=inlet(wm)
    pipes=[r for r in rows if r["item"] in PIPES]
    taps=[position(r) for r in original if r["item"]=="pipe" and wm.visible(position(r))]
    entry=info["tap"]
    site=Site(wm)
    allowed={tile(position(r)) for r in original+pipes}
    blocked,tunnels=avoid_mixing(site,rows,allow=allowed)
    tunnels.update(tile(position(r)) for r in original if r["item"]=="pipe-to-ground")
    choices=sorted((dist(position(r),end),position(r),end) for r in pipes if r["item"]=="pipe" for end in taps)
    best=None
    for gap,start,end in choices[:32]:
        if best and gap>=len(best[0])+1:
            break
        path=link(site,tile(start),tile(end),OIL,blocked,tunnels,buried=False,attached=True)
        if not path:
            continue
        branch=path[1:-1]
        if (best and len(best[0])<=len(branch)) or not Site(wm).fits(rows+branch):
            continue
        if audit(original+pipes+branch,old["tap"],entry):
            best=branch,end
    if best:
        info.update(label="补采已探明油井并接入现有原油干管",joins=best[1])
        return rows+best[0],info
