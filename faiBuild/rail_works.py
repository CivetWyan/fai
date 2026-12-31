"""Dedicated elevated rail with surveyed mining and independent receiving lines."""
from collections import Counter
import copy
import math

import district
import extraction
import geo
import industry as I
import outpost
import resource_site as S
import shuttle
import survey
import terrain
import yard


def consumer(plant,planet,researched):
    import projects
    if not isinstance(plant,dict)or plant.get("kind")not in ("line","reclaim","chemistry"):
        raise ValueError("收货工厂请选择独立的 line、reclaim 或 chemistry 工序。")
    if (set(plant)&{"area","view","inventory","researched","output","state","origin"} or
        I.world(plant.get("planet",planet))!=planet):
        raise ValueError("请在铁路工程主请求中填写地形和研究，工厂必须位于同一星球。")
    q=projects.plan(dict(plant,planet=planet,researched=researched))
    if (not q["validation"]["ok"] or not q.get("design",{}).get("blueprint")or q.get("copies",1)!=1
        or q.get("first_fill")or q.get("startup_fluids_by_planet")or (q.get("startup")or{}).get("design")):
        raise ValueError("需要能单独布置的单组生产区，不含额外开机或预充工序。")
    inputs=[v for v in q["design"]["ports"]if v["kind"]=="input"]
    if len(inputs)!=1 or inputs[0].get("fluid") or not inputs[0].get("feed_per_min"):
        raise ValueError("每个卸车口只连接一条有分口预算的固体单入口生产线。")
    return q,inputs[0]


def ends(area,s,e,rows):
    """Reserve the whole bridge corridor, including open space above the sea."""
    vertical=s[0]==e[0]
    u=int(vertical)
    v=1-u
    along=1 if s[u]<e[u]else -1
    delta=along*(e[u]-s[u])
    def at(t):return along*(t[u]+.5-s[u])
    def lane(t):return -1<=at(t)<=delta+1 and -2<=t[v]-s[v]<2
    land=terrain.parse(area)
    forbidden={t for t in land if lane(t)}
    forbidden.update(tuple(p)for p in area.get("unknown_resources",[]))
    source=[]
    dest=[]
    for row in rows:
        name=row["item"]
        if name in ("rail-support","elevated-straight-rail","rail-ramp"):
            row["block"]="bridge"
            continue
        left=at((row["x"]-.5,row["y"]-.5))<delta/2
        row["block"]="load"if left else"drop"
        if name in ("straight-rail","train-stop"):
            forbidden.update(shuttle._tiles(row))
        else:(source if left else dest).append(row)
    left={p for p in land-forbidden if at(p)<delta/2}
    right=land-forbidden-left
    return source,dest,left,right


def inbound(area,world,loading,ports,mask,ore,quantity,opts,reverse=False):
    previous=[]
    blocks=[]
    links=[]
    subset=outpost.exclude(area,terrain.parse(area)-mask,None)
    order=list(enumerate(ports))
    for index,p in (reversed(order)if reverse else order):
        if p["kind"]!="input" or not p.get("wagon"):continue
        if p["item"]!=ore:raise ValueError("装车端物料不一致。")
        p["feed_per_min"]=quantity
        cells,extra,bp,link,feeds=outpost.attach(p,index,loading,ports,world,subset,set(),previous,**opts)
        if extra or feeds:raise ValueError("需要采矿流体的原料必须先规划独立的供液站。")
        link.update(consumer="load",wagon=p["wagon"])
        blocks.append(bp)
        links.append(link)
        loading.extend(cells)
    return blocks,links


