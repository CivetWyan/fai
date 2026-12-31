"""Build the main belts once and resume the same physical factory after a restart."""
import asyncio
from collections import deque
from math import dist, floor

from faiThink.core.blackboard import World
from faiThink.core.registry import position, slot_key
from faiThink.plan.energy import budget, nominal
from faiThink.plan.milestones import PLAYBOOK, record
from faiThink.plan.research_planner import next_research
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_blocks import IRON, COPPER, RED, GREEN
from faiThink.planners.bus_layout import plan
from faiThink.skills.base import DELTAS, footprint, walk
from faiThink.skills.district import construct, has_output
from faiThink.skills.mining import maintenance, opening

TECH = ("automation", "logistics", "electric-mining-drill", "fast-inserter", GREEN, "repair-pack")
NAMES = {"mine-iron-ore":"铁矿区","mine-copper-ore":"铜矿区","mine-coal":"电力煤矿",
         "power":"燃煤电站","grid":"主干电网","smelting":"原矿总线","production":"板材总线",
         IRON:"集中炼铁", COPPER:"集中炼铜", RED:"红瓶支线", GREEN:"绿瓶支线",
         "laboratory":"带式实验室"}
ORDER = ("grid", "mine-coal", "link-mine-coal-coal", "smelting", "link-smelting-coal",
         "power", "mine-iron-ore", "link-mine-iron-ore-iron-ore", IRON,
         "mine-copper-ore", "link-mine-copper-ore-copper-ore", COPPER,
         "link-smelting-iron-plate", "link-smelting-copper-plate", "production",
         RED, "link-production-automation-science-pack", "laboratory",
         GREEN, "link-production-logistic-science-pack")
PREFIX = "bus-"


def prioritize(wm,store):
    """Build the electrical paths to extraction before downstream workshops.

    Pull only unbuilt poles and trunk splitters forward. Keep every existing
    ownership receipt with its original project when resuming older saves.
    """
    bus=wm.mem["factory_bus"]
    if bus.get("primed_plan"):
        return
    projects=wm.registry.projects
    jobs=[projects[pid] for pid in bus["jobs"]]
    pole=projects.get("steam-1",{}).get("pole")
    rows=[r for p in jobs for r in p["parts"]]
    poles={tuple(position(r)) for r in rows if r["item"]=="small-electric-pole"}
    needed=set()
    if pole:
        root=tuple(pole)
        queue=deque([root])
        previous={root:None}
        while queue:
            a=queue.popleft()
            for b in sorted(poles-previous.keys()):
                if dist(a,b)<=7.5:
                    previous[b]=a
                    queue.append(b)
        for r in rows:
            if r["item"] not in ("electric-mining-drill","steam-engine"):
                continue
            cells=footprint(r)
            point=next((b for b in previous if any(
                max(abs(x+.5-b[0]),abs(y+.5-b[1]))<2.5 for x,y in cells)),None)
            if point is None:
                raise ValueError("开机电网无法覆盖采矿机或蒸汽机")
            while point!=root:
                needed.add(point)
                point=previous[point]
    moved=[]
    for p in jobs:
        if p["district"] in ("grid","smelting","mine-coal","power"):
            continue
        work=[]
        for d in p["parts"]:
            upfront=((d["item"]=="small-electric-pole" and tuple(position(d)) in needed)
                     or (d["item"]=="splitter" and p.get("product") in (IRON,COPPER)))
            if upfront and slot_key(wm.surface,position(d)) not in wm.registry.owned:
                moved.append(d)
            else:
                work.append(d)
        if len(work)!=len(p["parts"]):
            p["parts"]=work
            p.pop("shopping",None)
    if moved:
        pid="bus-startup"
        first=wm.registry.register(pid,wm.surface,wm.tick,"district",moved,
                                  district="startup",transport="belt",label="开机电网与原矿分流器")
        first["status"]="planned"
        bus["jobs"].insert(0,pid)
    bus["primed_plan"]=True
    store.commit(wm.tick,"startup_order",dict(moved=len(moved)),wm.mem)


def phase_extraction(wm, store):
    """Commission each ore belt on starter steam. Add the remaining drills on main power."""
    bus = wm.mem["factory_bus"]
    jobs = bus["jobs"]
    projects = wm.registry.projects
    mines = ["bus-mine-" + k for k in ("coal", "iron-ore", "copper-ore")]
    if (bus.get("extraction_order") or "M1.7" in wm.mem["finished"]
            or not all(k in jobs for k in [*mines, "bus-power"])
            or projects["bus-power"]["status"] != "planned"):
        return
    power = wm.mem["power"]
    if power["capacity_kw"] < power["load_kw"] + len(mines)*nominal("electric-mining-drill"):
        return
    # Prepare the whole change before mutating a saved plan. No installed
    # building, construction receipt or original belt route changes owner.
    changes = []
    for pid in mines:
        p = projects[pid]
        extra_id = "bus-expand-" + p["resource"]
        if p["status"] not in ("planned","building") or extra_id in projects:
            return
        drills = [r for r in p["parts"] if r["item"]=="electric-mining-drill"]
        belts = {tuple(position(r)):DELTAS[r["direction"]] for r in p["parts"]
                 if r["item"]=="transport-belt"}
        if not drills or any(slot_key(wm.surface,position(r)) in wm.registry.owned
                             or slot_key(wm.surface,position(r)) in p.get("confirmed",{}) for r in drills):
            return

        def runway(drill):
            dx,dy = DELTAS[drill["direction"]]
            pos = (drill["x"]+2*dx, drill["y"]+2*dy)
            seen = set()
            while pos in belts and pos not in seen:
                seen.add(pos)
                dx,dy = belts[pos]
                pos = pos[0]+dx,pos[1]+dy
            return len(seen)

        first = max((r for r in drills if "#ore-" not in r.get("ore_outlet","")),key=runway)
        if not runway(first):
            return
        changes.append((p,extra_id,[r for r in drills if r is not first]))
    for p,extra_id,extra in changes:
        if not extra:
            continue
        p["parts"] = [r for r in p["parts"] if r not in extra]
        p["bbox"] = [[fn(r[k] for r in p["parts"]) for k in ("x","y")] for fn in (min,max)]
        for key in ("shopping","collecting","remaining","capacity"):
            p.pop(key,None)
        extension = wm.registry.register(extra_id,wm.surface,wm.tick,"belt-mine",extra,
                    transport="belt",district="expand-"+p["resource"],resource=p["resource"],
                    label=p["label"]+"扩容")
        extension["status"] = "planned"
        # Keep each expansion in the original commissioning order, after
        # the full power plant and alongside its upstream belt connection.
        jobs.insert(max(jobs.index("bus-power"),jobs.index(p["id"]))+1,extra_id)
    for pid in mines[1:]:
        jobs.remove(pid)
    at = jobs.index(mines[0])+1
    jobs[at:at] = mines[1:]
    bus["extraction_order"] = True
    store.commit(wm.tick,"extraction_order",dict(mines=mines),wm.mem)


