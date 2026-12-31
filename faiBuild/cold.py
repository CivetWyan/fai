"""Size a heated, self-fuelling logistics district. All reports separate one build from repeated blocks."""
from collections import Counter
import math

import cold_balance as C
import cold_block as B
import industry as I
import plan
import yard

# Keep the worst possible startup within one heating tower and one short robot network.
LIMITS={"cryogenic-science-pack":12,"lithium":30,"lithium-plate":30,"quantum-processor":12,
        "fusion-reactor":.048,"fusion-generator":.24,
        "fusion-power-cell":6,"foundation":2.5,"ice-platform":5,"rocket-fuel":5,
        "cryogenic-plant":1,"fluoroketone-cold":120,"solid-fuel":35,"water":600,"ice":60,"ammonia":1600}
REFS=["https://wiki.factorio.com/Aquilo","https://wiki.factorio.com/Heating_tower",
      "https://wiki.factorio.com/Heat_pipe","https://wiki.factorio.com/Cryogenic_plant"]
IGNITION=I.ITEMS["solid-fuel"]["stack"]

# Candidate orders from the offline layout sweep in cold_samples.py. Even
# preferred variants go through the router and on-site validation every time.
PREFERRED={
    ("cryogenic-science-pack",8):(39,44,17,26),("cryogenic-science-pack",7):(25,39,10,5),
    ("rocket-fuel",5):(24,13,17,36),("rocket-fuel",6):(24,22,38,26),
    ("ice-platform",5):(19,17,4,3),("ice-platform",4):(18,3,8,10),("ice-platform",3):(11,1,13,15),
    ("quantum-processor",7):(5,37,8,49),("cryogenic-plant",7):(1,21,3,12),
    ("foundation",7):(39,2,35,12),("fusion-power-cell",6):(35,17,33,41),
    ("lithium-plate",4):(13,47,3,39),("lithium-plate",6):(1,24,28,21),
    ("fluoroketone-cold",5):(43,1,13,17),("lithium",4):(47,3,1,51),
    ("water",3):(31,36,37,40),
    ("quantum-processor",8):(75,83,4,5),("quantum-processor",9):(35,25,16,10),
    **{(k,8):(83,91,56,15,32) for k in ("fusion-reactor","fusion-generator")},
    **{(k,9):(53,77,88,16) for k in ("fusion-reactor","fusion-generator")},
    **{(k,10):(34,84,17,56) for k in ("fusion-reactor","fusion-generator")},
    **{(k,2):(1,7,35,43) for k in ("solid-fuel","ice","ammonia")},
}


def bootstrap(h):
    # Each heat pipe stores 1 MJ/K and the tower stores 5. Allow the far
    # end to exceed the freezing threshold and leave one minute for robots.
    lift=h["threshold_c"]-15+1.2*h["longest_hops"]+15
    net=40-h["demand_kw"]/1000
    seconds=(5+h["pipes"])*lift/net+60
    return max(100,math.ceil(seconds*40/C.POWER_MJ/IGNITION)*IGNITION)


def _scale(values,copies):
    return {k:round(v*copies,6)for k,v in values.items()}


def _config(item,rate,advanced):
    return C.compute(item,rate,40,advanced=advanced)


def _attempt(config,item,researched,origin,area,flow):
    reasons=[]
    blocked=None
    key=(item,sum(s["machines"]for s in config["stages"]))
    candidates=dict.fromkeys((*PREFERRED.get(key,()),*range(24)))
    for attempt,i in enumerate(candidates,1):
        try:
            b,heat,labels=B.build(config,item,i)
            d=B.finish(b,heat,labels,item,researched,origin,area,flow)
        except ValueError as exc:
            reasons.append(str(exc))
            continue
        if d["validation"]["ok"]:return d,heat,attempt
        blocked=d
        if not area or any(x["code"]not in("area","access","port")and x["level"]=="error"
                           for x in d["validation"]["issues"]):break
    if blocked:return blocked,None,attempt
    raise ValueError("玄冥星工区没有找到完整的管路和热网。"+str(Counter(reasons).most_common(1)[0][0]))


