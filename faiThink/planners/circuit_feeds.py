"""Match a verified idle circuit workshop to a compatible surplus metal belt."""
from math import dist
from faiThink.core.registry import contents,position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.branches import connect,foundation,tech_for,reserve,outlets_to_protect
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_blocks import BELT,IRON,Block,tile,turn
from faiThink.planners.bus_layout import ground
from faiThink.planners.industry_bus import side_tap,elbow_tap
from faiThink.skills.base import direction

from faiThink.planners import copper_support

PROCESSOR="processor-iron-feed"
STAGES=(*copper_support.STAGES,PROCESSOR)
BANK="bus-regional-iron-plate"
SHOP="bus-processor-circuits"
RECIPE="electronic-circuit"


def feeds(stage):
    if stage!=PROCESSOR:
        return copper_support.feeds(stage)
    take=SHOP+"-take-"+IRON
    return SHOP,take,SHOP+"-link-"+take[4:]+"-"+IRON,BANK+"-link-"+BANK[4:]+"-"+IRON,"processor_iron"


def private(wm,bus):
    return (wm.surface=="nauvis" and wm.mem.get("goal")=="auto" and not wm.players
            and not wm.mem.get("shared") and not wm.mem.get("cargo") and not wm.mem.get("expedition")
            and PROCESSOR not in bus.get("stages",{}) and "rocket-silo" in bus.get("stages",{}))


def spare_iron(wm):
    furnaces=(e for e in wm.registry.local(wm.surface) if e["project"]==BANK and
              e["name"].endswith("furnace") and 0<=wm.tick-e["last"]<=7200)
    return sum(e.get("status")=="full_output" and contents(e,"output")[IRON]>=50 for e in furnaces)>=3


def observe(wm,bus):
    copper_support.observe(wm,bus)
    if not private(wm,bus) or not wm.complete or not wm.fresh("view","world"):
        return
    shop,take,inlet,source,key=feeds(PROCESSOR)
    state=bus.setdefault(key,{})
    if wm.tick-state.get("checked",-360)<360:
        return
    state["checked"]=wm.tick
    projects=wm.registry.projects
    for pid in (BANK,source,shop,inlet,take):
        p=projects.get(pid,{})
        if (p.get("owner")!="self" or p.get("surface")!=wm.surface or
                p.get("status") not in ("installed","running","commissioning")):
            state.clear()
            return
    expected=sum(r.get("recipe")==RECIPE for r in projects[shop]["parts"])
    assemblers=[e for e in wm.registry.local(wm.surface) if e["project"]==shop
                and e.get("recipe")==RECIPE and 0<=wm.tick-e["last"]<=900]
    if not expected or len(assemblers)!=expected:
        return
    stamp=min(e["last"] for e in assemblers)
    if max(e["last"] for e in assemblers)-stamp>150:
        return
    # Distinguish an empty iron belt from a dry copper or power line.
    hungry=sum(e.get("status")=="item_ingredient_shortage" and not contents(e,"input")[IRON]
               and contents(e,"input")["copper-cable"]>=3 for e in assemblers)
    if hungry*2<=expected:
        state.clear()
        return
    cycles={str(e["unit"]):e.get("products_finished") for e in assemblers}
    if None in cycles.values():
        return
    initial=state.get("product",{})
    slow=initial==cycles
    rate=projects[shop].get("forecast_rate",0)
    if expected>=3 and rate>0 and initial.keys()==cycles.keys():
        # A few plates can keep one assembler moving. Compare the total
        # green circuits actually made against one third of planned demand.
        elapsed=stamp-state["since"]
        made=sum(cycles.values())-sum(initial.values())
        slow=all(cycles[k]>=n for k,n in initial.items()) and (elapsed<3600 or made*10800<rate*elapsed)
    if not slow or not 0<=stamp-state.get("at",0)<10800:
        state.clear()
        state.update(checked=wm.tick,product=cycles,at=stamp,since=stamp,samples=1)
    elif stamp>state["at"]:
        state.update(at=stamp,samples=state["samples"]+1)
        if state["samples"]>=3 and stamp-state["since"]>=3600 and spare_iron(wm):
            state["needed"]=stamp


def required(wm,bus):
    if (private(wm,bus) and bus.get("survey",{}).get(PROCESSOR,0)<3
            and 0<=wm.tick-bus.get("processor_iron",{}).get("needed",-10800)<7200 and spare_iron(wm)):
        return PROCESSOR
    if copper_support.due(wm,bus):
        return copper_support.next_stage(bus)


def endpoints(wm,stage):
    _,_,inlet,source,_=feeds(stage)
    sink=[position(r) for r in wm.registry.projects[inlet]["parts"] if r["item"]==BELT]
    lane=[position(r) for r in wm.registry.projects[source]["parts"] if r["item"]==BELT]
    if not sink or not lane:
        raise ValueError("缺少电路收料口或扩建金属板带")
    return sink+sorted(lane,key=lambda a:dist(a,sink[0]))[:20]


def bypass(wm,stage):
    item=IRON if stage==PROCESSOR else copper_support.COPPER
    _,take,inlet,source,_=feeds(stage)
    from faiThink.plan.feed_repair import access
    land,_,_=ground(wm)
    base=foundation(wm)
    root=wm.registry.projects.get("steam-1",{}).get("pole")
    report=audit([base],root)
    if report["issues"]:
        raise ValueError(report["issues"][0])
    pure={tile(position(r)) for r,m in zip(base.rows,report["materials"])
          if r["item"]==BELT and m==[item]}
    def live(pid):
        for r in wm.registry.projects.get(pid,{}).get("parts",()):
            pt=position(r)
            if r["item"]!=BELT or tile(pt) not in pure or not wm.visible(pt):
                continue
            e=wm.at(pt,BELT)
            if wm.registry.owns(wm.surface,e) and e.get("dir")==direction(r["direction"]):
                yield r
    points=[tile(position(r)) for r in live(source)]
    ends=[r for pid in (take,inlet) for r in live(pid)]
    land-=reserve(wm.mem["factory_bus"].get("spares",()))|outlets_to_protect(base,[])
    choices=list(access(ends,land,2))
    if not points or not choices:
        raise ValueError("需要同时看清富余金属板和电路供料口")
    poles=[position(r) for r in base.rows if r["item"]=="small-electric-pole"]
    fb=FaiBuild()
    last="电路补料支线超过施工预算"
    for i in range(12):
        # A narrow takeoff can share one accessible intake with several
        # different taps. Vary the donor before abandoning that intake.
        x,y,face,u,v=choices[(i//6 if stage==copper_support.SECOND else i)%len(choices)]
        target=Block("processor-intake" if item==IRON else "cable-intake")
        target.port("input",item,x,y,turn(face,2),60 if stage==copper_support.SECOND else 120)
        try:
            select=elbow_tap if i%2 else side_tap
            tap=select(stage,item,points,(x+u,y+v),land,poles,i//2)
            if not tap:continue
            if stage==copper_support.SECOND:
                # Limit the additional withdrawal so the red line still receives copper.
                for r in tap.rows:
                    if r["item"]=="fast-inserter":
                        r["item"]="inserter"
                tap.ports[0]["feed_per_min"]=60
            made,edges=connect(wm,fb,tech_for(wm),land,[tap],target.ports,[(tap.key,target.key,item)],stage)
            if sum(len(b.rows) for b in made)<=(55 if stage==copper_support.SECOND else 140):
                return made,edges
        except ValueError as exc:
            last=str(exc)
    raise ValueError(last)
