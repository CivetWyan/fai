"""Compare Vulcanus oil routes and account for the seed and every outlet."""
import math

import fb
import industry as I
import plan
import tech

ADVANCED="coal-liquefaction"
SIMPLE="simple-coal-liquefaction"


def _option(item,per_min,mode,research,supply,tier,belt,reserve,base,sinks):
    choices={"heavy-oil":ADVANCED if mode=="cycle" else SIMPLE}
    if mode=="cycle" and item=="solid-fuel":
        choices["solid-fuel"]="solid-fuel-from-light-oil"
    args=dict(item=item,per_min=per_min,planet="vulcanus",tier=tier,belt=belt,recipe_override=choices,base=base,
              researched=research,supply=supply,reserve_pct=reserve)
    p=plan.plan(**args)
    recipes=[s["recipe"]for s in p['stages']]
    ok=bool(p["stages"]) and not (p["extra_inputs"] or p["upstream_inputs"]) and choices["heavy-oil"] in recipes
    if mode=="cycle" and (not tech.Tech(research).entity("storage-tank") or item=="heavy-oil"):
        ok=False
    extra={}
    for fluid in ("heavy-oil","light-oil","petroleum-gas","water","steam"):
        if fluid==item:
            continue
        v=plan.line_surplus(p["stages"],fluid)*60
        if v>.0005:
            extra[fluid]=round(v,5)
    unused={k:round(v-sinks.get(k,0),6)for k,v in extra.items()if sinks.get(k,0)+1e-6<v}
    q=dict(mode=mode,available=ok,per_min=p["per_min"],inputs={k:v["net"]for k,v in p["input_budget"].items()},
           seed=dict(p["startup_fluids"]),surplus_per_min=extra,unassigned_per_min=unused,
           machines=sum(s["machines"]for s in p["stages"]),recipes=recipes)
    return args,q


def _primed(args,area,origin,flow,outlet_tanks=False,water_limit=None):
    """Build a standby refinery on the same coal, calcite and acid networks."""
    import layout, orient, survey, terrain
    p=plan.plan(**args)
    if p.get("required_sections",1)>1:
        raise ValueError("自动引油需要独立回路。请降低每组速率后分组。")
    if not tech.Tech(args["researched"]).recipe(SIMPLE):
        raise ValueError("自动引油需要解锁简易煤液化。")
    missing={"coal","calcite","sulfuric-acid"}-set(p["base_inputs"])
    if missing:
        raise ValueError("自动引油需要共用煤、方解石和硫酸的原料入口。")
    charge=p["startup_fluids"].pop("heavy-oil",0)
    if not charge:raise ValueError("主线没有需要补充重油的循环。")
    seed=plan.plan("heavy-oil",50,planet="vulcanus",recipe_override={"heavy-oil":SIMPLE},
                   researched=args["researched"],belt=p["belt"])
    if len(seed["stages"])!=1 or seed["stages"][0]["recipe"]!=SIMPLE:
        raise ValueError("缺少可用的引油工序。")
    stage=seed["stages"][0]
    # Size the belts/arms for the occasional batch. Never credit standby
    # production towards steady consumption or surplus.
    stage.update(crafts_per_s=0,load=0,role="standby")
    n=next(i for i,x in enumerate(p["stages"]) if x["recipe"]==ADVANCED)
    p["stages"].insert(n,stage)
    p["evidence"].insert(n,plan.ref.describe(stage))
    p["notes"]=[s for s in p["notes"] if not ("冷启动" in s and ("重油" in s or "heavy-oil"in s))]
    batches=math.ceil(charge/plan.net_out(plan.R[SIMPLE],"heavy-oil"))
    p["auto_primer"]=dict(recipe=SIMPLE,below=120,release_above=200,batches=batches,charge=charge,
                          ingredients={u["name"]:u["amount"]*batches for u in plan.R[SIMPLE]["ingredients"]})
    if water_limit is not None:
        condense=[s for s in p["stages"] if s["recipe"]=="steam-condensation"]
        if len(condense)!=1:raise ValueError("此回路没有共用蒸汽的冷凝工序。")
        condense[0]["water_limit"]=water_limit
        p["auto_primer"]["water_limit"]=water_limit
    if outlet_tanks:p["outlet_tanks"]=True
    layout.MIRROR=False
    d=layout.design(p,belt=p["belt"])
    if not d.get("place") or sum(e.get("duty")=="oil_primer"for e in d["place"])!=1:
        raise ValueError("没有成功连接储罐和引油控制线。")
    if area is not None:
        area=survey.normalize(area)
        if area.get("truncated") or area.get("surface","vulcanus") not in ("vulcanus",None):
            raise ValueError("请提供完整的祝融星勘察区域。")
        if area.get("inputs") or area.get("outputs") or area.get("auto_ports"):
            raise ValueError("自动引油暂不接入固定物料口。请为完整工区预留出入口。")
        fit=terrain.place(d,terrain.parse(area))
        if not fit:raise ValueError("区域不足以放下主线、引油工序和所有接口。")
        _,flow,side,origin=fit
    else:
        side={"east":"north","west":"south","north":"west","south":"east"}.get(flow)
        if not side:raise ValueError("请指定布局方向。")
    orient.apply(orient.Frame(flow,side,I.coord(origin)),d)
    if area is not None:
        if survey.check_design(d,area):raise ValueError("自动引油工区与场地或接口冲突。")
        d["clear"]=terrain.to_clear(area,d)
    return fb._finish(d,p)


