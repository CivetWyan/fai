"""A single heated Aquilo silo with local propellant and two imported intermediates."""
import math
from collections import Counter

import cargo
import cold
import cold_balance as balance
import cold_block as block
import industry as I
import rocket

PARTS=rocket.PARTS
IMPORTS=tuple(n for n in rocket.FEEDS if n!="rocket-fuel")


def _dock(b, load, charging_ports):
    # Separate belts carry both part ingredients directly to the silo.
    # The cold module's own provider boxes supply a single fuel requester.
    b.add("rocket-silo",-24,-5)
    b.add("requester-chest",-20,5,want={"rocket-fuel":32})
    b.add("fast-inserter",-20,4,8)
    for x,n in [(-23,IMPORTS[0]),(-17,IMPORTS[1]),*([(-20,load)] if load else [])]:
        parcel = x == -20
        if parcel:
            b.add("passive-provider-chest",x,-6)
        b.add("bulk-inserter" if parcel else "fast-inserter",x,-7 if parcel else -6,0,filters=[n])
        for y in range(-11,-7 if parcel else -6):
            b.add("transport-belt",x,y,8)
        b.port("input",n,(x,-11),step=(0,-1),flow=8,note="待发射货物"if parcel else"进口火箭组件原料")
        b.sealed.update((x,y)for y in range(-30,-11))
    for x,y in ((-29,-8),(-29,-2),(-26,5))[:charging_ports]:
        b.add("roboport",x,y,charging=True)
    b.forbid=set(b.sealed)


def _build(config,i,load,charging_ports=0):
    b,h,labels=block.build(config,"rocket-fuel",i,extension=lambda b:_dock(b,load,charging_ports))
    return b,h,labels


# These are starting points for geometric searches. A different count of
# machines changes the shape of the hot and cold pipe trees.
ORDER={(True,8):(14,37,46,60),(True,7):(20,46,35,62),(True,6):(60,27,1,41),
       (True,4):(34,29,43,26),(False,6):(24,51,61,23),(False,8):(32,19,31,36)}


def _place(config,advanced,load,t,origin,area,flow,charging_ports):
    n=sum(s["machines"]for s in config["stages"])
    errors=[]
    blocked=None
    for count,i in enumerate(dict.fromkeys((*ORDER.get((advanced,n),()),*range(32))),1):
        try:
            b,h,labels=_build(config,i,load,charging_ports)
            d=block.finish(b,h,labels,"rocket-fuel",t,origin,area,flow)
            if not d["validation"]["ok"]:
                blocked=d
                if not area or any(v['level']=='error'and v['code']not in ('area','port','access')
                                   for v in d["validation"]["issues"]):break
                continue
            if load:rocket._auto_load(d)
            return d,h,count
        except ValueError as e:
            errors.append(str(e))
    if blocked:return blocked,None,count
    raise ValueError("无法给低温发射区安排完整的供热与管线。"+Counter(errors).most_common(1)[0][0])