def phase_power(wm,store):
    """Close the coal and iron loops before ordering the other four engine rows."""
    bus = wm.mem["factory_bus"]
    jobs = bus["jobs"]
    projects = wm.registry.projects
    plant = projects.get("bus-power")
    if (not bus.get("extraction_order") or not plant or "bus-expand-power" in projects
            or PREFIX+IRON not in jobs or "bus-power" not in jobs):
        return
    # Legacy saves may already have the full station and one drill per mine.
    # Resume any work in progress, defer only untouched drill expansions.
    if plant["status"]=="running" and projects[PREFIX+IRON]["status"]=="planned":
        later=[k for k in ("bus-expand-coal","bus-expand-iron-ore")
               if k in jobs and jobs.index(k)<jobs.index(PREFIX+IRON)
               and projects[k]["status"]=="planned" and not projects[k].get("confirmed")]
        if later:
            for k in later:
                jobs.remove(k)
            at=jobs.index(PREFIX+IRON)+1
            jobs[at:at]=later
            store.commit(wm.tick,"power_order",dict(phase_two=later,deferred=0),wm.mem)
        return
    if plant["status"] != "planned" or plant.get("confirmed"):
        return
    # steam_row emits one self-contained pump/boiler/engine group through
    # the first burner arm. Keep the whole feed belt and every grid pole.
    parts = plant["parts"]
    end = next((i+1 for i,r in enumerate(parts) if r["item"]=="burner-inserter"),0)
    first = [r["item"] for r in parts[:end]]
    if (first.count("offshore-pump") != 1 or first.count("boiler") != 1
            or first.count("steam-engine") != 2):
        return
    deferred = {"pipe","boiler","burner-inserter","steam-engine"}
    extra = [r for r in parts[end:] if r["item"] in deferred]
    if not extra or any(slot_key(wm.surface,position(r)) in wm.registry.owned for r in extra):
        return
    plant["parts"] = parts[:end] + [r for r in parts[end:] if r["item"] not in deferred]
    # Preserve the full footprint for defense planning.
    for field in ("shopping","shopping_left","collecting","remaining"):
        plant.pop(field,None)
    pid = "bus-expand-power"
    extension = wm.registry.register(pid,wm.surface,wm.tick,"belt-power",extra,
                transport="belt",district="expand-power",label="燃煤电站扩容")
    extension["status"] = "planned"
    # One operating drill per resource supplies the initial belt. Commission
    # the iron branch before spending hundreds of starter plates on drills.
    later = [k for k in ("bus-expand-coal","bus-expand-iron-ore")
             if k in jobs and projects[k]["status"]=="planned"]
    for k in later:
        jobs.remove(k)
    at = jobs.index(PREFIX+IRON)+1
    jobs[at:at] = [*later,pid]
    store.commit(wm.tick,"power_order",dict(phase_two=[*later,pid],deferred=len(extra)),wm.mem)


def register(wm,store,blocks,edges):
    report=audit(blocks,wm.registry.projects.get("steam-1",{}).get("pole"))
    if report["issues"]:
        raise ValueError(report["issues"][0])
    rows=[r for b in blocks for r in b.rows]
    for a,b in report["underground"]:
        rows[a]["partner"]=position(rows[b])
        rows[b]["partner"]=position(rows[a])
    groups={}
    for b in blocks:
        for d in b.rows:
            section=d.get("section")
            group=section if b.key in ("smelting","production") and section in (IRON,COPPER,RED,GREEN) else b.key
            groups.setdefault(group,[]).append(d)
    if groups.keys()-set(ORDER) or any(PREFIX+key in wm.registry.projects for key in groups):
        raise ValueError("总线图和已登记工地不一致")
    jobs=[]
    for key in ORDER:
        if key not in groups:
            continue
        parts=groups[key]
        opts=dict(transport="belt",label=NAMES.get(key,"跨区传送带"),district=key)
        kind="district"
        if key.startswith("mine-"):
            kind="belt-mine"
            opts.update(resource=key[5:])
        elif key in (IRON,COPPER):
            kind="belt-smelt"
            opts.update(product=key)
        elif key in (RED,GREEN):
            kind="belt-science"
            opts.update(product=key,target=30,meters=[position(d) for d in parts if d.get("recipe")==key])
        elif key=="power":
            kind="belt-power"
        pid=PREFIX+key
        jobs.append(pid)
        wm.registry.register(pid,wm.surface,wm.tick,kind,parts,**opts)["status"]="planned"
    wm.mem["factory_bus"]=dict(jobs=jobs,surface=wm.surface,count=len(rows),tick=wm.tick,
                links=[{k:e[k] for k in ("source","target","item","tiles")} for e in edges],
                lanes=[q for b in blocks for q in b.lanes],taps=[q for b in blocks for q in b.taps],
                lab_ports=next(b.ports for b in blocks if b.key=="laboratory"),
                center=list(wm.pos),assembled=0,underground=len(report["underground"]))
    from faiThink.planners.fields import save_outlets
    save_outlets(wm.mem["factory_bus"],blocks,edges)
    wm.mem["plan_version"]+=1
    wm.mem.pop("cargo",None)
    wm.mem.pop("shortage",None)
    wm.mem.pop("blocker",None)
    store.commit(wm.tick,"district",dict(parts=len(rows),links=len(edges),labs=report["labs"]),wm.mem)


def stage_materials(wm):
    """While red science runs, assemble the parts used at the front of the main belt queue."""
    from faiThink.skills.logistics_self import supply, fetch
    red = wm.registry.projects.get("red", {})
    if (not red.get("started") or wm.mem.get("factory_bus") or wm.research_stalled
            or not wm.research.get("current") or wm.me.get("remote_view")
            or wm.frames["inv"]["main"]["free"] < wm.cfg["executor"]["free_slots"] + 4):
        return
    # Each order is bounded. The lab feeder and critical boiler service run first.
    orders = [("transport-belt",100),("stone-furnace",16),("small-electric-pole",32),
              ("inserter",12),("burner-inserter",5)]
    if "electric-mining-drill" in wm.done:
        orders.append(("electric-mining-drill",3))
    for item, count in orders:
        if wm.stock[item]+wm.queued[item] >= count:
            continue
        if wm.queued:
            break
        ready, step = supply(wm,{item:count},"bus-stock")
        if step:
            if step.name == "craft":
                step.reason="趁实验室研究，为电矿和冶炼总线备料 "+item
            return step
        if not ready:
            break
    for item, count in ((IRON,300),(COPPER,160),("stone",80)):
        if wm.stock[item] < count-15:
            if step := fetch(wm,item,"bus-stock",count=count-wm.stock[item],minimum=16):
                return step


def finish_repairs(wm):
    """Restore only the missing starter research on a pre-upgrade save."""
    from math import ceil
    from faiThink.config import prototypes
    from faiThink.skills.base import transfer
    from faiThink.skills.build import build_list
    from faiThink.skills.logistics_self import supply
    projects=wm.registry.projects
    lab=projects.get("lab-1")
    if (not lab or lab["surface"]!=wm.surface or lab.get("transport")=="belt"
            or not wm.complete or not wm.fresh("research","view","inv") or wm.queued
            or not wm.research_stalled or wm.research.get("current")!="repair-pack"
            or "repair-pack" in wm.done or RED not in wm.done
            or projects.get(PREFIX+RED,{}).get("produced_tick")
            or not projects.get("bus-laboratory")):
        return
    # Leave the belt district untouched. The old lab needs only its machine
    # and poles for this final starter batch. No input bins or feeder arms.
    parts=[r for r in lab["parts"] if r["item"] in ("lab","small-electric-pole")]
    if not any(r["item"]=="lab" and position(r)==lab["lab"] for r in parts):
        return
    ready,step=build_list(wm,dict(lab,parts=parts))
    if not ready:
        return step
    pid=lab["id"]
    pos=lab["lab"]
    if not wm.visible(pos):
        return walk(wm,pos,"复核启动实验室，恢复修理包研究",project=pid)
    row=wm.at(pos,"lab")
    if (not wm.registry.owns(wm.surface,row) or row.get("summary")
            or row.get("status")!="missing_science_packs"):
        return
    unit=prototypes()["technologies"]["repair-pack"]["unit"]
    needed=max(1,ceil(unit["count"]*(1-(wm.research.get("progress") or 0))-1e-6))
    ready,step=supply(wm,{RED:needed},pid)
    if not ready:
        return step
    return transfer(wm,"insert",row,RED,needed,pid,"用启动实验室完成修理包研究")


