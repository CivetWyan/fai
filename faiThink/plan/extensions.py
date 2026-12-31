"""Continue the same physical factory after the red/green milestone."""
from math import floor

from faiThink.core.registry import position
from faiThink.plan.milestones import record
from faiThink.planners.branches import BLUE, BRICK, STEEL, foundation
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_blocks import COPPER, IRON, tile
from faiThink.skills.base import walk
from faiThink.skills.district import construct
from faiThink.skills.stock_taps import taps

LABELS = {"regional-station":"跨区煤矿、取水与蒸汽电站","station":"第二电站与独立煤带","kiln":"炼钢、石砖与原料分流", "second":"第二冶炼区和板材总线汇流",
          "blue":"石油化工与蓝瓶科研"}
from faiThink.planners import industry_bus
LABELS.update(industry_bus.LABELS)
LABELS["solid-fuel-recovery"]="回收副产石油气并入火箭固体燃料带"
from faiThink.planners import blue_iron,boiler_feed,circuit_feeds,copper_support,flow,green_support
LABELS[boiler_feed.STAGE]="从备用矿区煤带分流，补给老锅炉和熔炉"
LABELS[circuit_feeds.PROCESSOR]="从有余量的铁板带向处理器绿电路补铁"
LABELS[copper_support.STAGE]="从富余铜板带直供红电路线缆"
LABELS[copper_support.SECOND]="从红电路富余铜板带分流至绿电路线缆"
LABELS[blue_iron.STAGE]="从上游铁板带补给蓝瓶专线"
LABELS[flow.STAGE]="从在产冶炼段补给手雷铁板"
LABELS[green_support.STAGE]="第二冶炼区补给绿瓶齿轮铁板"
LABELS[green_support.CIRCUITS]="利用机械臂余料补给绿瓶电路板"
LABELS[green_support.BELTS]="利用余料带为绿瓶传送带工位补铁"
LABELS[green_support.ARMS]="第二冶炼区补给绿瓶机械臂铁板"
from faiThink.planners.nauvis_metals import LINES as METALS, HULL_STEEL
LABELS[HULL_STEEL]="平台地基专用钢材冶炼区"
LABELS.update({"regional-"+item:"跨区供矿与"+line[2]+"扩产" for item,line in METALS.items()})
MILESTONES=("M3.1","M3.2","M3.3","M3.4","M3.5")


def chemical_priority(pid):
    return pid not in ("bus-blue-grid", "bus-petrochem", "bus-water-chemical",
                       "bus-blue-link-smelter-coal-c-coal")


def construction_rank(pid):
    """Feed engines while the rest of the campus is under construction."""
    if pid=="bus-solid-fuel-recovery" or pid.startswith(tuple("bus-"+s+"-" for s in circuit_feeds.STAGES)):
        return 0
    if not chemical_priority(pid) or pid.startswith(tuple("bus-"+s+"-" for s in green_support.RECIPES)):
        return 0
    if pid in ("bus-chemical-labs","bus-blue-link-laboratory-packs",
               "bus-blue-link-chemical-science-pack-chemical-science-pack"):
        return 3
    if pid.startswith("bus-blue-link-") and not pid.endswith(("-iron-plate","-steel-plate")):
        return 2
    return 1


def pipeline_ready(wm):
    """Start the long run when its non-handcraftable component is proven."""
    bus=wm.mem.get("factory_bus") or {}
    if (not bus.get("stages",{}).get("blue") or bus.get("oil_connected")
            or wm.surface!="nauvis" or wm.players or wm.mem.get("shared")):
        return False
    if bus.get("pipe_departure") or bus.get("oil_segments"):
        return True
    if wm.stock["pump"]>=2 or wm.stock["engine-unit"]>=2:
        return True
    return sum(e.get("products_finished",0) for e in wm.registry.local(wm.surface,"assembling-machine-2")
               if e.get("recipe")=="engine-unit" and e["project"]=="bus-"+BLUE)>=2


