"""Campaign surveys that require more than one local observation."""
from math import ceil, dist, floor

from faiThink.planners.field_path import clearance, hazards
from faiThink.planners.regional import MAX_AGE, STATION


STONE_MIN=45000


def centre(point):
    return tuple(32*floor(v/32)+16 for v in point)


def corridor(target,source,variant=0):
    """Scan from the deposit back to the existing plant with overlapping windows."""
    shift=(46,26,6)[variant%3]
    first=centre([a if abs(a-b)<96 else a+(shift if a<b else -shift) for a,b in zip(target,source)])
    last=centre([b+max(-56,min(56,a-b)) for a,b in zip(target,source)])
    n=max(1,ceil(max(abs(a-b) for a,b in zip(first,last))/96))
    return list(dict.fromkeys(centre([a+(b-a)*i/n for a,b in zip(first,last)]) for i in range(n+1)))


def deposits(wm,ore,contacts,minimum,*,limit=540):
    """Do not send a field crew through a known nest or back to the starter seam."""
    threats=hazards(wm)
    choices=[]
    for row in wm.local["resources"].get(ore,{}).values():
        if row.get("count",0)<50 or row.get("amount",0)<minimum:
            continue
        pos=row["pos"]
        for dest in contacts:
            length=dist(pos,dest)
            if not 95<=length<=limit or any(clearance(pos,dest,q)<46 for q in threats):
                continue
            choices.append((length+1000000/row["amount"],pos,dest))
    found=[]
    for _,p,d in sorted(choices):
        if not any(dist(p,q)<48 for q,_ in found):
            found.append((p,d))
    return found


def survey_fields(wm,name,points,label):
    """Keep only complete local frames in memory. Resurvey after a restart or a long detour."""
    from faiThink.plan.extensions import survey_target
    key=(wm.surface,name,tuple(map(tuple,points)))
    cached=getattr(wm,"field_scans",{})
    prev=cached.get(key,[])
    if prev and any(not 0<=wm.tick-v["t"]<MAX_AGE-600 for v in prev):
        prev=[]
    wm.field_scans={key:prev}
    while len(prev)<len(points):
        q=points[len(prev)]
        if step:=survey_target(wm,q,label,field=True):
            return None,step
        if not wm.complete or not wm.fresh("view","world"):
            return None,None
        x,y=wm.view["origin"]
        if not (x<=q[0]<x+len(wm.view["grid"][0]) and y<=q[1]<y+len(wm.view["grid"])):
            return None,None
        if len(prev)+1==len(points):
            return prev,None
        prev.append(wm.view)
    raise ValueError("跨区勘察缺少终点")


def silo_trip(ports,origin,variant=0):
    """Keep the junction in the last view. Survey the ends that it cannot cover."""
    from faiThink.plan.extensions import chemical_center
    sources=[q["feed_from"] for q in ports]
    hub=tuple(chemical_center(sources,origin,variant))
    shift=(32,8,48)[variant%3]
    outstanding=set()
    for p in sources:
        if max(abs(a-b) for a,b in zip(p,hub))<60:
            continue
        start=centre([a+max(-shift,min(shift,b-a)) for a,b in zip(p,hub)])
        n=ceil(max(abs(a-b) for a,b in zip(start,hub))/96)
        for i in range(n):
            outstanding.add(centre([a+(b-a)*i/n for a,b in zip(start,hub)]))
    points=[]
    while outstanding:
        near=points[-1] if points else origin
        q=min(outstanding,key=lambda k:(dist(near,k),k))
        points.append(q)
        outstanding.remove(q)
    return [*points,hub]


