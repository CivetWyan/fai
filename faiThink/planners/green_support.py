"""Relieve a measured iron shortage in the existing green science line."""
from math import dist

from faiThink.core.registry import contents, position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.branches import connect, foundation, tech_for
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_blocks import BELT, IRON, GREEN, Block, tile, turn
from faiThink.planners.bus_layout import ground
from faiThink.planners.industry_bus import elbow_tap, side_tap
from faiThink.skills.base import direction

STAGE="green-iron-feed"
ARMS="green-inserter-feed"
CIRCUITS="green-circuit-feed"
BELTS="green-belt-feed"
RECIPES={STAGE:"iron-gear-wheel",ARMS:"inserter",CIRCUITS:"electronic-circuit",BELTS:"transport-belt"}
SAMPLES={STAGE:"green_feed",ARMS:"green_arms",CIRCUITS:"green_circuits",BELTS:"green_belts"}
PREVIOUS={ARMS:STAGE,CIRCUITS:ARMS,BELTS:CIRCUITS}
SHOP="bus-"+GREEN
DONOR="bus-second-link-second-iron-plate-iron-plate"


def endpoints(wm,stage=STAGE):
    return [position(r) for key in (SHOP,DONOR)
            for r in wm.registry.projects.get(key,{}).get("parts",())
            if r.get("recipe")==RECIPES[stage] or (key==DONOR and r.get("material")==IRON)]


def observe(wm,bus):
    """Count different readings, not control cycles or old offscreen machines."""
    stage=next((k for k in RECIPES if k not in bus.get("stages",{})),BELTS)
    if (stage in bus.get("stages",{}) or "blue" not in bus.get("stages",{})
            or wm.players or wm.mem.get("shared") or wm.surface!="nauvis"
            or not wm.complete or not wm.fresh("view","world")):
        return
    if stage!=STAGE and not installed(wm,bus,stage):
        return
    state=bus.setdefault(SAMPLES[stage],{})
    if state.get("due") or wm.tick-state.get("checked",-600)<145:
        return
    state["checked"]=wm.tick
    machines=[e for e in wm.registry.local(wm.surface) if e["project"]==SHOP
              and e.get("recipe")==RECIPES[stage] and wm.tick-e["last"]<120]
    if not machines:
        return
    need=2 if stage==STAGE else 1
    if stage in (CIRCUITS,BELTS):
        # Only a backed-up donor can afford another consumer.
        backed=any(e["project"] in bus["stages"][PREVIOUS[stage]]
                   and e.get("status")=="waiting_for_space_in_destination" and wm.tick-e["last"]<120
                   for e in wm.registry.local(wm.surface,"fast-inserter"))
        other,n=("copper-cable",3) if stage==CIRCUITS else ("iron-gear-wheel",1)
        if not backed or any(contents(e,"input")[other]<n for e in machines):
            state["samples"]=0
            return
    if stage==ARMS and any(not all(contents(e,"input")[item] for item in ("iron-gear-wheel","electronic-circuit"))
                           for e in machines):
        state["samples"]=0
        return
    if not all(e.get("status")=="item_ingredient_shortage" and contents(e,"input")[IRON]<need for e in machines):
        if any(e.get("status")=="full_output" or contents(e,"input")[IRON]>=need for e in machines):
            state["samples"]=0
        return
    labs=[e for e in wm.registry.local(wm.surface,"lab") if e["project"]=="bus-chemical-labs"
          and wm.tick-e["last"]<120]
    if len(labs)<3:
        return
    hungry=sum(e.get("status")=="missing_science_packs" and contents(e,"input")["chemical-science-pack"]
               and contents(e,"input")["automation-science-pack"] and not contents(e,"input")[GREEN] for e in labs)
    if hungry<3 or hungry*2<len(labs):
        state["samples"]=0
        return
    if wm.tick-state.get("sample",0)>1800:
        state["samples"]=0
    state.update(sample=wm.tick,samples=state.get("samples",0)+1)
    if state["samples"]>=3:
        state["due"]=wm.tick