def oil_supply(wm):
    """Prepare the crude connection in parallel with the remaining unlocks."""
    bus = wm.mem.get("factory_bus", {})
    jobs = bus.get("stages", {}).get("blue", [])
    if not jobs or "well-1" not in wm.registry.projects or not wm.complete:
        return
    from faiThink.plan.district import rebuilding
    projects = wm.registry.projects
    if (projects["well-1"]["status"] != "running" or "bus-petrochem" not in jobs
            or any(projects[k]["status"] not in ("installed", "running", "awaiting-research")
                   for k in jobs if not chemical_priority(k))
            or any(rebuilding(projects[k]) for k in bus["jobs"])):
        return
    from faiThink.skills.oil_trunk import feed
    ready, step = feed(wm)
    if not ready:
        bus["current"] = step.project if step and step.project in projects else "bus-petrochem"
    return step


def register(wm,store,stage,blocks,edges):
    bus=wm.mem["factory_bus"]
    base=foundation(wm)
    root=wm.registry.projects.get("steam-1",{}).get("pole")
    report=audit([base,*blocks],root)
    if report["issues"]:
        raise ValueError(report["issues"][0])
    rows=base.rows+[r for block in blocks for r in block.rows]
    for a,b in report["underground"]:
        if a>=len(base.rows) or b>=len(base.rows):
            if min(a,b)<len(base.rows):
                raise ValueError("扩建不能改变已投运地下带配对")
            rows[a]["partner"]=position(rows[b])
            rows[b]["partner"]=position(rows[a])
    special={"rocket-silo":"silo-1","orbital-pad":"landing-nauvis"}
    ids=[special.get(block.key,"bus-"+block.key) for block in blocks]
    if len(set(ids))!=len(ids) or any(k in wm.registry.projects for k in ids) or any(not q.rows for q in blocks):
        raise ValueError("重复的扩建工地")
    for pid,block in zip(ids,blocks):
        label="跨区煤矿与蒸汽电站 "+stage.rsplit("-",1)[-1] if stage.startswith("regional-station-") else LABELS[stage]
        opts=dict(transport="belt",district=block.key,label=label,stage=stage)
        kind="district"
        if supply:=next((r for r in block.rows if r.get("supply_train")),None):
            opts.update(supply_train=supply["supply_train"],supply_limit=supply["supply_limit"])
        if branch:=next((r for r in block.rows if r.get("ore_source")),None):
            kind="belt-mine"
            opts.update(resource=branch["material"],ore_source=branch["ore_source"],
                        source_projects=branch["source_projects"])
        elif any(r["item"]=="electric-mining-drill" for r in block.rows):
            kind="belt-mine"
            opts["resource"]=next(r["section"] for r in block.rows if r["item"]=="electric-mining-drill")
        elif block.key in (STEEL,BRICK,"second-"+IRON,"second-"+COPPER):
            kind="belt-smelt"
            opts["product"]=block.key.removeprefix("second-")
        elif block.key==HULL_STEEL or (block.key.startswith("regional-") and block.key[9:] in METALS):
            kind="belt-smelt"
            opts["product"]=STEEL if block.key==HULL_STEEL else block.key[9:]
        elif block.key in ("station","regional-station") or (
                block.key==stage and stage.startswith("regional-station-")):
            kind="belt-power"
        elif block.key in (BLUE,industry_bus.PURPLE,industry_bus.YELLOW):
            kind="belt-science"
            opts.update(product=block.key,target=15,meters=[position(r) for r in block.rows if r.get("recipe")==block.key])
        elif block.key=="rocket-silo":
            kind="silo"
            opts.update(silo=position(next(r for r in block.rows if r["item"]=="rocket-silo")),
                        inputs=[],platform=dict(name="faiThink-"+wm.me["name"]+"-"+str(wm.tick)))
        elif block.key=="orbital-pad":
            kind="landing"
            opts.update(outlet=position(next(r for r in block.rows if r["item"]=="cargo-landing-pad")),
                        inputs=[],orders={})
        elif block.key in industry_bus.LINES:
            kind="belt-line"
            product=industry_bus.GREEN_CHIP if block.key==industry_bus.CPU_GREEN else block.key
            opts.update(product=product)
        for port in block.ports:
            if port["kind"]=="output" and port["item"]==opts.get("product"):
                opts["forecast_rate"]=port["feed_per_min"]
                break
        reserved=block.key=="orbital-pad" and stage=="blue"
        if reserved:
            opts.update(label=LABELS[block.key],stage=block.key)
            bus.setdefault("stages",{})[block.key]=[pid]
        wm.registry.register(pid,wm.surface,wm.tick,kind,block.rows,**opts)["status"]="reserved" if reserved else "planned"
    used=set()
    for e in edges:
        used.update([(e["source"],e["item"],"output"),(e["target"],e["item"],"input")])
    used.update((r["ore_source"],r["material"],"output") for b in blocks for r in b.rows if r.get("ore_source"))
    spares=bus.get("spares",[])+[p for q in blocks for p in q.ports]
    bus["spares"]=[p for p in spares if (p["block"],p["item"],p["kind"]) not in used]
    if stage=="blue":
        # Commission the refinery before the long downstream electronics build.
        ids.sort(key=chemical_priority)
    if stage=="kiln":
        # Complete the iron and fuel paths before starting the longer stone
        # branch. No change to the surveyed route or underground pairs.
        later={"bus-mine-stone","bus-"+BRICK}
        later.update(f"bus-kiln-link-{e['source']}-{e['item']}" for e in edges if e["target"]==BRICK)
        ids.sort(key=lambda pid:pid in later)
    if stage==HULL_STEEL or (stage.startswith("regional-") and stage[9:] in METALS):
        # Keep the return belt alongside its mine. Installing the tap in
        # between would take the character back across the entire district.
        ids.sort(key=lambda pid:pid not in ("bus-"+stage+"-grid","bus-mine-"+stage)
                 and not pid.startswith("bus-"+stage+"-link-mine-"+stage+"-"))
    bus["jobs"].extend(ids)
    bus["count"]+=len(rows)-len(base.rows)
    bus["links"].extend({k:e[k] for k in ("source","target","item","tiles")} for e in edges)
    bus["underground"]=len(report["underground"])
    bus.setdefault("stages",{})[stage]=ids
    bus.pop("installed",None)
    wm.mem["plan_version"]+=1
    wm.mem.pop("blocker",None)
    store.commit(wm.tick,"extension",dict(stage=stage,parts=len(rows)-len(base.rows),links=len(edges)),wm.mem)


