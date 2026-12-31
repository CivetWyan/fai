"""Combine a production block and its electricity and heat supply on the same surveyed site."""
from collections import Counter
import math

import district
import industry as I
import port_budget
import terrain
import thermal_links
import startup_stock

FORBIDDEN={"kind","planet","item","per_min","area","origin","flow","side","view","state","output",
           "inventory","researched","supply","survey_options","ports","jobs","prepared"}


def _target(world,production,item,rate,techs,options):
    import projects
    if production not in ("line","reclaim","chemistry"):
        raise ValueError("选择单条产线、废料联产或祝融星化工。")
    if not isinstance(options,dict) or set(options)&FORBIDDEN:
        raise ValueError("请在主请求填写星球、科技、物品、速度、场地和总供给。")
    req=dict(options,kind=production,item=item,per_min=rate,planet=world,researched=techs)
    make=projects.plan(req)
    if production=="line" and make.get("design") and make["validation"]["ok"] and district.blocked_ports(make["design"]):
        trial=dict(req,layout="bus")
        alternate=projects.plan(trial)
        if alternate["validation"]["ok"] and alternate.get("design") and not district.blocked_ports(alternate["design"]):
            make,req=alternate,trial
    if make["kind"]!=production or make.get("source_only"):
        raise ValueError("请先选择可独立建造的生产单元。超大产线可分组后分别配电。")
    if not make["validation"]["ok"] or not make.get("design",{}).get("place"):
        raise ValueError("生产项目缺少科技、原料或可施工的布局，请先检查该项目。")
    if abs(rate-make["per_min"])>1e-4:raise ValueError("产线的实际设计速率与需求不符。")
    if make["design"].get("heating",{}).get("uncovered"):
        raise ValueError("部分生产设备未能布置热管。请先调整产线或拆分工区。")
    return req,make


def _branches(ports,feed,plant,product):
    """Tie each budget and delivery to its own physical terminal after packing."""
    rates=Counter()
    receipts=[]
    excluded=[]
    branches=plant["copies"]
    for i,p in enumerate(ports):
        item=p["item"]
        if p["kind"]!="input":
            if item==product:
                take=p['kind']=="output" and p["block"]=="make" and p.get("count_as_delivery",True)
                p["count_as_delivery"]=take
                (receipts if take else excluded).append(dict(
                    index=i,block=p.get("source_block",p["block"]),item=item,
                    position=p.get("pipe")or p["belt"],feed_from=p.get("feed_from"),flow=p.get("flow")))
            continue
        if p.get("initial"):continue
        if p["block"] not in ("make","melt"):
            amount=plant["input_per_min"][item]/branches
            p.update(consumer=plant["mode"],net_per_min=amount,feed_per_min=amount,allocation="per_block")
        if "feed_per_min"not in p:raise ValueError("缺少逐口供给量 "+item)
        rates[item]+=p["feed_per_min"]
    if rates.keys()!=feed.keys() or any(abs(rates[k]-v)>.0001 for k,v in feed.items()):
        raise ValueError("物料入口预算之和与全厂需求不一致。")
    if not receipts:raise ValueError("没有可单独验收的成品口。")
    for p in ports:
        if p["kind"]=="input"and not p.get("initial"):
            p["feed_share"]=round(p["feed_per_min"]/rates[p["item"]],9)
    rows=port_budget.locations(ports)
    for b in rows:
        port=ports[b['index']]
        b['block']=port['block']
        if port.get('source_block'):b['source_block']=port['source_block']
    return dict(port_feeds=rows,receipt_points=receipts,excluded_points=excluded)