def installed(wm,bus,stage=ARMS):
    first=bus["stages"].get(PREVIOUS.get(stage,STAGE))
    return bool(first and all(wm.registry.projects.get(k,{}).get("status") in ("installed","running")
                              for k in first))


def due(wm,stage=STAGE):
    bus=wm.mem["factory_bus"]
    return (bus.get(SAMPLES[stage],{}).get("due") and stage not in bus["stages"]
            and (stage==STAGE or installed(wm,bus,stage))
            and bus.get("survey",{}).get(stage,0)<3 and not wm.players and not wm.mem.get("shared")
            and "fast-inserter" in wm.done and all(wm.registry.projects.get(key,{}).get("status")
                in ("installed","running","commissioning") for key in (SHOP,DONOR,"bus-second-iron-plate")))


def paid_link(wm):
    """Finish a short, already surveyed iron tap during a prolonged repair campaign."""
    from collections import Counter
    from faiThink.core.registry import slot_key
    from faiThink.plan.economy import hand_bill
    from faiThink.skills.logistics_self import pending_materials
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or not wm.complete
            or wm.me.get("remote_view") or wm.mem.get("expedition") or wm.mem.get("cargo")
            or not wm.fresh("view","world","inv") or dist(wm.pos,wm.local["base"])>115):
        return []
    for stage in RECIPES:
        keys=bus.get("stages",{}).get(stage,())
        if not keys or not bus.get(SAMPLES[stage],{}).get("due"):
            continue
        if stage!=STAGE and not installed(wm,bus,stage):
            continue
        projects=wm.registry.projects
        work=[k for k in keys if projects.get(k,{}).get("status") in ("planned","building","degraded")]
        if not work or any(projects[k].get("owner")!="self" or projects[k].get("transport")!="belt"
                           or projects[k].get("surface")!=wm.surface for k in work):
            continue
        missing=[r for k in work for r in projects[k]["parts"]
                 if slot_key(wm.surface,position(r)) not in wm.registry.owned]
        if len(missing)>18 or any(dist(wm.pos,position(r))>105 for r in missing):
            continue
        bill=hand_bill(pending_materials(wm,Counter(r["item"] for r in missing)),wm.stock,wm.done)
        if not bill.missing and not bill.locked and bill.seconds<=12:
            return work
    return []


def local_repair(wm,damaged):
    """Use a visit to the gear shop even during secondary district repairs."""
    return (wm.surface=="nauvis" and not wm.players and not wm.mem.get("shared")
            and not wm.me.get("remote_view") and not wm.mem.get("expedition")
            and dist(wm.pos,wm.local["base"])<115 and all(p["id"].startswith(
                ("bus-second-copper-","bus-second-link-second-copper-","bus-regional-station",
                 "bus-second-link-smelter-coal-b-", "bus-"+STAGE+"-", "bus-"+ARMS+"-", "bus-"+CIRCUITS+"-")) for p in damaged))


def direct_intake(wm,machines,points,land,base,root,stage):
    """Use an open reach across a corner before adding a parallel belt."""
    from faiThink.skills.base import DELTAS,footprint,part
    from faiThink.skills.batch import available
    from faiThink.planners.site_select import Site
    site=Site(wm)
    poles=[position(r) for r in base.rows if r["item"]=="small-electric-pole"
           and wm.registry.owns(wm.surface,wm.at(position(r),r["item"]))]
    cells=set()
    for r in machines:
        entity=wm.at(position(r))
        if (entity and wm.registry.owns(wm.surface,entity) and entity.get("recipe")==RECIPES[stage]
                and entity["name"].startswith("assembling-machine-")):
            cells.update(footprint(r))
    for item,reach in (("inserter",1),("long-handed-inserter",2)):
        if not available(wm,item):
            continue
        for x,y in sorted(points):
            for face,(dx,dy) in DELTAS.items():
                a,b=x-dx*reach,y-dy*reach
                if (a-dx*reach,b-dy*reach) not in cells or (a,b) not in land:
                    continue
                row=part(item,a+.5,b+.5,face)
                if (not any(max(abs(a+.5-i),abs(b+.5-j))<=2 for i,j in poles)
                        or not site.fits([row])):
                    continue
                block=Block(stage+"-intake",[row])
                if not audit([base,block],root)["issues"]:
                    return [block],[]
    raise ValueError("余料带与目标工位之间没有可直接取料的空位")


