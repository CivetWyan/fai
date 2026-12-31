"""Space Age power modules. Rates are for one independent block unless named total."""
from collections import Counter
from math import ceil, sqrt

import geo
import industry as I
from yard import Yard, cold_entities
from layout import N,E_,S_,W_


def _kw(name):
    item=I.ENERGY.get(name,{})
    return item.get("active_kw",0)+item.get("drain_kw",0)


def _wire_load(b):
    return sum(_kw(e["name"]) for e in b.ents if geo.etype(e["name"])!="lightning-attractor")/1000


def _belt(b, x0, x1, y, item, belt="transport-belt"):
    for x in range(x0,x1+1):
        b.add(belt,x,y,E_)
    b.port("input",item,(x0,y),step=(-1,0),flow=E_)


def _steam_row(b, n, hot=False, cold=False):
    """Water passthrough. On Aquilo the heating spine crosses above underground water."""
    pitch=6 if cold else 4
    for i in range(n):
        x=pitch*i
        b.add("heat-exchanger" if hot else "boiler",x,0)
        for y in (-5,-10):
            b.add("steam-turbine" if hot else "steam-engine",x,y)
        if cold:
            for y in (1,0):
                b.add("heat-pipe",x+4,y)
            for y in range(-6,1):
                b.add("heat-pipe",x+3,y)
            if i+1<n:
                b.add("pipe-to-ground",x+3,1,W_)
                b.add("pipe-to-ground",x+5,1,E_)
        elif i+1<n:
            b.pipe(x+3,1)
    b.pipe(-1,1)
    b.port("input","water",(-1,1),step=(-1,0),fluid=True)
    if hot:
        for x in range(-1 if cold else 1,pitch*(n-1)+(5 if cold else 2)):
            b.add("heat-pipe",x,2)
    return pitch


def _boilers(n,fuel):
    b=Yard()
    step=_steam_row(b,n)
    for i in range(n):
        b.add("inserter",1+i*step,2,S_)
    _belt(b,0,1+step*(n-1),3,fuel)
    gross=n*1.8
    return b,gross,{fuel:gross*60/I.ITEMS[fuel]["fuel_mj"],"water":360*n}


def _thermal(kind,fuel,cold,heating_mw):
    b=Yard()
    pitch=_steam_row(b,4,hot=True,cold=cold)
    mid=(3*pitch)//2+1
    if kind=="fission":
        b.add("nuclear-reactor",mid-2,3)
        b.add("inserter",mid-1,8,S_)
        b.add("inserter",mid+1,8,N)
        b.add("transport-belt",mid-1,9,N)
        b.port("input",fuel,(mid-1,9),step=(0,1),flow=N)
        b.add("transport-belt",mid+1,9,S_)
        b.port("output","depleted-uranium-fuel-cell",(mid+1,9),flow=S_,note="排出乏燃料，送去后处理")
        if cold:
            for y in (8,9):
                b.add("heat-pipe",mid,y)
        burn=40
    else:
        b.add("heating-tower",mid-1,3)
        for x in (mid-1,mid+1):
            b.add("fast-inserter",x,6,S_)
        _belt(b,mid-1,mid+1,7,fuel)
        if cold:
            b.add("heat-pipe",mid,6)
            for x in (mid-2,mid+2):
                for y in range(3,7):
                    b.add("heat-pipe",x,y)
        burn=40/I.EQUIPMENT["heating-tower"]["effectivity"]
    if cold:
        heating_mw+=sum(I.ENERGY.get(e["name"],{}).get("heat_kw",0) for e in b.ents)/1000
    gross=40-heating_mw
    # 500 C steam has 0.097 MJ/unit and the exchanger expands water tenfold.
    return b,gross,{fuel:60*burn/I.ITEMS[fuel]["fuel_mj"],"water":gross*6/.097}


