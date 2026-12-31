"""Size repeated factories from actual deliveries in metered trials.

The same machinery can perform very differently at distinct input allocations.
Only reproduce eligible cases through the public API, then check both the exported
blueprint and the feed rates against the original experiment.
"""
import math
import copy

import industry as I
import project_evidence
import plan


def profile(record, reserve):
    """Two measured windows are evidence for sizing, never a plant-wide proof."""
    rates=record.get("delivered_rates") or []
    durations=record.get("window_s") or []
    if record.get("scope")!="port_metered" or not record.get("repeat_request"):return
    if len(rates)!=2 or len(durations)!=2 or min(durations)<600 or min(rates)<=0:return
    if record.get("unpowered") or record.get("frozen") or not record.get("branches"):return
    # Never count overproduction as free capacity. Tier and reserve are
    # embodied in the exact line and inlet quotas used in the test.
    planned=record["requested"]
    slow=min(rates)
    credited=math.floor(min(planned,slow)*(1-reserve/100)*1e6)/1e6
    if credited<=0:return
    return dict(case=record["case"],observed_per_min=list(rates),seconds=list(durations),slower_per_min=slow,
                planned_per_min=planned,reserve_pct=reserve,credited_per_min=credited,sha256=record["sha256"],
                trial_passed=record["passed"])


def _joint_limit(prof,row,reserve):
    """A matched parallel run can reduce the credit for a block, never raise it."""
    single=[(p['item'],p['consumer'],p['per_min'])for p in row['branches']]
    matched=[]
    for r in project_evidence.library()["records"]:
        n=r.get("copies",0)
        if (r.get("scope")!="combined_delivery" or r.get("block_case")!=row["case"] or
                r.get("block_sha256")!=prof["sha256"] or r["world"]!=row["world"] or
                r.get("item")!=row["item"] or n<2 or r.get("seconds",0)<2400):continue
        if [(p["item"],p["consumer"],p["per_min"])for p in r.get("branches",[])]!=single*n:continue
        quota=r.get("metered_per_min",{})
        if (set(quota)!=set(row["metered_per_min"]) or
                any(abs(v*n-quota[k])>.0001 for k,v in row["metered_per_min"].items())):continue
        rates=list(r.get("per_block_rates",{}).values())
        if len(rates)!=n or abs(sum(rates)-r.get("per_min",0))>1e-5:continue
        slower=min(rates)
        recent=r.get("late_windows") or []
        if len(recent)==2:slower=min(slower,sum(recent)/(2*n))
        matched.append(dict(case=r["case"],copies=n,per_min=r["per_min"],slowest=min(rates),
                           late_windows=recent,limit_per_min=slower,passed=r["passed"]))
    if not matched:return
    observed=min(matched,key=lambda r:r["limit_per_min"])
    previous=prof["credited_per_min"]
    credited=math.floor(max(0,observed["limit_per_min"])*(1-reserve/100)*1e6)/1e6
    prof.update(parallel_trial=observed,single_credit=previous,
                credited_per_min=min(previous,credited),derated=credited<previous)

