"""An island launch cell with only scrap, heavy oil and grid power at its boundary."""
import math

import cold_block
import industry as I
import orient
import plan
import rocket
import salvage
import scrap
import tech
import yard

FUEL_RATE=60*plan.ENT["assembling-machine-3"]["crafting_speed"]/plan.R["rocket-fuel"]["energy"]
CARGO=["low-density-structure","processing-unit"]


def _amount(recipe,item,side="ingredients"):
    return next(i["amount"]for i in plan.R[recipe][side]if i["name"]==item)


def _process(fuel):
    light=_amount("rocket-fuel","light-oil")*fuel
    cracking=light/_amount("heavy-oil-cracking","light-oil","results")
    water=cracking*_amount("heavy-oil-cracking","water")
    ice=water/_amount("ice-melting","water","results")
    oil=cracking*_amount("heavy-oil-cracking","heavy-oil")
    solid=fuel*_amount("rocket-fuel","solid-fuel")
    maximum=oil+solid*_amount("solid-fuel-from-heavy-oil","heavy-oil")
    return dict(ice=ice,water=water,light_oil=light,solid_fuel=solid,cracking_oil=oil,maximum_oil=maximum)


def _build(n,stock):
    b=salvage._build(n,stock,"passive-provider-chest")
    # A corridor to open air, even with return recyclers beside the original inlet.
    source=b.ports.pop()
    u=source["belt_tile"][0]+1
    b.add(scrap.YELLOW,u,0,12)
    for y in range(-12,0):b.add(scrap.YELLOW,u,y,8)
    b.port("input","scrap",(u,-12),step=(0,-1),flow=8,note="只接普通品质废料")
    x=u+16
    b.add("chemical-plant",x,-10,0,recipe="ice-melting")
    b.add("fast-inserter",x+3,-9,4)
    b.add("requester-chest",x+4,-9,want={"ice":12})
    labels={}
    def pipe(dx,y,name):
        b.pipe(x+dx,y)
        labels[x+dx,y]=name
    for y in (-7,-6):pipe(0,y,"water")
    b.add("chemical-plant",x,-5,0,recipe="heavy-oil-cracking")
    for i in range(2,11):pipe(i,-6,"heavy-oil")
    b.port("input","heavy-oil",(x+10,-6),step=(1,0),fluid=True,note="从重油海接入，裂解用水取自废料中的冰")
    # Backfill solid fuel only if the shared logistic store is low.
    b.add("chemical-plant",x+6,-5,0,recipe="solid-fuel-from-heavy-oil")
    b.add("fast-inserter",x+7,-2,0,logistic=cold_block._filter("solid-fuel",30,"<"))
    b.add("passive-provider-chest",x+7,-1,provides="solid-fuel")
    pipe(2,-2,"light-oil")
    b.add("assembling-machine-3",x+1,-1,0,recipe="rocket-fuel")
    b.add("requester-chest",x-1,0,want={"solid-fuel":40})
    b.add("fast-inserter",x,0,12)
    b.add("fast-inserter",x+4,0,12,logistic=cold_block._filter("rocket-fuel",80,"<"))
    b.add("passive-provider-chest",x+5,0,provides="rocket-fuel")
    b.add("roboport",x+6,0)
    b.add("rocket-silo",x,6)
    for j,item in enumerate(rocket.FEEDS):
        xx=x+1+3*j
        b.add("requester-chest",xx,4,want={item:50})
        b.add("fast-inserter",xx,5,0)
    return b,labels


def _logistics(d,b,labels):
    frame=orient.Frame(d["frame"]["bus_flow"],d["frame"]["units_side"],d["origin"])
    bp=yard.decode(d["blueprint"])
    indexed={(e["position"]["x"]+d["origin"][0],e["position"]["y"]+d["origin"][1]):e for e in bp["entities"]}
    placed={(e["x"],e["y"]):e for e in d["place"]}
    points={}
    stores={}
    for src in b.ents:
        pt=frame.point(src["x"],src["y"])
        entity,manual=indexed[pt],placed[pt]
        assert entity["name"]==src["name"]==manual["item"]
        if src["name"] in ("roboport","rocket-silo"):
            points[src["name"]]=list(pt)
        if src.get("holds"):
            stores[src["holds"]]=list(pt)
        if src.get("want"):
            manual["requests"]=src["want"]
            entity["request_filters"]=cold_block._request(src["want"])
        if src.get("logistic"):
            manual["logistic_condition"]=src["logistic"]
            entity["control_behavior"]=dict(connect_to_logistic_network=True,logistic_condition=src['logistic'])
        if src["name"]=="pipe":
            manual["fluid"]=labels[src["tx"],src["ty"]]
        name=src.get("holds")or src.get("provides")
        if name:
            manual["provides"]=name
            d.setdefault("logistic_outputs",{}).setdefault(name,[]).append(list(pt))
    for p in d["place"]:
        if p.get("requests")or p.get("provides")or p.get("logistic_condition"):
            if max(abs(a-b) for a,b in zip((p['x'],p['y']),points["roboport"]))>=25:
                raise ValueError("物流供应点在机器人覆盖之外。")
    d["blueprint"]=yard.encode(bp)
    return points,stores


