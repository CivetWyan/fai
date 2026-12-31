"""Diagnose an existing production block from ordinary faiDo observations only."""
from collections import Counter,defaultdict
import math

import geo
import grid_observation
import industry as I
import plan
import port_check
import reconcile
import survey
import terrain
import throughput
import yard

# Inspection order, not a prediction about causality.
STEPS={
    "site":"复查地表、变更标记、保留区和已探明范围。先保留原厂。",
    "construction":"先补齐缺失实体或等待施工虚影完成，再复查接口和跨区接线。",
    "damage":"暂停在受损区域扩建，留出检修通道，检查维修材料和机器人是否到位。",
    "power":"核对当前区域的接电、发电端燃料、独立电网和储能。恢复后再观察耗电设施。",
    "heat":"先给供热塔点火并接通热管，逐段复核远端温度和冻结状态。",
    "fuel":"检查燃料来源、入口和取料条件，保留重启库存。",
    "configuration":"复核原配方、地下接口、朝向和控制条件。保留现场，不直接覆盖。",
    "resources":"请复查矿床或岸线，提前规划替补矿区。保留已接通的工厂与现有进料口。",
    "outlet":"先检查成品和副产物出口是否有连续接收能力，监视库存是否继续累积。",
    "feed":"按缺少的物料从设备回查配方、取料和上游接口。仅凭带子空闲不能证明断料。",
    "control":"复查控制条件和物流目标值。按需停机可以是正常状态。",
    "delivery":"核对独立收货窗口、下游需求和物流周转，排除停机后再评估扩建。",
    "observe":"继续采集稳定期的现场视野和独立出口读数。",
    "accept":"当前交付窗口达到目标。保留原厂，之后定期复核输入和副产物库存。",
}
STATUSES={
    "power":{"no_power","low_power","not_connected_to_electric_network"},
    "heat":{"frozen"},
    "fuel":{"no_fuel"},
    "configuration":{"no_recipe","recipe_not_researched"},
    "outlet":{"full_output","fluid_output_full","output_full","waiting_for_space_in_destination","waiting_for_space_in_destination_not_full"},
    "feed":{"no_ingredients","item_ingredient_shortage","fluid_ingredient_shortage","no_input_fluid","missing_required_fluid"},
    "control":{"disabled_by_control_behavior","disabled_by_script"},
}
STATE={s:k for k,values in STATUSES.items() for s in values}


def _tick(v):
    return I.required(v.get("tick",v.get("t")),"tick",hi=2**53-1,integer=True,allow_zero=True)


def _contents(e):
    if e.get('summary'):return None
    inv=Counter()
    # Contents may be abbreviated. Never infer a missing item from a clipped list.
    for field in ("input","fluid"):
        for row in e.get(field)or []:
            if row[0]=="...":return None
            if len(row)<=2 or row[2]=="normal":
                inv[row[0]]+=I.required(row[1],"物料数量",hi=1e15,allow_zero=True)
    return inv


def _lack(spec,e):
    recipe=plan.R.get(spec.get("recipe")or e.get("recipe"))
    have=_contents(e)
    if not recipe or have is None:return []
    st=e.get("status")
    kind="fluid"if st in ("fluid_ingredient_shortage","no_input_fluid")else "item"if st=="item_ingredient_shortage" else None
    return sorted({v["name"]for v in recipe.get("ingredients",[])
                  if (not kind or v.get("type","item")==kind)and have[v["name"]]+.01<v.get("amount",0)})


def _culture_readings(design,built,report):
    """A maturation bin can hold live bacteria and their ore. Other items have no exit."""
    import integrity
    rows=design["place"]
    def point(i):return rows[i]["x"],rows[i]["y"]
    result=[]
    for index,arm,exits,culture,ore in integrity.culture_bins(rows):
        pt=point(index)
        chest=built.get(pt)
        if not chest:continue
        contents=chest.get("items") if not chest.get("summary") else None
        dirty=Counter()
        complete=isinstance(contents,list) or contents=={}
        for row in contents or []:
            if not isinstance(row,(tuple,list)) or len(row)<2 or row[0]=="...":
                complete=False
                continue
            name=row[0]
            if isinstance(name,str) and name not in (culture,ore):
                count=I.required(row[1],"矿箱物品数量",integer=True,hi=1e9,allow_zero=True)
                if count:dirty[name]+=count
        feed=point(arm)
        check=grid_observation.filter_check(rows[arm],built.get(feed))
        status="unobserved" if not check else "matched" if check["match"] else "mismatch"
        detail=dict(at=list(pt),arm=list(feed),culture=culture,ore=ore,filter_status=status,
                    observed_contents=complete,unexpected=dict(dirty),exits=[list(point(i))for i in exits])
        feeder=built.get(feed)
        if feeder:detail["arm_unit"]=feeder.get("unit",feeder.get("unit_number"))
        result.append(detail)
        if dirty:
            report("outlet","contaminated_culture_bin",pt,rows[index]["item"],
                   chest.get("unit",chest.get("unit_number")),arm=list(feed),unexpected=dict(dirty),keep=[culture,ore])
    return result


