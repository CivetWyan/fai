"""Aggregate a playable project's upstream orders, with separate planetary ledgers."""
from collections import Counter,defaultdict
import math

import cargo
import cold
import industry as I
import plan


def _rates(r):
    return {k:round(v,6) for k,v in sorted(r.items()) if v>1e-8}


def _atlas(rows):
    return {w:_rates(v)for w,v in sorted(rows.items()) if any(v.values())}


def _tune(options,key,params,need):
    """The consumer keeps its contractual rate. Size and cost the producer independently."""
    if key not in options:return
    config=options.pop(key)
    allowed={"headroom_pct","design_per_min"}
    if params['kind']=='line':
        allowed.update(("layout","belt","tier","reserve_pct","machine_override","recipe_override","flow","side","ore_window_s"))
    if not isinstance(config,dict) or set(config)-allowed:
        raise ValueError("生产分区 "+key+" 存在不支持的调整项。")
    if "headroom_pct" in config and "design_per_min" in config:
        raise ValueError("请用增量百分比或设计流量中的一个来调整 "+key)
    value=need
    if "headroom_pct"in config:
        value=need*(1+I.required(config["headroom_pct"],"headroom_pct",hi=500,allow_zero=True)/100)
    if "design_per_min" in config:
        value=I.required(config["design_per_min"],"design_per_min",hi=1e7)
        if value<need-1e-8:raise ValueError(key+" 的设计流量不能低于下游需求。")
    params.update({k:v for k,v in config.items() if k not in ("headroom_pct","design_per_min")})
    params["per_min"]=value


def _limit(supply,worlds):
    if supply is None:return {}
    if not isinstance(supply,dict):raise ValueError("请按星球提供上限。")
    caps={}
    for w,items in supply.items():
        w=I.world(w)
        if w not in worlds:raise ValueError("供料表包含未参与该项目的星球 "+w)
        if not isinstance(items,dict):raise ValueError("请按星球、物料分组提供每分钟供应上限。")
        caps[w]={plan.ref.resolve(k):I.required(n,k,allow_zero=True,hi=1e10)for k,n in items.items()}
    return caps