def survey_target(wm, center, label, *, field=False):
    """Any reachable tile in the chunk gives the same five-chunk observation."""
    if all(floor(a/32)==floor(b/32) for a,b in zip(wm.pos,center)):
        return None
    x,y=center
    # Stay inside the chunk even if walking stops at the edge of tolerance.
    choices=[[x+dx+.5,y+dy+.5] for dx in range(-12,12) for dy in range(-12,12)
             if wm.tile((x+dx,y+dy))=="."]
    if choices and wm.complete and field and wm.visible(center):
        # A five-chunk survey needs only the first reachable clearing in
        # the target chunk. Its centre can be a pocket behind a furnace.
        from faiThink.skills.egress import component
        steps=component(wm,tuple(map(floor,wm.pos)),limit=5500)
        def score(q):
            a,b=map(floor,q)
            cost=steps.get((a,b),10000)
            room=sum((a+i,b+j) in steps for i,j in ((1,0),(-1,0),(0,1),(0,-1)))
            return cost-1.5*room,(q[0]-x)**2+(q[1]-y)**2
        choices.sort(key=score)
    else:
        choices.sort(key=lambda q:(q[0]-x)**2+(q[1]-y)**2)
    if not wm.visible(center):
        choices.insert(0,center)
    # Do not spend hundreds of attempts on neighbouring tiles in an
    # inaccessible chunk. Try a handful of distinct approaches, then move on.
    candidates=[]
    for pos in choices:
        if any(abs(pos[0]-x)+abs(pos[1]-y)<6 for x,y in candidates):
            continue
        candidates.append(pos)
        if len(candidates)>4:
            break
        step=walk(wm,pos,"勘察"+label,tol=2,project="factory",detour=field)
        failed=wm.mem["failures"].get(step.key)
        if failed and wm.tick-failed["tick"]<wm.cfg["executor"]["avoid_ticks"]:
            continue
        return step
    raise ValueError("该勘察区暂未找到可达落脚点")