def route_drop(port,q,mask,area,other,rank,belt,anchor,flow):
    start=district._port(port)
    incoming=district._pt(port["belt"])
    if incoming not in mask or start not in mask:raise ValueError("卸车端没有可用的地面接驳位。")
    solids=set(other)
    available=mask-solids
    if start not in available:raise ValueError("卸车带交接格被占用。")
    blocked=outpost.exclude(area,terrain.parse(area)-available,None)
    d=q["design"]
    choices=[]
    for cells,ports,part,pose in outpost.positions(d,blocked,available,anchor,flow,{port["item"]:start}):
        feed=next(s for s in ports if s["kind"]=="input")
        end=district._port(feed)
        target=outpost.tile(feed)
        if start in outpost.footprint(cells):continue
        no=outpost.footprint(cells)
        for s in ports:
            if s["kind"]=="output":no.update(district._access(s))
        if start in no or end in no:continue
        path=extraction.route(start,{end},available,no)
        if not path:continue
        if len(path)>480:continue
        rows=[]
        for a,b in zip(path,path[1:]+[target]):
            direction=next(d for d in geo.VEC if extraction.step(a,d)==b)
            rows.append(dict(item=belt,x=a[0]+.5,y=a[1]+.5,direction=I.DIRNAME[direction],block="delivery"))
        receiving=next(e for e in cells if target in yard.tiles(e))
        key=receiving["item"].replace("underground-belt","transport-belt")
        rate=I.plan.BELTS.get(key,0)*(60 if I.DIR[receiving["direction"]]==direction else 30)
        if rate+1e-6<feed["feed_per_min"]:continue
        for e in cells:e["block"]=f"receiver_{rank}"
        exposed=[dict(s,block=f"receiver_{rank}",wagon=rank) for s in ports if s["kind"]!="input"]
        pose.update(wagon=rank,from_belt=list(incoming),to_belt=list(target),path=[list(p)for p in path])
        choices.append((len(path),cells,rows,part,exposed,pose))
    if not choices:raise ValueError("未找到完整卸货通道。调整收货工厂落点、轨道中心或扩展岸边陆地。")
    return min(choices,key=lambda a:a[0])[1:]


def assemble(base,parts,extra,copper,origin):
    # Assemble at absolute coordinates first. Only the final blueprint uses
    # a relative frame. Its origin must retain the odd rail centre grid.
    deck=base["design"]
    part=yard.decode(deck["blueprint"])
    for e in part["entities"]:
        for j,k in enumerate(("x","y")):e["position"][k]+=deck["origin"][j]
    bp=yard.decode(district._merge([part,*parts],extra,copper))
    bp["label"]="faiBuild · 矿区跨岛联运"
    for e in bp["entities"]:
        for j,k in enumerate(("x","y")):e["position"][k]-=origin[j]
    ground=yard.encode(bp)
    train=yard.decode(base["with_train_blueprint"])
    renumber={}
    for e in train["entities"][len(part["entities"]):]:
        assert e["name"]in ("locomotive","cargo-wagon")
        renumber[e["entity_number"]]=len(bp["entities"])+1
        e["entity_number"]=renumber[e["entity_number"]]
        for j,k in enumerate(("x","y")):e["position"][k]+=deck["origin"][j]-origin[j]
        bp["entities"].append(e)
    bp["schedules"]=train["schedules"]
    for s in bp["schedules"]:s["locomotives"]=[renumber[i]for i in s["locomotives"]]
    bp["label"]+=" · 含列车"
    return ground,yard.encode(bp)

