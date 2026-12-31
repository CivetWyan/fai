"""Rejoin an existing chemical iron inlet from an upstream single-material belt."""
from math import dist

from faiThink.core.registry import contents,position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.branches import connect,foundation,tech_for
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_blocks import BELT,IRON,Block,tile,turn
from faiThink.planners.bus_layout import ground
from faiThink.planners.industry_bus import side_tap
from faiThink.skills.base import direction

STAGE="blue-iron-feed"
SOURCE=("bus-link-smelting-iron-plate","bus-production")
INLET="bus-blue-link-iron-junction-next-iron-plate"
SHOP="bus-chemical-science-pack"
LAB="bus-chemical-labs"


def observe(wm,bus):
    """Require an active iron bank and repeated, distinct observations of a dry recipe."""
    if (STAGE in bus.get("stages",{}) or "regional-iron-plate" not in bus.get("stages",{})
            or wm.surface!="nauvis" or wm.players or wm.mem.get("shared")
            or wm.mem.get("goal")!="auto" or not wm.complete or not wm.fresh("view","world")):
        return
    state=bus.setdefault("blue_iron",{})
    if wm.tick-state.get("checked",-300)<300:
        return
    state["checked"]=wm.tick
    projects=wm.registry.projects
    if not all(projects.get(k,{}).get("status") in ("installed","running","commissioning")
               for k in (*SOURCE,INLET,SHOP,LAB)):
        state.clear()
        return
    machines=[e for e in wm.registry.local(wm.surface)
              if e["project"]==SHOP and e.get("recipe") and wm.tick-e["last"]<=150]
    labs=[e for e in wm.registry.local(wm.surface,"lab") if e["project"]==LAB and wm.tick-e["last"]<=150]
    if not labs or not machines:
        return
    if not any(e.get("status")=="missing_science_packs" and contents(e,"input")["automation-science-pack"]
               and contents(e,"input")["logistic-science-pack"] and not contents(e,"input")["chemical-science-pack"]
               for e in labs):
        state.clear()
        return
    missing=[e for e in machines if e["recipe"] in ("pipe","iron-gear-wheel","electronic-circuit")
             and e.get("status")=="item_ingredient_shortage" and not contents(e,"input")[IRON]
             and (e["recipe"]!="electronic-circuit" or contents(e,"input")["copper-cable"]>=3)]
    if not missing:
        return
    if not any(e.get("status")=="working" and wm.tick-e["last"]<=600 and e["project"]=="bus-iron-plate"
               for e in wm.registry.local(wm.surface)):
        return
    state.pop("needed",None)
    for e in missing:
        key=str(e["unit"])
        count=e.get("products_finished")
        if count is None:
            continue
        rows=state.setdefault("machines",{})
        m=rows.get(key,{})
        if m.get("product")!=count or not 0<=e["last"]-m.get("at",0)<=10800:
            rows[key]=dict(product=count,at=e["last"],since=e["last"],samples=1)
        elif e["last"]>m["at"]:
            m.update(at=e["last"],samples=m["samples"]+1)
            if m["samples"]>=3 and m["at"]-m["since"]>=3600:
                state["needed"]=wm.tick


def due(wm,bus):
    return (STAGE not in bus.get("stages",{}) and bus.get("survey",{}).get(STAGE,0)<3
            and 0<=wm.tick-bus.get("blue_iron",{}).get("needed",-10800)<10800
            and wm.surface=="nauvis" and wm.mem.get("goal")=="auto" and not wm.players
            and not wm.mem.get("shared") and not wm.mem.get("expedition") and not wm.mem.get("cargo"))


def endpoints(wm):
    return [position(r) for key in (*SOURCE,INLET) for r in wm.registry.projects[key]["parts"]
            if r["item"]==BELT and r.get("material")==IRON]


def bypass(wm):
    """Keep the existing feed intact. Never mix materials or alter underground pairs."""
    from faiThink.plan.feed_repair import access
    land,_,_=ground(wm)
    base=foundation(wm)
    root=wm.registry.projects.get("steam-1",{}).get("pole")
    report=audit([base],root)
    if report["issues"]:
        raise ValueError(report["issues"][0])
    single={tile(position(r)) for r,kinds in zip(base.rows,report["materials"])
            if r["item"]==BELT and kinds==[IRON]}
    def live(pid):
        for r in wm.registry.projects[pid]["parts"]:
            pt=position(r)
            if r["item"]!=BELT or tile(pt) not in single or not wm.visible(pt):
                continue
            e=wm.at(pt,BELT)
            if wm.registry.owns(wm.surface,e) and e.get("dir")==direction(r["direction"]):
                yield r
    points=[tile(position(r)) for pid in SOURCE for r in live(pid)]
    line=list(live(INLET))
    if not points or not line:
        raise ValueError("未同时看清上游铁板与蓝瓶专线")
    ends=line[len(line)//2:]
    poles=[position(r) for r in base.rows if r["item"]=="small-electric-pole"]
    choices=sorted(access(ends,land,2),key=lambda a:min(dist(a[:2],q) for q in points))
    fb=FaiBuild()
    for i,(x,y,face,u,v) in enumerate(choices[:18]):
        target=Block("blue-intake")
        target.port("input",IRON,x,y,turn(face,2),45)
        try:
            tap=side_tap(STAGE,IRON,points,(x+u,y+v),land,poles,i%3)
            if not tap:
                continue
            # A single basic arm limits draw ahead of red and green science.
            for row in tap.rows:
                if row["item"]=="fast-inserter":
                    row["item"]="inserter"
            made,edges=connect(wm,fb,tech_for(wm),land,[tap],target.ports,[(tap.key,target.key,IRON)],STAGE)
            if sum(len(b.rows) for b in made)<=72 and not audit([base,*made],root)["issues"]:
                return made,edges
        except ValueError:
            continue
    raise ValueError("蓝瓶补铁线无安全短路径，保留原有输送带")