def chemical_center(ports, origin, cursor):
    if not ports:
        return [32*floor(x/32)+16 for x in origin]
    points = []
    a, b = ((max(axis)+min(axis))/2 for axis in zip(*ports))
    for i in range(-2, 3):
        for j in range(-2, 3):
            q = [32*(floor(a/32)+i)+16, 32*(floor(b/32)+j)+16]
            radius = max(abs(c-v) for p in ports for c,v in zip(q,p))
            points.append((radius, (q[0]-a)**2 + (q[1]-b)**2, q))
    possible = sorted(t for t in points if t[0] < 78) or [min(points)]
    return possible[cursor % len(possible)][2]


def workshop_centers(wm,stage,origin):
    """Rank 5x5 chunk windows by actual supply lines, including distant workshops."""
    ib=industry_bus
    bus=wm.mem["factory_bus"]
    if stage=="rocket-silo":
        inputs={ib.CPU,ib.LDS,ib.FUEL}
    elif stage=="orbital-pad":
        inputs={ib.WHITE}
    else:
        inputs=set(ib.LINES[stage][1])
        if stage==ib.FUEL:
            inputs.add("petroleum-gas")
        if stage in (ib.BLACK,ib.PURPLE,ib.YELLOW):
            inputs.add("lab")
        if stage==ib.BLACK and ib.AP in bus.get("stages",{}):
            inputs={ib.IRON,"coal",ib.AP,BRICK,"lab"}
    groups={k:set() for k in inputs}
    def chunk(pos):
        return tuple(floor(c/32) for c in pos)
    for pid in bus["jobs"]:
        for row in wm.registry.projects[pid]["parts"]:
            if row["item"]=="lab" and BLUE in row.get("packs",[]):
                item="lab"
            elif row["item"]=="pipe":
                item=row.get("fluid")
            else:
                item=row.get("material") or row.get("recipe")
            if item in groups:
                groups[item].add(chunk(position(row)))
    # The silo and landing pad use dedicated ends, not a generic side tap.
    if stage in ("rocket-silo","orbital-pad"):
        for p in bus.get("spares",()):
            if p["item"] in inputs and (p["kind"]=="output")==(stage=="rocket-silo"):
                groups[p["item"]]={chunk(p["feed_from"])}
    if stage in (ib.RED_CHIP,ib.CPU):
        for p in bus.get("spares",()):
            if (p["item"] in inputs and p["item"] in (ib.RED_CHIP,ib.GREEN_CHIP)
                    and p["kind"]=="output"):
                groups[p["item"]]={chunk(p["feed_from"])}
    sources=[points for points in groups.values() if points]
    x0,y0=chunk(origin)
    pool={(x0+i,y0+j) for i in range(-1,2) for j in range(-1,2)}
    for points in sources:
        for x,y in points:
            pool.update((x+i,y+j) for i in range(-2,3) for j in range(-2,3))
    def rank(c):
        x,y=c
        gaps=[min(max(abs(x-u),abs(y-v)) for u,v in group) for group in sources]
        # A margin puts supply lines and both ends of a new branch in view.
        return (sum(g>2 for g in gaps),max(gaps,default=0),sum(gaps),
                abs(x-x0)+abs(y-y0),x,y)
    return [[32*x+16,32*y+16] for x,y in sorted(pool,key=rank)]


