"""One Nauvis construction queue. Physical outputs unlock work independently of benchmarks."""
from faiThink.core.registry import position
from faiThink.plan.milestones import record
from faiThink.planners.industry_bus import (GREEN_CHIP,RED_CHIP,CPU,CPU_GREEN,ELECTRIC,FRAME,FUEL,FLOOR,
                                           LDS,LABELS,PURPLE,YELLOW)
from faiThink.planners.bus_blocks import tile
from faiThink.skills.base import walk
from faiThink.skills.district import construct
from faiThink.skills.stock_taps import taps

# Prioritize a complete launch. Each dependency is a real workshop or research.
WORKS=(
    (GREEN_CHIP,"automation-2"),
    ("plastic-bar","plastics"),
    (RED_CHIP,"advanced-circuit"),
    ("concrete","concrete"),
    ("battery","battery"),
    (CPU,CPU),
    (LDS,LDS),
    (FUEL,FUEL),
    (ELECTRIC,"electric-engine"),
    # Route all three rocket inputs while their dedicated outlets are open.
    # The silo itself needs motors, but does not consume robot frames.
    ("rocket-silo","rocket-silo"),
    (FRAME,"robotics"),
    (FLOOR,"rocket-silo"),
    ("orbital-pad","rocket-silo"),
    ("refined-concrete","concrete"),
)
# Supply both halves of the spare lab inputs while orbital research runs.
# Keep these dependencies separate from the first launch.
LAB_WORKS=(
    (YELLOW,YELLOW),
    ("electric-furnace","advanced-material-processing-2"),
    ("productivity-module","productivity-module"),
    ("rail","railway"),
    (PURPLE,PURPLE),
)
# These capped takeoffs are exclusively for construction and launch manifests.
# Factory ingredients stay on the physical links between buildings.
TAKEOFF={"steel-plate":2,"piercing-rounds-magazine":1,"flamethrower-ammo":1,"rocket":1,GREEN_CHIP:2,RED_CHIP:2,"concrete":2,"refined-concrete":2,"battery":2,
         CPU:2,LDS:2,ELECTRIC:2,FRAME:1,FLOOR:4}


def work_order(wm):
    """Supply laser backup for a repeatedly breached factory as soon as sulfur is flowing."""
    bus=wm.mem.get("factory_bus",{})
    stages=bus.get("stages",{})
    if (wm.surface=="nauvis" and wm.mem.get("goal")=="auto" and bus.get("siege_sites")
            and "blue" in stages and "battery" in wm.done and "laser" in wm.done
            and wm.mem.get("power",{}).get("capacity_kw",0)>=25000
            and bus.get("survey",{}).get("battery",0)<3 and not wm.mem.get("expedition")
            and not wm.players and not wm.mem.get("shared")
            and (not bus.get("survey_origin",{}).get(GREEN_CHIP) or "battery" in stages)
            and sum(p["kind"]=="flame" and bool(p.get("front")) and p["surface"]==wm.surface
                    and p["status"]!="abandoned" for p in wm.registry.projects.values())>=2):
        return (("battery","battery"),*(row for row in WORKS if row[0]!="battery"))
    return WORKS


def materials(wm,item,*,source=None):
    source=source or item
    pid="bus-pickup-"+source
    label=LABELS.get(source,"跨区钢材" if source=="regional-steel-plate" else source)
    p=wm.registry.projects.get(pid)
    if not p:
        line=wm.registry.projects["bus-"+source]
        points={tile(position(r)) for r in line["parts"]
                if r["item"]=="transport-belt" and r.get("material")==item}
        if not points:
            raise ValueError("找不到施工取料带 "+item)
        if not all(wm.visible(pt) for pt in points):
            return False,walk(wm,min(points),"前往"+label+"取料带",project=pid)
        parts,bins=taps(wm,{item:points},limits={item:TAKEOFF[item]})
        p=wm.registry.register(pid,wm.surface,wm.tick,"pickup",parts,bins=bins,transport="belt",
                               label=label+"施工取料",anchor=position(parts[0]))
    if p["status"] not in ("installed","running"):
        # A small private takeoff is outside the main list of bus jobs.
        # Inspect its exact marks so construct can use the available metal
        # equivalents before a timber survey takes us out of the district.
        if (not p.get("installed") and p.get("owner")=="self" and p.get("kind")=="pickup"
                and wm.surface=="nauvis" and wm.mem.get("goal")=="auto"
                and not wm.players and not wm.mem.get("shared") and not wm.me.get("remote_view")
                and not wm.stock["wood"] and not wm.queued and wm.stock["iron-plate"]>=45
                and wm.stock["steel-plate"]>=6 and "electric-energy-distribution-1" in wm.done
                and (wm.tick-p.get("metal_inspection",-5400)>=5400
                     or 0<=wm.tick-p.get("metal_inspection",-5400)<3000)):
            for r in p["parts"]:
                if (r["item"] in ("wooden-chest","small-electric-pole") and not wm.stock[r["item"]]
                        and not wm.visible(position(r))):
                    if wm.tick-p.get("metal_inspection",-5400)>=5400:
                        p["metal_inspection"]=wm.tick
                    return False,walk(wm,position(r),"核实发射物资取料站能否使用铁箱和中型电杆",project=pid)
        return False,construct(wm,p)
    return True,None