def design(launches_per_min=.08,*,planet="fulgora",reserve_pct=20,robots=24,buffer_min=3,stock=None,
           supply=None,researched=None,area=None,origin=(0,0),flow="south",productivity_pct=0):
    if I.world(planet)!="fulgora":raise ValueError("废料发射单元用于雷神星岛屿。")
    t=I.research(researched)
    if not isinstance(stock,(type(None),dict)):raise ValueError("stock 应为每组保留库存。")
    rate=I.required(launches_per_min,"launches_per_min",hi=20)
    reserve=I.required(reserve_pct,"reserve_pct",allow_zero=True,hi=150)
    bots=I.required(robots,"robots",integer=True,hi=300)
    minutes=I.required(buffer_min,"buffer_min",hi=60)
    factor=1+I.required(productivity_pct,"productivity_pct",allow_zero=True,hi=300)/100
    budget=rate*(1+reserve/100)*rocket.PARTS
    profile=_process(FUEL_RATE)
    # Size each cell to cover the least probable part and the minimum ice.
    outputs=I.resources.SCRAP
    per_raw=min([outputs[k]/rocket.FEEDS[k]for k in CARGO]+[outputs["ice"]*FUEL_RATE/profile["ice"]])
    limit=min(salvage.capacity(k)/p for k,p in outputs.items())
    maximum=min(salvage.MAX,math.floor(limit*.90/factor/scrap.PER_MACHINE+1e-6))
    if maximum<1:raise ValueError("高增产率需要更大的余料处理能力。")
    capacity=min(FUEL_RATE,maximum*scrap.PER_MACHINE*factor*per_raw)
    copies=math.ceil(budget/capacity-1e-9)
    n=max(1,math.ceil(budget/(copies*per_raw*factor*scrap.PER_MACHINE)-1e-9))
    feed=n*scrap.PER_MACHINE
    defaults={k:math.ceil(feed*p*factor*minutes-1e-9)for k,p in outputs.items()}
    defaults.update({"low-density-structure":100,"processing-unit":100,"solid-fuel":80,"ice":30,"holmium-ore":200})
    for name,count in (stock or {}).items():
        k=plan.ref.resolve(name)
        if k not in outputs:raise ValueError("库存目标仅限十二种拆解产物。")
        defaults[k]=I.required(count,k,integer=True,allow_zero=True,hi=1e7)
    issues=[]
    for k,h in defaults.items():
        if h>47*I.ITEMS[k]["stack"]:issues.append(I.issue("storage","单组保留库存过大。",item=k))
        if k in CARGO+["ice","solid-fuel"] and h<1:
            issues.append(I.issue("storage","启动原料至少保留一件。",item=k))
    for k in ("scrap-recycling","rocket-part","logistic-robot"):
        if not tech.Tech(t).recipe(k):issues.append(I.issue("research","缺少工序或物流科技。",recipe=k))
    native={"scrap":feed*copies,"heavy-oil":round(profile["maximum_oil"]*copies,6)}
    for item,cap in (supply or {}).items():
        k=plan.ref.resolve(item)
        if k not in native:raise ValueError("岛屿入口只接废料和重油。")
        if I.required(cap,k,hi=1e10,allow_zero=True)+1e-6<native[k]:
            issues.append(I.issue("supply","原料供应不足以覆盖全部工区满负荷设计。",item=k,needed=native[k]))
    b,labels=_build(n,defaults)
    d=b.finish("雷神星 · 小岛发射单元","fulgora",t,origin,area,flow=flow)
    issues+=d["validation"]["issues"]
    if copies>1 and area is not None:
        issues.append(I.issue("repeat_region","选区只放置首组，其他组需另选独立地块。","warning"))
    points,stores=_logistics(d,b,labels)if d["validation"]["ok"]else ({},{})
    required={k:v*copies for k,v in d["materials"].items()}
    required["logistic-robot"]=copies*bots
    issues.append(I.issue("stochastic","废料掉落为随机过程，备货期间首发较慢。观察相邻整批到货时间再承诺发射频率。","warning"))
    checked=I.validation(issues)
    d["validation"]=checked
    theoretical=min(FUEL_RATE,feed*factor*per_raw)
    return dict(kind="island",planet="fulgora",copies=copies,launches_per_min=rate,
                design_rate=rate*(1+reserve/100),expected_ceiling=theoretical*copies/rocket.PARTS,
                reserve_pct=reserve,parts_per_launch=rocket.PARTS,stock_per_block=defaults,
                storage_positions=stores,assets=points,robots_per_block=bots,recyclers_per_block=n,
                productivity_pct=round((factor-1)*100,6),total_materials=required,
                peak_mw=round(I.power_draw(d["place"])["peak_mw"]*copies,6),
                feed_per_min=native,native_per_min=native,sorted_per_min={k:round(v*feed*factor*copies,6)for k,v in outputs.items()},
                components_per_min={k:round(v*rate*rocket.PARTS,6)for k,v in rocket.FEEDS.items()},
                production_per_block={k:round(v,6) for k,v in profile.items()},design=d,validation=checked,
                steps=["检查岛屿可用范围和独立物流网络。按定位点施工，先接入电力。",
                       "每组物流机器人指令平台放入指定数量的普通物流机器人，接废料与重油。",
                       "检查冰融水、重油裂解与燃料库存，核对发射井的三种原料。多余产物会被就地回收。",
                       "外接平台和待运货物，确认收货仓位足够。先测首发，再复测多批连续实收。"],
                notes=["整张蓝图每组一座发射井，含分拣、库存、溢流回收、融冰、裂解、固体燃料补产与火箭燃料装配。",
                       "重油按不计回收固体燃料的单组满产上限预留。实际供货箱低于 30 时补产固体燃料。",
                       "每组独立供电与物流覆盖。机器人需手动装入，采集、输电、货物与平台另备。每组保留库存以外的物料会损失。",
                       "默认无产能模组。请按实际废料回收科技填写增产百分比，避免余料堵塞。"],
                references=["https://wiki.factorio.com/Fulgora","https://wiki.factorio.com/Recycler","https://wiki.factorio.com/Rocket_silo"])