async def survey(wm,store,stage):
    from faiThink.planners.survey_worker import propose
    if not wm.complete or not wm.fresh("view","world"):
        wm.mem["waiting"]="同步扩建区域"
        return
    bus=wm.mem["factory_bus"]
    origin=bus.get("center",wm.local["base"])
    i=bus.setdefault("survey",{}).get(stage,0)
    shifts=[(0,0),(0,-1),(1,0),(-1,0),(0,1),(1,-1),(-1,-1),(1,1),(-1,1)]
    label=LABELS[stage]
    # On first entry, including a pre-fix save, use the available observation.
    # A failed trip must not stall the cursor before the planner ever runs.
    checked=bus.setdefault("survey_origin",{})
    if stage == "blue":
        # The chemical district needs *all* the existing input ports in
        # the same survey. A walk back from the oil field can take several
        # segments. Pick a stable destination rather than replan en route.
        ports = [p["feed_from"] for p in bus.get("spares", [])
                 if p["block"] in ("iron-junction-next", "copper-junction", STEEL, "smelter-coal-c")]
        lab = wm.registry.projects.get("bus-laboratory", {})
        last = next((r for r in reversed(lab.get("parts", [])) if r.get("material") == "packs"), None)
        if last:
            ports.append(position(last))
        center = chemical_center(ports, origin, i if stage in checked else 0)
        checked.setdefault(stage, center)
    elif stage==blue_iron.STAGE or stage in circuit_feeds.STAGES:
        ends=blue_iron.endpoints(wm) if stage==blue_iron.STAGE else circuit_feeds.endpoints(wm,stage)
        center=chemical_center(ends,origin,i)
        checked.setdefault(stage,center)
    elif stage==boiler_feed.STAGE:
        center=chemical_center(boiler_feed.endpoints(wm),origin,i)
        checked.setdefault(stage,center)
    elif stage==flow.STAGE:
        center=chemical_center(flow.endpoints(wm),origin,i)
        checked.setdefault(stage,center)
    elif stage in green_support.RECIPES:
        center=chemical_center(green_support.endpoints(wm,stage),origin,i)
        checked.setdefault(stage,center)
    elif stage in industry_bus.LABELS:
        # A workshop can be much further than one chunk from the original
        # spawn. Walk to a stable observation point, even across restarts.
        centers=workshop_centers(wm,stage,origin)
        if stage==industry_bus.FLOOR:
            # Start near the extra copper bank and an upstream steel belt.
            # Freeze the ranking at the first visit so a walk between chunks
            # cannot change the destination.
            if stage not in checked and (bank:=wm.registry.projects.get("bus-regional-copper-plate")):
                boxes=[bank.get("bbox"),wm.registry.projects.get("bus-steel-plate",{}).get("bbox")]
                if all(boxes):
                    ends=[(a+b)/2 for a,b in zip(*boxes[0])]
                    steel=[(a+b)/2 for a,b in zip(*boxes[1])]
                    candidates=[q for q in centers if all(max(abs(a-b) for a,b in zip(q,src))<70
                                                          for src in (ends,steel))]
                    if candidates:
                        checked[stage]=min(candidates,key=lambda q:sum((a-b)**2 for a,b in zip(q,wm.pos)))
            if checked.get(stage) in centers:
                centers.remove(checked[stage])
                centers.insert(0,checked[stage])
        if stage==industry_bus.AP and (shop:=wm.registry.projects.get("bus-pickup-firearm-magazine")):
            # Prefer a shared builder route with the existing ordinary magazines.
            from math import dist
            centers[:3]=sorted(centers[:3], key=lambda c:dist(c,shop["anchor"]))
        center=centers[i%len(centers)]
        checked.setdefault(stage,center)
    elif stage not in checked:
        center=[32*floor(a/32)+16 for a in wm.pos]
    else:
        u,v=shifts[i%len(shifts)]
        center=[32*(floor(c/32)+d)+16 for c,d in zip(origin,(u,v))]
    trip=None
    if stage in (industry_bus.YELLOW,industry_bus.PURPLE) and i%4!=0:
        from faiThink.plan.regional import laboratory_trip,survey_fields,MAX_AGE
        trip=laboratory_trip(wm,stage,origin,i-1)
    try:
        spec=stage
        if trip:
            start=bus.setdefault("lab_departure",{}).setdefault(stage,wm.tick)
            if not 0<=wm.tick-start<MAX_AGE:
                raise ValueError("跨区科研产线勘察超时，重新选址")
            scans,step=survey_fields(wm,stage,trip,label+"供料与实验室回流带")
            if scans is None:
                return step
            spec=dict(regional="laboratory",item=stage,scans=scans)
        elif step:=survey_target(wm,center,label):
            return step
        wm.mem["waiting"]="核对"+label+"接口"
        blocks,edges=await propose(wm,wm,store.folder,stage=spec,timeout=55)
        if wm.alive and not wm.mem.get("paused") and wm.surface==bus["surface"]:
            register(wm,store,stage,blocks,edges)
    except ValueError as exc:
        if stage not in checked:
            checked[stage]=center
        else:
            bus["survey"][stage]=i+1
        wm.mem["blocker"]=str(exc)
        store.commit(wm.tick,"survey_failed",dict(stage=stage,reason=str(exc),center=center,points=trip),wm.mem)
    if trip:
        bus.get("lab_departure",{}).pop(stage,None)
        wm.field_scans={}


