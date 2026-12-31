"""Plan only the capacity missing at the outlet. Keep large requests proportional to one repeated design."""
from collections import Counter
import math

import cold
import district
import industry as I
import plan
import retrofit
import survey
import terrain
import throughput
import yard


def sizes(p):
    count=max(1,p.get("required_sections",1))
    return count,sum(math.ceil(x["machines"]/count)*count for x in p["stages"])


def oversized(p):
    # Very large goals expand superlinearly when every repeated belt, net and
    # interaction is routed at once. Return an independently routable module.
    n,m=sizes(p)
    return n>24 or m>900


def _scale(values,n):
    return {k:round(x*n,6)for k,x in sorted(values.items())}


def _existing(existing,area):
    if existing is None:return area,None
    if area is None:raise ValueError("保留旧厂时需要提供包含扩建位置的勘察区域。")
    ref=retrofit.normalize(existing)
    if not ref["place"]:raise ValueError("旧厂快照没有实体。")
    h=retrofit.fingerprint(ref)
    a=survey.normalize(area)
    x,y=a["origin"]
    rows=[list(row) for row in a['rows']]
    for e in ref["place"]:
        for u,v in yard.tiles(e):
            if 0<=u-x<len(rows[0]) and 0<=v-y<len(rows) and rows[v-y][u-x] in terrain.BUILD:
                rows[v-y][u-x]='R'
    return dict(a,rows=[''.join(r)for r in rows]),h


def _measure(history,target,world):
    if history is None:return None
    if not isinstance(history,dict):raise ValueError("history 需要出口测量请求。")
    obs=dict(history)
    if obs.pop("kind","measure")!="measure":raise ValueError("请提供收货点原始读数。")
    if I.world(obs.pop("planet",world))!=world or plan.ref.resolve(obs.pop("item",target))!=target:
        raise ValueError("目标与现有产线交付品或地表不匹配。")
    if obs.get("quality","normal")!="normal":raise ValueError("扩建只抵扣普通品质交付。")
    obs.pop('per_min',None)
    measured=throughput.design(target,planet=world,**obs)
    if any(v['code']in('shared','window')for v in measured["validation"]["issues"]):
        raise ValueError("产能抵扣需要专属收货点，以及预热后两个各覆盖至少一分钟的有效窗口。")
    return measured