def candidates(item,world,delta,reserve,supply,equipment,block=None,*,adaptive=False,sample_case=None):
    limits={plan.ref.resolve(k):I.required(v,k,allow_zero=True,hi=1e12)for k,v in (supply or {}).items()}
    if equipment is not None and not isinstance(equipment,dict):
        raise ValueError("equipment 请按进口设备名称填写可用台数。")
    owned={plan.ref.resolve(k):int(I.required(v,k,allow_zero=True,integer=True,hi=1e9))
           for k,v in (equipment or {}).items()}
    seen={}
    for row in project_evidence.library()["records"]:
        if row.get("kind")!="line" or row["world"]!=world or row.get("item")!=item:continue
        if sample_case is not None and row["case"]!=sample_case:continue
        req=row.get("repeat_request") or {}
        if req.get("kind")!="line" or req.get("planet")!=world or req.get("item")!=item:continue
        if block is not None and abs(block-req['per_min'])>1e-7:continue
        prof=profile(row,reserve)
        if not prof:continue
        key=(row["sha256"],row["requested"],tuple((b["consumer"],b['item'],b['per_min'])for b in row["branches"]))
        # Repeated measurements of one plan use the lower result.
        if key not in seen or prof["credited_per_min"]<seen[key][0]["credited_per_min"]:
            seen[key]=prof,row
    all_options=[]
    for prof,row in seen.values():
        if adaptive and delta>prof["credited_per_min"]+1e-7:_joint_limit(prof,row,reserve)
        credited=prof['credited_per_min']
        if credited<=0:
            prof.update(reasons=[dict(reason="stalled")],copies=0,solid_per_min=0,entity_count=0)
            all_options.append(prof)
            continue
        copies=max(1,math.ceil(delta/credited-1e-10))
        req=copy.deepcopy(row["repeat_request"])
        inputs={k:round(v*copies,6)for k,v in row['metered_per_min'].items()}
        problems=[]
        for k,rate in inputs.items():
            if rate>limits.get(k,math.inf)+1e-6:problems.append(dict(reason="supply",item=k,required=rate,available=limits[k]))
        for m in sorted(set((req.get('machine_override')or {}).values())):
            need=row.get("equipment_needed",{}).get(m,1)*copies
            if owned.get(m,0)<need:
                problems.append(dict(reason="equipment",item=m,available=owned.get(m,0),required=need))
        prof.update(copies=copies,request=req,feed_per_min=inputs,entity_count=row['entity_count']*copies,
                    solid_per_min=round(sum(n for k,n in inputs.items()if not plan.is_fluid(k)),6),
                    reasons=problems)
        all_options.append(prof)
    return all_options,owned


def select(target,world,delta,*,reserve,supply,stock,block,researched,objective,max_mw,adaptive=False,sample_case=None):
    import projects
    if objective not in ('materials','entities','blocks'):
        raise ValueError("优化目标可选 materials、entities 或 blocks。")
    options,owned=candidates(target,world,delta,reserve,supply,stock,block,adaptive=adaptive,sample_case=sample_case)
    order={'materials':('solid_per_min','entity_count','copies'),
           'entities':('entity_count','solid_per_min','copies'),
           'blocks':('copies','entity_count','solid_per_min')}[objective]
    options.sort(key=lambda p:(*(p[k] for k in order),p['case']))
    # Keep former experiments available for comparison without rebuilding
    # retired profiles or applying their receipts to a replacement layout.
    replacements={r["supersedes"]:r["case"] for r in project_evidence.library()["records"]
                  if r.get("supersedes") and r.get("kind")=="line" and r.get("world")==world and r.get("item")==target}
    selected=sample=None
    for prof in options:
        if prof["case"] in replacements:
            prof["reasons"].append(dict(reason="superseded",replacement=replacements[prof["case"]]))
        if prof['reasons']:continue
        if selected:
            prof["checked"]=False
            continue
        prof["checked"]=True
        try:
            trial=projects.plan(dict(prof['request'],researched=researched))
        except ValueError as exc:
            prof['reasons'].append(dict(reason="research_or_layout",message=str(exc)))
            continue
        if not trial["validation"]["ok"] or prof['case'] not in {x["case"] for x in (trial.get("evidence") or {}).get("records",[])}:
            prof['reasons'].append(dict(reason="not_reproduced"))
            continue
        count=prof["copies"]
        for name,spec in trial.get('imported_machines',{}).items():
            if spec['count']*count>owned.get(name,0):
                prof["reasons"].append(dict(reason="equipment",item=name,required=spec["count"]*count,available=owned.get(name,0)))
        if max_mw is not None and trial["peak_mw"]*count>max_mw+1e-8:
            prof['reasons'].append(dict(reason='power',required=round(trial['peak_mw']*count,6),available=max_mw))
        if not prof["reasons"]:selected,sample=prof,trial
    return dict(options=options,selection=selected,objective=objective),sample