def laboratory_trip(wm,stage,origin,variant=0):
    """Visit the product lanes and the reserved laboratory inlet in one trip."""
    from faiThink.planners import industry_bus as ib
    from faiThink.core.registry import position
    if stage not in (ib.YELLOW,ib.PURPLE):
        return
    ports=wm.mem["factory_bus"].get("spares",())
    sink=next((p for p in ports if p["block"]=="chemical-labs" and
               p["item"]==stage and p["kind"]=="input"),None)
    if not sink:
        return
    ends=[sink]
    for item in ib.LINES[stage][1]:
        outlet=next((p for p in ports if p["kind"]=="output" and
                     p["item"]==p["block"]==item and not p.get("fluid")),None)
        if outlet:
            ends.append(outlet)
            continue
        # A dedicated belt already connected to a silo still has a
        # workshop-side run where a separate arm can draw material.
        project=wm.registry.projects.get("bus-"+item,{})
        lane=[position(r) for r in project.get("parts",()) if r["item"]==ib.BELT
              and r.get("material")==item]
        if not lane:
            return
        ends.append(dict(feed_from=lane[len(lane)//2]))
    points=silo_trip(ends,origin,variant)
    if len(points)>1:
        return points


async def silo_connection(wm,store):
    """One survey still suffices if all three products can share a local site."""
    from faiThink.plan.extensions import chemical_center,register,survey
    from faiThink.planners.regional import silo_ports
    from faiThink.planners.survey_worker import propose
    bus=wm.mem["factory_bus"]
    stage="rocket-silo"
    crew=bus.get("silo_crew")
    if not crew:
        ports=silo_ports(wm)
        if not ports or wm.players or wm.mem.get("shared") or wm.surface!="nauvis":
            return await survey(wm,store,stage)
        center=chemical_center([p["feed_from"] for p in ports],wm.pos,0)
        fits=all(max(abs(a-b) for a,b in zip(p["feed_from"],center))<78 for p in ports)
        tries=bus.setdefault("survey",{}).get(stage,0)
        if (fits and tries<2) or tries%4==3:
            return await survey(wm,store,stage)
        crew=bus["silo_crew"]=dict(points=silo_trip(ports,wm.pos,tries),started=wm.tick)
        bus.setdefault("survey_origin",{}).setdefault(stage,center)
    try:
        if wm.tick-crew["started"]>MAX_AGE:
            raise ValueError("发射井供料走廊勘察超时")
        prior,step=survey_fields(wm,stage,crew["points"],"发射井三条成品带和汇合区")
        if prior is None:
            return step
        wm.mem["waiting"]="核对处理器、低密度框架和火箭燃料专线"
        spec=dict(regional="silo",scans=prior)
        blocks,edges=await propose(wm,wm,store.folder,stage=spec,timeout=30)
        if wm.alive and not wm.mem.get("paused") and wm.surface==bus["surface"]:
            register(wm,store,stage,blocks,edges)
    except ValueError as exc:
        attempts=bus.setdefault("survey",{})
        attempts[stage]=attempts.get(stage,0)+1
        wm.mem["blocker"]=str(exc)
        store.commit(wm.tick,"survey_failed",dict(stage=stage,reason=str(exc),points=crew["points"]),wm.mem)
    bus.pop("silo_crew",None)
    wm.field_scans={}


def brownout(wm):
    grid=wm.mem.get("power",{}).get("network")
    return bool(grid and sum(e.get("electric_net")==grid and e.get("status")=="low_power"
                and wm.tick-e["last"]<900 for e in wm.registry.local(wm.surface))>=5)


def next_station(wm):
    """Keep separate intakes, ore belts and projects for subsequent measured deficits."""
    bus=wm.mem["factory_bus"]
    stages=bus.get("stages",{})
    if crew:=bus.get("regional_crew"):
        key=crew.get("key",STATION)
        return key if key not in stages else None
    if STATION not in stages:
        return STATION
    grid=wm.mem.get("power",{})
    if (not brownout(wm) or grid.get("load_kw",0)<grid.get("capacity_kw",0)*.9):
        bus.pop("low_power_since",None)
        return
    start=bus.setdefault("low_power_since",wm.tick)
    if wm.tick-start<1200:
        return
    existing=[STATION]
    while f"{STATION}-{len(existing)+1}" in stages:
        existing.append(f"{STATION}-{len(existing)+1}")
    for key in existing:
        plant=wm.registry.projects.get("bus-"+key,{})
        if (plant.get("status")!="running" or not plant.get("produced_tick")
                or wm.tick-plant["produced_tick"]<3600):
            return
        expected=sum(r["item"]=="steam-engine" for r in plant["parts"])
        powered=sum(e["project"]==plant["id"] and e.get("electric_net")==grid.get("network")
                    and e.get("status") in ("working","low_power","full_output")
                    for e in wm.registry.local(wm.surface,"steam-engine"))
        if not expected or powered<.8*expected:
            # Reconnect or refuel a disabled plant, don't cover up its loss
            # by drawing another power plant on the same coal field.
            return
    return f"{STATION}-{len(existing)+1}"


async def expand_power(wm,store,*,urgent=False):
    from faiThink.plan.extensions import register
    from faiThink.planners.survey_worker import propose
    bus=wm.mem["factory_bus"]
    power=wm.mem.get("power",{})
    stages=bus.get("stages",{})
    if (wm.surface!="nauvis" or "blue" not in stages or
            wm.players or wm.mem.get("shared") or not wm.complete or not wm.fresh("view","world")
            or wm.tick<bus.get("regional_retry",0) or not power.get("capacity_kw")):
        return False,None
    key=next_station(wm)
    if not key:
        return False,None
    if urgent and not bus.get("regional_crew") and not brownout(wm):
        return False,None
    if not bus.get("regional_crew"):
        if key==STATION and not urgent and (power["capacity_kw"]>=25000 or power.get("load_kw",0)<power["capacity_kw"]*.9):
            return False,None
        contacts=[e["pos"] for e in wm.registry.local(wm.surface,"offshore-pump")]
        options=deposits(wm,"coal",contacts,250000,limit=380)
        if not options:
            return False,None
        i=bus.get("regional_attempt",0)
        target,source=options[(i//3)%len(options)]
        bus["regional_crew"]=dict(target=target,source=source,variant=i%3,started=wm.tick,key=key)
    survey=bus["regional_crew"]
    target,source=survey["target"],survey["source"]
    try:
        if wm.tick-survey["started"]>MAX_AGE:
            raise ValueError("煤矿至电站的勘察超时")
        points=corridor(target,source,survey["variant"])
        prior,step=survey_fields(wm,key,points,"电站煤矿与取水岸线")
        if prior is None:
            return True,step
        wm.mem["waiting"]="核对电站煤带、独立取水和并网线路"
        spec=dict(regional=STATION,key=key,scans=prior,target=target,source=source)
        blocks,edges=await propose(wm,wm,store.folder,stage=spec,timeout=30)
        if wm.alive and not wm.mem.get("paused") and wm.surface==bus["surface"]:
            register(wm,store,key,blocks,edges)
            bus.pop("low_power_since",None)
            bus.pop("regional_attempt",None)
            bus.pop("regional_crew",None)
            wm.field_scans={}
    except ValueError as exc:
        bus.pop("regional_crew",None)
        wm.field_scans={}
        bus["regional_attempt"]=bus.get("regional_attempt",0)+1
        bus["regional_retry"]=wm.tick+3600*min(8,bus["regional_attempt"])
        store.commit(wm.tick,"survey_failed",dict(stage=key,reason=str(exc),target=target),wm.mem)
        return False,None
    return True,None


def horizon(wm,ore,groups):
    """Minutes at full draw from the tiles actually covered by active drills."""
    drills=[d for group in groups for d in group if d.get("status")!="no_minable_resources"]
    if not drills:
        return 0
    cells=set()
    for d in drills:
        x,y=map(floor,d["pos"])
        cells.update((i,j) for i in range(x-2,x+3) for j in range(y-2,y+3))
    if not all(wm.visible(q) and wm.tile(q)!="?" for q in cells):
        return
    row=next((r for r in wm.view.get("resources",()) if r["name"]==ore),None)
    if not row or not row.get("tiles") or row.get("count",0)>len(row["tiles"]):
        return
    amount=sum(n for x,y,n in row["tiles"] if (x,y) in cells)
    return amount/(30*len(drills))


def backed_up(wm,ore,group,index):
    """A full outlet and a stocked downstream bank cannot benefit from another input belt."""
    if ore not in ("iron-ore","copper-ore") or index not in (0,1):
        return False
    live=[e for e in group if e.get("status")!="no_minable_resources"]
    blocked=sum(e.get("status")=="waiting_for_space_in_destination" for e in live)
    if (len(live)<2 or blocked*3<len(live)
            or any(not 0<=wm.tick-e.get("last",-10800)<10800 for e in live)):
        return False
    pid=("bus-","bus-second-")[index]+ore.replace("-ore","-plate")
    p=wm.registry.projects.get(pid,{})
    if p.get("status")!="running" or p.get("owner")!="self" or p.get("transport")!="belt":
        return False
    rows=[e for e in wm.registry.local(wm.surface) if e["project"]==pid and e["name"].endswith("-furnace")
          and 0<=wm.tick-e["last"]<10800]
    # A staggered output can have one of three drills paused at a time.
    # In that case require stronger downstream evidence.
    full=sum(e.get("status")=="full_output" for e in rows)
    return len(rows)>=3 and (full*3>=len(rows)*2 or blocked*2>=len(live) and full*2>=len(rows))


def need_remote(wm, ore, groups):
    """Leave time to build the new drills before construction supplies run dry."""
    if not groups or "blue" not in wm.mem.get("factory_bus",{}).get("stages",{}):
        return
    drills=[d for group in groups for d in group]
    remaining=[sum(d.get("status")!="no_minable_resources" for d in q) for q in groups]
    # A full belt or a grid fault is not evidence of exhaustion.
    if not sum(remaining):
        return 0
    if not any(d.get("status")=="working" for d in drills):
        return
    if (ore=="stone" and len(groups)==1 and len(drills)>=4 and remaining[0]<=1 and
            any(wm.registry.projects[d["project"]].get("reserve_ore")=="stone" for d in drills)
            and not backed_up(wm,ore,groups[0],0)):
        return 0
    minutes=horizon(wm,ore,groups)
    if minutes is not None and minutes<35 and (len(drills)>4 or minutes<15):
        return remaining.index(min(remaining))
    index=remaining.index(min(remaining))
    if backed_up(wm,ore,groups[index],index):
        return
    if any(d.get("status")!="no_minable_resources" and
           wm.registry.projects[d["project"]].get("regional_mine") for d in drills):
        return
    # Once there is crude, protect the first two plate lines before the
    # large steel, circuit and construction orders compete for the last seam.
    if (wm.mem["factory_bus"].get("oil_connected") and len(groups)==2 and
            wm.registry.projects.get("bus-chemical-science-pack",{}).get("produced_tick") and
            ore in ("iron-ore","copper-ore","coal") and
            sum(remaining)<{"iron-ore":16,"copper-ore":9,"coal":7}[ore] and
            sum(d.get("status")=="working" for d in drills)*2>=sum(remaining)):
        # Industrial fuel has its own supply. The generator feed is separate.
        if ore=="coal" and remaining[1]<=4 and any(d.get("status")=="working" for d in groups[1]):
            return 1
        return remaining.index(min(remaining))
    if len(drills)>=8 and sum(remaining)*3<=len(drills):
        return remaining.index(min(remaining))


def furnace_capacity(p,item):
    scale=5 if item=="steel-plate" else 1
    return sum((37.5 if r["item"]=="steel-furnace" else 18.75)/scale for r in p["parts"]
               if r["item"] in ("steel-furnace","stone-furnace") and r.get("section")==item)


def ore_limits(wm,item):
    """The two banks have separate ore belts. A full drill is still productive."""
    from faiThink.plan.feed_repair import deposits
    if item not in ("iron-plate","copper-plate"):
        return {}
    groups=list(deposits(wm,item.replace("-plate","-ore")))
    if len(groups)!=2:
        return {}
    return {prefix+item:min(450,30*sum(e.get("status")!="no_minable_resources" for e in g))
            for prefix,g in zip(("bus-","bus-second-"),groups)}


def bootstrap_steel(wm):
    """Don't require a full train of steel furnaces to start producing its steel."""
    from faiThink.core.registry import contents
    from faiThink.plan.economy import hand_bill
    # The full 450/min train has 12 iron and 12 steel furnaces.
    bill=hand_bill({"steel-furnace":24},wm.stock,wm.done)
    need=bill.missing["steel-plate"]
    if not need:
        return False
    bins=sum(contents(e)["steel-plate"] for e in wm.registry.sources(wm.surface,"steel-plate",wm.pos)
             if e["project"] in ("bus-metals","bus-pickup-regional-steel-plate"))
    return bins<need


def early_steel(wm):
    """Sustained ammunition/engine demand can exhaust steel before red circuits."""
    bus=wm.mem.get("factory_bus",{})
    return bool(wm.mem.get("goal")=="auto" and bus.get("oil_connected")
                and "regional-steel-plate" not in bus["stages"] and "flamethrower" in wm.done
                and wm.registry.projects.get("bus-chemical-science-pack",{}).get("produced_tick")
                and "military-science-pack" in bus["stages"] and bootstrap_steel(wm))


def metal_order(wm):
    """Budget plates for the next consumers, with independent survey backoffs."""
    bus=wm.mem["factory_bus"]
    stages=bus["stages"]
    if ("advanced-material-processing" not in wm.done or "fast-inserter" not in wm.done or
            wm.mem.get("power",{}).get("capacity_kw",0)<18000 or brownout(wm)):
        return
    orders=[("iron-plate","electronic-circuit",750),
            ("steel-plate","advanced-circuit",90),
            ("copper-plate","processing-unit",600)]
    if early_steel(wm):
        orders.insert(0,("steel-plate","military-science-pack",90))
    for item,trigger,rate in orders:
        if (trigger not in stages or "regional-"+item in stages or
                bus.get("metal_retry",{}).get(item,0)>wm.tick):
            continue
        # A stalled line needs its supply restored first. A saturated output
        # cannot prove how much will be available under a new rocket load.
        smelting=[p for k in bus["jobs"] if (p:=wm.registry.projects[k]).get("product")==item
                  and p["kind"]=="belt-smelt" and p["status"] in ("running","installed")]
        if not smelting:
            continue
        limits=ore_limits(wm,item)
        capacity=sum(min(furnace_capacity(p,item),limits.get(p["id"],float("inf"))) for p in smelting)
        if capacity<rate:
            return item


def launch_before_retry(wm,bus):
    """A failed optional extension must not hold the launch pad waiting for another survey."""
    from faiThink.plan.launch_window import paid_handover
    if paid_handover(wm):
        return True
    if not bus.get("metal_attempt",{}).get("steel-plate"):
        return False
    from faiThink.plan.silo_stock import silo_order
    from faiThink.planners.industry_bus import FLOOR
    silo=silo_order(wm)
    line=wm.registry.projects.get("bus-"+FLOOR,{})
    return bool(silo and silo.get("installed") and line.get("produced_tick")
                and not silo.get("departures") and wm.tick-line["produced_tick"]<54000)


def hull_smelter(wm):
    """Check the actual demand on the dedicated foundation feed before adding a second train of furnaces."""
    from faiThink.planners.industry_bus import FLOOR
    from faiThink.planners.nauvis_metals import HULL_STEEL,contacts
    from faiThink.config import prototypes
    bus=wm.mem["factory_bus"]
    stages=bus.get("stages",{})
    stock=wm.registry.projects.get("bus-regional-steel-plate",{})
    line=wm.registry.projects.get("bus-"+FLOOR,{})
    if (FLOOR not in stages or HULL_STEEL in stages or launch_before_retry(wm,bus) or stock.get("status")!="running"
            or not stock.get("produced_tick") or line.get("status") not in ("installed","running")
            or bus.get("metal_retry",{}).get("steel-plate",0)>wm.tick or brownout(wm)
            or wm.mem.get("power",{}).get("capacity_kw",0)<25000
            or not any(contacts(wm,"steel-plate",stage=HULL_STEEL))):
        return False
    per=next(r["amount"] for r in prototypes()["recipes"][FLOOR]["ingredients"] if r["name"]=="steel-plate")
    load=per*line.get("forecast_rate",0)
    supply=sum((37.5 if r["item"]=="steel-furnace" else 18.75)/5
               for pid in bus["jobs"] if (p:=wm.registry.projects[pid]).get("product")=="steel-plate"
               and p["kind"]=="belt-smelt" and p["status"] in ("installed","running")
               for r in p["parts"] if r["item"] in ("stone-furnace","steel-furnace") and r.get("section")=="steel-plate")
    return load>supply


async def expand_metals(wm,store):
    from faiThink.core.registry import position
    from faiThink.plan.extensions import register
    from faiThink.planners.nauvis_metals import LINES,contacts,HULL_STEEL
    from faiThink.planners.survey_worker import propose
    bus=wm.mem["factory_bus"]
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.mem.get("expedition")
            or not wm.complete or not wm.fresh("view","world")):
        return False,None
    crew=bus.get("metal_crew")
    if not crew:
        item=metal_order(wm)
        if item:
            stage="regional-"+item
        elif hull_smelter(wm):
            item,stage="steel-plate",HULL_STEEL
        else:
            return False,None
        ports=[position(r) for r in contacts(wm,item,stage=stage)]
        ore=LINES[item][0]
        options=deposits(wm,ore,ports,250000)
        from faiThink.planners.fields import outlets
        spares=[q for q,_ in outlets(wm,ore,300)]
        if spares:
            def match(pair):
                return min(((-min(450,q["feed_per_min"]),dist(q["belt"],pair[0])) for q in spares
                            if dist(q["belt"],pair[0])<=78),default=(0,0))
            options.sort(key=match)
        from faiThink.planners.rail_supply import offers
        rail=next(offers(wm,item,ports),None)
        if rail and bus.get("rail_feed_retry",{}).get(item,0)<=wm.tick:
            options=[(rail[0]["outlet"],rail[1])]
        if not options:
            bus.setdefault("metal_retry",{})[item]=wm.tick+10800
            return False,None
        i=bus.get("metal_attempt",{}).get(item,0)
        target,source=options[(i//3)%len(options)]
        crew=bus["metal_crew"]=dict(item=item,target=target,source=source,variant=i%3,started=wm.tick,stage=stage)
    item,target,source=crew["item"],crew["target"],crew["source"]
    stage=crew.get("stage","regional-"+item)
    if stage==HULL_STEEL and launch_before_retry(wm,bus):
        bus.pop("metal_crew",None)
        wm.field_scans={}
        return False,None
    if not crew.get("delivery_check"):
        from faiThink.planners.rail_supply import offers
        crew["delivery_check"]=wm.tick
        if stage=="regional-"+item and bus.get("rail_feed_retry",{}).get(item,0)<=wm.tick:
            if offer:=next(offers(wm,item,[source]),None):
                crew["station"]=offer[0]["id"]
                crew["target"]=target=offer[0]["outlet"]
    try:
        # Travel can be interrupted before the first reading. The actual
        # windows are still checked individually by survey_fields and faiBuild.
        if not 0<=wm.tick-crew["started"]<2*MAX_AGE:
            raise ValueError("冶炼区与矿场的勘察超时")
        points=corridor(target,source,crew["variant"])
        if points[-1]!=centre(source):
            points.append(centre(source))
        prior,step=survey_fields(wm,stage,points,LINES[item][2]+"冶炼区和矿带")
        if prior is None:
            return True,step
        wm.mem["waiting"]="核对冶炼区矿量、工业煤带和成品并线 "+item
        spec=dict(regional="smelter",item=item,key=stage,scans=prior,target=target,source=source,
                  starter=stage=="regional-steel-plate" and bootstrap_steel(wm))
        blocks,edges=await propose(wm,wm,store.folder,stage=spec,timeout=27)
        if not wm.alive or wm.mem.get("paused") or wm.surface!=bus["surface"]:
            return True,None
        register(wm,store,stage,blocks,edges)
        bus.pop("metal_crew",None)
        wm.field_scans={}
    except ValueError as exc:
        bus.pop("metal_crew",None)
        wm.field_scans={}
        if crew.get("station"):
            bus.setdefault("rail_feed_retry",{})[item]=wm.tick+36000
        tries=bus.setdefault("metal_attempt",{})
        tries[item]=tries.get(item,0)+1
        bus.setdefault("metal_retry",{})[item]=wm.tick+min(18000,3600*tries[item])
        store.commit(wm.tick,"survey_failed",dict(stage=stage,reason=str(exc),target=target),wm.mem)
        return False,None
    return True,None


async def remote_mine(wm,store,ore,index,*,shared=None):
    """Keep the receipt and replenishment logic used by local reserve mines."""
    from faiThink.core.registry import position
    from faiThink.plan.feed_repair import links,validate
    from faiThink.planners.bus_blocks import Block
    from faiThink.planners.survey_worker import propose
    from faiThink.skills.district import construct
    bus=wm.mem["factory_bus"]
    if (wm.players or wm.mem.get("shared") or wm.surface!="nauvis" or
            not wm.complete or not wm.fresh("view","world") or
            wm.tick<bus.get("remote_retry",{}).get(ore,0)):
        return False,None
    crew=bus.get("mine_crew")
    if not crew:
        ports=[position(r) for r in links(wm,ore,index)]
        options=([(shared["target"],shared["source"])] if shared else
                 deposits(wm,ore,ports,STONE_MIN if ore=="stone" else 250000))
        if not options:
            return False,None
        i=bus.setdefault("remote_attempt",{}).get(ore,0)
        target,source=options[(i//3)%len(options)]
        pid="bus-reserve-"+ore+"-"+str(1+sum(p.get("reserve_ore")==ore for p in wm.registry.projects.values()))
        crew=bus["mine_crew"]=dict(target=target,source=source,variant=i%3,started=wm.tick,ore=ore,index=index,pid=pid)
        if shared:
            crew["shared"]=shared
    target,source,pid=crew["target"],crew["source"],crew["pid"]
    try:
        if not 0<=wm.tick-crew["started"]<2*MAX_AGE:
            raise ValueError("跨区矿带勘察超时")
        # Start close enough to see both edges of the seam, and end at
        # the consumer. The final frame must verify the actual inlet.
        if crew.get("shared"):
            from faiThink.plan.rail_reserve import waypoints,prepare_track
            if not crew.get("route"):
                crew["route"]=waypoints(wm,crew["shared"],pid[4:])
            if action:=prepare_track(wm,crew):
                return True,action
            points=list(map(tuple,crew["route"]))
        else:
            points=corridor(target,source,(crew["variant"]+2)%3)
        if points[-1]!=centre(source):
            points.append(centre(source))
        prior,step=survey_fields(wm,pid,points,ore+" 新矿出口与供料带")
        if (crew.get("shared") and "departed" not in crew
                and any(getattr(wm,"field_scans",{}).values())):
            # One bounded allowance after reaching the seam, even if
            # the outbound leg was interrupted by a nest or a breach.
            crew["departed"]=crew["started"]
            crew["started"]=min(wm.tick,crew["started"]+MAX_AGE)
        if prior is None:
            return True,step
        wm.mem["waiting"]="核对跨区矿带连接和供电 "+ore
        spec=dict(regional="mine",scans=prior,ore=ore,index=index,key=pid[4:],target=target,source=source,
                  shared=crew.get("shared"))
        blocks,edges=await propose(wm,wm,store.folder,stage=spec,timeout=30)
        if not wm.alive or wm.mem.get("paused") or wm.surface!=bus["surface"]:
            return True,None
        block=Block(pid[4:],[r for b in blocks for r in b.rows])
        if crew.get("shared") and (not edges or edges[0].get("rail_project",{}).get("shared_with")!=crew["shared"]["parent"]
                or edges[0]["source"]!=crew["shared"]["outlet"] or edges[0].get("mine_outlet")!=index):
            raise ValueError("未接入选定的双线与已建矿带")
        validate(wm,block,remote=True,edges=edges)
    except ValueError as exc:
        bus.pop("mine_crew",None)
        wm.field_scans={}
        if crew.get("shared"):
            bus["share_retry"]=wm.tick+7200
            store.commit(wm.tick,"supply_blocked",dict(ore=ore,target=target,reason=str(exc),shared=True),wm.mem)
            return False,None
        tries=bus.setdefault("remote_attempt",{})
        tries[ore]=tries.get(ore,0)+1
        bus.setdefault("remote_retry",{})[ore]=wm.tick+min(10800,1800*tries[ore])
        store.commit(wm.tick,"supply_blocked",dict(ore=ore,target=target,reason=str(exc)),wm.mem)
        return False,None
    bus.pop("mine_crew",None)
    wm.field_scans={}
    p=wm.registry.register(pid,wm.surface,wm.tick,"belt-mine",block.rows,exhausted=index,resource=ore,
                           reserve_ore=ore,regional_mine=target,district=pid[4:],stage=pid[4:],
                           transport="belt",label="跨区补充原矿 "+ore)
    if info:=edges[0].get("rail_project"):
        spec=dict(info)
        name=spec.pop("id")
        wm.registry.register(name,wm.surface,wm.tick,"rail-network",spec.pop("parts"),mine=pid,**spec)
        p.update(rail_project=name,label="双线铁路补充原矿 "+ore)
    bus["jobs"].append(pid)
    from faiThink.planners.fields import save_outlets,connect_receipt
    save_outlets(bus,blocks,edges)
    connect_receipt(p,edges)
    bus["count"]+=len(block.rows)
    bus["current"]=pid
    bus.pop("installed",None)
    store.commit(wm.tick,"crossfeed",dict(ore=ore,exhausted=index,target=target,
                 parts=len(block.rows),fresh=True,belt=edges[0]["tiles"]),wm.mem)
    return True,construct(wm,p)