def bootstrap(wm,preference):
    """Finish belt prerequisites without building more temporary production cells."""
    from faiThink.skills.science import feeder, refill
    from faiThink.skills.logistics_self import supply
    if step:=next_research(wm,TECH,[RED],preference):
        return step
    projects=wm.registry.projects
    if projects.get("steam-1",{}).get("status") in ("degraded","installed"):
        from faiThink.skills.power import steam
        ready,step=steam(wm)
        if not ready:
            return step
    if projects.get("lab-1",{}).get("status") in ("building","degraded"):
        from faiThink.skills.power import lab_array
        ready,step=lab_array(wm,projects["steam-1"]["pole"])
        if not ready:
            return step
    if step:=feeder(wm,[RED]):
        return step
    p=wm.registry.projects.get("red")
    if p and p.get("started") and p["status"]!="degraded":
        if step:=refill(wm,p):
            return step
    else:
        _,step=supply(wm,{RED:10},"lab-1")
        return step
    if step:=stage_materials(wm):
        return step
    wm.mem["waiting"]="等待电矿、快速机械臂、绿瓶和修理包技术解锁"
    return maintenance(wm,urgent=False)


POWER_PATH = ("bus-power", "bus-link-smelting-coal", "bus-smelting",
              "bus-link-mine-coal-coal", "bus-mine-coal", "bus-grid", "bus-startup", "bus-expand-power")


def rebuilding(p):
    """A supply trip resets 'degraded' to 'building', not the installation history."""
    return p.get("status")=="degraded" or (p.get("status")=="building" and p.get("installed") is not None)


def split_feeders(wm):
    """An islanded remote plant still has generation. Neither end need be blacked out."""
    networks=wm.mem.get("power",{}).get("networks",())
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or wm.mem.get("expedition") or wm.mem.get("cargo")
            or len({n.get("id") for n in networks if n.get("generation_kw",0)>0})<2
            or not any(n.get("load_kw",0)>n.get("generation_kw",0) for n in networks)):
        return
    for name in wm.mem.get("factory_bus",{}).get("jobs",()):
        if not name.startswith("bus-regional-station") or not name.endswith("-grid"):
            continue
        p=wm.registry.projects.get(name,{})
        if (not rebuilding(p) or p.get("owner")!="self" or p.get("installed") is None
                or p.get("surface")!=wm.surface or p.get("transport")!="belt"):
            continue
        for r in p["parts"]:
            key=slot_key(wm.surface,position(r))
            if (r["item"] in ("small-electric-pole","medium-electric-pole")
                    and p.get("confirmed",{}).get(key)==r["item"] and key not in wm.registry.owned):
                yield name
                break


def cold_stations(wm):
    """Repair a water feed when all or a substantial part of the steam bank goes cold."""
    power=wm.mem.get("power",{})
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or wm.mem.get("expedition") or wm.mem.get("cargo") or not power.get("network")
            or power.get("load_kw",0)<=power.get("capacity_kw",0)):
        return
    for name in wm.mem.get("factory_bus",{}).get("jobs",()):
        if name!="bus-station" and not name.startswith("bus-regional-station"):
            continue
        p=wm.registry.projects.get(name,{})
        if (p.get("kind")!="belt-power" or p.get("surface")!=wm.surface or p.get("owner")!="self"
                or p.get("transport")!="belt" or not p.get("installed") or not rebuilding(p)):
            continue
        engines=[e for e in wm.registry.local(wm.surface,"steam-engine") if e["project"]==name
                 and e.get("electric_net")==power["network"]]
        dry=sum(e.get("status")=="no_input_fluid" for e in engines)
        # A pair of broken pipes can stop fourteen engines while the
        # six nearest the pump continue to generate on the same grid.
        # A second intake may be gone while stored steam still supports
        # the near half. Six dry 900 kW engines are already a 5.4 MW loss.
        broken=[r["item"] for r in p["parts"]
                if p.get("confirmed",{}).get(key:=slot_key(wm.surface,position(r)))==r["item"]
                and key not in wm.registry.owned]
        missing=set(broken)&{"offshore-pump","boiler","pipe","pipe-to-ground","steam-engine"}
        # Partially restored boilers can feed neighbouring engines while
        # their own fuel arms and turbines are still missing. Finish the bank.
        if (broken and 0<=wm.tick-p.get("bank_recovery",-18000)<18000
                or broken.count("steam-engine")>=2
                or {"transport-belt","burner-inserter"}&set(broken) and any(
                    e.get("status")=="no_fuel" and e["project"]==name
                    for e in wm.registry.local(wm.surface,"boiler"))):
            yield name
            continue
        if (any(e.get("status")=="working" for e in engines) and (dry<3 or 2*dry<len(engines))
                and not (dry>=6 and "offshore-pump" in missing)):
            continue
        if missing and (not engines or dry):
            yield name


def power_path(wm):
    yield from POWER_PATH
    yield from split_feeders(wm)
    yield from cold_stations(wm)


def power_damage(wm):
    """Retain priority after construct() changes degraded to building."""
    bus = wm.mem.get("factory_bus", {})
    projects = wm.registry.projects
    if not bus or bus.get("surface") != wm.surface:
        return
    for name in power_path(wm):
        p = projects.get(name, {})
        if rebuilding(p):
            return p


def power_priority(wm):
    """Do not lose the entire grid while chasing a series of distant breaches."""
    damaged=power_damage(wm)
    if not damaged:
        return 722
    if ((damaged.get("id")=="bus-station" or damaged.get("id","").startswith("bus-regional-station")) and wm.complete
            and wm.fresh("view","world","inv","self") and not any(
                e[1]=="unit" and dist(wm.pos,e[2:4])<36 for e in wm.view.get("enemies",()))):
        # Restore a cold bank before supplying the port or a new workshop.
        # Real loss of multiple pieces matters here, not theoretical peak load alone.
        power=wm.mem.get("power",{})
        if (damaged.get("kind")=="belt-power" and damaged.get("owner")=="self"
                and (len(damaged.get("missing_units",{}))>=6 or 0<=wm.tick-damaged.get("bank_recovery",-18000)<18000)
                and not wm.players and not wm.mem.get("shared")
                and not wm.me.get("remote_view") and not wm.mem.get("expedition") and not wm.mem.get("cargo")
                and power.get("network") and power.get("capacity_kw",0)<power.get("load_kw",0)):
            return 730
        return 725
    station=wm.mem.get("factory_bus",{}).get("station_guard",{}).get("pos")
    if not station:
        return 722
    from faiThink.skills.military import TOWER,rounds
    if any(rounds(g)>=5 and dist(g["pos"],station)<16 for g in wm.registry.local(wm.surface,TOWER)):
        return 724
    return 722


def local_outages(wm):
    """Affordable, previously installed outpost repairs within this work area."""
    from collections import Counter
    from faiThink.plan.economy import hand_bill
    from faiThink.skills.logistics_self import pending_materials
    if dist(wm.local["base"],wm.pos)<=100:
        return
    for pid in wm.mem.get("factory_bus",{}).get("jobs",()):
        p=wm.registry.projects.get(pid,{})
        if (not rebuilding(p) or p.get("surface")!=wm.surface or p.get("owner")!="self"
                or p.get("transport")!="belt" or not (p.get("kind")=="belt-mine" or
                (p.get("kind")=="district" and pid.startswith("bus-regional-") and "-link-" in pid))):
            continue
        lost=[r for r in p["parts"] if (key:=slot_key(wm.surface,position(r))) not in wm.registry.owned
              and key not in p.get("dry_slots",{})]
        if not lost or not all(dist(position(r),wm.pos)<52 for r in lost):
            continue
        need=pending_materials(wm,Counter(r["item"] for r in lost))
        bill=hand_bill(need,wm.stock,wm.done)
        if not bill.locked and not bill.missing:
            yield pid