def design(goal=None,*,planet=None,orders=None,researched=None,regions=None,available=None,power_limits=None,
           allow_imports=True,layout="rows",scrap_margin=10,period_min=None,origins=None,line_options=None):
    """Build each product once, combine scrap by joint yield, keep interplanetary transport explicit.

    Child requests are replayable, with no implicit placement of remote orders.
    Existing measured rates belong in expand, budget limits here represent spare capacity.
    """
    import projects
    if (goal is None)==(orders is None):raise ValueError("请传入一个终端项目 goal 或一组产出 orders。")
    if goal is not None and (not isinstance(goal,dict) or goal.get('kind')not in ('rocket','power','science')):
        raise ValueError("终端项目支持发射井、发电或科研。其他产品请使用 orders。")
    if layout not in ('rows','compact','bus'):raise ValueError("未知产线布局。")
    if not isinstance(allow_imports,bool):raise ValueError("allow_imports 应为布尔值。")
    if goal and any(k in goal for k in ('output','inventory','state','researched','view','area')):
        raise ValueError("库存、科技和各区地形请放在外层，终端区域使用 regions.final。")
    goal=dict(goal or {})
    home=I.world(planet or goal.get("planet","nauvis"))
    if "planet" in goal and I.world(goal["planet"])!=home:raise ValueError("终端项目与规划星球不符。")
    if home=="space-platform":raise ValueError("终端请指定行星，平台生产可从行星科研项目分配。")
    techs=I.research(researched)
    margin=I.required(scrap_margin,"scrap_margin",hi=200,allow_zero=True)
    period=I.required(period_min,"period_min",hi=14400) if period_min is not None else None
    if regions is not None and not isinstance(regions,dict):raise ValueError("regions 需要按分区编号指定地形。")
    regions=dict(regions or {})
    if len(regions)>24:raise ValueError("区域数超过单个项目上限。")
    if line_options is not None and (not isinstance(line_options,dict) or len(line_options)>24):
        raise ValueError("line_options 需按分区编号设置各产线参数。")
    options=dict(line_options or {})
    origins={plan.ref.resolve(k):I.world(v)for k,v in (origins or {}).items()}
    raw,shipments,goods,sites=(defaultdict(Counter)for _ in range(4))
    surplus=Counter()
    power=Counter()
    materials=defaultdict(Counter)
    equipment=defaultdict(Counter)
    sized=defaultdict(Counter)
    heat=Counter()
    transport=defaultdict(Counter)
    area_taken=defaultdict(dict)
    prime=defaultdict(Counter)
    sorted_demand=Counter()
    issues=[]
    tasks=[]
    final=None

    def record(key,params,product=None,rate=None):
        params=dict(params)
        if techs is not None:params['researched']=techs
        if key in regions:
            if params['kind']=='flight':raise ValueError("平台不能套用地面区域。")
            params["area"]=regions.pop(key)
        child=projects.plan(params)
        world=child['planet']
        d=child.get("design")or {}
        if not child["validation"]["ok"] or not child.get("blueprint_sha256"):
            msg=[v["message"] for v in child["validation"]["issues"] if v["level"]=="error"]
            issues.append(I.issue("child","子项目无法生成可建造蓝图。",id=key,reason=msg[:2]))
        design_rate=params.get("per_min",rate)if product else None
        if product and design_rate is not None:
            sized[world][product]+=design_rate
            if child.get("per_min") is not None and child["per_min"]+1e-5<design_rate:
                issues.append(I.issue("rate","子项目实际规划低于设计流量。",id=key,required=design_rate,planned=child['per_min']))
        if "heating" in child["requires"]:
            issues.append(I.issue("heating","有工区无法全覆盖供热。",id=key))
        if d.get("place")and params.get('area'):
            import yard
            cells={t for e in d["place"]for t in yard.tiles(e)}
            for other,taken in area_taken[world].items():
                if cells&taken:issues.append(I.issue("overlap","指定子区域放置结果相互重叠。",a=other,b=key))
            area_taken[world][key]=cells
        power[world]+=child.get('peak_mw',0)
        heat[world]+=child.get('heat_mw',0)
        materials[world].update(child.get('total_materials')or {})
        for name,info in (child.get("imported_machines")or {}).items():
            if info["count"]:
                equipment[world][name]+=info["count"]
        if child['kind']=='flight':
            for v in child.get('manifest',[]):
                if v['quality']!='normal':raise ValueError("分区预算暂只合并普通品质构造。")
                materials[world][v["item"]]+=v["count"]
        copies=child.get('copies',1)
        if d.get('plan'):
            factor=copies if child['kind']=='expand'and not child.get("combined") else 1
            prime[world].update({k:v*factor for k,v in d['plan'].get('startup_fluids',{}).items()})
        task=dict(id=key,kind=child['kind'],planet=world,request=params,item=product,per_min=rate,copies=copies,
                  design_per_min=design_rate,headroom_per_min=round(design_rate-rate,6)if rate is not None else None,
                  imported_machines=child.get('imported_machines')or {},
                  status=child["status"],requires=child["requires"],placement=child.get('placement'),
                  size=d.get('size'),peak_mw=child.get('peak_mw'),heat_mw=child.get('heat_mw'),
                  blueprint_sha256=child.get('blueprint_sha256'),verified=bool(child.get('evidence')),
                  requires_transport=child.get('imports_per_min',{}),issues=child['validation']['issues'])
        tasks.append(task)
        return child

    def bought(world,item,n):
        shipments[world][item]+=n
        if origins.get(item)==world:
            raise ValueError("进口物料的起运星应与接收星不同。请检查 "+item+" 的供应约定。")
        source=origins.get(item)or I.resources.imports_for(world).get(item)
        if source is None:
            source={"superconductor":"fulgora","processing-unit":"fulgora","low-density-structure":"fulgora",
                    "tungsten-carbide":"vulcanus","tungsten-plate":"vulcanus","quantum-processor":"aquilo",
                    "holmium-plate":"fulgora","carbon-fiber":"gleba"}.get(item)
        if source==world:source=None
        if source is None and world!="nauvis":source="nauvis"
        transport[source or "existing",world][item]+=n

    if goal:
        final=record("final",dict(goal,planet=home))
        if goal["kind"]=="science":
            if not final.get('packs_per_min'):raise ValueError("该科技由事件触发，请查看解锁条件。")
            for item,n in final["packs_per_min"].items():
                world=origins.get(item,final["origins"][item])
                goods[world][item]+=n
                if world!=home:transport[world,home][item]+=n
        else:
            if goal["kind"]=="power" and final.get("net_mw",0)>0:
                issues.append(I.issue("island_start","发电工区的上游设备需要先有独立启动电源。","warning"))
            for item,n in (final.get("feed_per_min") or final.get("input_per_min")or {}).items():
                method=final.get("upstream",{}).get(item,{}).get("kind")
                if method=="import":bought(home,item,n)
                else:goods[home][item]+=n
    else:
        if not isinstance(orders,dict)or not 1<=len(orders)<=12:raise ValueError("请提供 1 至 12 种物品及每分钟目标。")
        for item,n in orders.items():
            item=plan.ref.resolve(item)
            world=origins.get(item,home)
            if item not in I.ITEMS and not plan.is_fluid(item):raise ValueError("未知目标 "+item)
            value=I.required(n,item,hi=1e7)
            goods[world][item]+=value
            if world!=home:transport[world,home][item]+=value
    for world,targets in sorted(goods.items()):
        for item,n in sorted(targets.items()):
            if n<=0:continue
            key=world+"."+item
            if world=='space-platform':
                if item!='space-science-pack':
                    issues.append(I.issue("mission","该物料需要单独落实飞行任务。",item=item,per_min=n))
                    continue
                if home!="nauvis":
                    issues.append(I.issue("delivery","白瓶驻留平台默认在新地星上空，需另行中转。",destination=home))
                record(key,dict(kind="flight",mission="white",start="nauvis",drop={item:max(1,math.ceil(n*10))}),item,n)
                issues.append(I.issue("orbital","驻留平台必须按实际收货量验证目标。","warning",item=item,required=n))
                continue
            method=I.resources.LOCAL[world].get(item)
            if world=="fulgora"and method=="scrap":
                sorted_demand[item]+=n
                continue
            if method:
                raw[world][item]+=n
                continue
            if world=="aquilo"and item in cold.LIMITS:
                params=dict(kind="cold",item=item,planet=world,per_min=n)
            else:
                params=dict(kind="line",item=item,planet=world,per_min=n,layout=layout)
            _tune(options,key,params,n)
            child=record(key,params,item,n)
            for k,v in child.get("native_per_min",{}).items():
                if world=="fulgora"and k=="scrap"and child.get("sorted_per_min"):continue
                raw[world][k]+=v
            sorted_demand.update(child.get("sorted_per_min")or {})
            for k,v in child.get("imports_per_min",{}).items():bought(world,k,v)
            for k,v in child.get('provided_per_min',{}).items():sites[world][k]+=v
    if options:raise ValueError("找不到可调整的生产分区 "+"、".join(sorted(options)))
    if any(t['headroom_per_min'] for t in tasks):
        issues.append(I.issue("headroom","已按扩容后的设计流量预留原料、电力与设备。下游消耗保持原目标，多余产物需要限流或缓存。","warning"))
    if sorted_demand:
        child=record("sort",dict(kind="scrap",planet="fulgora",demand=dict(sorted_demand),reserve_pct=margin,compact=True))
        raw["fulgora"]["scrap"]+=child["feed_per_min"]
        surplus.update({t['item']:t["surplus_per_min"]for t in child["streams"]})
        issues.append(I.issue("stochastic","所有废料需求合并计算。各出口都要有缓存及持续消纳路径。","warning"))
    if regions:raise ValueError("没有对应任务的地形区域 "+"、".join(sorted(regions)))
    moved=[]
    for (src,dst),items in sorted(transport.items()):
        if src=='space-platform':
            moved.append(dict(source=src,destination=dst,items_per_min=_rates(items),delivery="drop"))
            continue
        if any(plan.is_fluid(k)for k in items):
            issues.append(I.issue("shipping","液体不可按散装火箭货物运输，请单独核算桶装与返桶。",source=src,destination=dst))
            continue
        load=cargo.rates(items,cadence_min=period)
        demand=load['launches_per_min']
        move=dict(source=src,destination=dst,items_per_min=_rates(items),launches_per_min=demand,delivery="rocket",
                  loads=load["items"])
        if src!='existing':
            move['request']=dict(kind="rocket",planet=src,per_min=dict(items),period_min=period)
            move['freight_request']=dict(kind="freight",start=src,end=dst,per_min=_rates(items))
            if period is not None:move['freight_request']["period_min"]=period
            if techs is not None:move['freight_request']["researched"]=techs
        moved.append(move)
    if moved:
        issues.append(I.issue("transport","跨星区原料与科技包需落实起运、航线和着陆舱。运输设施和起运星发射成本另计。",
                              "warning" if allow_imports else "error"))
    for world,caps in _limit(available,set(raw)|set(shipments)|set(goods)|{home}).items():
        for item,limit in caps.items():
            minimum=sum(m[world].get(item,0)for m in (raw,shipments,sites))
            if not minimum:issues.append(I.issue("unused","未使用该项原料上限。","warning",planet=world,item=item))
            elif minimum>limit+1e-6:
                issues.append(I.issue("supply","合计用量超过可用流量。",planet=world,item=item,minimum=minimum,available=limit))
    for world,v in (power_limits or {}).items():
        world=I.world(world)
        cap=I.required(v,"power_limits",allow_zero=True,hi=1e12)
        if power[world]>cap+1e-6:issues.append(I.issue("power","分区合计负载超过可用电力。",planet=world,minimum=power[world],available=cap))
    tasks.sort(key=lambda t:(0 if t['id']=='sort' else 2 if t['id']=='final'else 1,t["id"]))
    total=Counter()
    for m in materials.values():total.update(m)
    return dict(kind="chain",planet=home,tasks=tasks,orders_by_planet=_atlas(goods),
                design_by_planet=_atlas(sized),imported_machines_by_planet=_atlas(equipment),
                resources_by_planet=_atlas(raw),imports_by_planet=_atlas(shipments),provided_by_planet=_atlas(sites),
                startup_fluids_by_planet=_atlas(prime),materials_by_planet={w:dict(m)for w,m in materials.items()},
                total_materials=dict(total),peak_mw_by_planet=_rates(power),heat_mw_by_planet=_rates(heat),
                sorted_per_min=_rates(sorted_demand),surplus_per_min=_rates(surplus),transport=moved,
                feed_per_min=(final or {}).get("feed_per_min"),packs_per_min=(final or {}).get("packs_per_min"),
                freshness=(final or {}).get("freshness"),
                buffer=(final or {}).get("buffer",{}),supply_jobs=[t['request']for t in tasks],
                steps=["根据各星球分账确认可用流量和启动资源。为每个子项目选择独立落点。",
                       "先落实采集、分拣和跨星区补给，再逐项生成子项目，核对接口和出口实收。",
                       "连接分区间的供给，填满缓冲后启用终端，观察最慢一环及连续交付。"],
                validation=I.validation(issues),notes=["产线与终端分别返回可复现请求，合计预算覆盖所列分区和重复组。各区之间的搬运、电网、采集、运输设施另计。",
                    "星际货物按起点和终点汇总。库存按星球分别核实。单组蓝图的记录不能替代整链试运转。"])