def design(planet="aquilo",launches_per_min=.3,*,advanced=True,load_item=None,reserve_pct=5,
           robots=100,charging_ports=None,researched=None,origin=(0,0),flow="south",area=None,supply=None,max_mw=None,
           hub=None,spare_slots=0):
    if I.world(planet)!="aquilo":raise ValueError("低温发射工区仅适用于玄冥星。")
    t=I.research(researched)
    if not isinstance(advanced,bool):raise ValueError("advanced 应为布尔值。")
    rpm=I.required(launches_per_min,"launches_per_min",hi=500)
    margin=I.required(reserve_pct,"reserve_pct",hi=100,allow_zero=True)
    bots=int(I.required(robots,"robots",hi=350,integer=True))
    load=None
    if load_item is not None:
        load=I.plan.ref.resolve(load_item)
        if load not in I.ITEMS or not cargo.max_units(load):
            raise ValueError("装运货物必须是可以上火箭的物品。")
        if load in ("ice","solid-fuel","rocket-fuel",*IMPORTS,"space-platform-starter-pack"):
            raise ValueError("请选择独立于工区内部物料的常规货品。专用启动包需要单独发射。")
    elif hub is not None or spare_slots:
        raise ValueError("核对收货仓位需要先指定 load_item。")
    # The silo is calculated without module or research productivity,
    # including handling allowance and a single launch in flight at a time.
    seconds=PARTS*rocket.RECIPE["energy"]/I.EQUIPMENT["rocket-silo"]["crafting_speed"]+rocket.ANIMATION+8
    limit=min(60/seconds,.32 if advanced else .15)
    if load:
        # Up to one lane at 450/min and a conservative sustained arm load.
        limit=min(limit,360/cargo.max_units(load))
    planned=rpm*(1+margin/100)
    copies=max(1,math.ceil(planned/limit-1e-10))
    per=planned/copies
    # The fuel and ice share a logistics network with the payload. With 100
    # robots, a single port sustained only 0.156/min in the isolated cold run.
    # A second one reached 0.362/min. More did not improve the result.
    automatic=charging_ports is None
    if automatic:
        charging_ports=int(per>.15+1e-10)
    else:
        charging_ports=int(I.required(charging_ports,"charging_ports",hi=3,integer=True,allow_zero=True))
    fuel=per*PARTS*rocket.FEEDS["rocket-fuel"]
    config=balance.compute("rocket-fuel",fuel,40,advanced=advanced)
    d,h,attempts=_place(config,advanced,load,t,I.coord(origin),area,flow,charging_ports)
    issues=list(d["validation"]["issues"])
    if charging_ports==0 and per>.15+1e-10:
        issues.append(I.issue("charging","玄冥星高频补料可能让机器人排队充电。已保留单平台设置，建议加一座指令平台并核对轨道实收。","warning"))
    q=dict(kind="cold_launch",planet="aquilo",copies=copies,launches_per_min=rpm,
           designed_per_min=planned,per_block_per_min=rpm/copies,reserve_pct=margin,advanced=advanced,
           design=d,load_item=load,charging_ports=charging_ports,automatic_charging=automatic,attempts=attempts,validation=I.validation(issues))
    if not h:return q
    actual=balance.compute("rocket-fuel",fuel,h["demand_kw"]/1000,advanced=advanced)
    size={v['recipe']:v['machines']for v in config['stages']}
    for v in actual["stages"]:v["machines"]=size[v["recipe"]]
    native=cold._scale(actual["native_per_min"],copies)
    imports={k:round(v*PARTS*planned,7)for k,v in rocket.FEEDS.items()if k in IMPORTS}
    payload={} if not load else {load:round(planned*cargo.max_units(load),7)}
    receipt=None
    if load:
        receipt=cargo.pack({load:cargo.max_units(load)},hub=hub,spare_slots=spare_slots)
        issues+=receipt["validation"]["issues"]
    feed={**native,**imports,**payload}
    for k,r in (supply or {}).items():
        if k not in feed:
            issues.append(I.issue("unused_supply","发射工区不需要外供该物料。","warning",item=k))
        elif I.required(r,k,allow_zero=True)+1e-5<feed[k]:
            issues.append(I.issue("supply","进料不足以覆盖发射目标与预留余量。",item=k,needed=feed[k]))
    if I.validate_technology({"logistic-robot":1},["rocket-part"],t):
        issues.append(I.issue("technology","尚未解锁物流机器人或火箭组件工艺。"))
    power=I.power_draw(d["place"])["peak_mw"]*copies
    if max_mw is not None and I.required(max_mw,"max_mw")<power:
        issues.append(I.issue("power","发射区外部电力预算不足。",needed_mw=power))
    if copies>1:
        issues.append(I.issue("copies","返回单组蓝图。各组应使用独立的物流网络，并分别接入进口件。","warning",count=copies))
    ignition=cold.IGNITION
    stock=cold.bootstrap(h)
    if stock-ignition>I.ITEMS['solid-fuel']['stack']*48:
        issues.append(I.issue("bootstrap","启动固体燃料超过单箱容量，需要拆分工区。"))
    cost=Counter(d["materials"])
    cost["logistic-robot"]+=bots
    cost["solid-fuel"]+=stock
    if bots<30:issues.append(I.issue("robots","机器人数量较少，需要复查补料与装货等待时间。","warning"))
    startup=dict(roboport=h["roboport"],charging_ports=h.get('charging_ports',[]),tower=h["tower"],seed_chest=h["seed_chest"],
        heat_mw=40,solid_fuel=stock,ignition=ignition,reserve=stock-ignition,robots=bots,
        full_fire_per_min=config["feed_per_min"])
    steps=["先铺设冰平台与混凝土，安装单组工区，确认没有接入已有的物流网络。",
           "接通电网、氨溶液和原油。两条独立带分别接入蓝板和轻质框架。",
           f"确认 {1+charging_ports} 座指令平台处于同一工区网络，在主平台加入 {bots} 台物流机器人。向续料箱放 {stock-ignition} 个固体燃料，再给供热塔放 {ignition} 个点火。",
           "检查最远端已解冻，氨制燃料在补充，余冰回收正常。等待火箭燃料经机器人送入发射井。",
           "接入货物带并指定轨道平台的地面物流请求。确认已启用请求且有接收仓位。" if load else "单独装入载荷并核对轨道目的地与仓位。",
           "以平台连续实收核对频次，监测冰、固体燃料、进口件与未满足的物流需求。"]
    q.update(batch=cargo.max_units(load) if load else None,parts_per_launch=PARTS,
             hub_requests=[dict(item=load,quality="normal",count=cargo.max_units(load),
                                min_delivery=cargo.max_units(load),import_from="aquilo")] if load else [],
             total_materials={k:v*copies for k,v in cost.items()},silos=copies,
             peak_mw=round(power,6),heat_mw=round(h["demand_kw"]*copies/1000,6),
             imports_per_min=imports,import_transport=cargo.rates(imports),payload_per_min=payload,
             native_per_min=native,feed_per_min=feed,per_block=actual,receipt_per_launch=receipt,
             fuel_per_min=round(fuel*copies,6),startup_per_block=startup,
             steps=steps,notes=["工区用本地氨制燃料同时解决持续供热与发射燃料。外部仍要持续供电并进口蓝板和轻质框架。",
                               "货物带按满箭估算。初装、持续供给和收货仓位分开核算。实际装货时间取决于物流机器人速度和平台请求。"],
             references=[*cold.REFS,"https://wiki.factorio.com/Rocket_silo"],validation=I.validation(issues))
    return q