def _acid(n):
    b=Yard()
    b.add("chemical-plant",0,0,N,recipe="acid-neutralisation")
    for x in range(3):
        b.pipe(x,-1)
    b.port("input","sulfuric-acid",(0,-1),step=(0,-1),fluid=True)
    b.add("fast-inserter",-1,1,W_)
    for y in range(-1,2):
        b.add("transport-belt",-2,y,S_)
    b.port("input","calcite",(-2,-1),step=(0,-1),flow=S_)
    for x in range(max(3,4*((n-1)//2)+2)):
        b.pipe(x,3)
    for i in range(n):
        b.add("steam-turbine",4*(i//2),4+5*(i%2))
    # Every reaction yields 1,000 steam at 500 C. Do not use a water pump.
    crafts=n*60*60/1000
    return b,n*5.82,{"calcite":crafts,"sulfuric-acid":100*crafts}


def _fusion(cold=False):
    b=Yard()
    b.add("fusion-reactor",0,0)
    # One of the two plasma inlets touches each reactor outlet.
    b.add("fusion-generator",1,-5,N)
    b.add("fusion-generator",2,6,S_)
    b.add("cryogenic-plant",-11,0,E_,recipe="fluoroketone-cooling")
    for x in range(-12,2):
        b.pipe(x,-6)
    for x in range(-12,3):
        b.pipe(x,11)
    for y in range(-5,11):
        # Two underpasses let the heat network enter both sides of the
        # otherwise enclosed cold return and cryogenic plant.
        if cold and y in (-4,-1,5,9):
            b.add("pipe-to-ground",-12,y,N if y in (-4,5) else S_)
        elif not cold or not (-4<y<-1 or 5<y<9):
            b.pipe(-12,y)
    for y in range(5):
        b.pipe(-6,y)
    for x in range(-5,0):
        b.pipe(x,1)
    for y in (0,-1):
        b.pipe(-3,y)
    b.port("input","fluoroketone-cold",(-3,-1),step=(0,-1),fluid=True,initial=True,
           note="仅冷启动时灌入，保留回流空间，正常运转后关闭补液")
    b.add("inserter",6,2,E_)
    b.add("transport-belt",7,2,N)
    b.port("input","fusion-power-cell",(7,2),step=(0,1),flow=N)
    return b,100,{"fusion-power-cell":6000/I.ITEMS["fusion-power-cell"]["fuel_mj"]}


def _solar(mw,planet,orbit):
    space=planet=="space-platform"
    if space:
        loc=I.LOCATIONS[I.world(orbit,orbit=True)]
        peak=loc['space_solar_pct']*.0006
        mean=1
    else:
        loc=I.LOCATIONS[planet]
        peak=loc["solar_pct"]*.0006
        dusk,evening,morning,dawn=loc["daylight"]
        transition=evening-dusk+dawn-morning
        night=morning-evening
        mean=1-night-transition/2
    panels=ceil(mw/(mean*peak)-1e-10)
    banks=0
    if not space:
        # Integral of max(0,load-PV) over the two linear ramps plus the night.
        deficit=(night+transition*mw/(2*panels*peak))*loc["day_ticks"]/60*mw
        banks=ceil(max(deficit/5, mw/.3, (peak*panels-mw)/.3)-1e-10)
    b=Yard()
    width=max(1,ceil(sqrt(panels)))
    stride=3 if space else 4
    for i in range(panels):
        b.add('solar-panel',3*(i%width),stride*(i//width))
    y0=stride*ceil(panels/width)
    width=max(1,width*3//2)
    for i in range(banks):
        b.add('accumulator',2*(i%width),y0+3*(i//width))
    summary=dict(continuous_mw=round(panels*mean*peak,6), peak_mw=round(panels*peak,6),
                 solar_pct=round(peak/.0006), day_seconds=0 if space else loc["day_ticks"]/60,
                 storage_mj=5*banks, discharge_mw=.3*banks,orbit=orbit if space else None)
    return b,panels*mean*peak,{},summary


def _storm(mw,collector,quiet):
    b=Yard()
    count=ceil(max(mw*quiet/5,mw/.3))
    width=ceil(sqrt(count+1))
    mid=width//2
    b.add(collector,2*mid,3*mid)
    for i in range(count):
        if i>=mid*width+mid:
            i+=1
        b.add('accumulator',2*(i%width),3*(i//width))
    hit=1000*I.EQUIPMENT[collector]['efficiency']
    # Even a charged collector loses energy from its own buffer. The lower
    # bound below assumes every captured joule can leave that buffer.
    summary=dict(quiet_seconds=quiet,storage_mj=5*count,charge_mw=round(.3*count,4),
                 discharge_mw=round(.3*count,4),nominal_mj_per_strike=hit,
                 minimum_strikes_per_min=round(mw*60/hit,5), capacity_guaranteed=False)
    return b,None,{},summary

MODES={"nauvis":"boiler","vulcanus":"acid","gleba":"tower","fulgora":"lightning","aquilo":"tower",
       "space-platform":"solar"}
ALIASES={"火电":"boiler","核裂变":"fission","裂变":"fission","核聚变":"fusion","聚变":"fusion",
         "雷电":"lightning","太阳能":"solar","供热塔":"tower","硫酸中和":"acid","steam":"boiler","nuclear":"fission"}
SOURCES={
    "boiler":"Boiler","tower":"Heating_tower","fission":"Nuclear_reactor","fusion":"Fusion_reactor",
    "acid":"Acid_neutralisation","solar":"Solar_panel","lightning":"Lightning_collector"}


def _split_capacity(mode, demand, world, orbit, quiet, heat, collector):
    cold=world=="aquilo"
    if mode=="boiler":
        return 16*(1.8-_kw("inserter")/1000)
    if mode=="acid":
        return 32*5.82-(_kw("chemical-plant")+_kw("fast-inserter"))/1000
    if mode=="fusion":
        return 100-(_kw("fusion-reactor")+_kw("cryogenic-plant")+_kw("inserter"))/1000
    if mode in ("tower","fission"):
        sample, gross, _ = _thermal(mode, "solid-fuel", cold, heat)
        return gross-_wire_load(sample)
    if mode=="solar":
        if world=="space-platform":
            return .0006*I.LOCATIONS[orbit]["space_solar_pct"]*144
        # Split big fields into repeated blocks for bounded layout/search cost.
        loc=I.LOCATIONS[world]
        return min(.0006*loc["solar_pct"]*.7*144,120*5/(loc["day_ticks"]/60*.24))
    if mode=="lightning":
        bank=99 if collector=="lightning-collector" else 48
        return bank*min(.3,5/quiet)
    raise ValueError("不支持的发电方式")


def design(planet="nauvis", mw=5, mode="auto", *, orbit="nauvis", fuel=None, reserve_pct=0, heat_mw=0,
           quiet_seconds=None, collector=None, researched=None, supply=None, origin=(0,0), area=None, flow="south"):
    """Size independently connectable modules. Every copy needs its own supply interfaces."""
    world=I.world(planet)
    orbit=I.world(orbit,orbit=True)
    mw=I.required(mw,"mw",hi=100000)
    reserve_pct=I.required(reserve_pct,"reserve_pct",hi=500,allow_zero=True)
    heat=I.required(heat_mw,"heat_mw",hi=35,allow_zero=True)
    t=I.research(researched)
    available=I.tech.Tech(t)
    if mode=="auto":
        mode=MODES[world]
        if mode=="tower" and not available.entity("heating-tower") and available.entity("nuclear-reactor"):
            mode="fission"
    mode=ALIASES.get(mode,mode)
    if mode not in SOURCES:
        raise ValueError("不支持的发电方式")
    if mode=="acid" and world!="vulcanus":
        raise ValueError("硫酸中和发电依赖祝融星的高压环境")
    if mode=="lightning" and world!="fulgora":
        raise ValueError("雷电发电需要雷神星的自然雷暴")
    if heat and mode not in ("tower","fission"):
        raise ValueError("此发电方式没有可供外接的高温热管")
    if fuel and mode not in ("tower","boiler"):
        raise ValueError("此发电方式不接受自选燃料")
    if mode=="boiler" and world=="space-platform":
        raise ValueError("太空平台不支持燃烧锅炉，改用太阳能、裂变或聚变")
    if collector is None:
        collector="lightning-collector" if available.entity("lightning-collector") else "lightning-rod"
    if collector not in ("lightning-collector","lightning-rod"):
        raise ValueError("未知的雷电收集设备")
    quiet=I.required(180 if quiet_seconds is None else quiet_seconds,"quiet_seconds",hi=7200)
    demand=mw*(1+reserve_pct/100)
    limit=_split_capacity(mode,demand,world,orbit,quiet,heat,collector)
    if limit<=0:
        raise ValueError("热负荷超出单个发电单元的能力")
    copies=max(1,ceil(demand/limit-1e-9))
    block=demand/copies
    notes=[]
    steps=[]
    issues=[]
    summary={}
    startup={}
    if mode in ("tower","boiler"):
        fuel=I.plan.ref.resolve(fuel) if fuel else {
            "nauvis":"coal","vulcanus":"coal","fulgora":"solid-fuel","gleba":"jellynut",
            "aquilo":"solid-fuel"}.get(world,"solid-fuel")
        if fuel not in ("coal","solid-fuel","wood","rocket-fuel","carbon","jellynut","nuclear-fuel"):
            raise ValueError("此燃料未校验进料能力，请使用煤、木材、碳、固体燃料、火箭燃料、果冻果或核燃料")
        startup[fuel]=1
    if mode=="boiler":
        n=ceil(block/(1.8-_kw("inserter")/1000)-1e-9)
        b,gross,inputs=_boilers(n,fuel)
        startup[fuel]=n
        steps.append("先接入水和燃料，每台锅炉手放一份燃料，自发电后由机械臂接管。")
    elif mode=="acid":
        n=ceil((block+(_kw("chemical-plant")+_kw("fast-inserter"))/1000)/5.82-1e-9)
        b,gross,inputs=_acid(n)
        steps.append("接通独立启动电源和硫酸，持续输入方解石。观察 500°C 蒸汽到达最远汽轮机后并网。")
    elif mode in ("fission","tower"):
        if mode=="fission":
            fuel="uranium-fuel-cell"
            startup[fuel]=1
        b,gross,inputs=_thermal(mode,fuel,world=="aquilo",heat)
        if mode=="tower" and inputs[fuel]>2*2.25*60:
            raise ValueError("两只快速机械臂无法维持满负荷供料，换用热值较高的燃料")
        summary.update(thermal_mw=40,external_heat_mw=heat,internal_heat_mw=round(40-gross-heat,6),
                       water_per_second=round(inputs["water"]/60,5))
        # Heat capacity in MJ/K. A full cold start must warm the entire
        # connected mass before it can power its own feed arms.
        mass=(10 if mode=="fission" else 5)+sum(e["name"] in ("heat-exchanger","heat-pipe") for e in b.ents)
        heat_up=mass*535
        warm_seconds=ceil(heat_up/(40-summary["internal_heat_mw"])*1.15)
        initial=ceil(warm_seconds*inputs[fuel]/60)
        startup[fuel]=initial
        summary.update(heat_capacity_mj_per_k=mass,preheat_seconds=warm_seconds)
        steps.append("先接水，预热时先隔离外接热负荷。等待最远换热器超过 500°C 且蒸汽出口升压后再带负载。")
        if mode=="fission":
            steps.append(f"每堆手放 {initial} 枚燃料棒用于冷启动，启动前检查燃料棒排出口。")
            steps.append("接通乏燃料回收带，每个反应堆按连续燃烧一枚燃料棒 200 秒备料。")
            notes.append("独立单堆按 40 MW 热功率核算，未计相邻反应堆加成。")
        else:
            steps.append(f"首批燃料手放入塔，料带另备足预热库存。用独立电源驱动进料臂约 {warm_seconds} 秒，直至汽轮机出力。")
        if heat:
            steps.append("从换热器背面的横向热管端点接出保温支路。外接热负荷按每组分别扣除。")
    elif mode=="fusion":
        b,gross,inputs=_fusion(world=="aquilo")
        startup={"fusion-power-cell":1,"fluoroketone-cold":200}
        summary.update(coolant_per_s=4,coolant_moving="fluoroketone-hot",power_input_mw=10)
        steps+=["用外部电源先带动反应堆与低温工厂。灌入首批冷氟酮后关断补液，送入聚变燃料。",
                "确认等离子体到达两台发电机，热氟酮在低温工厂冷却并回到反应堆后再切除启动电源。"]
        notes.append("独立聚变模块不计相邻加成。氟酮是启动循环库存，运输损失需另行补充。")
    elif mode=="solar":
        b,gross,inputs,summary=_solar(block,world,orbit)
        steps.append("将整组接入电网，再检查蓄电池的充放电余量。" if world!="space-platform" else
                     "从枢纽已连通的平台边缘扩建。航行前按全程最低日照重新核算。")
    else:
        b,gross,inputs,summary=_storm(block,collector,quiet)
        steps.append("先用备用电源启动。连续记录完整昼夜的最低储电和掉电时长，再决定是否减少备用机组。")
        issues.append(I.issue("stochastic","雷暴间隔和落点随机，计算值仅用于储电与最低捕获量估算。","warning"))
    if world=="aquilo":
        steps.insert(0,"在冰面核对地基，先手动点燃热源。水、燃料与物料的外部输送也要预热。")
    if world=="fulgora" and mode!="lightning":
        notes.append("单独检查避雷设施覆盖。间歇性雷电未计入本机组常规发电功率。")
    own=_wire_load(b)
    produced=round(gross-own,6) if gross is not None else None
    init=round(own if mode in ("fusion","acid","tower") else 0,6)
    d=b.finish("power · "+mode,world,t,origin,area,flow=flow,auto_heat=world=="aquilo" and mode not in ("fission","tower"))
    if world=="aquilo" and mode not in ("tower","fission"):
        summary["needs_external_heat_mw"]=I.power_draw(d["place"])["heating_mw"]
        if d.get("heat_inlets"):
            steps.insert(0,"先从标注的热管入口接通外部热源，确认热氟酮和冷氟酮所在管线都已解冻。"
                         if mode=="fusion" else "从热管入口接通外部热源，确认设备已解冻。")
    issues+=d["validation"]["issues"]
    inputs={k:round(v*copies,7) for k,v in inputs.items()}
    contract=I.input_contract(world,inputs,t)
    if contract["shared_streams"]:
        steps.append("氨溶液分离的氨供固体燃料，冰送去融化供换热器，接好余量出口。启动前预存燃料和水。")
    if any(q["kind"]=="made" for q in contract["upstream"].values()):
        notes.append("净功率扣除了机组自耗。采集、供料和外部保温设备另计，需按上游清单单独建设。")
    for k,u in contract["upstream"].items():
        if u["kind"]=="missing":
            issues.append(I.issue("source",f"{k} 缺少上游供给"))
    if contract["imports_per_min"]:
        issues.append(I.issue("imports","需要建立持续进口或指定已有库存。","warning",items=contract["imports_per_min"]))
    if copies>1:
        notes.append(f"图纸为单组，共需 {copies} 组。各组分别接入料口、电网和启动物资。")
        if area is not None:
            issues.append(I.issue("repeat_region","给定区域只定位了第一组，其余组还需选择空地。","warning",remaining=copies-1))
    if supply:
        for k,cap in supply.items():
            k=I.plan.ref.resolve(k)
            if k in inputs:
                amount=inputs[k]
            elif k in contract['native_per_min']:
                amount=contract['native_per_min'][k]
            else:
                issues.append(I.issue("unused_supply",f"本方案不使用 {k} 作为连续供料。","warning"))
                continue
            cap=I.required(cap,k,allow_zero=True)
            if amount>cap+1e-7:
                issues.append(I.issue("supply",f"{k} 限供不足以支撑全部机组满负荷运行。",required=amount,limit=cap))
    if produced is not None and produced*copies+1e-5<demand:
        issues.append(I.issue("power","机组净功率不足。"))
    return dict(kind="power",planet=world,mode=mode,requested_mw=mw,design_mw=round(demand,6),
                copies=copies,net_mw=round(produced*copies,6) if produced is not None else None,
                per_block=dict(gross_mw=round(gross,6) if gross is not None else None,
                               auxiliary_mw=round(own,6),net_mw=produced,black_start_mw=init,
                               initial_items=startup,**summary),
                total_materials={k:v*copies for k,v in d["materials"].items()},
                input_per_min=inputs,**contract,steps=steps,notes=notes+d["notes"],
                validation=I.validation(issues),design=d,
                references=["https://wiki.factorio.com/"+SOURCES[mode],"https://wiki.factorio.com/Power_production"])
