"""Fixed design ratings for surveyed fields, independent of live outage handling."""
import json
from functools import cache
from math import dist, floor

from faiThink.config import BUILD
from faiThink.core.registry import position, slot_key

DRILL="electric-mining-drill"


@cache
def facts():
    return json.loads((BUILD/"data"/"extraction.json").read_text(encoding="utf8"))


def drill_rate(ore):
    """Normal quality, before productivity bonuses. Not a production counter."""
    data=facts()
    resource=data["resources"].get(ore)
    if not resource or resource["category"] not in data["machines"][DRILL]["categories"]:
        return
    return 60*data["machines"][DRILL]["speed"]*resource["amount"]/resource["time"]


def oil_rating(fb,tiles):
    spec=facts()["resources"]["crude-oil"]
    return sum(fb._call("extraction","well_rates",spec,n,0,60)["now_per_min"] for x,y,n in tiles)


def stamp(p):
    """A damaged or depleted installation keeps its original nameplate."""
    if p.get("capacity") or p.get("owner")!="self" or p.get("surface")!="nauvis":
        return
    resource=p.get("resource")
    if p["kind"]=="belt-mine" and (speed:=drill_rate(resource)):
        points=[position(r) for r in p["parts"] if r["item"]==DRILL]
        peak=len(points)*speed
        unit="items/min"
    elif p["kind"]=="well" and resource=="crude-oil":
        points=[position(r) for r in p["parts"] if r["item"]=="pumpjack"]
        peak=p.get("forecast",{}).get("peak_per_min")
        unit="fluid/min"
    else:
        return
    if not points or peak is None:
        return
    center=[round(sum(axis)/len(points),1) for axis in zip(*points)]
    p["capacity"]=dict(resource=resource,center=center,machines=len(points),
                       nominal_per_min=round(peak,3),unit=unit,planned=p["created_tick"])


def primary_drill(r):
    """The first bank connects to the trunk. Numbered banks await a separate outlet."""
    return r["item"]==DRILL and "#ore-" not in r.get("ore_outlet","")


def split_rows(wm,p):
    """Only count drill rows feeding this route. A parked belt is not a supplier."""
    outlet=p.get("ore_source")
    if outlet:
        # A feeder built later contains only belts and poles. Its drills are
        # still owned by the original bank, even after the physical handoff.
        for key in p.get("source_projects",()):
            source=wm.registry.projects.get(key,{})
            if (source.get("surface")==wm.surface and source.get("owner")=="self"
                    and source.get("status") in ("running","installed")):
                for r in source["parts"]:
                    if r["item"]==DRILL and r.get("ore_outlet")==outlet:
                        yield source,r
        return
    for r in p["parts"]:
        if primary_drill(r):
            yield p,r


def outlets(wm,ore,minimum=30,*,target=None):
    """Read idle, commissioned rows from the registry before surveying another deposit."""
    bus=wm.mem["factory_bus"]
    for port in bus.get("spares",()):
        if (not port.get("ore_bank") or port["kind"]!="output" or port["item"]!=ore
                or port["feed_per_min"]<minimum or target and dist(target,port["belt"])>78):
            continue
        belt=wm.registry.owned.get(slot_key(wm.surface,port["belt"]),{})
        if belt.get("name")!="transport-belt" or belt.get("project") not in bus["jobs"]:
            continue
        providers=[]
        available=0
        for key in bus["jobs"]:
            p=wm.registry.projects[key]
            if (p.get("resource")!=ore or p.get("owner")!="self" or p["surface"]!=wm.surface
                    or p.get("status") not in ("running","installed")):
                continue
            for r in p["parts"]:
                if r["item"]!=DRILL or r.get("ore_outlet")!=port["block"]:
                    continue
                e=wm.registry.owned.get(slot_key(wm.surface,position(r)),{})
                if e.get("name")==DRILL and e.get("project")==key and e.get("status")!="no_minable_resources":
                    if key not in providers:
                        providers.append(key)
                    available+=drill_rate(ore)
        if available>=minimum:
            yield port,providers