def pickup(wm):
    pid="bus-metals"
    p=wm.registry.projects.get(pid)
    if not p:
        points={}
        for k in (STEEL,BRICK):
            rows=wm.registry.projects["bus-"+k]["parts"]
            points[k]={tile(position(r)) for r in rows if r.get("material")==k}
        cells=set.union(*points.values())
        if not all(wm.visible(c) for c in cells):
            return False,walk(wm,[(min(a)+max(a))/2 for a in zip(*cells)],"定位钢材和砖取料点",project=pid)
        parts,bins=taps(wm,points,limits={STEEL:2,BRICK:1})
        p=wm.registry.register(pid,wm.surface,wm.tick,"pickup",parts,bins=bins,
                               transport="belt",label="钢材和砖取料点",anchor=position(parts[0]))
    if p["status"] in ("building","degraded"):
        return False,construct(wm,p)
    return True,None


def steel_pickup(wm):
    """The new steel belt may join downstream of the old builder stock."""
    bus=wm.mem["factory_bus"]
    if wm.tick<bus.get("steel_pickup_retry",0):
        return
    from faiThink.plan.space_program import materials
    try:
        _,step=materials(wm,"steel-plate",source="regional-steel-plate")
        return step
    except ValueError:
        bus["steel_pickup_retry"]=wm.tick+10800


async def armaments(wm,store):
    """Bound optional expansions. A blocked tap must not put the launch on hold."""
    from faiThink.plan.space_program import materials
    bus=wm.mem["factory_bus"]
    for item,tech in ((industry_bus.BLACK,industry_bus.BLACK),("flamethrower-ammo","flamethrower"),
                      ("rocket","rocketry")):
        if tech not in wm.done:
            continue
        if item not in bus["stages"]:
            if bus.get("survey",{}).get(item,0)>=4:
                continue
            return True,await survey(wm,store,item)
        if item==industry_bus.BLACK:
            continue
        if wm.tick<bus.get("pickup_retry",{}).get(item,0):
            continue
        try:
            ready,step=materials(wm,item)
            if not ready and step:
                return True,step
        except ValueError:
            bus.setdefault("pickup_retry",{})[item]=wm.tick+10800
    return False,None


async def armor_piercing(wm,store):
    """Fund a small belt line once ongoing attacks justify recurring AP orders."""
    from math import dist
    from faiThink.plan.space_program import materials
    item=industry_bus.AP
    bus=wm.mem["factory_bus"]
    if item in bus.get("stages",{}):
        if wm.tick>=bus.get("pickup_retry",{}).get(item,0):
            try:
                ready,step=materials(wm,item)
                if not ready and step:
                    return True,step
            except ValueError:
                bus.setdefault("pickup_retry",{})[item]=wm.tick+10800
        return False,None
    if (not {"automation-2","military-2","fast-inserter"}<=wm.done
            or wm.registry.projects.get("bus-pickup-firearm-magazine",{}).get("status")
            not in ("installed","running")
            or bus.get("survey",{}).get(item,0)>=3 or "blue" in bus.get("stages",{})
            or "well-1" in wm.registry.projects or wm.local.get("targets",{}).get("well-1")
            or dist(wm.pos,wm.local["base"])>95):
        return False,None
    if any(a["waves"]>=3 and a["lost"]>=12 for a in wm.local.get("breaches",())):
        return True,await survey(wm,store,item)
    return False,None