def mass_damage(wm):
    """Several concurrent breaches require a continuous repair shift."""
    bus=wm.mem.get("factory_bus",{})
    if ("blue" not in bus.get("stages",{}) or wm.surface!="nauvis"
            or wm.players or wm.mem.get("shared") or not wm.complete):
        return False
    down=lost=0
    for k in bus.get("jobs",()):
        p=wm.registry.projects.get(k,{})
        if (rebuilding(p) and p.get("confirmed") and p.get("surface")==wm.surface and p.get("owner")=="self"
                and (p.get("installed") is not None or p.get("produced_tick"))):
            # One chemical factory can lose an entire belt, several
            # assemblers and a power spine while counting as one job.
            # Only previously acknowledged slots count as casualties.
            dry=p.get("dry_slots",{})
            missing=sum(key not in wm.registry.owned and key not in dry for key in p["confirmed"])
            down+=int(missing>0)
            lost+=missing
            if down>=6 or lost>=35:
                bus["repair_until"]=wm.tick+7200
                return True
    # Finish the last few connections after the count falls below 35.
    # A fresh planned factory cannot prolong the emergency shift.
    if not lost:
        bus.pop("repair_until",None)
    return bool(lost and 0<bus.get("repair_until",0)-wm.tick<=7200)


def mine_repair(wm):
    """Keep the paid repair of a large ore source together through the trip home."""
    from collections import Counter
    from faiThink.plan.economy import hand_bill
    from faiThink.skills.logistics_self import pending_materials
    from faiThink.plan.field_repair import station_feeder,ore_source
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or not wm.complete or not bus
            or wm.players or wm.mem.get("shared") or wm.mem.get("cargo") or wm.mem.get("expedition")):
        return
    # Prefer the lost drill bank over a smaller disconnected feeder.
    # Continue with the same mine once fewer than three drills remain.
    jobs=[]
    for pid in bus.get("jobs",()):
        p=wm.registry.projects.get(pid,{})
        if (not (ore_source(p) or station_feeder(wm,p))
                or p.get("owner")!="self"
                or p.get("surface")!=wm.surface or p.get("transport")!="belt" or p.get("kind")!="belt-mine"
                or not p.get("installed") or not rebuilding(p)):
            continue
        absent=Counter(r["item"] for r in p["parts"]
                       if (key:=slot_key(wm.surface,position(r))) not in wm.registry.owned
                       and key not in p.get("dry_slots",{}) and p.get("confirmed",{}).get(key)==r["item"])
        # A pair of lost drills on a multi-belt field can prevent
        # commissioning a different, already paid outlet of the same field.
        parallel=(absent["electric-mining-drill"]>=2 and sum(absent.values())>=6 and
                  any(q.get("ore_bank")==p.get("district") and q.get("feed_per_min",0)>=300
                      for q in bus.get("spares",()) if q.get("ore_bank")))
        if not absent or (absent["electric-mining-drill"]<3 and not parallel and not (
                bus.get("current")==pid and wm.mem.get("active_job",{}).get("name")=="repair-supply")):
            continue
        bill=hand_bill(pending_materials(wm,absent),wm.stock,wm.done)
        if not bill.missing and not bill.locked:
            focus=p.get("regional_mine") or position(p["parts"][0])
            jobs.append((-absent["electric-mining-drill"],dist(focus,wm.pos),pid))
    if jobs:
        return min(jobs)[2]


def nearby_feed(wm):
    """Close a paid gap in ore, fuel or research feeds as the builder passes."""
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.mem.get("goal")!="auto"
            or wm.mem.get("cargo") or wm.mem.get("expedition") or wm.me.get("remote_view")
            or wm.mode!="normal" or wm.queued or not wm.complete or not wm.fresh("self","view","world","inv")
            or "blue" not in bus.get("stages",{}) or not wm.stock["transport-belt"]
            or dist(wm.pos,wm.local["base"])>125 or power_damage(wm)
            or any(e[1]=="unit" and dist(e[2:4],wm.pos)<45 for e in wm.view.get("enemies",()))):
        return
    for pid in bus.get("jobs",()):
        p=wm.registry.projects[pid]
        lab_feed=(pid in bus["stages"]["blue"] and pid.startswith("bus-blue-link-"))
        if (p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("transport")!="belt"
                or not p.get("installed") or not rebuilding(p)
                or not (p.get("kind")=="belt-mine" or (p.get("kind")=="district"
                        and (lab_feed or pid.startswith("bus-regional-") and "-link-" in pid)))):
            continue
        rows=[r for r in p["parts"] if (key:=slot_key(wm.surface,position(r))) not in wm.registry.owned
              and key not in p.get("dry_slots",{})]
        if (1<=len(rows)<=min(16,wm.stock["transport-belt"]) and all(r["item"]=="transport-belt"
                and p.get("confirmed",{}).get(slot_key(wm.surface,position(r)))==r["item"]
                and dist(position(r),wm.pos)<=(60 if lab_feed and wm.research_stalled else 38)
                and wm.visible(position(r)) for r in rows)):
            return pid


def lab_repair(wm):
    """Use existing parts at a broken laboratory before fetching replacements."""
    pid="bus-chemical-labs"
    p=wm.registry.projects.get(pid,{})
    if (not p.get("installed") or not rebuilding(p) or p.get("owner")!="self"
            or p.get("surface")!=wm.surface or p.get("transport")!="belt" or wm.mode!="normal"
            or wm.mem.get("expedition") or wm.mem.get("cargo") or wm.mem.get("goal")!="auto"
            or not wm.complete or not wm.fresh("view","inv","world") or wm.queued):
        return
    stock=wm.stock
    for row in p["parts"]:
        pos=position(row)
        if (not stock[row["item"]] or dist(wm.pos,pos)>60 or not wm.visible(pos)
                or row.get("type")=="output" or wm.tile(pos)!="."):
            continue
        key=slot_key(wm.surface,pos)
        if key not in wm.registry.owned and p.get("confirmed",{}).get(key)==row["item"]:
            return pid


def supplies_priority(wm):
    from faiThink.plan import siege
    if (wm.surface=="nauvis" and wm.complete and not wm.me.get("remote_view")
            and not wm.players and not wm.mem.get("shared") and not power_damage(wm)
            and not wm.mem.get("cargo") and not wm.mem.get("expedition")
            and not any(e[1]=="unit" and dist(e[2:4],wm.pos)<36 for e in wm.view.get("enemies",()))
            and ((dist(wm.local["base"],wm.pos)>120 and next(local_outages(wm),None)) or mine_repair(wm)
                 or nearby_feed(wm) or lab_repair(wm))):
        # Prefer a complete repair kit over a fresh depot trip.
        return 725
    if siege.needed(wm):
        return 722
    if (mass_damage(wm) and not power_damage(wm) and not wm.stock["gun-turret"]
            and not wm.queued["gun-turret"] and not any(e[1]=="unit" and dist(e[2:4],wm.pos)<36
                                                       for e in wm.view.get("enemies",()))):
        # At equal rank a remote repair retains the last-task bonus,
        # even after steel for the first oil defence is ready.
        if siege.priority_battery(wm):
            return 723
        return 724
    return 722