def _reading(design,area,view,with_detail):
    now=view.get("tick",view.get("t",0))
    aggregate=area.get("observations")
    oldest=now-((aggregate or {}).get("oldest_age")or 0)
    missing=set()
    by=defaultdict(list)
    for e in view.get("entities")or []:
        if e.get("pos") and e.get("type")not in ("resource","character","item-entity","tile-ghost"):
            by[tuple(e['pos'])].append(e)
    problems={}
    state=Counter()
    present=0
    built={}
    materials=set()
    temperatures=[]
    def report(key,reason,at,item,unit=None,**data):
        observed=oldest
        if aggregate and key!="site":
            observed=min((r["observed_tick"]for r in by[at]if r.get("unit",r.get("unit_number"))==unit),default=oldest)
        problems[key,reason,at,item,unit]=dict(at=list(at),item=item,reason=reason,observed_tick=observed,**data)
    if area.get('truncated')or view.get("truncated"):
        report("site","truncated",tuple(area['origin']),"view")
        missing.update(t for e in design["place"]for t in yard.tiles(e))
        return problems,state,present,[],set(),None,missing,{},[]
    for spec in design["place"]:
        pt=spec["x"],spec["y"]
        name=spec["item"]
        expect=[r for r in by[pt] if (r.get("ghost") or r.get("name"))==name]
        tiles=yard.tiles(spec)
        zones=[terrain.zone(area,p)for p in tiles]
        if any(v in ("!","?"," ")for v in zones):
            missing.update(t for t,z in zip(tiles,zones)if z in ("?"," "))
            report("site","out_of_view"if "!"not in zones else "hazard",pt,name)
            continue
        if not expect:
            blocked=bool(by[pt])or any(v not in terrain.BUILD for v in zones)
            report("site" if blocked else "construction","occupied"if blocked else "missing",pt,name)
            continue
        e=expect[0]
        unit=e.get("unit",e.get("unit_number"))
        if e.get("force")not in (None,"player")or e.get("deconstruct")or e.get("upgrade_to")or len(expect)!=1:
            report("site","changed",pt,name,unit)
            continue
        if e.get("ghost"):
            report("construction","ghost",pt,name,unit)
            continue
        present+=1
        built[pt]=e
        if "health"in e and e.get("health")is not None and e["health"]<e.get("max_health",math.inf):
            report("damage","health",pt,name,unit,health=e["health"])
        if e.get("temp")is not None and name=="heat-pipe":
            temperatures.append((e["temp"],pt))
        if e.get("quality","normal")!=spec.get("quality","normal"):
            report("configuration","quality",pt,name,unit)
        if spec.get("recipe") and spec["recipe"]!=e.get("recipe")and geo.etype(name)!="furnace":
            report("configuration","recipe",pt,name,unit,recipe=spec.get("recipe"))
        direct=I.DIR.get(spec.get("direction"),spec.get("direction",0))
        if geo.etype(name)in reconcile.DIRECTION and grid_observation.direction_mismatch(name,direct,e.get("dir")):
            report("configuration","direction",pt,name,unit,expected=direct)
        if geo.etype(name)=="inserter":
            check=grid_observation.filter_check(spec,e)
            if check and not check["match"]:
                report("configuration","wrong_filter",pt,name,unit,**check)
        if e.get("io") and spec.get("type") and e['io']!=spec['type']:
            report("configuration","io",pt,name,unit,expected=spec["type"])
        if e.get("pair")is False and geo.etype(name)in ("pipe-to-ground","underground-belt"):
            report("configuration","unpaired",pt,name,unit)
        status="frozen" if e.get("frozen")else e.get("status")
        if status:state[status]+=1
        key=STATE.get(status)
        if key:
            idle=grid_observation.standby(spec,status)
            if idle:
                state[idle]+=1
                continue
            # A temporarily waiting arm is a weak signal. Surface it separately
            # in the histogram, not as a blockage of the production block.
            if geo.etype(name)=="inserter" and key in ("outlet","feed","control"):continue
            lack=_lack(spec,e) if key=="feed"else []
            materials.update(lack)
            report(key,status,pt,name,unit,recipe=spec.get("recipe"),short=lack)
    bins=_culture_readings(design,built,report)
    ports=[]
    if with_detail:
        interfaces=port_check.inspect(design,area,view)
        for p,r in zip(design.get("ports",[]),interfaces):
            link=r["status"]
            if link in port_check.UNKNOWN and r["outside"] and link!="hidden":
                missing.add(tuple(map(math.floor,r["outside"])))
                report("site","port_"+link,tuple(r["at"]),p["item"])
            if link in port_check.BAD and link not in ("occupied","obstructed") and tuple(r["at"])in built:
                report("configuration","port_"+link,tuple(r["at"]),p["item"])
            pt=tuple(p.get("pipe")or p.get("belt")or ())
            e=built.get(pt,{})
            items=Counter()
            if p.get("fluid"):
                rows=e.get("fluid",[])
            else:
                rows=[r for v in (e.get("belt")or {}).values()for r in v]
            for k,n,*_ in rows:items[k]+=n
            detailed=bool(e)and not e.get("summary")
            ports.append(dict(item=p["item"],kind=p["kind"],at=list(pt),visible=bool(e),detailed=detailed,interface=r,
                              quantity=items.get(p["item"],0)if detailed else None,contents=dict(items)if detailed else None))
    low=min(temperatures) if temperatures else None
    return problems,state,present,ports,materials,low,missing,grid_observation.inspect(design,built),bins