def design(item,per_min,*,planet="nauvis",block_per_min=None,history=None,existing=None,expect_sha256=None,
           area=None,origin=(0,0),spacing=2,layout="rows",belt=None,base=None,researched=None,
           supply=None,reserve_pct=None,tier=None,recipe_override=None,machine_override=None,ore_window_s=None,
           flow=None,side=None,max_mw=None):
    import projects
    world=I.world(planet)
    target=plan.ref.resolve(item)
    if world=="space-platform":raise ValueError("请为平台逐艘规划任务，分别保留枢纽。")
    if layout not in ("rows","compact","bus"):raise ValueError("不支持的布局类型。")
    if existing and existing.get("surface",world)!=world:raise ValueError("保留区域与目标地表不符。")
    requested=I.required(per_min,"per_min",hi=1e9)
    measured=_measure(history,target,world)
    delta=max(0.,requested-(measured or {}).get("credited_per_min",0))
    area,snapshot=_existing(existing,area)
    if expect_sha256 is not None and expect_sha256!=snapshot:
        raise ValueError("旧厂指纹不匹配，请复核原厂后重新扩建。")
    issues=list(measured["validation"]["issues"])if measured else []
    known=(measured or {}).get("credited_per_min",0.)
    result=dict(kind="expand",planet=world,item=target,requested_per_min=requested,measurement=measured,
                existing_per_min=known,delta_per_min=round(delta,6),before_sha256=snapshot,changes=[])
    if delta<1e-7:
        return dict(result,satisfied=True,per_min=known,added_per_min=0,copies=0,total_materials={},
                    validation=I.validation(issues),steps=["现有稳定交付已达到目标。保持现状，继续观察上下游。"])
    t=I.research(researched)
    space=I.required(spacing,"spacing",integer=True,lo=1,hi=12)
    per_group=I.required(block_per_min,"block_per_min",hi=1e8)if block_per_min is not None else delta
    use_cold=world=="aquilo"and target in cold.LIMITS and base is None and not recipe_override and not machine_override
    if use_cold:
        per_group=min(per_group,cold.LIMITS[target])
        common=dict(kind="cold",item=target,planet=world,researched=t)
    else:
        params=dict(planet=world,base=base,tier=tier,layout=layout,belt=belt,researched=t,reserve_pct=reserve_pct,
                    recipe_override=recipe_override,machine_override=machine_override,ore_window_s=ore_window_s)
        common=dict(kind="line",item=target,**params)
        p=plan.plan(target,delta,**params)
        if p.get("source_only"):raise ValueError("该原料由源头提供，请扩充采集或运输。")
        sections,machines=sizes(p)
        # Preserve the continuous demand, rounding up the machinery of each
        # copy independently. Bound physical work even for million-unit goals.
        per_group=min(per_group,delta/max(sections,math.ceil(machines/90),1))
        if flow:common["flow"]=flow
        if side:common["side"]=side
    count=max(1,math.ceil(delta/per_group-1e-10))
    cap=delta/count
    limits={plan.ref.resolve(k):I.required(v,k,allow_zero=True,hi=1e12)/count for k,v in (supply or {}).items()}
    opts=dict(common,per_min=cap)
    if limits:opts["supply"]=limits
    options=dict(opts,origin=I.coord(origin))
    if area and (count==1 or use_cold):options["area"]=area
    if use_cold and flow:options['flow']=flow
    if use_cold and side:raise ValueError("低温工区只支持整体旋转。")
    if not use_cold and oversized(plan.plan(target,cap,**params)):
        raise ValueError("单组配方仍需大量工序，请以外部提供的中间产物分段。")
    sample=projects.plan(options)
    single=sample.get("design")or {}
    if not sample["validation"]["ok"]or not single.get("place"):
        checks=sample["validation"]
        if checks["ok"]:checks=I.validation([I.issue("layout","没有可用于扩建的实体。")])
        return dict(result,validation=checks,sample_request=options,total_materials={})
    if sample.get("copies",1)!=1:raise ValueError("单组需要继续拆分。")
    issues.extend(sample["validation"]["issues"])
    actual=sample['per_min']
    added=round(actual*count,6)
    if added+1e-5<delta:
        issues.append(I.issue("spare","新供给不足，扩建后仍有缺口。","warning",short=round(delta-added,6)))
    if world=="aquilo" and single.get('heating',{}).get("uncovered"):
        issues.append(I.issue("heating","该工序需另行布置防冻，不能直接复制未供热的工区。"))
    power=round(sample["peak_mw"]*count,6)
    if max_mw is not None and power>I.required(max_mw,"max_mw",hi=1e10):
        issues.append(I.issue("power","新增负载超过剩余供电。",needed=power))
    merged=False
    d=single
    material=Counter({k:n*count for k,n in sample["total_materials"].items()})
    placements=[]
    if area and count>1:
        if use_cold:raise ValueError("空间内多组低温工区需要保持独立物流，请分区域调用 cold。")
        if count>12:raise ValueError("当前选区需分批施工。每批最多 12 组，也可去掉 area 获取单组蓝图与总需求。")
        if flow or side:raise ValueError("区域内重复布局自动旋转。固定朝向请按单组规划。")
        jobs=[dict(opts,id="new-"+str(i+1))for i in range(count)]
        layout_plan=district.design(area,jobs=jobs,planet=world,researched=t,spacing=space)
        issues.extend(x for x in layout_plan["validation"]["issues"] if x.get('block')is None)
        if not layout_plan["validation"]["ok"]:
            return dict(result,validation=layout_plan["validation"],copies=count,sample_request=opts)
        merged=True
        result["grids"]=layout_plan["grids"]
        placements=layout_plan["placements"]
        d=layout_plan["design"]
        material=Counter(layout_plan["total_materials"])
    elif count>1:
        issues.append(I.issue("replicas","按单组蓝图和合计预算返回。每组需独立接入原料、供电与收货点。","warning",count=count))
    jobs=[]
    sorted_input=_scale(sample.get("sorted_per_min",{}),count)
    if sorted_input:jobs.append(dict(kind="scrap",planet="fulgora",demand=sorted_input))
    if measured:
        issues.append(I.issue("existing","新增供给按现有工厂使用后可分配的剩余流量计算。","info"))
    steps=["保留旧厂和独立出口。复核现有产能、可分流余量、供电和禁建区域。",
           "先搭一组，接通所有入口及副产物出口。用独立收货点记录预热后的两个交付窗口。",
           "首组实测达标后逐组扩建。每组复查原主线下游，若原线减产则重新计算缺口。"]
    if use_cold:steps[1:1]=sample["steps"]
    answer=dict(result,per_min=round(known+added,6),added_per_min=added,per_block_per_min=actual,
                copies=count,combined=merged,placements=placements,sample_request=options,sample_sha256=sample["blueprint_sha256"],
                per_block_materials=sample["total_materials"],total_materials=dict(material),peak_mw=power,
                heat_mw=round(sample.get("heat_mw",0)*count,6),supply_jobs=jobs,sorted_per_min=sorted_input,
                design=d,validation=I.validation(issues),steps=steps,notes=["用现有独立交付较低值抵扣目标。物料和电力仅列新增部分。",
                        "重复组按相同配方和装配条件计算。区内各组的物料口需要独立接线和持续供给。"])
    if area:answer["area"]=area
    if sample.get("imported_machines"):
        answer["imported_machines"]={k:dict(v,count=v["count"]*count)for k,v in sample["imported_machines"].items()}
    if use_cold:answer.update(startup_per_block=sample['startup_per_block'],per_block=sample['per_block'])
    for k in ("feed_per_min","native_per_min","imports_per_min","provided_per_min"):
        answer[k]=_scale(sample.get(k,{}),count)
    return answer