def emergency_supply(wm):
    """Finish a severed feed before making individual magazines indefinitely."""
    bus=wm.mem.get("factory_bus",{})
    if (not bus or wm.surface!="nauvis" or not wm.complete or wm.me.get("remote_view")
            or wm.players or wm.mem.get("shared") or power_damage(wm)):
        return
    projects=wm.registry.projects
    if not projects.get("bus-power",{}).get("produced_tick"):
        return
    # The crew may have built the entire mine and its long belt before a
    # raid on the city end. This line has no first installation tick yet.
    candidates=list(local_outages(wm))
    if local:=nearby_feed(wm):
        candidates.append(local)
    if mine:=mine_repair(wm):
        candidates.append(mine)
    if lab:=lab_repair(wm):
        candidates.append(lab)
    from faiThink.plan.field_repair import station_feeder
    for pid in bus.get("jobs",()):
        p=projects.get(pid,{})
        if rebuilding(p) and station_feeder(wm,p):
            if any(k not in wm.registry.owned and k not in p.get("dry_slots",{}) for k in p.get("confirmed",{})):
                candidates.append(pid)
    for pid in bus.get("jobs",()):
        p=projects.get(pid,{})
        if (p.get("reserve_ore")!="iron-ore" or p.get("status") not in ("building","degraded")
                or not (p.get("field_departure") or rebuilding(p))):
            continue
        if rebuilding(p) or (len(p.get("confirmed",{}))>=.85*len(p["parts"]) and
                all(slot_key(wm.surface,position(r)) in wm.registry.owned
                    for r in p["parts"] if r["item"]=="electric-mining-drill")):
            candidates.append(pid)
    if mass_damage(wm):
        # Oil and steel unlock the first sustained defence. A batch of
        # replacement labs can otherwise consume the entire repair shift.
        from faiThink.plan.siege import restore_oil_defence
        if (not candidates and not any(p.get("kind")=="flame" and p.get("status")=="running"
                                      for p in projects.values())):
            if step:=restore_oil_defence(wm):
                return step
        if not candidates:
            from faiThink.planners.green_support import paid_link
            candidates.extend(paid_link(wm))
        # Feed the original copper workshop and both iron banks first.
        # Return the green pack and engine inputs to service before the
        # longer rebuild of the second copper smelter and remote sites.
        urgent=("bus-station","bus-second-grid","bus-second-link-second-iron-ore-","bus-second-iron-ore",
                "bus-second-link-kiln-coal-c-","bus-second-iron-plate","bus-second-link-second-iron-plate-",
                "bus-link-mine-copper-ore-copper-ore","bus-mine-copper-ore","bus-expand-copper-ore",
                "bus-copper-plate","bus-logistic-science-pack","bus-laboratory",
                "bus-kiln-grid","bus-kiln-link-","bus-steel-plate","bus-blue-link-steel-plate-")
        core=[pid for pid in bus["jobs"] if rebuilding(projects[pid]) and pid.startswith(urgent)]
        candidates.extend(sorted(core,key=lambda k:next(i for i,t in enumerate(urgent) if k.startswith(t))))
    # A raid can interrupt engine inputs or destroy the chemical lab
    # belt while distant copper repairs are ongoing. Restore the active
    # research chain before dispatching another outpost order.
    if bus.get("stages",{}).get("blue"):
        for pid in bus["stages"]["blue"]:
            if pid!="landing-nauvis" and rebuilding(projects.get(pid,{})):
                candidates.append(pid)
    ap="piercing-rounds-magazine"
    for pid in ("bus-materials","bus-tools",*bus.get("stages",{}).get(ap,()),"bus-pickup-"+ap):
        if rebuilding(projects.get(pid,{})):
            candidates.append(pid)
    for pid in candidates:
        p=projects[pid]
        if p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("transport")!="belt":
            continue
        bus["current"]=pid
        if pid==mine:
            from faiThink.planners.mine_flame import pack_defence
            if step:=pack_defence(wm,pid):
                return step
        if step:=construct(wm,p):
            return step
        if p["status"] not in ("installed","running","commissioning"):
            return


def recover_iron(wm):
    """Restore the only plate supply before dependent buildings or routine refills."""
    projects = wm.registry.projects
    bus = wm.mem.get("factory_bus")
    if (not bus or wm.surface != "nauvis" or wm.me.get("remote_view") or not wm.complete
            or projects.get("bus-second-iron-plate", {}).get("produced_tick")
            or not projects.get("bus-iron-plate", {}).get("produced_tick")
            or power_damage(wm)):
        return
    for pid in ("bus-mine-iron-ore","bus-link-mine-iron-ore-iron-ore","bus-iron-plate",
                "bus-link-smelting-iron-plate","bus-production","bus-expand-iron-ore"):
        p=projects.get(pid,{})
        if not rebuilding(p):
            continue
        if pid=="bus-expand-iron-ore" and not wm.stock["electric-mining-drill"]:
            drills=wm.registry.local(wm.surface,"electric-mining-drill")
            active=sum(e["project"] in ("bus-mine-iron-ore",pid) and e.get("status") in
                       ("working","waiting_for_space_in_destination") for e in drills)
            if active>=5:
                return
        bus["current"]=pid
        wm.mem["waiting"]="抢修铁矿、熔炼和板材供应"
        return construct(wm,p)


def rebuild_starter(wm, starter):
    from faiThink.skills.power import steam
    if starter.get("status") in ("degraded", "installed", "building"):
        wm.mem["waiting"] = "恢复电矿启动所需的水泵与蒸汽机"
        ready, step = steam(wm)
        if ready:
            starter["status"] = "running"
        return step


def generator_running(wm):
    """A severed branch can leave a dark lab while the main grid still runs.
    Burning coal at the old starter cannot reconnect that branch."""
    grid=wm.mem.get("power",{})
    if not grid.get("network") or not wm.fresh("world") or not grid.get("capacity_kw"):
        return False
    if any(e.get("electric_net")==grid["network"] and e.get("status")=="working"
           and 0<=wm.tick-e["last"]<=1200 for e in wm.registry.local(wm.surface,"steam-engine")):
        return True
    # The plant leaves the camera on a long trip. A live, powered load on
    # the same network rules out a total shutdown. Stale nameplate data or
    # appliances on another grid do not.
    live={"electric-mining-drill","assembling-machine-2","assembling-machine-3","lab",
          "pumpjack","electric-furnace","chemical-plant","oil-refinery","rocket-silo"}
    return any(e.get("electric_net")==grid["network"] and e["name"] in live and
               e.get("status")=="working" and 0<=wm.tick-e["last"]<=240
               for e in wm.registry.local(wm.surface))