def analyze(q,views,threshold_seconds=30,receipt=None):
    if not isinstance(views,list)or not 1<=len(views)<=60:raise ValueError("需要 1 到 60 张现场视野。")
    total=sum(len(s.get("entities")or [])+len(s.get("entities_extra")or []) for v in views for s in v.get("views",[v]))
    if total>150000:raise ValueError("请减少历史视野的数量。")
    threshold=I.required(threshold_seconds,"threshold_seconds",hi=86400,allow_zero=True)
    planet=q["planet"]
    d=q["design"]
    since={}
    ticks=[]
    for i,src in enumerate(views):
        area,v=survey.capture(src)
        if v.get("surface")!=planet:raise ValueError("观测与原工厂不在同一星球。")
        t=_tick(v)if len(views)>1 or v.get("tick",v.get("t"))is not None else 0
        if ticks and t<=ticks[-1]:raise ValueError("现场快照时间必须严格递增。")
        ticks.append(t)
        faults,states,present,ports,short,low,missing,grid,bins=_reading(d,area,v,i==len(views)-1)
        minerals=[]
        review=None
        if q.get("kind")in ("extract","outpost","reinforce")and not (area.get("truncated")or v.get("truncated")):
            import mine_watch
            earliest=t-((area.get("observations")or{}).get("oldest_age")or 0)
            minerals=mine_watch.update(q,src,earliest,faults,missing)
            if earliest>0:review=mine_watch.next_review(minerals,earliest)
        if q.get("grids")==1 and grid.get("state")=="separate":
            pt=next((e["x"],e["y"])for e in d["place"]if geo.etype(e["item"])=="electric-pole")
            faults["power","separate_grids",pt,"electricity",None]=dict(at=list(pt),reason="separate_grids",item="electricity",observed_tick=t)
        current={}
        for k,v0 in faults.items():
            seen=v0["observed_tick"]
            previous=since.get(k)
            current[k]=(previous[0],seen)if previous and previous[1]<=seen else (seen,seen)
        since=current
    groups=defaultdict(list)
    for key,x in faults.items():
        seconds=(since[key][1]-since[key][0])/60
        groups[key[0]].append(dict(x,span_seconds=round(seconds,2),persistent=seconds>=threshold and seconds>0))
    measured=None
    if receipt is not None:
        if not isinstance(receipt,dict):raise ValueError("receipt 应列出出口计量参数。")
        item=q.get("item")
        if not item or not q.get("per_min"):raise ValueError("此类工程需单独使用 measure 验收。")
        opts=dict(receipt)
        if set(opts)-{"sinks","samples","quality","exclusive","settle_seconds"}:raise ValueError("请勿覆盖原产线的星球、成品或计划产量。")
        if "samples"not in opts:
            if not opts.get("sinks"):raise ValueError("指定收货箱或提供独立出口读数。")
            opts["samples"]=[dict(tick=t,view=v)for t,v in zip(ticks,views)]
        measured=throughput.design(item,planet=planet,per_min=q["per_min"],**opts)
        if measured["last_tick"]>ticks[-1]or measured["first_tick"]<ticks[0]:raise ValueError("出口读数需要位于本次现场观测时间范围内。")
    findings=[]
    for key in STEPS:
        if not groups.get(key):continue
        specific={"wrong_filter","contaminated_culture_bin"}
        rows=sorted(groups[key],key=lambda v:(v["reason"]not in specific,not v["persistent"],-v["span_seconds"],v["at"]))
        reasons=Counter(r["reason"]for r in rows)
        action=STEPS[key]
        if key=="resources" and set(reasons)=={"resource_reserve"}:
            action="按当前矿量无法确认下一保障周期。先预留接替矿区和补料线路，复查实际消耗。"
        if "wrong_filter" in reasons:
            action="按坐标打开机械臂，核对并启用计划中的白名单。保留电路和取放方向，随后复查。"
        if "contaminated_culture_bin" in reasons:
            action="先复核菌种入箱臂的白名单。只移出矿箱中的变质物，保留细菌和矿石，其他异物逐项核实。"
        findings.append(dict(category=key,count=len(rows),persistent=sum(r["persistent"]for r in rows),
                             reasons=dict(reasons),examples=rows[:8],action=action))
    hard={"site","construction","damage","configuration","heat","power","fuel","resources"}
    urgent=next((x for x in findings if x["category"]in hard or
                 "contaminated_culture_bin" in x["reasons"] or x["persistent"]and x["category"]!="control"),None)
    if urgent:stage=urgent["category"]
    elif measured and measured["target_met"]:stage="accept"
    elif measured and measured["exclusive"]and all(x["code"]!="window"for x in measured['validation']['issues']):stage="delivery"
    elif findings:stage=findings[0]["category"]
    else:stage="observe"
    lowest=dict(temperature=low[0],at=list(low[1])) if low else None
    action=next((f["action"]for f in findings if f["category"]==stage),STEPS[stage])
    return dict(stage=stage,action=action,mineral_readings=minerals,mine_review=review,culture_bins=bins,first_tick=ticks[0],last_tick=ticks[-1],samples=len(ticks),
                duration_seconds=round((ticks[-1]-ticks[0])/60,2),present=present,expected=len(d['place']),
                threshold_seconds=threshold,findings=findings,status_counts=dict(states),ports=ports,grid=grid,
                coldest_pipe=lowest,receipt=measured,short_items=sorted(short),
                interface_counts=port_check.summary([r["interface"]for r in ports]),
                observations=area.get("observations"),rescan=survey.rescan(missing))