def track_industry(wm,store):
    for mid in MILESTONES:
        if not record(wm,store,mid):
            wm.mem["milestone"]=mid
            break


def field_supplies(wm):
    """Make one trip with the machine and the first transmission spans."""
    from faiThink.skills.logistics_self import supply
    from faiThink.skills.batch import available
    bus = wm.mem["factory_bus"]
    if "well-1" in wm.registry.projects or not available(wm,"pumpjack"):
        bus.pop("relay_order",None)
        return True, None
    from math import ceil, dist
    target=wm.local.get("targets", {}).get("well-1")
    home=dist(wm.pos,wm.local["base"])<=(155 if target else 90)
    kit=wm.stock["pumpjack"] and wm.stock["pipe"]
    order=bus.get("relay_order")
    if order and order["target"]!=target:
        bus.pop("relay_order")
        order=None
    if not order:
        # Returning from a raid can consume the entire original stock of poles.
        # Don't recall an explorer or replenish every time a span is placed.
        poles=40
        pumps=pipes=1
        if target:
            from faiThink.skills.electric import nearest_pole
            anchor=nearest_pole(wm,target)
            if not home or not anchor or dist(target,anchor)<49:
                return True,None
            # Preload the first cluster while copper and iron are still
            # nearby. The live extraction plan remains authoritative on site.
            nearby=[p.get("count",1) for p in wm.local["resources"].get("crude-oil",{}).values()
                    if dist(target,p["pos"])<48]
            pumps=min(3,max(nearby,default=1))
            pipes=1 if pumps==1 else 10*pumps
            poles=min(100,ceil(dist(target,anchor)/6)+7+5*(pumps-1))
            if kit and bus.get("relay_target")==target and wm.stock["small-electric-pole"]>=20:
                return True,None
            if wm.stock["pumpjack"]>=pumps and wm.stock["pipe"]>=pipes and wm.stock["small-electric-pole"]>=poles:
                bus["relay_target"]=target
                return True,None
        elif bus.get("oil_departure") and kit and (not home or
                wm.tick-bus["oil_departure"]<5400 or wm.stock["small-electric-pole"]>=25):
            return True,None
        order=bus["relay_order"]=dict(target=target,poles=poles,pumps=pumps,pipes=pipes)
    # A timber trip can itself leave the central area. Finish the same order.
    ready, step = supply(wm, {"pumpjack":order.get("pumps",1),"pipe":order.get("pipes",1),
                              "small-electric-pole":order["poles"]}, "well-1")
    if ready:
        bus.pop("relay_order",None)
        bus["oil_departure"] = wm.tick
        bus["relay_target"] = target
    elif (not step and target and wm.queued and not wm.mem.get("shortage")
            and any(wm.queued[k] for k in ("pumpjack","pipe","small-electric-pole"))):
        from faiThink.skills.electric import nearest_pole
        anchor=nearest_pole(wm,target)
        if anchor and dist(wm.pos,anchor)>16:
            step=walk(wm,anchor,"制作采油设备途中前往输电起点",tol=5,project="well-1")
    return ready, step


def field_rations(wm):
    """One short visit to visible fish before exploration, including after death."""
    from math import dist
    from faiThink.skills.military import fish
    bus=wm.mem["factory_bus"]
    if "well-1" in wm.registry.projects or wm.local.get("targets",{}).get("well-1"):
        return
    trip=bus.get("fishing")
    if not trip or (wm.mem["deaths"] and wm.mem["deaths"][-1]>trip["started"]):
        trip=bus["fishing"]=dict(started=wm.tick)
    if (trip.get("done") or wm.tick-trip["started"]>1800 or wm.stock["raw-fish"]>=5
            or not wm.view.get("fish") or dist(wm.pos,wm.local["base"])>115):
        trip["done"]=True
        return
    step=fish(wm)
    if (step and dist(wm.pos,step.expect["pos"])<=45
            and wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-18000)>=1800):
        return step
    trip["done"]=True


