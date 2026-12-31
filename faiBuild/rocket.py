"""Sustained cargo launches. Separate the silo feed, upstream supply and payload."""
import math
import itertools

import cargo
import industry as I
import yard

PARTS=I.DATA["constants"]["rocket_parts"]
RECIPE=I.plan.R["rocket-part"]
FEEDS={v["name"]:v["amount"] for v in RECIPE["ingredients"]}
# Normal-quality Space Age silo, 2.1. 1617 ticks if it already has parts.
ANIMATION=1617/60


def silo(goods=()):
    b=yard.Yard()
    b.add("rocket-silo",0,0)
    for item,x in zip(FEEDS,(1,4,7)):
        b.add("fast-inserter",x,-1,0)
        for j in range(2,6):
            b.add("transport-belt",x,-j,8)
        b.port("input",item,(x,-5),step=(0,-1),flow=8,note="仅供建造火箭组件，发往平台的货物另装。")
    if goods:
        b.add("roboport",11,1)
        for i,name in enumerate(goods):
            x=1+3*i
            b.add("passive-provider-chest",x,10)
            b.add("fast-inserter",x,11,8,filters=[name])
            for y in range(12,15):b.add("transport-belt",x,y,0)
            b.port("input",name,(x,14),step=(0,1),flow=0,note="待运货物，接入发射区供货箱")
    return b


def _auto_load(d):
    if not d.get("blueprint"):return
    bp=yard.decode(d["blueprint"])
    e=next(e for e in bp["entities"]if e["name"]=="rocket-silo")
    e["use_transitional_requests"]=True
    next(p for p in d["place"]if p["item"]=="rocket-silo")["use_transitional_requests"]=True
    d["blueprint"]=yard.encode(bp)


def _supplies(world,feeds,techs,import_items):
    """Compare sending each intermediate to providing its offworld precursors."""
    standard=I.input_contract(world,feeds,techs)
    variants=[]
    if import_items is None:
        candidates=[k for k,v in standard["upstream"].items() if v.get("imports")]
        combos=itertools.chain.from_iterable(itertools.combinations(candidates,i) for i in range(len(candidates)+1))
    else:
        if not isinstance(import_items,(tuple,list,set)):
            raise ValueError("import_items 需要物品名列表")
        combos=[tuple({I.plan.ref.resolve(k)for k in import_items})]
    for combo in combos:
        imported=set(combo)
        if not imported<=FEEDS.keys():
            raise ValueError("外运成品只接受发射井所需的三项组件原料。")
        src=I.input_contract(world,{k:v for k,v in feeds.items() if k not in imported},techs) if imported else standard
        for k in sorted(imported):
            src["imports_per_min"][k]=src["imports_per_min"].get(k,0)+feeds[k]
            src["upstream"][k]=dict(kind="import",per_min=feeds[k],label="直接外运成品",recipes=[],inputs={})
        expense=cargo.rates(src["imports_per_min"])
        variants.append((expense["launches_per_min"],len(imported),src,expense,
                         dict(direct=sorted(imported),imports_per_min=src["imports_per_min"],
                              launches_per_min=expense["launches_per_min"])))
    variants.sort(key=lambda q:q[:2])
    return variants[0][2],variants[0][3],[v[4]for v in variants]