def design(target,observed,*,history=None,expected_blueprint=None,threshold_seconds=30,receipt=None,planet=None,
           installed=None,shift=None):
    import projects
    if not isinstance(target,dict)or target.get("kind")not in set(reconcile.SUPPORTED)|{"reinforce"} or set(target)&{"state","view"}:
        raise ValueError("请传入原始地面工区的固定请求。")
    q=projects.plan(dict(target,output="full"))
    if not q['validation']['ok']or not q.get("design",{}).get("place")or q.get("planet")=="space-platform":
        raise ValueError("原始项目没有可检查的地面设施。")
    if planet and planet!=q['planet']:raise ValueError("星球不匹配。")
    if expected_blueprint is not None and expected_blueprint!=q.get("blueprint_sha256"):raise ValueError("规划已改变，无法沿用原蓝图核查。")
    if q.get("copies",1)>1 and not q.get("placements"):raise ValueError("请按单个生产区逐组核对。")
    if history is not None and not isinstance(history,list):raise ValueError("history 需要视野列表。")
    if installed is not None:
        import reinforce
        if not target.get("area"):raise ValueError("回读接替记录需要原工区的固定 area。")
        q=reinforce.tracked(q,observed,installed,(0,0)if shift is None else shift)
    elif shift is not None:raise ValueError("诊断位移需要对应的已登记支线。")
    v=analyze(q,(history or [])+[observed],threshold_seconds,receipt)
    if installed:v["checked_batches"]=len(installed)
    import mine_watch
    mine_watch.followup(q,v,target)
    warnings=[]
    if v["stage"]!="accept":
        warnings.append(I.issue("inspect",v["action"],"warning"))
    return dict(kind="diagnose",planet=q["planet"],original_sha256=q.get("blueprint_sha256"),
                **v,steps=[v['action']],validation=I.validation(warnings),
                notes=["持续时间按连续出现同一读数的首尾快照计算。只对原设计坐标内的设备作判断。出口瞬时存量不代表产量。"])