def restore_power(wm):
    """Rebuild broken power/coal links, then prime a cold system exactly where needed."""
    if not wm.complete or wm.surface != "nauvis" or wm.me.get("remote_view"):
        return
    bus = wm.mem.get("factory_bus")
    plant = wm.registry.projects.get("bus-power", {})
    if not bus:
        return
    if plant.get("installed") is None:
        # The starter is still the only possible supply for the first coal
        # drills. Destruction during bus construction must not retire it.
        return rebuild_starter(wm, wm.registry.projects.get("steam-1", {}))
    for name in power_path(wm):
        p=wm.registry.projects.get(name,{})
        if not rebuilding(p):
            continue
        bus["current"] = p["id"]
        wm.mem["waiting"] = "优先抢修供电与供煤线路"
        if (p.get("kind")=="belt-power" and p.get("installed") and len(p.get("missing_units",{}))>=6
                and (not p.get("bank_recovery") or p["bank_recovery"]<p["installed"])):
            p["bank_recovery"]=wm.tick
        step=construct(wm,p)
        if step or p["status"] not in ("installed","commissioning","running"):
            return step
    if plant.get("status") not in ("installed", "running") or generator_running(wm):
        return
    # A previous running flag survives a blackout. Use observed generation
    # and inputs instead. Don't loop between cold boilers outside our view.
    rows = [e for e in wm.registry.local(wm.surface) if e["project"] in ("bus-power","bus-expand-power")]
    boilers = [e for e in rows if e["name"] == "boiler"]
    if not boilers or any(e.get("status") != "no_fuel" for e in boilers):
        return
    if any(e["name"] == "steam-engine" and e.get("status") == "working" for e in rows):
        return
    if not any(e.get("status") == "no_power" for e in wm.registry.local(wm.surface)
               if e["name"] in ("electric-mining-drill","lab","assembling-machine-1")):
        return
    if wm.tick - bus.get("last_prime", -3600) < 1800:
        return
    # Belt boilers are exclusively fed by inserters. Bootstrap the coal
    # loop from its separate steam set, even if that set needs rebuilding.
    pid = "steam-1"
    starter = wm.registry.projects.get(pid, {})
    if (starter.get("surface") != wm.surface or starter.get("kind") != "steam"
            or starter.get("transport") == "belt" or not starter.get("burners")):
        return
    if starter.get("status") not in ("running", "commissioning"):
        return rebuild_starter(wm, starter)
    pos = starter["burners"][0]
    if not wm.visible(pos):
        return walk(wm, pos, "检查停电后的启动锅炉", project=pid)
    row = wm.at(pos, "boiler")
    if not wm.registry.owns(wm.surface, row) or row.get("status") != "no_fuel":
        return
    from faiThink.skills.base import transfer
    from faiThink.skills.logistics_self import acquire
    if not wm.stock["coal"]:
        return acquire(wm, "coal", 12, pid)
    step = transfer(wm, "fuel", row, "coal", min(wm.stock["coal"], wm.cfg["factory"]["boiler_fill"]),
                    pid, "电煤循环停机，点燃启动锅炉恢复采煤")
    step.expect["black_start"] = True
    return step


def fuel(wm):
    plant=wm.registry.projects.get(PREFIX+"power",{})
    # A rebuilt main station shouldn't send us back to every obsolete
    # startup furnace while waiting for the first restored steam reading.
    running=plant.get("status")=="running" or bool(plant.get("produced_tick"))
    if not running:
        return maintenance(wm)
    # A cold coal belt cannot power its own electric drills. Re-ignite only
    # the starter boiler, leaving the permanent boiler feed untouched.
    plants=[e for e in wm.registry.local(wm.surface,"boiler") if e["project"] in ("bus-power","bus-expand-power")
            and wm.tick-e["last"]<=600]
    mines=[e for e in wm.registry.local(wm.surface,"electric-mining-drill")
           if wm.tick-e["last"]<=600]
    if not generator_running(wm) and ((plants and all(e.get("status")=="no_fuel" for e in plants)) or
            (mines and all(e.get("status")=="no_power" for e in mines))):
        if step:=maintenance(wm,boilers_only=True):
            wm.mem["waiting"]="煤带断电，重新点燃启动锅炉"
            return step
    if wm.registry.projects.get(PREFIX+COPPER,{}).get("status")!="running":
        return maintenance(wm,exclude_steam=True)


async def trial(wm,store):
    from faiThink.skills.power import steam
    if not set(TECH)<=wm.done:
        wm.mem["waiting"]="试验要求已解锁红绿瓶及电矿"
        return
    ready,step=steam(wm,engines=2)
    if not ready:
        return step
    if step:=fuel(wm):
        return step
    if "M2.3" in wm.mem["finished"]:
        wm.mem["goal_complete"]=True
        return
    return await advance(wm,store)


def survey_points(wm):
    anchors=[]
    for pid in ("starter-iron-ore-1","starter-copper-ore-1","starter-coal-1","steam-1"):
        if p:=wm.registry.projects.get(pid):
            anchors.append(position(p["parts"][0]))
    anchors=anchors or [wm.local["base"]]
    # faiDo observes five whole chunks across, centered on the player's chunk.
    low=[min(z) for z in zip(*anchors)]
    high=[max(z) for z in zip(*anchors)]
    center=[floor((a+b)/64) for a,b in zip(low,high)]
    options=[]
    for dx in range(-2,3):
        for dy in range(-2,3):
            q=[(center[0]+dx)*32+16,(center[1]+dy)*32+16]
            score=sum(max(0,abs(a-b)-70)**2 for pt in anchors for a,b in zip(pt,q))
            options.append((score+dist(wm.local["base"],q)*.1,q))
    return [q for _,q in sorted(options)]


async def design(wm,store):
    if not wm.complete or not wm.fresh("view","world"):
        wm.mem["waiting"]="等待完整厂区视野"
        return
    trial=wm.mem.setdefault("bus_survey",dict(index=0))
    points=survey_points(wm)
    center=points[trial["index"]%len(points)]
    if any(floor(a/32)!=floor(b/32) for a,b in zip(wm.pos,center)):
        return walk(wm,center,"勘察矿区、岸线及总线走廊",tol=5,project="factory")
    wm.mem["waiting"]="核对矿带、冶炼、板材及科研区的连通性"
    local=World(wm.cfg,dict(projects=wm.registry.projects.copy(),owned=wm.registry.owned.copy(),
                             surfaces={wm.surface:wm.local.copy()},forbidden=wm.mem.get("forbidden",[])))
    local.observe(wm.status,wm.frames.copy())
    try:
        from faiThink.planners.survey_worker import propose
        blocks,edges=await propose(local,wm,store.folder)
        if wm.surface==local.surface and wm.alive and not wm.mem.get("paused"):
            register(wm,store,blocks,edges)
    except ValueError as exc:
        trial.update(error=str(exc),index=trial["index"]+1)
        wm.mem["blocker"]=str(exc)
        store.commit(wm.tick,"survey_failed",dict(reason=str(exc),center=center),wm.mem)
    return None


def close_repair(wm,p):
    """A higher-priority interruption may follow the last verified placement."""
    if (not rebuilding(p) or not p.get("installed") or not p.get("confirmed")
            or p.get("owner")!="self" or p.get("surface")!=wm.surface
            or p.get("meters") or p.get("freight") or p.get("pending_recipes")
            or p.get("kind")=="rail-network" or not wm.complete or not wm.fresh("view","world")
            or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or any(k not in wm.registry.owned and k not in p.get("dry_slots",{}) for k in p["confirmed"])):
        return
    from faiThink.skills.district import survey
    try:
        missing,step=survey(wm,p)
    except ValueError:
        return
    if missing or step or p.get("pending_recipes"):
        return
    p.update(status="installed",repaired_tick=wm.tick)
    for key in ("shopping","shopping_left","collecting"):
        p.pop(key,None)