def reserve_power(wm):
    """Budget before a long trip. Never interrupt exploration or hold it on a tight site."""
    from math import dist
    bus=wm.mem["factory_bus"]
    power=wm.mem.get("power",{})
    if ("station" in bus.get("stages",{}) or bus.get("survey",{}).get("station",0)>=2
            or "well-1" in wm.registry.projects or wm.local.get("targets",{}).get("well-1")
            or dist(wm.pos,wm.local["base"])>90):
        return False
    return (0<power.get("capacity_kw",0) and
            power.get("load_kw",0)>=.9*power["capacity_kw"])


async def advance(wm,store):
    bus=wm.mem["factory_bus"]
    bus["expansion_check"]=wm.tick
    stages=bus.get("stages",{})
    track_industry(wm,store)
    if "steel-processing" not in wm.done:
        wm.mem["waiting"]="等待钢铁加工研究"
        return
    if "kiln" not in stages:
        return await survey(wm,store,"kiln")
    ready,step=pickup(wm)
    if not ready:
        return step
    if "second" not in stages:
        return await survey(wm,store,"second")
    if "oil-gathering" not in wm.done:
        wm.mem["waiting"]="等待原油开采解锁"
        return
    busy,step=await armor_piercing(wm,store)
    if busy:
        return step
    if reserve_power(wm):
        return await survey(wm,store,"station")
    ready,step=field_supplies(wm)
    if not ready:
        wm.mem["waiting"]="准备抽油机、管道和输电线"
        return step
    if step:=field_rations(wm):
        return step
    from faiThink.skills.oil import well
    ready,step=well(wm)
    if not ready:
        wm.mem["waiting"]="寻找油田，铺设电网并确认抽油机出油"
        return step
    if "blue" not in stages:
        if not {"oil-processing", "automation-2", "engine"} <= wm.done:
            wm.mem["waiting"]="等待炼油、组装机和发动机解锁"
            return
        return await survey(wm,store,"blue")
    from faiThink.skills.oil_trunk import feed
    ready,step=feed(wm)
    if not ready:
        return step
    if BLUE not in wm.done:
        wm.mem["waiting"]="化工厂已布线，等待研究解锁剩余配方"
        if "station" not in stages and bus.get("survey",{}).get("station",0)<6:
            return await survey(wm,store,"station")
        return
    from faiThink.plan.regional import expand_power
    busy,step=await expand_power(wm,store)
    if busy:
        return step
    # Start the black lab feed before extended refits. Repeated attacks
    # otherwise postpone flamethrowers until after a whole smelter upgrade.
    black=industry_bus.BLACK
    if (black in wm.done and black not in stages and bus.get("survey",{}).get(black,0)<4
            and any(a.get("lost",0)>=8 for a in wm.local.get("breaches",()))):
        return await survey(wm,store,black)
    from faiThink.plan.regional import early_steel
    from faiThink.skills.upgrades import refit
    # A half-finished field survey should not be abandoned to buy upgrades.
    if "regional-steel-plate" in stages and not bus.get("metal_crew"):
        if step:=steel_pickup(wm):
            return step
    if not bus.get("metal_crew") and not early_steel(wm):
        if step:=refit(wm):
            return step
    busy,step=await armaments(wm,store)
    if busy:
        return step
    if "station" not in stages and bus.get("survey",{}).get("station",0)<6:
        return await survey(wm,store,"station")
    if wm.registry.projects["bus-"+BLUE].get("produced_tick") or "M3.5" in wm.mem["finished"]:
        from faiThink.plan.space_program import advance as launch_program
        return await launch_program(wm,store)
    p=wm.registry.projects["bus-"+BLUE]
    if not all(wm.visible(pos) for pos in p["meters"]):
        return walk(wm,p["meters"][len(p["meters"])//2],"查看蓝瓶生产和科研",project=p["id"])
    wm.mem["waiting"]="等待第一批蓝瓶送达科研线"