def layout(start,end,area,*,planet="fulgora",item=None,per_min=None,plant=None,anchor=None,flow=None,
           wagons=1,batch=None,cycle_seconds=180,buffer_min=1,belt="transport-belt",arm="bulk-inserter",
           fuel="solid-fuel",name=None,search=0,machine=None,productivity_pct=0,horizon_min=60,
           reserve_policy="conservative",researched=None,dock_layout="standard",aisle=None,load_order="auto",
           power_mode="external",quiet_seconds=None,fuel_mode="external",_cache=None):
    import projects
    if _cache is None:_cache={}
    planet=I.world(planet)
    if power_mode not in ("external","lightning")or (power_mode=="lightning"and planet!="fulgora"):
        raise ValueError("铁路供电可选 external 或雷神星的 lightning。")
    if quiet_seconds is not None and power_mode!="lightning":raise ValueError("无雷储能时长只用于雷电供能。")
    if not isinstance(area,dict):raise ValueError("请提供含矿格明细和两岸地形的勘察区。")
    area=survey.normalize(area)
    if area.get("surface",planet)!=planet or area.get("truncated"):raise ValueError("请补全同一星球的两岸勘察。")
    if area.get("inputs")or area.get("outputs"):
        raise ValueError("装卸口由两端站台决定，请用 start、end 和收货工厂 anchor 指定位置。")
    wagons=I.required(wagons,"车厢数",integer=True,hi=6)
    horizon=I.required(horizon_min,"保障时长",hi=1e6)
    bonus=I.required(productivity_pct,"采矿加成",allow_zero=True,hi=1e5)
    if fuel_mode not in ("external","salvage"):raise ValueError("机车补给方式请选择 external 或 salvage。")
    salvage=fuel_mode=="salvage"
    if salvage and (wagons!=1 or planet!="fulgora"or fuel!="solid-fuel"or
                    not isinstance(plant,dict)or plant.get("kind")!="reclaim"):
        raise ValueError("副产物回送需要雷神星单车厢废料联产，机车使用固体燃料。")
    if anchor is not None:
        if wagons>1:raise ValueError("固定收货工厂落点仅支持单车厢。")
        anchor=I.coord(anchor,"收货工厂左上角")
    if flow is not None and flow not in I.DIR:raise ValueError("收货工厂朝向不正确。")
    parent=None
    if plant is not None:
        if "consumer"not in _cache:_cache["consumer"]=consumer(plant,planet,researched)
        parent,p=_cache["consumer"]
        ore=p["item"]
        if item is not None and I.plan.ref.resolve(item)!=ore:raise ValueError("货物与收货工厂唯一入口不一致。")
        amount=p["feed_per_min"]*wagons
        if per_min is not None and abs(I.required(per_min,"原料运量")-amount)>1e-5:
            raise ValueError("指定工厂后请省略原料运量或与工厂入口需求保持一致。")
    else:
        if anchor or flow:raise ValueError("尚未指定收货工厂。")
        ore=I.plan.ref.resolve(item or "scrap")
        amount=I.required(300 if per_min is None else per_min,"原料运量")
    mode,resource=S.source(planet,ore)
    if mode!="solid"or S.RESOURCES[resource].get("fluid"):raise ValueError("请选择无需流体供给的本地固体矿物。")
    base=shuttle.design(start,end,area=area,planet=planet,item=ore,per_min=amount,wagons=wagons,
                        batch=batch,cycle_seconds=cycle_seconds,buffer_min=buffer_min,belt=belt,arm=arm,fuel=fuel,
                        name=name,search=search,researched=researched,dock_layout=dock_layout,
                        fuel_station="drop"if salvage else "load")
    if not base["validation"]["ok"]:
        raise ValueError("专列无法满足要求。"+" ".join(v["message"]for v in base["validation"]["issues"]))
    deck=base["design"]
    track=deck["place"]
    issues=list(base["validation"]["issues"])
    if parent:issues.extend(parent["validation"]["issues"])
    ports=deck["ports"]
    loading,receiving,mask,other=ends(area,base["start"],base["end"],track)
    if not loading or not receiving:raise ValueError("缺少两岸装卸设备。")
    known=S.readings(area)
    unknown=set(map(tuple,area.get("unknown_resources",[])))
    if any(t in known or t in unknown for e in track if e["block"]!="bridge"for t in shuttle._tiles(e)):
        raise ValueError("站台与已知矿床或未探明的矿格重叠，请移动站台。")
    stock_ports=[p for p in ports if p.get("purpose")=="locomotive"]
    free_ports=[p for p in ports if p["kind"]=="output"]
    nload=len(loading)
    nrecv=len(receiving)
    opts=dict(research=researched,bonus=bonus,horizon=horizon,machines={ore:machine},reserve_policy=reserve_policy)
    if load_order not in ("auto","front","back"):raise ValueError("矿机分配顺序请选 auto、front 或 back。")
    # Local to this request. Mirroring the far station cannot affect
    # the source half. The stop stays on the original side in both cases.
    centre=(tuple(base["start"]),tuple(base["end"]))
    trials=["front","back"]if load_order=="auto" and wagons>1 else ["back"if load_order=="back"else "front"]
    fits=[]
    errors=[]
    for order in trials:
        block=loading[:]
        try:
            key=centre+("load",dock_layout in ("load","both"),order)
            if key in _cache:
                if isinstance(_cache[key],str):raise ValueError(_cache[key])
                added,parts,links=copy.deepcopy(_cache[key])
                block.extend(added)
            else:
                parts,links=inbound(area,planet,block,ports,mask,ore,amount/wagons,opts,order=="back")
                _cache[key]=copy.deepcopy((block[nload:],parts,links))
        except ValueError as exc:
            _cache[key]=str(exc)
            errors.append(str(exc))
            continue
        fits.append((len(block),order,block,parts,links))
        if len(block)-nload<=wagons*14:break
    if not fits:raise ValueError(errors[0])
    _,order,loading,parts,links=min(fits,key=lambda v:v[0])
    links.sort(key=lambda link:link["wagon"])
    assert len(links)==wagons
    details=copy.deepcopy(base["delivery"])
    quota=details.get("depart_at",details["per_train"])
    belt_limit=details["belt_limit_per_min"]/wagons
    peak=min(min(r["peak_per_min"],belt_limit)for r in links)*wagons
    # This is a lower bound. It excludes the startup delay, transfer arms,
    # train travel and fuel delivery. The first receipt always follows it.
    fill=quota*60/peak
    details.update(source_per_min=peak,first_departure_min_s=round(fill,4),departure_items=quota,
                   allowed_gap_s=round(60*quota/amount,4))
    if fill>horizon*60:
        issues.append(I.issue("startup_train","矿机满速也无法在指定时长内凑齐首车，降低发车下限或延长任务。"))
    for link in links:
        field=link["field"]
        if field.get("expected_only"):
            issues.append(I.issue("estimated_reserve","矿量采用平均消耗率，请在预期耗尽前复测。","warning"))
    if parent:
        downstream=[]
        poses=[]
        reserved=outpost.footprint(receiving)|set(known)
        if salvage:
            for p in stock_ports:reserved.update(district._access(p))
        if aisle is None:aisle=8 if wagons>1 else 0
        aisle=I.required(aisle,"卸车预留通道",integer=True,hi=64,allow_zero=True)
        def apron(p):
            face=I.DIR[p["flow"]]
            return district._access(p)|{extraction.step(district._port(p),face,i)for i in range(aisle)}
        for rank,port in enumerate(free_ports,1):
            pending=set().union(*(apron(p)for p in free_ports[rank:]))
            key=centre+("drop",dock_layout in ("drop","both"),aisle,rank)
            if key not in _cache:
                _cache[key]=route_drop(port,parent,other,area,reserved|pending,rank,belt,anchor,flow)
            cells,route,part,exits,pose=copy.deepcopy(_cache[key])
            parts.append(part)
            poses.append(pose)
            receiving.extend(cells)
            receiving.extend(route)
            reserved.update(outpost.footprint(cells+route))
            for p in exits:reserved.update(district._access(p))
            downstream.extend(exits)
    else:downstream=free_ports;poses=[]
    wires=[]
    extras=[e for e in receiving if e.get("block")=="delivery"]
    returned=None
    if salvage:
        import fuel_return
        candidates=[p for p in downstream if p["kind"]=="output"and p["item"]=="solid-fuel"]
        if len(candidates)!=1:raise ValueError("收货端需要保留一个独立的固体燃料副产物出口。")
        source=candidates[0]
        key=centre+("salvage",dock_layout in ("drop","both"),aisle)
        if key not in _cache:
            _cache[key]=fuel_return.route(receiving,source,downstream,stock_ports,other-set(known),belt,researched)
        extra,port,returned=copy.deepcopy(_cache[key])
        downstream[downstream.index(source)]=port
        receiving.extend(extra)
        extras.extend(extra)
        stock_ports=[]
    final=stock_ports+downstream
    storage={}
    for key,work,border,openings in (("load",loading,mask,stock_ports),("drop",receiving,other,downstream)):
        before=len(work)
        links_added,count=district._power(work,border-set(known),openings,extras,researched)
        if count!=1:raise ValueError("无法将一侧的采矿或生产设施接到站台电网。")
        wires.extend(links_added)
        if any(district._pt((e["x"],e["y"]))not in border for e in work[before:]):
            raise ValueError("中继杆超出这一侧的可用地形。")
        if power_mode=="lightning":
            import island_grid
            bank,copper,info=island_grid.install(work,openings,border-set(known),
                                  180 if quiet_seconds is None else quiet_seconds,researched)
            extras.extend(bank)
            wires.extend(copper)
            work.extend(bank)
            storage[key]=info
    if storage:
        issues.append(I.issue("variable_power","雷电来量有波动，满电续航按峰值负载计算。先核验两岸蓄电，低电时暂停启用专列。","warning"))
    additions=loading[nload:]+receiving[nrecv:]
    cells=track+additions
    new=outpost.footprint(additions)
    if (len(new)!=sum(len(yard.tiles(e))for e in additions)or not new<=terrain.parse(area)
        or new&outpost.footprint(loading[:nload]+receiving[:nrecv])):
        raise ValueError("矿机、出料带或收货设备互相重叠或触碰禁建格。")
    access={t for p in final for t in ({district._port(p)}if p.get("fluid")else district._access(p))}
    if not access<=terrain.parse(area) or access.intersection(known) or access&unknown:
        raise ValueError("燃料入口或收货口外的接驳格碰到矿床、未知区或障碍，请调整站位。")
    if district.blocked_ports(dict(place=loading+receiving,ports=final)):
        raise ValueError("燃料接入或下游收货口受阻。")
    x,y,a,b=deck["footprint"]
    box=yard.bounds(new|{(x,y),(a-1,b-1)})
    x,y,a,b=box
    origin=[x-x%2,y-y%2]
    ground,full=assemble(base,parts,extras,wires,origin)
    if len(yard.decode(ground)["entities"])!=len(cells):raise ValueError("联运工程蓝图缺少设备。")
    materials=Counter(deck["materials"])+Counter(I.count_materials(additions))
    total=Counter(base["total_materials"])+Counter(I.count_materials(additions))
    clear=set(map(tuple,deck["clear"]))|{t for t in new if terrain.zone(area,t)=="C"}
    checks=I.validation(issues)
    draw=[I.power_draw(side)["peak_mw"] for side in (loading,receiving)]
    d=dict(place=cells,origin=origin,footprint=box,size=[a-x,b-y],ports=final,clear=sorted(clear),
           source_sites=[v["site"]for v in links],materials=dict(materials),validation=checks,
           blueprint=ground if checks["ok"]else "")
    digest=projects.signature(dict(ore=ore,track=base["start"]+base["end"],delivery=details,
        mines=[v["field"]["signature"]for v in links],receiver=parent and parent["blueprint_sha256"],power=draw))
    result=dict(kind="railworks",planet=planet,train=base["train"],stations=base["stations"],start=base["start"],end=base["end"],
        item=parent["item"] if parent else ore,per_min=parent["per_min"]*wagons if parent else amount,
        design=d,delivery=details,dock_layout=dock_layout,aisle=aisle,load_order=order,freight_item=ore,
        transfer_limit_per_min=min(details["one_train_per_min"],peak),freight_per_min=amount,receivers=poses,connections=links,
        horizon_min=horizon,reserve_policy=reserve_policy,productivity_pct=bonus,spans=base["spans"],
        field_signature=digest,buffer_items=base["buffer_items"],schedule=base["schedule"],fuel=fuel,
        total_materials=dict(total),grids=2,peak_mw=round(sum(draw),6),shore_power_mw=dict(load=draw[0],drop=draw[1]),
        validation=checks,with_train_blueprint=full if checks["ok"]else "",source_ids=base["source_ids"],
        steps=["复核直轨中心、两岸地面、桥跨支点和矿床，确认站名唯一。","高架只供一列双头货车使用。给两岸分别接电，接通两处机车燃料入口。",
               "按车厢检查独立装卸带，先让矿机工作，再启用自动行车。","记录首车到达、每次装货与卸车、矿量和独立收货。按最慢一轮复核发车间隔。"],
        notes=["工厂目标按每个车厢的独立生产线累加。初次装车时间是理论下界，不含运输、卸货或工厂开机时间。",
               "两岸依赖各自供电和外供机车燃料。发车数量是下限，装车臂可能在列车离站前继续放料。"])
    result["power_mode"]=power_mode
    if storage:
        result["shore_storage"]=storage
        result["steps"][1]="两岸分别检查避雷器、铜线与蓄电池，先在雷雨中充电，备足两端机车燃料。"
        result["notes"][-1]="两岸独立收集雷电，满电续航不代表每天都能充满。机车持续外供燃料，发车下限可能略有超出。"
    result["fuel_mode"]=fuel_mode
    if returned:
        result["fuel_return"]=returned
        result["startup"]={"ingredients":{"solid-fuel":16},"per_locomotive":8,"locomotives":2}
        result["steps"][1]="核对两岸电网和储备。首次出发前分别给两台机车装 8 个固体燃料，检查卸车站回送和余料出口。"
        result["notes"][-1]="卸车站分流回收的固体燃料，优先核对两台车头的库存变化。分流器遇到堵塞可改走另一侧，溢流仍需持续清运。"
        result["notes"].append("回收量随机，首轮装料仅作启动预算。若机车库存持续减少，请提前备好应急燃料。")
    return result