def _bootstrap(plant,make,heat):
    n=plant["copies"]
    spec=plant["per_block"]
    fuel=Counter({k:qty*n for k,qty in spec["initial_items"].items()})
    seconds=spec.get("preheat_seconds",0)
    if heat:
        # Worst-case cold start with production and heat distribution already
        # attached. Include pipe mass and deduct heating load before net output.
        mass=spec["heat_capacity_mj_per_k"]+heat["distribution_pipes"]
        seconds=max(seconds,math.ceil(mass*535/spec["gross_mw"]*1.15))
        for key in fuel:
            fuel[key]=max(fuel[key],math.ceil(seconds*plant["input_per_min"][key]/60))
        heat.update(warm_mass_mj_per_k=mass,check_threshold_c=30)
    start=make.get("startup")or {}
    primer=dict(start.get("ingredients")or {}) if start.get("integrated") else {}
    if make.get("seed_required"):primer["heavy-oil"]=make["seed_required"]
    if not start.get("integrated"):
        for k,v in make["design"].get("plan",{}).get("startup_fluids",{}).items():primer.setdefault(k,v)
    total=fuel+Counter(primer)
    drive=round(spec["black_start_mw"]*n,6)
    # The production block shares the live network even before inputs arrive.
    idle=I.power_draw(make["design"]["place"])["idle_mw"]
    return dict(plant_stock=dict(fuel),production_stock=primer,initial_items=dict(total),
                preheat_seconds=seconds,external_drive_mw=round(drive+idle,6) if drive else 0,
                station_drive_mw=drive,idle_mw=idle,
                auto_prime=bool(start.get("integrated")),connected_heat=bool(heat))


def _area(world,area,make,plant):
    if area is not None:return area
    w,h=make["design"]["size"]
    x,y=plant["design"]["size"]
    n=math.ceil(math.sqrt(plant["copies"]))
    width=max(w+24,100)+n*(x+9)
    height=max(h+24,88)+n*(y+9)
    if width*height>200000:raise ValueError("工区过大，请分批供电与扩建。")
    return dict(surface=world,rows=["."*width]*height,origin=[0,0],declared_clear=True)


