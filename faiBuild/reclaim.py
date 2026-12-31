"""Turn a Fulgora target into sealed groups supplied only by scrap and the heavy-oil sea."""
import math
from collections import Counter

import district
import industry as I
import plan
import planet_resources as R
import port_budget
import scrap


def _jobs(item,rate,reserve,techs,layout,belt,machines,buffers,regulate,outlet_tanks=True):
    import projects
    split=item!="water"
    request=dict(kind="line",planet="fulgora",item=item,per_min=rate,layout=layout,
                 belt=belt,machine_override=machines,researched=techs)
    if split:request["base"]="water"
    if plan.is_fluid(item):request["outlet_tanks"]=outlet_tanks
    q=projects.plan(request)
    if q["kind"]!="line" or q.get("source_only") or not q["validation"]["ok"]:
        raise ValueError("需要能在雷神星本地制造的成品。一次拆解物可直接使用 scrap。")
    if abs(q["per_min"]-rate)>.0001 or not q.get("design") or q.get("imports_per_min"):
        raise ValueError("本地生产能力或进口原料约束不能满足目标。")
    recipes={s["recipe"]for s in q["design"]["plan"]["stages"]}
    if regulate and {"electrolyte","heavy-oil-cracking"}<=recipes and "heavy-oil" in q["feed_per_min"]:
        request["supply"]={"heavy-oil":math.ceil(q["feed_per_min"]["heavy-oil"]*100000+.5)/100000}
        limited=projects.plan(request)
        if not limited["validation"]["ok"] or abs(limited["per_min"]-rate)>.0001:
            raise ValueError("原料限流布局未能满足要求，需调整加工能力或供给。")
        q=limited
    sorted_inputs=dict(q["sorted_per_min"])
    water=q["feed_per_min"].get("water",0)
    unknown=set(q["feed_per_min"])-set(R.SCRAP)-{"water","heavy-oil"}
    if unknown:raise ValueError("需要额外的外部原料 "+", ".join(sorted(unknown)))
    if not sorted_inputs and not water:raise ValueError("成品不使用废料分选原料。")
    requests=[dict(request,id="main")]
    prepared={projects.signature(request):q}
    links=[["sort","main",k]for k in sorted(sorted_inputs)]
    if water:
        if "ice" in sorted_inputs:raise ValueError("冰同时作为原料和制水来源时需要独立分流。")
        melt=dict(kind="line",item="water",per_min=water,planet="fulgora",outlet_tanks=True,researched=techs)
        m=projects.plan(melt)
        if not m["validation"]["ok"] or set(m["feed_per_min"])!={"ice"}:
            raise ValueError("无法单独布置冰化水工区。")
        prepared[projects.signature(melt)]=m
        sorted_inputs["ice"]=m["feed_per_min"]["ice"]
        requests.insert(0,dict(melt,id="melt"))
        links[:0]=[["sort","melt","ice"],["melt","main","water"]]
    # Do not multiply demand by the reserve. This would incorrectly mark
    # the spare stream as committed to production rather than overflow.
    req=dict(kind="scrap",planet="fulgora",compact=True,demand=sorted_inputs,
             reserve_pct=reserve,overflow=sorted(sorted_inputs),buffer_min=buffers,researched=techs)
    source=projects.plan(req)
    if not source["validation"]["ok"]:raise ValueError("废料分选缺少科技或分流通道。")
    requests.insert(0,dict(req,id="sort"))
    prepared[projects.signature(req)]=source
    return requests,links,source,q,prepared


def _feeds(ports,source,copies):
    rates=Counter()
    for p in ports:
        if p["kind"]!="input":continue
        n=p["item"]
        if n not in ("scrap","heavy-oil"):
            raise ValueError("仍有未连接的内部原料口 "+n)
        if n=="scrap":
            amount=source["feed_per_block"]
            p.update(consumer="scrap-recycling",net_per_min=amount,feed_per_min=amount,allocation="per_block")
        if "feed_per_min" not in p:raise ValueError("缺少进料预算 "+n)
        rates[n]+=p["feed_per_min"]
    if abs(rates["scrap"]-source["feed_per_min"]*copies)>.0001:
        raise ValueError("独立废料入口与分区数量不符。")
    for p in ports:
        if p.get("kind")=="input":p["feed_share"]=round(p["feed_per_min"]/rates[p["item"]],9)
    branches=port_budget.locations(ports)
    for b in branches:b["block"]=ports[b["index"]]["block"]
    return {k:round(v,6)for k,v in rates.items()},branches