def bypass(wm,stage=STAGE):
    """Trace the exact iron belt serving the starved assembly machine."""
    from faiThink.plan.feed_repair import access
    fb=FaiBuild()
    land,_,_=ground(wm)
    base=foundation(wm)
    root=wm.registry.projects.get("steam-1",{}).get("pole")
    report=audit([base],root)
    if report["issues"]:
        raise ValueError(report["issues"][0])
    single={tile(position(r)) for r,kind in zip(base.rows,report["materials"])
            if r["item"]==BELT and kind==[IRON]}
    def live(key):
        for r in wm.registry.projects[key]["parts"]:
            pos=position(r)
            if r["item"]!=BELT or tile(pos) not in single or not wm.visible(pos):
                continue
            e=wm.at(pos,BELT)
            if wm.registry.owns(wm.surface,e) and e.get("dir")==direction(r["direction"]):
                yield r
    donors=wm.mem["factory_bus"]["stages"][PREVIOUS[stage]] if stage in (CIRCUITS,BELTS) else [DONOR]
    points=[tile(position(r)) for key in donors for r in live(key)]
    from faiThink.skills.base import DELTAS, footprint
    machines=[r for r in wm.registry.projects[SHOP]["parts"] if r.get("recipe")==RECIPES[stage]]
    if not points or not machines:
        raise ValueError("尚未看清第二路铁板带和绿瓶工位")
    if stage==BELTS:
        return direct_intake(wm,machines,points,land,base,root,stage)
    targets=set().union(*(footprint(r) for r in machines))
    # A long arm can pick up four tiles from the machine centre.
    feeds=set()
    for r in wm.registry.projects[SHOP]["parts"]:
        if r["item"] not in ("inserter","fast-inserter","long-handed-inserter"):
            continue
        length=2 if r["item"]=="long-handed-inserter" else 1
        x,y=tile(position(r))
        u,v=DELTAS[r["direction"]]
        if (x-u*length,y-v*length) in targets:
            feeds.add((x+u*length,y+v*length))
    rows=list(live(SHOP))
    cells={tile(position(r)):r for r in rows}
    def reaches_input(pos):
        seen=set()
        while pos in cells and pos not in seen:
            seen.add(pos)
            if pos in feeds:
                return True
            dx,dy=DELTAS[cells[pos]["direction"]]
            pos=pos[0]+dx,pos[1]+dy
        return False
    ends=[r for t,r in cells.items() if reaches_input(t)]
    # Try the actual intake before routing around its previous bends.
    def score(row):
        return (stage==CIRCUITS and row[:2] not in feeds,min(dist(row[:2],q) for q in points))
    choices=sorted(access(ends,land,2),key=score)
    poles=[position(r) for r in base.rows if r["item"]=="small-electric-pole"]
    last="没有可补入铁板的绿瓶工位入口"
    for i,(x,y,face,u,v) in enumerate(choices[:16]):
        target=Block({STAGE:"gear-feed",ARMS:"arm-feed",CIRCUITS:"circuit-feed"}[stage])
        target.port("input",IRON,x,y,turn(face,2),120 if stage==STAGE else 45)
        try:
            tap=(elbow_tap if stage==CIRCUITS else side_tap)(stage,IRON,points,(x+u,y+v),land,poles,i%3)
            if not tap:
                continue
            made,edges=connect(wm,fb,tech_for(wm),land,[tap],target.ports,[(tap.key,target.key,IRON)],stage)
            if sum(len(b.rows) for b in made)<=(32 if stage==CIRCUITS else 96):
                return made,edges
        except ValueError as exc:
            last=str(exc)
    raise ValueError(last)