def connect_receipt(project,edges):
    for e in edges:
        if e.get("source_projects"):
            project.update(ore_source=e["source"],source_projects=e["source_projects"])
            return


def register_fields(wm):
    bus=wm.mem.get("factory_bus")
    if not bus or wm.surface!="nauvis" or wm.players or wm.mem.get("shared"):
        return
    # Only new extraction orders can add to the nameplates. No machine
    # inventory, production readings or periodic surveys are required.
    count=len(bus.get("jobs",()))
    if bus.get("field_count")==count and ("well-1" not in wm.registry.projects or bus.get("rated_oil")):
        return
    for key in [*bus.get("jobs",()),"well-1"]:
        p=wm.registry.projects.get(key)
        if p and p.get("kind") in ("belt-mine","well"):
            stamp(p)
    bus["field_count"]=count
    bus["fields"]=ledger(wm.mem)
    if "well-1" in wm.registry.projects:
        bus["rated_oil"]=True


def ledger(memory):
    """Group nearby banks by resource. Report design only, never infer actual flow."""
    groups=[]
    for key,p in memory.get("projects",{}).items():
        cap=p.get("capacity")
        if (not isinstance(cap,dict) or "nominal_per_min" not in cap or p["status"]=="abandoned"
                or p.get("surface")!="nauvis" or p.get("owner")!="self"):
            continue
        neighbors=[(dist(g["center"],cap["center"]),i) for i,g in enumerate(groups)
                   if g["resource"]==cap["resource"] and dist(g["center"],cap["center"])<=42]
        if not neighbors:
            groups.append(dict(resource=cap["resource"],center=cap["center"],unit=cap["unit"],
                               machines=0,nominal_per_min=0,banks=[]))
            g=groups[-1]
        else:
            g=groups[min(neighbors)[1]]
        g["banks"].append(key)
        g["machines"]+=cap["machines"]
        g["nominal_per_min"]=round(g["nominal_per_min"]+cap["nominal_per_min"],3)
    return groups


def in_patch(area,ore,target):
    """Keep other minerals blocked and expand only the selected connected patch."""
    survey={(x,y):n for q in area["resources"] if q["name"]==ore for x,y,n in q["tiles"]}
    if not survey:
        return
    seed=min(survey,key=lambda p:dist(target,p))
    if dist(seed,target)>55:
        return
    patch={seed}
    pending=[seed]
    while pending:
        x,y=pending.pop()
        for i in (-1,0,1):
            for j in (-1,0,1):
                q=x+i,y+j
                if q in survey and q not in patch:
                    patch.add(q)
                    pending.append(q)
    others=[q for q in area["resources"] if q["name"]!=ore]
    values=[[x,y,survey[x,y]] for x,y in sorted(patch)]
    return dict(area,resources=[*others,dict(name=ore,tiles=values)],
                unknown_resources=[*area.get("unknown_resources",()),*map(list,sorted(survey.keys()-patch))])


def strips(fb,area,land,tech,ore,flow,key,minimum):
    """Fill parallel belts, subtracting the ore reach and access of every prior row."""
    from faiThink.planners.bus_blocks import extraction
    from faiThink.planners.bus_layout import space
    ox,oy=area["origin"]
    current=area
    banks=[]
    taken=set()
    while True:
        try:
            row=extraction(fb,current,tech,ore,900,minimum=minimum if not banks else 30,flow=flow)
        except ValueError:
            break
        points=[[floor(r["x"]),floor(r["y"]),2] for r in row.rows if r["item"]==DRILL]
        cells=space(row)
        if not points or cells&taken or not cells<=land:
            break
        # Independent ports must have distinct block names so faiBuild
        # can route one supplier without accidentally feeding its neighbour.
        row.key=key if not banks else f"{key}#ore-{len(banks)+1}"
        row.ports[0].update(block=row.key,ore_bank=key)
        for part in row.rows:
            part["ore_outlet"]=row.key
        banks.append(row)
        taken.update(cells)
        mask=["".join("#" if (ox+i,oy+j) in cells else c for i,c in enumerate(line))
              for j,line in enumerate(current["rows"])]
        current=dict(current,rows=mask,working_drills=[*current.get("working_drills",()),*points])
    return banks