def design(start=None,end=None,area=None,*,dock_layout="auto",search=0,**options):
    """Fit each candidate to the mine, stations, bridge and receiving equipment."""
    variants=("standard","load","drop","both")if dock_layout=="auto"else (dock_layout,)
    if "_cache"in options:raise ValueError("请仅传入工程参数。")
    search=I.required(search,"search",integer=True,hi=80,allow_zero=True)
    auto=start is None or end is None
    if not auto and not search:return _fit(start,end,area,dock_layout,variants,options)
    if not isinstance(area,dict):raise ValueError("自动选站需要完整的两岸勘察。")
    import rail_sites
    world=I.world(options.get("planet","fulgora"))
    area=survey.normalize(area)
    readings=S.readings(area)
    params=dict(wagons=options.get("wagons",1),researched=options.get("researched"),variants=variants,
                fuel_station="drop"if options.get("fuel_mode")=="salvage"else"load",
                protected=set(readings)|set(map(tuple,area.get("unknown_resources",[]))))
    if auto:
        if search:raise ValueError("自动选站会固定已给定的单端坐标，省略 search 或同时提供两端。")
        item=options.get("item")
        if item is None and options.get("plant"):
            _,p=consumer(options["plant"],world,params["researched"])
            item=p["item"]
        mode,mineral=S.source(world,I.plan.ref.resolve(item or "scrap"))
        if mode!="solid" or S.RESOURCES[mineral].get("fluid"):
            raise ValueError("自动选站需要能直接开采并装车的固体原料。")
        ore={t for t,(name,n)in readings.items()if name==mineral and n>0}
        sites=rail_sites.locate(area,world,ore=ore,start=start,end=end,**params)
    else:
        sites=rail_sites.candidates(start,end,area,world,search=search,**params)
    first=None
    tries=0
    for s,e,sides,match in sites:
        tries+=1
        try:result=_fit(s,e,area,dock_layout,sides,options)
        except ValueError as exc:
            first=first or str(exc)
            if tries>=8:break
            continue
        result["site_search"]=dict(match,planned=tries)
        return result
    if first:raise ValueError(f"试排 {tries} 组完整站位后未能接通。"+first)
    raise ValueError("搜索范围内没有满足两岸地形、矿格保护和高架支点要求的站位。")


def _fit(start,end,area,dock_layout,variants,options):
    choices=[]
    errors=[]
    options=dict(options,_cache={})
    for side in variants:
        try:
            q=layout(start,end,area,dock_layout=side,**options)
        except ValueError as exc:
            errors.append(str(exc))
            if "卸货通道" not in str(exc)or options.get("aisle")is not None:continue
            try:q=layout(start,end,area,dock_layout=side,**dict(options,aisle=0))
            except ValueError:continue
        d=q["design"]
        score=(not q["validation"]["ok"],len(d["clear"]),len(d["place"]),math.prod(d["size"]))
        choices.append((score,q))
        if not q["receivers"]and side=="load"and dock_layout=="auto":break
    if not choices:raise ValueError(errors[0])
    result=min(choices,key=lambda v:v[0])[1]
    result["alternatives"]=[dict(layout=r["dock_layout"],order=r["load_order"],count=len(r["design"]["place"]),
        clear=len(r["design"]["clear"]),connectors=[len(p["path"])for p in r["receivers"]])for _,r in choices]
    return result