def update(wm,store):
    bus=wm.mem["factory_bus"]
    reg=wm.registry
    jobs=[reg.projects[pid] for pid in bus["jobs"]]
    job_ids=set(bus["jobs"])
    bus["assembled"]=sum(row["project"] in job_ids for row in reg.owned.values())
    for p in jobs:
        if rebuilding(p):
            close_repair(wm,p)
        if p["status"] == "awaiting-research":
            from faiThink.plan.economy import unlocks
            if unlocks(wm.done).intersection(p.get("pending_recipes", ())):
                p["status"] = "building"
        if p["status"]=="installed" and has_output(wm,p):
            p.update(status="running",started=wm.tick,produced_tick=wm.tick)
    for mid in ("M1.7","M2.1","M2.2","M2.3","M2.4","M2.5"):
        if not record(wm,store,mid):
            wm.mem["milestone"]=mid
            break
    else:
        wm.mem["milestone"]=next((k for k in PLAYBOOK if k.startswith("M3.") and k not in wm.mem["finished"]),"M4.1")
    if "kiln" in bus.get("stages",{}) and "M3.5" not in wm.mem["finished"]:
        # Throughput sampling continues in parallel. Count actual steel activity
        # as soon as it is seen, even while building the stone branch.
        from faiThink.plan.extensions import track_industry
        track_industry(wm,store)
    # Production benchmarks are recorded independently. Keep reporting the
    # active orbital project throughout construction, not just on survey ticks.
    if bus.get("launch_phase") and reg.projects.get("bus-chemical-science-pack",{}).get("produced_tick"):
        wm.mem["milestone"]=bus["launch_phase"]
    return jobs


def laboratory_order(wm,preference=None):
    """Keep research running while a long repair job owns the construction queue."""
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or wm.mem.get("expedition") or wm.mem.get("cargo") or not wm.complete
            or not wm.fresh("research","world") or "blue" not in wm.mem.get("factory_bus",{}).get("stages",{})
            or not wm.registry.projects.get("bus-chemical-science-pack",{}).get("produced_tick")
            or any(e[1]=="unit" and dist(e[2:4],wm.pos)<25 for e in wm.view.get("enemies",()))):
        return
    from faiThink.plan.security import technology,BLACK
    if (wm.registry.projects.get("bus-"+BLACK,{}).get("produced_tick")
            and "flamethrower" not in wm.done):
        if step:=technology(wm,True,defenses_only=True):
            return step
    return research(wm,preference)


def research(wm,preference):
    from faiThink.plan.expeditions import pending
    from faiThink.planners.expedition import flight_research
    targets=pending(wm)
    # Start propulsion and destination research as soon as the first white packs arrive.
    goals=["research-speed-3"] if wm.registry.projects.get("bus-chemical-science-pack",{}).get("produced_tick") else []
    if wm.mem.get("factory_bus",{}).get("oil_connected") and "stone-wall" in wm.done:
        goals.append("gate")
    goals+=[name for m in PLAYBOOK.values() if m["phase"]<=3 for name in m.get("research",())]
    goals+=["research-speed-1","research-speed-2","concrete","battery","advanced-oil-processing","processing-unit","low-density-structure",
            "rocket-fuel","electric-engine","research-speed-3","robotics","logistic-robotics","productivity-module",
            *flight_research(targets[0] if targets else "fulgora"),"research-speed-4","research-speed-5","research-speed-6",
            "toolbelt","radar","landfill","exoskeleton-equipment"]
    goals.extend("planet-discovery-"+target for target in targets[1:])
    goals.extend(name for m in PLAYBOOK.values() if m["phase"] in (4,5) for name in m.get("research",()))
    enabled=[RED]
    for item in (GREEN,"chemical-science-pack","production-science-pack","utility-science-pack"):
        p=wm.registry.projects.get(PREFIX+item,{})
        if p.get("produced_tick"):
            enabled.append(item)
    if wm.registry.projects.get("landing-nauvis",{}).get("received"):
        enabled.append("space-science-pack")
    if step:=next_research(wm,goals,enabled,preference):
        return step
    # After the current launch prerequisites, spend otherwise idle lab
    # cycles on throughput and firepower. Only use packs the factory has made.
    if (wm.mem.get("goal")!="auto" or not wm.mem.get("factory_bus",{}).get("oil_connected")
            or "chemical-science-pack" not in enabled or wm.research.get("current")):
        return
    upgrades=["mining-productivity-1","inserter-capacity-bonus-2","fluid-wagon","mining-productivity-2"]
    if wm.registry.projects.get("bus-military-science-pack",{}).get("produced_tick"):
        enabled.append("military-science-pack")
        upgrades=["refined-flammables-2","physical-projectile-damage-4",*upgrades,
                  "weapon-shooting-speed-4","stronger-explosives-3","energy-shield-equipment","refined-flammables-3",
                  "physical-projectile-damage-5","weapon-shooting-speed-5","laser-weapons-damage-4",
                  "laser-shooting-speed-4","inserter-capacity-bonus-3"]
    return next_research(wm,upgrades,enabled,preference)


def starter_service(wm):
    # Until each belt has independent output the starter furnaces are the
    # construction supply. A destroyed starter must not strand an entire site.
    projects=wm.registry.projects
    for ore, replacement,minimum in (("iron-ore",IRON,2),("coal","power",2),("copper-ore",COPPER,1),("stone","mine-stone",1)):
        if replacement and projects.get(PREFIX+replacement,{}).get("status")=="running":
            continue
        if sum(p["surface"]==wm.surface and p.get("resource")==ore and p["status"]=="running"
               and p["kind"] in ("burner","electric") for p in projects.values())>=minimum:
            continue
        from faiThink.skills.mining import startup
        for i in range(1,minimum+1):
            pid=f"starter-{ore}-{i}"
            if projects.get(pid,{}).get("status")!="running":
                return startup(wm,ore,pid)


def inspection_machine(project):
    """Retired drill slots stay in the blueprint but can never give a fresh reading."""
    dry = project.get("dry_slots", {})
    for row in project["parts"]:
        if row["item"] in ("electric-mining-drill", "steam-engine", "stone-furnace", "steel-furnace"):
            if slot_key(project["surface"], position(row)) not in dry:
                return row