def design(item="light-oil",per_min=600,*,planet="fulgora",area=None,reserve_pct=20,
           buffer_min=5,spacing=2,researched=None,layout="rows",belt=None,
           machine_override=None,supply=None,regulate=True,outlet_tanks=True):
    if I.world(planet)!="fulgora":raise ValueError("废料与重油海联产只适用于雷神星。")
    if not isinstance(outlet_tanks,bool):raise ValueError("outlet_tanks 应填布尔值。")
    if not isinstance(regulate,bool):raise ValueError("regulate 应填布尔值。")
    target=plan.ref.resolve(item)
    total=I.required(per_min,"per_min",hi=50000)
    reserve=I.required(reserve_pct,"reserve_pct",hi=200,allow_zero=True)
    techs=I.research(researched)
    answer=dict(kind="reclaim",planet="fulgora",item=target,requested_per_min=total,reserve_pct=reserve)
    count=1
    while True:
        jobs,links,sort,main,prepared=_jobs(target,total/count,reserve,techs,layout,belt,machine_override,buffer_min,regulate,outlet_tanks)
        if sort["copies"]==1:break
        count=max(count+1,math.ceil(count*sort["feed_per_min"]/(6*scrap.PER_MACHINE)-1e-9))
        if count>4:
            return dict(answer,minimum_groups=count,validation=I.validation([I.issue("batch","先规划一至四组，分批扩建。",minimum=count)]))
    group_jobs=[]
    transfers=[]
    for i in range(count):
        suffix="" if count==1 else "-"+str(i+1)
        group_jobs.extend(dict(j,id=j["id"]+suffix)for j in jobs)
        transfers.extend([a+suffix,b+suffix,item] for a,b,item in links)
    if area is None:
        long=max(main["design"]["size"])>76
        w,h=((196,180)if long else(116,94))
        if count>1:w*=2
        if count>2:h*=2
        area=dict(surface="fulgora",origin=[0,0],rows=["."*w]*h,declared_clear=True)
    site=district._pack(area,planet="fulgora",jobs=group_jobs,links=transfers,
                        spacing=spacing,researched=techs,prepared=prepared)
    answer.update({k:v for k,v in site.items()if k!="kind"})
    if not site["validation"]["ok"]:return answer
    d=site["design"]
    issues=list(site["validation"]["issues"])
    if len(transfers)!=len(site["connections"]):raise ValueError("区间接驳尚未完成。")
    amounts,branches=_feeds(d["ports"],sort,count)
    for k,v in (supply or {}).items():
        n=plan.ref.resolve(k)
        cap=I.required(v,n,allow_zero=True)
        if n not in amounts:raise ValueError("该工区不需要外接 "+n)
        if cap+.00001<amounts[n]:
            issues.append(I.issue("supply","外接原料不足，无法维持分选和成品工序。",item=n,required=amounts[n],limit=cap))
    destinations=[]
    bypass=[]
    for index,p in enumerate(d["ports"]):
        if p["item"]!=target or p["kind"]=="input":continue
        outlet=dict(index=index,block=p["block"],item=target,position=p.get("pipe")or p["belt"],
                    feed_from=p.get("feed_from"),flow=p.get("flow"))
        endpoint=p["block"].split("-")[0]=="main" and p["kind"]=="output"
        p["count_as_delivery"]=endpoint
        (destinations if endpoint else bypass).append(outlet)
    if len(destinations)!=count:
        raise ValueError("成品验收需要每个生产区各自的出口。")
    answer["receipt_points"]=destinations
    answer["excluded_points"]=bypass
    if bypass:
        issues.append(I.issue("mixed_origin","拆解区也直接产出同名物品。成品验收请绑定生产区的专属收货点。","warning",item=target))
    streams=[dict(s)for s in sort["streams"]]
    for s in streams:
        for k in ("mean_per_min","use_per_min","surplus_per_min","shortage_per_min","buffer_items","buffer_slots"):
            s[k]=round(s[k]*count,6)
    if reserve<1:issues.append(I.issue("variation","没有为废料产物波动预留明显余量。","warning"))
    issues.append(I.issue("outlets","每一路未用物料和旁路余料均须持续送往下游，堵塞会影响整个分选区。","warning"))
    equipment={k:dict(v,count=v["count"]*count)for k,v in main.get("imported_machines",{}).items()}
    tanks=[dict(item=e["duty"].split(":",1)[1],block=e["block"],pos=[e["x"],e["y"]],capacity=25000)
           for e in d["place"]if e["item"]=="storage-tank"and str(e.get("duty","")).startswith("outlet:")]
    line=main["design"]["plan"]
    answer.update(belt_buffers=line.get("belt_buffers",{}),light_oil_limit=next((s["light_oil_limit"]for s in line["stages"]if s.get("light_oil_limit")),None))
    answer.update(per_min=total,copies=count,feed_per_min=amounts,native_per_min=amounts,port_feeds=branches,
                  imported_machines=equipment,recyclers=sort["recyclers"]*count,buffer_min=sort["buffer_min"],
                  streams=streams,limiting_items=sort["limiting_items"],internal_tanks=tanks,
                  water_per_min=round(sum(c["demand_per_min"]for c in site["connections"]if c["item"]=="water"),6),
                  validation=I.validation(issues),steps=[
                      "先检查雷电覆盖、独立电网和全部余料出口。给每条废料带独立限流，接通重油海入口。",
                      "依次观察分选口、冰化水和下游用水工序。按各分区检查重油与水的实际液位。",
                      "只在成品出口计量。核对整段供料和多次库存起伏，余料口不得充当成品口。"],
                  notes=["废料按无模组且无额外产能加成的随机产出估算。预留量用于吸收波动，表内缓冲格数需要另外配置。",
                         "水在工区内由拆出的冰制得。跨区管道按连接表施工，供电、采矿和卸料需在现场落实。"])
    return answer