def design(item="plastic-bar",per_min=30,*,mode="auto",planet="vulcanus",researched=None,
           supply=None,tier=None,belt=None,reserve_pct=None,base=None,area=None,
           origin=(0,0),flow="south",seed_stock=0,sinks=None,include_primer=True,auto_prime=False,outlet_tanks=False,water_limit=None):
    if I.world(planet)!="vulcanus":
        raise ValueError("此化工组合适用于祝融星，其他星球请使用常规产线。")
    if mode not in ("auto","simple","cycle"):
        raise ValueError("选择 auto、simple 或 cycle")
    if not isinstance(outlet_tanks,bool):raise ValueError("outlet_tanks 应为布尔值。")
    if not isinstance(auto_prime,bool):raise ValueError("auto_prime 应为布尔值。")
    if water_limit is not None:
        water_limit=I.required(water_limit,"water_limit",lo=1,hi=24999,integer=True)
        if not auto_prime or mode!="cycle":
            raise ValueError("水位控制需要自动引油的循环煤液化方案。")
    if auto_prime and (mode=="simple" or seed_stock or not include_primer):
        raise ValueError("自动引油与指定简易液化、外接重油库存或省略引油设备互斥。")
    item=plan.ref.resolve(item)
    if item not in plan.R and item not in I.ITEMS and not plan.is_fluid(item):
        raise ValueError("未知的化工成品")
    rate=I.required(per_min,"per_min",hi=100000)
    if rate.is_integer():rate=int(rate)
    stock=I.required(seed_stock,"seed_stock",allow_zero=True)
    sinks={plan.ref.resolve(k):I.required(v,k,allow_zero=True)for k,v in (sinks or {}).items()}
    research=I.research(researched)
    options={m:_option(item,rate,m,research,supply,tier,belt,reserve_pct,base,sinks)for m in ("simple","cycle")}
    if auto_prime:
        cycle=options["cycle"][1]
        if cycle["available"]:
            cycle["auto_prime"]=True
            cycle["machines"]+=1
            cycle["recipes"].insert(cycle["recipes"].index(ADVANCED),SIMPLE)
            cycle["internal_charge"]=cycle.pop("seed")
            cycle["seed"]={}
    def score(entry):
        _,q=entry
        v=q["inputs"]
        return (not q["available"],-q["per_min"],bool(q["unassigned_per_min"]),
                v.get("coal",0),v.get("calcite",0),v.get("sulfuric-acid",0),q["machines"])
    order=sorted(options.values(),key=score) if mode=="auto" else [options[mode]]
    result=dict(kind="chemistry",planet="vulcanus",item=item,requested_per_min=rate,options=[q[1]for q in options.values()])
    for args,q in order:
        if not q["available"]:
            continue
        try:
            d=(_primed(args,area,origin,flow,outlet_tanks,water_limit) if auto_prime and q["mode"]=="cycle" else
               fb.design(**args,area=area,origin=origin,flow=flow,outlet_tanks=outlet_tanks))
        except ValueError as exc:
            q["reason"]=str(exc)
            continue
        if not d["validation"]["ok"]:
            q["reason"]=d["validation"]["issues"][:2]
            continue
        if q["mode"]=="cycle" and not auto_prime and not any(p["kind"]=="prime" for p in d["ports"]):
            q["reason"]="缺少可接入的启动管口。"
            continue
        break
    else:
        return dict(result,design=None,validation=I.validation([I.issue("route","没有能按当前科技、地形和原料运行的煤液化方案。")]))
    issues=list(d["validation"]["issues"])
    plan0=d["plan"]
    if plan0["per_min"]!=q["per_min"]:
        _,q=_option(item,plan0["per_min"],q["mode"],research,supply,tier,belt,reserve_pct,base,sinks)
        issues.append(I.issue("rate","受可用面积限制，已经降低设计产量。","warning"))
    if q["unassigned_per_min"]:
        issues.append(I.issue("byproducts","仍有需要持续消纳的副产品。储罐只能延迟堵塞。","warning",items=q["unassigned_per_min"]))
    prime=plan0["startup_fluids"].get("heavy-oil",0)
    missing=max(0,prime-stock)
    startup=None
    steps=["接通煤、方解石和硫酸。硫酸中和产蒸汽，需水时冷凝，按每个物料口核对供给。"]
    if prime:
        steps+=["将启动用重油送入标记的启动管口，完成后断开补油。先观察重油液位增长，再接入连续用料。"]
        if missing:
            issues.append(I.issue("primer","需先制备一批重油。","warning",amount=missing))
            recipe=plan.R[SIMPLE]
            batches=math.ceil(missing/plan.net_out(recipe,"heavy-oil"))
            startup=dict(recipe=SIMPLE,batches=batches,charge=prime,needed=missing,
                         ingredients={u["name"]:u["amount"]*batches for u in recipe["ingredients"]})
            if include_primer:
                cold=fb.design("heavy-oil",50,planet="vulcanus",recipe_override={"heavy-oil":SIMPLE},researched=research)
                if not cold["validation"]["ok"]:
                    issues.append(I.issue("seed_source","当前科技不能制造启动重油。"))
                startup["design"]=cold
    if plan0.get("auto_primer"):
        import port_budget
        result["port_feeds"]=port_budget.locations(d["ports"])
        startup=dict(plan0["auto_primer"],integrated=True)
        steps+=["空管启动。简易煤液化与主线共用原料，核对重油储罐和绿色信号线，低于 120 自动补油。","主炼油厂运行后确认简易液化停机，重油超过 200 才供下游。保留启动所需的原料缓冲。"]
    if water_limit:
        steps.append(f"用独立红线读取冷凝水储罐。水量低于 {water_limit} 时允许冷凝蒸汽，水量充足时保留蒸汽供循环液化。")
    if q["unassigned_per_min"]:
        steps.append("先接好副产物消纳产线，确认余液能持续排走。")
    if outlet_tanks:steps.append("逐一检查所有储罐的液体类型和排出管口。按流量配好消纳，预计装满时间只按单罐空余容量计算。")
    steps.append("短暂停止供煤再恢复，检查重油余量、产出和下游是否重新进入工作状态。")
    return dict(result,mode=q["mode"],outlet_tanks=d.get("outlet_tanks",[]),per_min=plan0["per_min"],startup=startup,seed_required=prime,
                startup_shortfall=missing,native_per_min={k:v for k,v in q["inputs"].items()if k in I.resources.LOCAL["vulcanus"]},
                auto_prime=bool(plan0.get("auto_primer")),feed_per_min={k:v["recommended"]for k,v in plan0["input_budget"].items()},
                inputs=q["inputs"],surplus_per_min=q["surplus_per_min"],steps=steps,design=d,
                peak_mw=I.power_draw(d["place"])["peak_mw"],validation=I.validation(issues),
                notes=["引油设备已接入主线。启动原料按整批预充估算，未计入稳态消耗，实际用量受储罐液位和补料节奏影响。"] if plan0.get("auto_primer") else
                      ["自动比较优先满足速率和余料消纳，再减少煤与方解石消耗。启动用简易液化单元独立布置，可复用。"])