def combine(banks):
    """One construction order, with one accessible output per extraction strip."""
    from faiThink.planners.bus_blocks import Block
    order=Block(banks[0].key,[r for bank in banks for r in bank.rows],
                [port for bank in banks for port in bank.ports])
    order.cells()
    return order


def field_options(fb,area,land,tech,ore,target,dest,minimum,key):
    """Compare orientations by usable ore coverage, then by main lane and haul."""
    from faiThink.skills.base import DELTAS
    deposit=in_patch(area,ore,target)
    if not deposit:
        return
    tiles={(x,y):n for q in deposit["resources"] if q["name"]==ore for x,y,n in q["tiles"]}
    plans=[]
    for flow in DELTAS:
        banks=strips(fb,deposit,land,tech,ore,flow,key,minimum)
        if not banks:
            continue
        covered=set()
        for bank in banks:
            for r in bank.rows:
                if r["item"]==DRILL:
                    x,y=floor(r["x"]),floor(r["y"])
                    covered.update((i,j) for i in range(x-2,x+3) for j in range(y-2,y+3))
        primary=banks[0].ports[0]
        value=sum(tiles.get(q,0) for q in covered)
        rank=(-value,-min(450,primary["feed_per_min"]),-sum(b.ports[0]["feed_per_min"] for b in banks),
              dist(primary["feed_from"],dest),len(banks))
        plans.append((rank,banks))
    for _,banks in sorted(plans,key=lambda entry:entry[0]):
        yield combine(banks)


def save_outlets(bus,blocks,edges):
    """Retain real unused belt positions when a crossfeed is folded into one job."""
    used={(e["source"],e["item"]) for e in edges}
    if used and bus.get("spares"):
        bus["spares"]=[q for q in bus["spares"] if (q["block"],q["item"]) not in used or q["kind"]!="output"]
    for block in blocks:
        for port in block.ports:
            if (port.get("ore_bank") and port["kind"]=="output" and (port["block"],port["item"]) not in used
                    and port not in bus.get("spares",())):
                bus.setdefault("spares",[]).append(port)


def reuse(wm,fb,tech,land,port,providers,ore,index,*,near=None,key=None,shared=None):
    """Plan a physical connection from an idle row to an existing, observed belt."""
    from faiThink.plan.feed_repair import access,live_belts
    from faiThink.planners.bus_blocks import Block,turn,tile
    from faiThink.planners.branches import connect
    if tile(port["feed_from"]) not in land:
        return
    targets=[]
    for x,y,face,u,v in access(live_belts(wm,ore,index),land,1):
        if near and dist(near,(x,y))>66:
            continue
        dst=Block("existing-inlet")
        dst.port("input",ore,x,y,turn(face,2),min(450,port["feed_per_min"]))
        targets.append(dst.ports[0])
    if key and targets and min(dist(port["feed_from"],d["feed_from"]) for d in targets)>=210:
        from faiThink.planners.branches import reserved_mine
        from faiThink.planners.rail_haul import haul
        bank=reserved_mine(wm,land,ore,300,key,outlet=port)
        if bank and (order:=haul(wm,fb,tech,land,bank,targets,ore,key,
                                   shared_with=shared["parent"] if shared else None)):
            made,edges=order
            edges[0].update(source=port["block"],source_projects=providers,mine_outlet=index)
            return made,edges
    if shared:
        return
    for dst in sorted(targets,key=lambda d:dist(port["feed_from"],d["feed_from"]))[:6]:
        try:
            made,edges=connect(wm,fb,tech,land,[],[port,dst],[(port["block"],dst["block"],ore)],"ore-feed")
        except ValueError:
            continue
        if not edges or not edges[0]["tiles"]:
            continue
        edges[0].update(source_projects=providers,mine_outlet=index)
        return made,edges