def design(item="cryogenic-science-pack",per_min=10,*,planet="aquilo",advanced=None,researched=None,
           origin=(0,0),area=None,flow="south",supply=None,max_mw=None):
    item=plan.ref.resolve(item)
    if I.world(planet)!="aquilo":raise ValueError("低温工区仅适用于玄冥星。")
    if item not in LIMITS:raise ValueError("支持的低温工区产品有 "+"、".join(LIMITS))
    t=I.research(researched)
    goal=I.required(per_min,"per_min",hi=100000)
    if advanced is not None and not isinstance(advanced,bool):raise ValueError("advanced 应为布尔值。")
    if advanced is None:
        advanced=item in {"cryogenic-science-pack","fusion-power-cell","quantum-processor","foundation","fluoroketone-cold",
                          "fusion-reactor","fusion-generator"}
    copies=math.ceil(goal/LIMITS[item]-1e-10)
    copies=max(1,copies)
    rate=goal/copies
    # Reserve full-rate heat generation for starting from 15 C. Use the
    # actual heat-pipe layout for steady-state production, not full fire.
    config=_config(item,rate,advanced)
    d,h,attempts=_attempt(config,item,t,I.coord(origin),area,flow)
    issues=list(d["validation"]["issues"])
    result=dict(kind="cold",planet="aquilo",item=item,per_min=goal,per_block_per_min=rate,
                copies=copies,advanced=advanced,design=d,attempts=attempts,validation=I.validation(issues))
    if not h:return result
    q=C.compute(item,rate,h['demand_kw']/1000,advanced=advanced)
    sizes={s["recipe"]:s["machines"]for s in config["stages"]}
    for s in q["stages"]:
        s["machines"]=sizes[s["recipe"]]
        s["player_examples"]=plan.ref.votes(s["recipe"],s["machine"])
    if d["heating"]["uncovered"] or h['demand_kw']>40000:
        issues.append(I.issue("heating","供热塔无法覆盖全部关键设备。"))
    power=I.power_draw(d["place"])
    if max_mw is not None and power["peak_mw"]*copies>I.required(max_mw,"max_mw"):
        issues.append(I.issue("power","给定供电上限无法覆盖工区设备。",needed_mw=power['peak_mw']*copies))
    feed=_scale(q["feed_per_min"],copies)
    if supply is not None:
        for k,n in sorted(feed.items()):
            if k in supply and I.required(supply[k],k,allow_zero=True)+1e-5<n:
                issues.append(I.issue("supply","供料低于持续运行所需。",item=k,needed=n,available=supply[k]))
    # One local roboport suffices for geometry. Peak demand includes four
    # charging points, with robot count a startup recommendation.
    # A dedicated platform cell takes ice straight from its separator.
    bots=30 if item=="ice-platform"else max(24,min(100,round(30+q["ice_process_per_min"]*.15+q["excess_ice_per_min"]*.1)))
    for k in ("logistic-robot","recycler"):
        if I.validate_technology({k:1},[],t):
            issues.append(I.issue("technology","缺少工区必要科技。",item=k))
    numbers=Counter(d["materials"])
    numbers["logistic-robot"]+=bots
    stock=bootstrap(h)
    numbers["solid-fuel"]+=stock
    if copies>1:
        issues.append(I.issue("copies","蓝图为单组，各组应使用彼此独立的物流网络。","warning",count=copies))
    isolated="本组使用独立物流网。避免与外部物流网相连，避免其他工厂影响冰库存控制。"
    steps=["先铺冰平台与混凝土，按蓝图建造单组设备。已有冰面与铺装可复用。",
           f"先接外部电源和原生流体。在续料箱预放 {stock-IGNITION} 个固体燃料，向机器人指令平台放入 {bots} 台物流机器人，再向供热塔直接投入 {IGNITION} 个固体燃料。",
           "将上游进口件按 logistic_inputs 位置送入指定被动供货箱。确认热管最远端和机器人指令平台均已解冻。",
           "观察供热塔温度、冰库存与回收机。余冰进入独立回收对，缺冰时允许额外烧掉氨制燃料。",
           "按物流输出箱或管道出口的实际增量验收，并连续检查供电和供热余量。"]
    if q["hot_return_per_min"]>0:
        steps.insert(-1,"检查热氟酮回流。储罐达到 1000 后暂停新制工厂的固体进料，给返流留出空间。")
    if item=="ice-platform":
        steps.insert(-1,"检查氨分离机旁的冰箱。机械臂直接把冰交给组装机，保留余冰回收空间与供热通道。")
    result.update(per_block=q,stages_per_block=q["stages"],native_per_min=_scale(q["native_per_min"],copies),
                  imports_per_min=_scale(q["imports_per_min"],copies),feed_per_min=feed,
                  total_materials={k:n*copies for k,n in sorted(numbers.items())},
                  peak_mw=round(power["peak_mw"]*copies,6),heat_mw=round(q["heat_mw"]*copies,6),
                  startup_per_block=dict(solid_fuel=stock,ignition=IGNITION,reserve=stock-IGNITION,seed_chest=h["seed_chest"],
                                         robots=bots,heat_mw=40,
                                         full_fire_per_min=config["native_per_min"],tower=h["tower"],roboport=h["roboport"]),
                  validation=I.validation(issues),steps=steps,references=REFS,
                  notes=[isolated,"主表按目标产量和实体防冻耗热估算。热机和缓存填充时耗料会更高，供热塔的燃料与启动电源需要分别准备。",
                         "电力预算包含本地机器人充电位。供水、取液、外星件运输、地表开拓和外部卸货另计。"])
    return result