async def advance(wm,store,preference=None):
    if not wm.mem.get("factory_bus"):
        wm.mem["milestone"]="M1.7"
        if wm.registry.projects.get("steam-1",{}).get("status")=="degraded":
            from faiThink.skills.power import steam
            return steam(wm)[1]
        return await design(wm,store)
    bus=wm.mem["factory_bus"]
    prioritize(wm,store)
    budget(wm)
    phase_extraction(wm,store)
    phase_power(wm,store)
    from faiThink.plan.fuel_balance import commission
    commission(wm,store)
    jobs=update(wm,store)
    if step:=research(wm,preference):
        return step
    from faiThink.plan import siege
    if siege.needed(wm):
        # Finish the bookkeeping for a restored site and dispatch straight
        # to the next priority site, without one stray trip across the map.
        finished=set()
        while True:
            site,stage=siege.priority_work(wm,jobs)
            if stage and not wm.queued:
                from faiThink.plan.extensions import survey
                return await survey(wm,store,stage)
            if not site or site["id"] in finished:
                break
            bus["current"]=site["id"]
            wm.mem["waiting"]="恢复科研与防线供给 · "+site["label"]
            if step:=construct(wm,site):
                return step
            if site["status"]=="building":
                return
            finished.add(site["id"])
    from faiThink.skills.stock_taps import commission
    damaged=[p for p in jobs if rebuilding(p)]
    by_id=wm.registry.projects
    from faiThink.plan.progress import expansion_shift,oil_team
    if crew:=oil_team(wm,bus):
        bus["current"]=crew["id"]
        if step:=construct(wm,crew):
            return step
    from faiThink.planners.regional import MAX_AGE
    if (order:=bus.get("infill_order")) and wm.tick-order["created"]>=36000:
        from faiThink.plan.petroleum import resurvey
        resurvey(wm,store)
    for key,limit in (("metal_crew",2*MAX_AGE),("silo_crew",MAX_AGE)):
        crew=bus.get(key)
        if crew and not 0<=wm.tick-crew["started"]<limit:
            # Run the normal timeout path even while a different line is damaged.
            from faiThink.plan import regional
            if key=="metal_crew":
                await regional.expand_metals(wm,store)
            else:
                await regional.silo_connection(wm,store)
    from faiThink.planners import blue_iron,circuit_feeds
    from faiThink.plan.progress import survey_in_progress,workshop_shift
    if ((feed:=circuit_feeds.required(wm,bus)) and not survey_in_progress(bus) and not wm.queued
            and dist(wm.pos,wm.local["base"])<105 and not power_damage(wm)
            and not workshop_shift(wm,bus) and wm.tick-wm.mem.get("under_attack",-10000)>=900):
        from faiThink.plan.extensions import survey
        return await survey(wm,store,feed)
    if (not damaged and blue_iron.due(wm,bus) and not survey_in_progress(bus)
            and not wm.queued and dist(wm.pos,wm.local["base"])<105 and not power_damage(wm)):
        from faiThink.plan.extensions import survey
        return await survey(wm,store,blue_iron.STAGE)
    if expansion_shift(wm,bus):
        from faiThink.plan import space_program
        # All existing work orders are installed. A damaged site elsewhere
        # must not keep the next route survey out of the scheduler forever.
        bus["expansion_check"]=wm.tick
        step=await space_program.advance(wm,store)
        for key in ("metal_crew","silo_crew"):
            if crew:=bus.get(key):
                crew["dispatched"]=True
        if (step or (bus.get("infill_order") and wm.queued)
                or bus.get("metal_crew") or bus.get("silo_crew") or len(bus["jobs"])!=len(jobs)):
            return step
    if bus.get("metal_crew") and not damaged:
        from faiThink.plan.progress import survey_window
        if survey_window(wm,bus):
            from faiThink.plan.regional import expand_metals
            busy,step=await expand_metals(wm,store)
            if busy:
                return step
    if not damaged and all(by_id[k]["status"] in ("running","installed")
                           for k in bus["jobs"][:bus["jobs"].index("bus-power")+1]):
        coal=by_id["bus-mine-coal"]
        plant=by_id["bus-power"]
        if plant["status"]!="running" or coal["status"]!="running":
            q=coal if coal["status"]!="running" else plant
            pos=position(next(d for d in q["parts"] if d["item"] in ("electric-mining-drill","steam-engine")))
            if not wm.visible(pos):
                return walk(wm,pos,"核实自动供煤与供电",project=q["id"])
            wm.mem["waiting"]="检查电矿出煤和燃煤电站启动"
            return
    if not damaged and (by_id["bus-power"]["status"]=="running" or bus.get("extraction_order")):
        from faiThink.skills.grid_repair import reconnect
        if step:=reconnect(wm):
            return step
    if not damaged:
        for materials,upstream in ((True,"production"),(False,GREEN)):
            if wm.registry.projects[PREFIX+upstream]["status"] in ("installed","commissioning","running"):
                ready,step=commission(wm,materials)
                if not ready:
                    bus["current"]="bus-materials" if materials else "bus-tools"
                    return step
    if not damaged:
        from faiThink.plan.regional import expand_power
        busy,step=await expand_power(wm,store,urgent=True)
        if busy:
            return step
        if "silo-1" in by_id and not any(p["status"]=="building" for p in jobs):
            from faiThink.skills.productivity import install
            if step:=install(wm):
                return step
    from faiThink.planners import green_support
    bridge={pid for stage in green_support.RECIPES for pid in bus.get("stages",{}).get(stage,())}
    if (not wm.queued and not wm.mem.get("expedition") and wm.complete and wm.fresh("view","world")
            and (not damaged or green_support.local_repair(wm,damaged))
            and (dist(wm.local["base"],wm.pos)<115 or not any(
                p["status"] in ("planned","building") for p in jobs))):
        for stage in green_support.RECIPES:
            if green_support.due(wm,stage):
                from faiThink.plan.extensions import survey
                return await survey(wm,store,stage)
    if not damaged:
        from faiThink.skills.stock_taps import circuit_stock
        if step:=circuit_stock(wm):
            return step
        if by_id.get("bus-chemical-science-pack",{}).get("status") in (
                "awaiting-research","commissioning","installed","running"):
            from faiThink.skills.upgrades import refit
            if step:=refit(wm,opportunistic=True):
                return step
    from faiThink.plan.extensions import construction_rank
    # Also handle existing saves whose labs were ordered ahead of their oil supply.
    ready_jobs = [q for q in jobs if q["status"] in ("planned","building")]
    # Completing a site is a bookkeeping transition. If the next site is
    # ready, propose its first action before lower-priority patrols can leave.
    seen=set()
    local_bridge=([q for q in ready_jobs if q["id"] in bridge] if bridge and damaged
                  and green_support.local_repair(wm,damaged) else [])
    if bridge and damaged and not local_bridge:
        local_bridge=[by_id[k] for k in green_support.paid_link(wm)]
    if not damaged and ready_jobs:
        from faiThink.planners.furnace_start import ahead,outlet
        if link:=outlet(wm,ready_jobs):
            local_bridge.append(link)
        elif stage:=ahead(wm):
            if stage not in bus["stages"]:
                from faiThink.plan.extensions import survey
                return await survey(wm,store,stage)
            local_bridge.extend(q for q in ready_jobs if q["id"] in bus["stages"][stage])
    from faiThink.plan.progress import workshop_order
    if workshop_shift(wm,bus):
        local_bridge=workshop_order(wm,bus)+local_bridge
    for p in [*local_bridge,*damaged,*sorted(ready_jobs,key=lambda q:construction_rank(q["id"]))]:
        if p["id"] in seen:
            continue
        seen.add(p["id"])
        bus["current"]=p["id"]
        wm.mem["waiting"]="准备"+p["label"]
        if (p.get("district")=="space-platform-foundation" and p["status"]!="degraded" and
                not p.get("robot_done") and by_id.get("bus-flying-robot-frame",{}).get("produced_tick")):
            from faiThink.skills.robots import workshop
            return await workshop(wm,p)
        step=construct(wm,p)
        if step or p["status"] not in ("installed","commissioning","awaiting-research"):
            return step
    bus.pop("current",None)
    bus.setdefault("installed",wm.tick)
    for p in jobs:
        if p["status"]=="installed" and p["kind"] in ("belt-power","belt-mine","belt-smelt"):
            mid = inspection_machine(p)
            if mid is None or wm.tick < p.get("inspect_after", 0):
                continue
            seen=wm.registry.owned.get(slot_key(wm.surface,position(mid)),{})
            if not wm.visible(position(mid)) and seen.get("last",-1)<p.get("installed",0):
                step = walk(wm,position(mid),"检查"+p["label"],project=p["id"])
                step.expect["inspection"] = True
                return step
    tools=wm.registry.projects.get("bus-tools")
    if tools and tools["status"]!="running" and not wm.visible(tools["anchor"]):
        return walk(wm,tools["anchor"],"核对带式建材区实际产出",project=tools["id"])
    # Keep the rate milestones honest without blocking a working factory on a
    # ten-minute benchmark or a saturated belt when research has paused.
    producing=all(by_id[PREFIX+k].get("produced_tick") for k in (RED,GREEN))
    if (producing or "M2.3" in wm.mem["finished"]) and wm.mem.get("goal")!="district":
        from faiThink.plan.extensions import advance as expand
        return await expand(wm,store)
    for p in jobs:
        if p.get("meters") and "M2.3" not in wm.mem["finished"] and wm.tick-p.get("meter_at",0)>900:
            if not all(wm.visible(pos) for pos in p["meters"]):
                return walk(wm,p["meters"][len(p["meters"])//2],"核对"+p["label"]+"产量",project=p["id"])
    wm.mem["waiting"]="总线运行中，核对加工完成数与实验室耗用"