def design(planet="nauvis",launches_per_min=None,*,payload=None,per_min=None,period_min=None,mode="auto",
           reserve_pct=0,buffer_launches=2,handling_seconds=8,researched=None,origin=(0,0),
           area=None,flow="south",supply=None,import_items=None,hub=None,spare_slots=0,
           loading_items=None,robots=32):
    world=I.world(planet)
    if world=="space-platform":
        raise ValueError("火箭发射井应建在行星表面。")
    techs=I.research(researched)
    margin=I.required(reserve_pct,"reserve_pct",hi=200,allow_zero=True)
    wait=I.required(handling_seconds,"handling_seconds",hi=3600,allow_zero=True)
    buffer=I.required(buffer_launches,"buffer_launches",hi=200,integer=True,allow_zero=True)
    manifest=cargo.pack(payload or {},mode=mode,hub=hub,spare_slots=spare_slots)
    issues=list(manifest["validation"]["issues"])
    if per_min and payload:
        raise ValueError("持续发货用 per_min，批量装运用 payload，请选其一。")
    if per_min and not isinstance(per_min,dict):
        raise ValueError("持续发货请输入每种货物的每分钟需求。")
    if mode=="mixed" and per_min:
        raise ValueError("混装只接受明确的批次货单。")
    shipping=cargo.rates(per_min or {},cadence_min=period_min)
    if hub is not None and per_min:
        # Simultaneous dedicated loads, or enough for one explicit dispatch window.
        window={v['item']:(math.ceil(v['per_min']*shipping['cadence_min']) if period_min else v["items_per_launch"]) for v in shipping['items']}
        manifest=cargo.pack(window,mode=mode,hub=hub,spare_slots=spare_slots)
        issues=list(manifest['validation']['issues'])
        issues.append(I.issue("receiving","按一个发运周期核对库存。未指定周期时，每种物品按一整箭同时到货估计。","info"))
    required=shipping['launches_per_min']
    if payload and period_min is not None:
        required=manifest['launches']/I.required(period_min,"period_min")
    if launches_per_min is None:
        launches_per_min=required or .3
    rpm=I.required(launches_per_min,"launches_per_min",hi=1000)
    if required>rpm+1e-7:
        issues.append(I.issue("dispatch","目标发射频次不足以运完指定货物。",required_per_min=required))
    planned=rpm*(1+margin/100)
    secs=RECIPE["energy"]*PARTS/I.EQUIPMENT['rocket-silo']['crafting_speed']
    # No productivity bonus, no overlap between part production and animation.
    interval=secs+ANIMATION+wait
    count=max(1,math.ceil(planned*interval/60-1e-9))
    feeds={k:round(v*PARTS*planned,8)for k,v in FEEDS.items()}
    sources,import_cost,strategies=_supplies(world,feeds,techs,import_items)
    if sources["imports_per_min"]:
        issues.append(I.issue("imports","当前方案需要持续地外补给，另核对起运星的发射与航线。","warning",
                              per_min=sources["imports_per_min"]))
    if any(u["kind"]=="missing" for u in sources["upstream"].values()):
        issues.append(I.issue("source","发射井原料存在无法落实的上游工序。"))
    if sources["sorted_per_min"]:
        issues.append(I.issue("stochastic","按废料回收均值折算，开机前需要预存原料并接通余料出口。","warning"))
    for k,v in (supply or {}).items():
        name=I.plan.ref.resolve(k)
        need=next((values[name] for values in (feeds,sources["native_per_min"],sources["imports_per_min"],
                                                sources["sorted_per_min"])if name in values),None)
        if need is None:
            issues.append(I.issue("unused_supply",f"当前方案未将 {name} 作为外部进料。","warning"))
        elif need>I.required(v,k,allow_zero=True)+1e-7:
            issues.append(I.issue("supply",f"{name} 不足以维持发射节奏。",minimum_per_min=need))
    goods=[]
    if loading_items is not None:
        if not isinstance(loading_items,(list,tuple))or not 1<=len(loading_items)<=4:
            raise ValueError("每个本地装运工区支持 1 至 4 种传送带货物。")
        for label in loading_items:
            name=I.plan.ref.resolve(label)
            if name not in I.ITEMS or not cargo.max_units(name)or name in goods:
                raise ValueError("本地装运物品不能重复，也不能使用无法装上火箭的物品。")
            goods.append(name)
        jobs=I.validate_technology({"logistic-robot":1},[],techs)
        if jobs:issues.append(I.issue("logistics","尚未解锁物流机器人。"))
        if mode!="auto":raise ValueError("本地物流装运使用自动请求。")
        if (payload or per_min) and set(goods)!={v['item']for v in (cargo.manifest(payload)if payload else shipping["items"])}:
            raise ValueError("输入带上的货物需要与装运清单一致。")
    elif robots!=32:raise ValueError("robots 仅用于带自动装货的发射单元。")
    d=silo(goods).finish("轨道发射单元",world,techs,origin,area,flow=flow,auto_heat=world=="aquilo")
    materials={k:v*count for k,v in d["materials"].items()}
    if goods:
        _auto_load(d)
        robots=I.required(robots,"robots",integer=True,hi=350)
        materials["logistic-robot"]=robots*count
        issues.append(I.issue("network","在单独的物流网络装入物流机器人，检查同轨其他平台的请求，避免跨订单取货。","warning"))
    issues+=d["validation"]["issues"]
    if count>1 and area is not None:
        issues.append(I.issue("repeat_region","区域中仅定位首个发射单元。","warning",remaining=count-1))
    power=I.power_draw(d["place"])
    steps=["按组件清单分别接三路进料，保持取货口和上方物流范围畅通。",
           "将待运货物与组件原料分开，核对平台请求、品质和发射井装载方式。",
           "持续观察至少三次实际到货，按停机和装载时间校正往返预算。"]
    if world=="aquilo":
        steps.insert(0,"在冰面上铺混凝土，接通供热并预热发射井和机械臂。")
    if world=="fulgora":
        steps.insert(0,"先备足回收的蓝板和轻质框架。冰融水和重油裂解制轻油，固体燃料从分拣线取。")
    if goods:
        steps.append("货物接入供货箱，核对发射井自动请求。枢纽设定起运星、目标数量与最低运量，收齐后再离开。")
    return dict(kind="rocket",planet=world,launches_per_min=rpm,design_rate=planned,copies=count,
                loading_items=goods,robots_per_block=robots if goods else 0,
                parts_per_launch=PARTS,steady_per_min=round(count*60/interval,6),
                interval_seconds_per_block=round(interval,3),fabrication_seconds=secs,
                animation_seconds=ANIMATION,handling_seconds=wait,feed_per_min=feeds,
                buffer={k:PARTS*v*buffer*count for k,v in FEEDS.items()},import_transport=import_cost,
                import_options=strategies,total_materials=materials,
                peak_mw=round(power["peak_mw"]*count,6),heat_mw=round(power["heating_mw"]*count,6)if world=="aquilo"else 0,
                payload=manifest,shipping=shipping,steps=steps,design=d,validation=I.validation(issues),**sources,
                notes=["每组含一座发射井、组件进料、货物入口及机器人指令平台。货物生产、机器人初装和轨道接收设施另备。" if goods else
                       "蓝图仅包含一座发射井及其组件进料。原料产线、装货物流和轨道接收设施需按清单配套。",
                       "按普通品质、无模组与无增产核算。为留出调度时间，保守地将组件生产、动画和装载用时相加。",
                       "周期性货单按整箭计算。只给批量货单未指定周期时，货单是一次性任务。"],
                references=["https://wiki.factorio.com/Rocket_silo"])