def design(item,per_min,*,planet="nauvis",production="line",options=None,mode="auto",
           reserve_pct=15,extra_mw=0,fuel=None,collector=None,quiet_seconds=None,area=None,
           spacing=3,researched=None,supply=None,near=None,first_fill=None,pickup_slots=None,local_water=False):
    import projects
    world=I.world(planet)
    if pickup_slots is not None:
        I.required(pickup_slots,"图外成品箱可用格数",integer=True,hi=1000000)
        if I.plan.is_fluid(I.plan.ref.resolve(item)):raise ValueError("流体收货请按储罐和实际流量核对。")
    if world=="space-platform":raise ValueError("平台供电请按轨道和全航程日照核算。")
    if not isinstance(local_water,bool)or (local_water and world!="aquilo"):
        raise ValueError("local_water 仅用于玄冥星供热机组的氨海融冰供水。")
    target=I.plan.ref.resolve(item)
    amount=I.required(per_min,"per_min",hi=1e6)
    techs=I.research(researched)
    extra=I.required(extra_mw,"extra_mw",allow_zero=True,hi=10000)
    make_req,make=_target(world,production,target,amount,techs,options if options is not None else {})
    usage=I.power_draw(make["design"]["place"])
    heat=usage["heating_mw"] if world=="aquilo"else 0
    if heat and mode not in ("tower","fission","auto","裂变","核裂变","供热塔"):
        raise ValueError("玄冥星联建工区需要自带高温热源的发电机组。")
    need=round(usage["peak_mw"]+extra,6)
    plant_req=dict(kind="power",planet=world,mode=mode,mw=need,heat_mw=heat,reserve_pct=reserve_pct,
                   collector=collector,quiet_seconds=quiet_seconds,fuel=fuel,researched=techs)
    plant=projects.plan(plant_req)
    if not plant["validation"]["ok"]:raise ValueError("发电机组的供能、科技或原料不足。")
    if heat and plant["copies"]!=1:raise ValueError("玄冥星联合供热请先以单个热源划分工区。")
    if local_water:
        import copy
        if not heat or plant["mode"]not in ("tower","fission")or plant["copies"]!=1:
            raise ValueError("本地制水需要单组供热塔或裂变电站。")
        # Size melting for the higher water draw *before* diverting heat
        # into the new cold block. Backpressure only idles this water line.
        water=plant["input_per_min"]["water"]
        melt_req,melt=_target(world,"line","water",water,techs,{})
        if set(melt["feed_per_min"])!={"ammoniacal-solution"}:
            raise ValueError("供水区需要能够从氨海分离冰，再将冰融化。")
        melt_draw=I.power_draw(melt["design"]["place"])
        usage=I.power_draw(make["design"]["place"]+melt["design"]["place"])
        heat=usage["heating_mw"]
        need=round(usage["peak_mw"]+extra,6)
        plant_req=dict(plant_req,mw=need,heat_mw=heat)
        plant=copy.deepcopy(projects.plan(plant_req))
        if plant["copies"]!=1 or not plant["validation"]["ok"]or plant["input_per_min"]["water"]>water+1e-5:
            raise ValueError("加入制水区后供热或供水不足，请拆分机组。")
    area=_area(world,area,make,plant)
    mask=terrain.parse(area)
    if not mask:raise ValueError("请提供可施工的陆地。")
    hint=I.coord(near) if near is not None else ((min(x for x,y in mask)+max(x for x,y in mask))//2,
                                                 (min(y for x,y in mask)+max(y for x,y in mask))//2)
    jobs=[dict(req,id=name,near=hint) for req,name in ((make_req,"make"),(plant_req,"plant"))]
    cache={projects.signature(req):q for req,q in ((make_req,make),(plant_req,plant))}
    links=None
    if local_water:
        jobs.append(dict(melt_req,id="melt",near=hint))
        cache[projects.signature(melt_req)]=melt
        links=[["melt","plant","water"]]
    site=district._pack(area,planet=world,jobs=jobs,researched=techs,spacing=spacing,prepared=cache,
                        links=links,station_links=local_water)
    site.update(kind="powered",production=production,planet=world,item=target,per_min=amount,
                requested_per_min=amount,mode=plant["mode"],station_copies=plant["copies"])
    if not site["validation"]["ok"]:return site
    if any(u["blueprint_sha256"]!=cache[projects.signature(u["request"])]["blueprint_sha256"] for u in site["projects"]):
        raise ValueError("排布时生产图纸改变，需按最终图纸重新核定负荷。")
    d=site["design"]
    issues=list(site["validation"]["issues"])
    if site["grids"]!=1:
        issues.append(I.issue("grid","生产区与机组未能并网，需另选位置。"))
    distribution=site["heat_distribution"]if local_water else thermal_links.install(d,area) if heat else {}
    if local_water:
        edge,=site["connections"]
        if not edge["fluid"]or edge["item"]!="water"or edge["supply_per_min"]+1e-6<edge["demand_per_min"]:
            raise ValueError("必须接通并核对融冰区至电站的实际供水管道。")
        if any(p["block"]=="plant"and p["kind"]=="input"and p["item"]=="water"for p in d["ports"]):
            raise ValueError("发电用水口没有完全连通。")
        # Account for the exposed link pipes after they have been routed.
        actual_heat=I.power_draw([e for e in d["place"]if e["block"]!="plant"])["heating_mw"]
        inc=max(0,actual_heat-heat)
        spec=plant["per_block"]
        plant["net_mw"]=round(plant["net_mw"]-inc,6)
        if need*(1+reserve_pct/100)>plant["net_mw"]+1e-6:raise ValueError("供水管线供热负荷超出机组预留。")
        heat=actual_heat
        spec.update(gross_mw=round(spec["gross_mw"]-inc,6),net_mw=plant["net_mw"],external_heat_mw=heat)
        site["local_water"]=dict(source="ammoniacal-solution",input_per_min=melt["feed_per_min"]["ammoniacal-solution"],
            water_per_min=water,required_per_min=edge["demand_per_min"],pipe_tiles=edge["tiles"],
            extra_heat_mw=round(inc,6),power_mw=melt_draw["peak_mw"],byproduct="ammonia",connection=edge)
    combined_draw=I.power_draw(d["place"])
    own=plant["per_block"]["auxiliary_mw"]*plant["copies"]
    if combined_draw["peak_mw"]>need+own+1e-5:
        issues.append(I.issue("extra_power","并网设备耗电超过规划负荷。"))
    bootstrap=_bootstrap(plant,make,distribution)
    if local_water:
        # The station cannot initially power the chemical plants supplying
        # its own water. Include their full demand even for burner reactors.
        bootstrap["external_drive_mw"]=round(bootstrap["station_drive_mw"]+bootstrap["idle_mw"]+melt_draw["peak_mw"],6)
        bootstrap["idle_mw"]=round(bootstrap["idle_mw"]+melt_draw["idle_mw"],6)
        bootstrap.update(water_from_ice=True,initial_water=0)
    suggestion=startup_stock.recommendation(make["design"].get("plan")or {})
    opening=suggestion if first_fill=="auto" else {} if first_fill is None else first_fill
    allocation=startup_stock.distribute(d["ports"],opening,block="make")
    bootstrap.update(suggested_fill=suggestion)
    bootstrap["initial_items"]=dict(Counter(bootstrap["initial_items"])+Counter(allocation["first_fill"]))
    site.update(allocation)
    net=plant["net_mw"]
    electricity=dict(production_mw=usage["peak_mw"],extra_mw=extra,load_mw=need,
                     design_mw=plant["design_mw"],net_mw=net,auxiliary_mw=round(own,6),
                     surplus_mw=round(net-need,6) if net is not None else None,
                     reserve_pct=reserve_pct,thermal_load_mw=heat,per_block=plant["per_block"])
    if net is None:
        spec=plant["per_block"]
        electricity.update(backup_mw=plant["design_mw"],storage_mj=spec["storage_mj"]*plant["copies"],
                           quiet_seconds=spec["quiet_seconds"],capacity_guaranteed=False)
    feed=Counter(make["feed_per_min"])
    feed.update(plant["input_per_min"])
    if local_water:
        feed["water"]-=plant["input_per_min"]["water"]
        if not feed["water"]:del feed["water"]
        feed.update(melt["feed_per_min"])
    feed={k:round(v,8)for k,v in sorted(feed.items())}
    contract=I.input_contract(world,feed,techs)
    for k,s in contract["upstream"].items():
        if s["kind"]=="missing":issues.append(I.issue("source","暂时没有可用的连续供应路线。",item=k))
    for item,limit in (supply or {}).items():
        demand=feed.get(item,contract["native_per_min"].get(item))
        if demand is None:raise ValueError("未知的持续进料 "+item)
        if demand>limit+1e-6:
            issues.append(I.issue("supply","电站与生产合计的原料需求超出持续供给。",item=item,required=demand,limit=limit))
    receipts=_branches(d['ports'],feed,plant,target)
    site.update(bootstrap=bootstrap,electricity=electricity,heat_distribution=distribution,
                total_materials=dict(d["materials"]),validation=I.validation(issues),feed_per_min=feed,
                imported_machines=make.get("imported_machines",{}),provided_per_min=make.get("provided_per_min",{}),
                **receipts,**contract)
    steps=["按分区核对建材和地基，给每个料口预留独立供给。启动阶段暂停生产供料。"]
    if heat:
        steps.append("热网按图一次接通。先给热源手工加料，外接供料设备也需保温。最远端设备解冻前保持启动电源。")
    if local_water:
        steps.append("给制水区和取液口供启动电力，先分离氨水并融冰，持续排出氨。等水进入换热器并稳定发电后再停启动外电。")
    steps.extend(s for s in plant["steps"]if not heat or not any(k in s for k in ("隔离外接","从换热器","约 ","每堆手放")))
    if heat:
        steps.append(f"按连通热网预留约 {bootstrap['preheat_seconds']} 秒预热燃料。核对换热器温度、蒸汽和最远生产设备，再增加负荷。")
    if bootstrap["production_stock"]:
        steps.append("按生产启动库存一次性预充。自动引油工序使用独立的首批供料额度。" if bootstrap["auto_prime"] else "按生产启动库存预充循环介质。")
    if allocation["first_fill"]:
        steps.append("主电网稳定后，将首次投料按指定入口分配一次。生产区的备料不与机组燃料混用。")
    elif suggestion:
        steps.append("低流量燃料从空带启动较慢。可预存首批煤，按 first_fill 建立一次性库存。")
    steps+=["等待机组并网，检查电力达到负载要求。按每个生产口的配置投料，持续排空余料口。",
            "关闭临时启动电源，分别记录成品实收、电网满足率和各入口实耗。"]
    if net is None:steps[-1]="保留备用电源，先实测连续多昼夜的缺电时长、最低储电和成品实收。"
    site.update(steps=steps,notes=["图中包含生产和电站之间的配电。外部矿场、取水、燃料加工、物流和其他工区的用电需另计。",
                    "投料表按机组设计负荷和生产预算相加。启动库存和临时启动电源另列。"]+plant.get("notes",[]))
    return site
