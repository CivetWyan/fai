"""Find live downstream taps on partially starved smelting lines."""
from math import dist

from faiThink.core.registry import contents, position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.branches import connect, foundation, tech_for
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_blocks import BELT, IRON, Block, tile, turn
from faiThink.planners.bus_layout import ground
from faiThink.skills.arsenal import BLACK
from faiThink.skills.base import DELTAS, direction, footprint

STAGE="military-iron-feed"
BANKS=("bus-iron-plate","bus-second-iron-plate")
SHOP="bus-"+BLACK


def endpoints(wm):
    return [position(r) for key in (SHOP,BANKS[0]) for r in wm.registry.projects.get(key,{}).get("parts",())
            if r.get("recipe")=="grenade" or r["item"]==BELT]


def observe(wm,bus):
    stages=bus.get("stages",{})
    if (STAGE in stages or not stages.get(BLACK) or not wm.complete or not wm.fresh("view","world")
            or any(wm.registry.projects.get(k,{}).get("status") not in ("installed","running")
                   for k in stages[BLACK])):
        return
    state=bus.setdefault("grenade_iron",{})
    if wm.tick-state.get("checked",-180)<150:
        return
    state["checked"]=wm.tick
    machines=[e for e in wm.registry.local(wm.surface) if e["project"]==SHOP
              and e.get("recipe")=="grenade" and 0<=wm.tick-e["last"]<120]
    if not machines:
        return
    if not all(e.get("status")=="item_ingredient_shortage" and contents(e,"input")[IRON]<5
               and contents(e,"input")["coal"]>=10 for e in machines):
        state.clear()
        return
    stamp=min(e["last"] for e in machines)
    produced=sum(e.get("products_finished",0) for e in machines)
    if produced!=state.get("made") or stamp-state.get("last",0)>1800:
        state.update(start=stamp,made=produced,samples=0)
        state.pop("due",None)
    if stamp>state.get("last",0):
        state.update(last=stamp,samples=state["samples"]+1)
    if stamp-state["start"]>=540 and state["samples"]>=3:
        state.setdefault("due",stamp)


def due(wm):
    bus=wm.mem["factory_bus"]
    return (bus.get("grenade_iron",{}).get("due") and BLACK in bus["stages"]
            and STAGE not in bus["stages"] and bus.get("survey",{}).get(STAGE,0)<4)


def live_rows(wm,key):
    for r in wm.registry.projects.get(key,{}).get("parts",()):
        pos=position(r)
        if not wm.visible(pos):
            continue
        e=wm.at(pos,r["item"])
        if wm.registry.owns(wm.surface,e) and (r["item"].endswith("-furnace")
                                              or e.get("dir")==direction(r["direction"])):
            yield r


def downstream(wm,key,item):
    """Count proven upstream furnaces per belt. End each trace at a gap, junction or unknown tile."""
    rows=list(live_rows(wm,key))
    furnaces={}
    for r in rows:
        if r["item"].endswith("-furnace"):
            e=wm.at(position(r),r["item"])
            if e.get("recipe")==item and (e.get("status")=="working" or contents(e,"output")[item]):
                furnaces.update(dict.fromkeys(footprint(r),tuple(position(r))))
    belts={tile(position(r)):r for r in rows if r["item"]==BELT}
    sources={p:set() for p in belts}
    for r in rows:
        if r["item"] not in ("inserter","fast-inserter","long-handed-inserter"):
            continue
        x,y=tile(position(r))
        dx,dy=DELTAS[r["direction"]]
        length=2 if r["item"]=="long-handed-inserter" else 1
        source=furnaces.get((x+dx*length,y+dy*length))
        cell=x-dx*length,y-dy*length
        while source and cell in belts and source not in sources[cell]:
            sources[cell].add(source)
            u,v=DELTAS[belts[cell]["direction"]]
            cell=cell[0]+u,cell[1]+v
    return {p:len(v) for p,v in sources.items()}


def bypass(wm):
    from faiThink.plan.feed_repair import access
    from faiThink.planners.industry_bus import side_tap
    land,_,_=ground(wm)
    base=foundation(wm)
    root=wm.registry.projects.get("steam-1",{}).get("pole")
    report=audit([base],root)
    if report["issues"]:
        raise ValueError(report["issues"][0])
    single={tile(position(r)) for r,kind in zip(base.rows,report["materials"])
            if r["item"]==BELT and kind==[IRON]}
    takes=[r for key in wm.mem["factory_bus"]["stages"][BLACK] for r in live_rows(wm,key)
           if r["item"]==BELT and tile(position(r)) in single]
    poles=[position(r) for r in base.rows if r["item"]=="small-electric-pole"]
    fb=FaiBuild()
    for bank in BANKS:
        flow=downstream(wm,bank,IRON)
        points=[p for p,n in flow.items() if p in single and n>=min(4,max(flow.values())) and n>=2]
        if not points:
            continue
        options=sorted(access(takes,land,2),key=lambda r:min(dist(r[:2],p) for p in points))
        for i,(x,y,face,u,v) in enumerate(options[:8]):
            sink=Block("grenade-feed")
            sink.port("input",IRON,x,y,turn(face,2),45)
            try:
                tap=side_tap(STAGE,IRON,points,(x+u,y+v),land,poles,i%3)
                made,edges=connect(wm,fb,tech_for(wm),land,[tap],sink.ports,[(tap.key,sink.key,IRON)],STAGE)
                if sum(len(b.rows) for b in made)<=96:
                    return made,edges
            except ValueError:
                continue
    raise ValueError("未找到能接入手雷产线的在产铁板带")