def design(item,per_min,*,planet="gleba",history=None,existing=None,expect_sha256=None,area=None,
           block_per_min=None,spacing=2,origin=(0,0),supply=None,equipment=None,
           max_mw=None,researched=None,margin_pct=5,objective="materials",adaptive=True,sample_case=None):
    """Request a capacity delta, and give the AI an independently verifiable block.

    A trial used one layout with independent inlets. Its evidence only applies
    to that single module. A compound blueprint needs a new combined trial.
    """
    import district,expansion,projects
    world=I.world(planet)
    target=plan.ref.resolve(item)
    if not isinstance(adaptive,bool):raise ValueError("adaptive 应为布尔值。")
    if sample_case is not None and (not isinstance(sample_case,str) or not sample_case):raise ValueError("sample_case 应填写原试验编号。")
    requested=I.required(per_min,"per_min",hi=1e8)
    known=expansion._measure(history,target,world)
    prior=(known or {}).get("credited_per_min",0)
    delta=max(0,requested-prior)
    space=int(I.required(spacing,"spacing",integer=True,lo=1,hi=12))
    reserve=I.required(margin_pct,"margin_pct",hi=70,allow_zero=True)
    cap=I.required(block_per_min,"block_per_min",hi=1e8) if block_per_min is not None else None
    power_limit=I.required(max_mw,"max_mw",allow_zero=True,hi=1e10) if max_mw is not None else None
    if existing is not None and existing.get("surface",world)!=world:raise ValueError("旧厂地表不匹配。")
    area,h=expansion._existing(existing,area)
    if expect_sha256 is not None and h!=expect_sha256:
        raise ValueError("保留区域指纹不一致，请重新读取旧厂。")
    this=dict(kind="steady",planet=world,item=target,requested_per_min=requested,measurement=known,before_sha256=h,
              existing_per_min=prior,delta_per_min=round(delta,6),basis="metered",changes=[])
    issues=list(known["validation"]["issues"]) if known else []
    if delta<1e-7:
        return dict(this,satisfied=True,copies=0,total_materials={},added_per_min=0,per_min=prior,
                    validation=I.validation(issues),steps=["已有工厂的交付满足目标，无需扩建。"])
    techs=I.research(researched)
    common=dict(reserve=reserve,supply=supply,stock=equipment,block=cap,researched=techs,objective=objective,max_mw=power_limit,
                adaptive=bool(area) and adaptive,sample_case=sample_case)
    comparison,sample=select(target,world,delta,**common)
    this["capacity_options"]=comparison
    this["adaptive"]=common["adaptive"]
    if any(p.get("derated")for p in comparison["options"]):
        issues.append(I.issue("parallel_limit","匹配的并联试验中有分区产量偏低，已按较低实收重新计算组数和用料。","info"))
    if area and not adaptive:
        issues.append(I.issue("single_only","按单组记录复核旧方案。现场并联实收可能低于估算。","warning"))
    if not sample:
        if sample_case:
            replacement=next((reason["replacement"] for profile in comparison["options"]
                              for reason in profile["reasons"] if reason["reason"]=="superseded"),None)
            if replacement:
                msg=f"原试验 {sample_case} 采用旧布局。请选择同供料复测的 {replacement}，或省略 sample_case 重新选型。"
                return dict(this,validation=I.validation([I.issue("superseded",msg)]))
        unsupported=not comparison["options"]
        msg=("暂无按每个入口分别计量且包含两个稳态窗口的试验。可先规划单组并实测。"
             if unsupported else "实测方案均无法满足给定的设备、科技、供电或输入限制。")
        return dict(this,validation=I.validation([I.issue("no_trial" if unsupported else "resources",msg)]))
    prof=comparison["selection"]
    count=prof["copies"]
    add=prof["credited_per_min"]*count
    if area and count>12:
        return dict(this,validation=I.validation([I.issue("batch","单区需布置 12 组以上，请缩小本次目标。")]))
    req=dict(prof["request"])
    opts=dict(req,researched=techs,origin=I.coord(origin))
    shift=I.coord(origin)
    if area:
        if area.get('inputs') or area.get('outputs') or area.get('auto_ports'):
            raise ValueError("测量过的同型组需要保留各自接口，定点布线请改用普通产线并重新计量。")
        jobs=[dict(req,id="steady-"+str(i+1))for i in range(count)]
        import projects
        source=projects.signature(dict(req,planet=world,researched=techs))
        combined=district._pack(area,jobs=jobs,planet=world,researched=techs,spacing=space,prepared={source:sample})
        if not combined["validation"]["ok"]:
            return dict(this,validation=combined["validation"],copies=count,sample_request=opts)
        if len(combined["projects"])!=count or any(p["blueprint_sha256"]!=prof["sha256"] for p in combined["projects"]):
            return dict(this,validation=I.validation([I.issue("changed","现场重排改变了单组蓝图，不能抵扣原实测值。")]))
        this["grids"]=combined["grids"]
        checks=combined["validation"]["issues"]
        issues.extend(checks)
        d=combined["design"]
        placements=combined["placements"]
        total=combined["total_materials"]
    else:
        if tuple(shift)!=(0,0):
            sample=projects.plan(opts)
            if prof['case'] not in {r['case']for r in (sample.get('evidence') or {}).get('records',[])}:
                raise ValueError("移动后蓝图发生变化，不能套用实测产量。")
        d=sample["design"]
        placements=[]
        total={k:n*count for k,n in sample["total_materials"].items()}
        if count>1:
            issues.append(I.issue("replicas","只输出单组蓝图，施工清单和负载已乘以组数。每组需要专用的进出料口。","warning",count=count))
    import port_budget
    feeds=port_budget.locations(d["ports"])
    for entry in feeds:
        p=d['ports'][entry['index']]
        if 'block'in p:entry["block"]=p['block']
    assembly=dict(per_min=round(prior+add,6),copies=count,combined=bool(area),placements=placements,
                  added_per_min=round(add,6),per_block_per_min=prof["credited_per_min"],
                  nominal_per_min=round(sample["per_min"]*count,6),sample_request=opts,port_feeds=feeds,
                  sample_sha256=prof['sha256'],sample_case=prof["case"],single_metered=prof,
                  per_block_materials=sample["total_materials"],total_materials=total,
                  peak_mw=round(sample["peak_mw"]*count,6),heat_mw=round(sample.get('heat_mw',0)*count,6),
                  design=d)
    for name in ("feed_per_min","native_per_min","imports_per_min","provided_per_min","sorted_per_min"):
        assembly[name]=expansion._scale(sample.get(name,{}),count)
    assembly["imported_machines"]={k:dict(v,count=v["count"]*count)for k,v in sample.get("imported_machines",{}).items()}
    if area:assembly["area"]=area
    if not prof["trial_passed"]:
        issues.append(I.issue("derated","该组试验未达到标称产量，已按较慢窗口重新折算。","warning"))
    if count>1:issues.append(I.issue("independent","每组数据来自单组试验，复制后应核实各组的独立供料和整厂的真实出货。","warning"))
    steps=["核对工区、启动电力和设备。先建一组，按接口分别限流，设置独立收货点。",
           "预热到产量稳定，连续测两个窗口。若较低值低于记入的产能，暂停扩建并重查库存、供料和堵点。",
           "仅在实收稳定后再建其他组。重新核对各组和旧厂的交付，不能抵扣共用仓库的其他产量。"]
    return dict(this,**assembly,validation=I.validation(issues),steps=steps,
                notes=["按两个稳态窗口的较低值和标称产量取小，再扣除指定余量。所需原料按试验原始供给累加。",
                       "现场电力、地形、进料分配和传送带负载需另行核对。"])