def lab_order(wm):
    """Use only actual recipe unlocks and a physically reserved input."""
    bus=wm.mem["factory_bus"]
    stages=bus["stages"]
    ports={p["item"] for p in bus.get("spares",()) if p.get("kind")=="input"
           and p.get("block")=="chemical-labs"}
    for item,required in LAB_WORKS:
        pack=YELLOW if item==YELLOW else PURPLE
        if (pack in stages or item in stages or pack not in ports or required not in wm.done
                or wm.tick<bus.get("lab_retry",{}).get(item,0)):
            continue
        if item==PURPLE and not all(k in stages for k in ("electric-furnace","rail","productivity-module")):
            continue
        return item


async def advance(wm,store):
    from faiThink.plan.extensions import survey
    from faiThink.skills.launch import platform
    from faiThink.plan.launch_window import first
    from faiThink.skills.landing import landing,science_platform
    from faiThink.skills.orbit import orbital
    from faiThink.plan import expeditions
    projects=wm.registry.projects
    bus=wm.mem["factory_bus"]
    todo=expeditions.pending(wm)
    if todo and wm.mem.get("destination") not in todo:
        wm.mem["destination"]=todo[0]
    def focus(phase, reason=None):
        bus["launch_phase"]=wm.mem["milestone"]=phase
        if reason:
            wm.mem["waiting"]=reason
    focus("M5.1")
    for phase in ("M5.1","M5.2","M5.3","M5.4","M5.5"):
        record(wm,store,phase)
    from faiThink.plan.regional import expand_metals,silo_connection
    from faiThink.plan.petroleum import resurvey
    if not wm.mem.get("expedition") and not bus.get("silo_crew"):
        if not bus.get("metal_crew"):
            busy,step=resurvey(wm,store)
            if busy:
                return step
        busy,step=await expand_metals(wm,store)
        if busy:
            return step
    for key,required in work_order(wm):
        if key=="rocket-silo":
            focus("M5.2")
        elif key==FLOOR:
            focus("M5.3")
        elif key=="orbital-pad":
            focus("M5.5")
        elif key=="refined-concrete":
            focus("M5.6")
        if key not in bus["stages"]:
            if required not in wm.done:
                wm.mem["waiting"]="等待研究解锁"+LABELS[key]
                return
            if (key==CPU and CPU_GREEN not in bus["stages"] and
                    wm.mem.get("power",{}).get("capacity_kw",0)>=18000 and
                    bus.get("survey",{}).get(CPU_GREEN,0)<3):
                return await survey(wm,store,CPU_GREEN)
            if key=="rocket-silo":
                return await silo_connection(wm,store)
            return await survey(wm,store,key)
        if key in TAKEOFF:
            ready,step=materials(wm,key)
            if not ready:
                return step
        # The starter pack itself consumes 60 foundations. Establish the
        # belt pickup before collecting it, while the silo builds its rocket.
        if key==FLOOR:
            silo=projects["silo-1"]
            ship=platform(wm,silo)
            if (not ship or not ship.get("hub") or not silo.get("platform",{}).get("hub")
                    or not any(d.get("first") for d in silo.get("departures",[]))):
                focus("M5.3","启动火箭，向新地星轨道发射首个平台")
                return first(wm,silo)
            # After handover the cargo handler owns the GUI. Re-entering
            # launch() on an open silo would close every follow-up manifest.
            if not science_platform(wm):
                focus("M5.4","发射平台组件，建设星岩采集和太空瓶生产线")
                return await orbital(wm)
        if key=="orbital-pad":
            from faiThink.skills import pack_loop
            ready,step=pack_loop.prepare(wm,store)
            if not ready:
                return step
        if key=="orbital-pad" and projects["landing-nauvis"]["status"]=="reserved":
            projects["landing-nauvis"]["status"]="planned"
            bus.pop("installed",None)
            return
        if key=="orbital-pad" and not projects["landing-nauvis"].get("received"):
            focus("M5.5","接收轨道科技包并经传送带送入实验室")
            return landing(wm,on_first_batch=True)
    record(wm,store,"M4.5")
    if not wm.mem.get("expedition") and (order:=lab_order(wm)):
        focus("M4.5","扩建"+LABELS[order]+"并接入实验室")
        prior=bus.get("survey",{}).get(order,0)
        step=await survey(wm,store,order)
        if bus.get("survey",{}).get(order,0)>prior and prior%3==2:
            # Do not strand a ready shuttle because one belt is boxed in.
            bus.setdefault("lab_retry",{})[order]=wm.tick+18000
        return step
    focus("M5.6","使用太空科技包研究推进器及目标星球")
    # The campaign needs a viable return flight. The one-way handler still
    # owns already loaded legacy voyages through route.in_progress().
    if wm.mem.get("expedition") or expeditions.plan_next(wm):
        return await expeditions.advance(wm,store)
