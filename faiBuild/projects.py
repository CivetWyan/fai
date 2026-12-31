"""Small, JSON-only entry point for planning projects. This module never contacts a game."""
from collections import Counter
import copy
import hashlib
import inspect
import json
import math
import threading

import bus_attach
import alternatives
import cargo
import chain
import chemistry
import commission
import cold
import cold_launch
import diagnose
import district
import reclaim
import dock
import expansion
import extraction
import resource_site
import fb
import flight
import freight
import industry as I
import island
import landing
import measured_capacity
import power
import preheat
import outpost
import powered
import project_evidence
import timed_delivery
import rail
import rail_works
import rail_network
import rail_junction
import rail_corridor
import rail_audit
import reconcile
import reinforce
import retrofit
import rocket
import science
import salvage
import shuttle
import scrap
import survey
import throughput
import upgrade_order

LOCK=threading.RLock()
SCHEMA="faibuild.project/1"


def line(item,per_min=None,*,planet="nauvis",base=None,tier=None,belt=None,origin=(0,0),researched=None,
         supply=None,layout="rows",flow=None,side=None,area=None,reserve_pct=None,recipe_override=None,machine_override=None,ore_window_s=None,
         fruit_reserve_weight=None,outlet_tanks=False,orbit=None):
    target=I.plan.ref.resolve(item)
    planet=I.world(planet)
    if orbit is not None:
        if planet!="space-platform":
            raise ValueError("只有驻留平台产线可指定供电轨道。")
        orbit=I.world(orbit,orbit=True)
    if layout not in ("rows","compact","bus"):raise ValueError("请选择 rows、compact 或 bus。")
    rate=I.required(per_min,"per_min",hi=1e9) if per_min is not None else None
    if rate is not None and rate.is_integer():rate=int(rate)
    if target not in I.plan.geo.GD['items'] and not I.plan.is_fluid(target) and target not in I.plan.R:
        raise ValueError("没有找到目标物品 "+target)
    if tier is not None:tier=I.required(tier,"tier",hi=3,integer=True)
    techs=I.research(researched)
    if rate:
        params=dict(planet=planet,base=base,tier=tier,belt=belt,researched=techs,layout=layout,
                    reserve_pct=reserve_pct,recipe_override=recipe_override,machine_override=machine_override,ore_window_s=ore_window_s)
        if area and area.get("inputs") and base is None:
            params["base"]=",".join(sorted({pt["item"] for pt in area["inputs"]}-I.plan.base_for(planet)))or None
        estimate=I.plan.plan(target,rate,supply=supply,**params)
        if expansion.oversized(estimate) and not estimate.get("source_only"):
            if outlet_tanks:raise ValueError("请按单组布置独立出口储罐。")
            if fruit_reserve_weight is not None:raise ValueError("请按单组设置果实分配，再分区扩建。")
            large=expansion.design(target,rate,area=area,origin=origin,supply=supply,flow=flow,side=side,**params)
            large["requested_kind"]="line"
            return large
    d=fb.design(target,rate,planet=planet,base=base,tier=tier,belt=belt,origin=I.coord(origin),
                researched=techs,supply=supply,layout=layout,flow=flow,side=side,area=area,
                reserve_pct=reserve_pct,recipe_override=recipe_override,machine_override=machine_override,ore_window_s=ore_window_s,outlet_tanks=outlet_tanks,orbit=orbit)
    import ingress, port_budget
    ingress.attach(d,area)
    p=d.get('plan') or {}
    if fruit_reserve_weight is not None and d['validation']['ok']:
        weight=I.required(fruit_reserve_weight,"fruit_reserve_weight",hi=20)
        if planet!="gleba":raise ValueError("果实分配只适用于句芒星。")
        port_budget.weight_reserve(d['ports'],weight)
        p["fruit_reserve_weight"]=weight
        d.setdefault("notes",[]).append(f"保留每条果实支路的配方净耗。分配余量时主环的相对权重为 {weight:g}，总供给不变。")
    checks=d['validation']
    issues=list(checks['issues'])
    if not checks["ok"] and not p.get("source_only") and not any(x['level']=='error'for x in issues):
        issues.append(I.issue("layout","规划没有得到能建造的产线。"))
    available,ordered,imports,extra=Counter(),Counter(),Counter(),Counter()
    for k,info in p.get("input_budget",{}).items():
        actual=info['recommended']
        origin_kind=p["input_sources"].get(k,{}).get('kind')
        if origin_kind=='import' or k in p.get('imports',{}):imports[k]+=actual
        elif planet=='fulgora' and origin_kind=="scrap":ordered[k]+=actual
        elif origin_kind and k in I.resources.LOCAL[planet]:available[k]+=actual
        else:extra[k]+=actual
    jobs=[]
    if ordered:
        available["scrap"]+=max(v/I.resources.SCRAP[k]for k,v in ordered.items())
        jobs.append(dict(kind="scrap",planet="fulgora",demand=dict(ordered)))
    if p.get("source_only") and not available and not imports and not ordered:
        extra[target]=p.get("per_min",rate)
    if rate and p.get("per_min",rate)+1e-5<rate:
        issues.append(I.issue("rate","受供料、场地或设备限制，实际计划低于指定产量。","warning",
                              requested=rate,planned=p["per_min"]))
    if d.get("heating",{}).get("status")=="routed":
        import heating
        d["heat_access"]=heating.taps(d,area)
        if d["heat_access"].get("blocked"):
            issues.append(I.issue("heat_access","部分热管接点缺少已确认的外部通道，请调整朝向或补充勘察。","warning"))
        if d["heat_access"].get("optional"):
            d["notes"].append("已标注额外供热接点，可用于缩短冷启动等待。按最远端温度验收。")
    if d.get("heating",{}).get("uncovered"):
        issues.append(I.issue("freezing","还有设备无法接热，先拆分生产步骤或预留供热通道。","warning",
                              count=d["heating"]["uncovered"]))
        if planet=="aquilo" and target in cold.LIMITS:
            alt=dict(kind="cold",planet=planet,item=target,per_min=rate or p["per_min"])
            if techs is not None:alt["researched"]=techs
            jobs.append(alt)
    equipment={k:dict(planet=v,count=d.get("materials",{}).get(k,0))for k,v in p.get("imported_machines",{}).items()}
    return dict(kind="line",planet=planet,item=target,requested_per_min=rate,per_min=p.get("per_min"),
                source_only=bool(p.get("source_only")),feed_per_min={k:v["recommended"]for k,v in p.get("input_budget",{}).items()},
                native_per_min={k:round(v,6) for k,v in available.items()},sorted_per_min=dict(ordered),
                port_feeds=port_budget.locations(d.get('ports',[])),
                ore_windows=p.get("ore_windows",{}),connectors=d.get("connectors",[]),outlet_tanks=d.get("outlet_tanks",[]),
                imports_per_min=dict(imports),provided_per_min=dict(extra),supply_jobs=jobs,imported_machines=equipment,
                peak_mw=I.power_draw(d.get("place",[]))["peak_mw"],heat_mw=d.get('heating',{}).get('demand_kw',0)/1000,
                validation=I.validation(issues),design=d,notes=d.get("notes",[]),
                steps=[]if p.get("source_only")else ["按勘察结果复查占地、进出口和已有电网。","接入供电，寒冷地区先供热，再连接物料与副产物出口。",
                                                      "按工序检查产量和库存变化，记录稳定期的出口实收。"])


def map_site(area):
    a=survey.normalize(area)
    issues=[]
    if a.get("truncated"):
        issues.append(I.issue("truncated","观测未列全实体，缩小选区后再获取视野。"))
    return dict(kind="survey",area=a,survey=survey.analyze(a),validation=I.validation(issues))


HANDLERS={"line":line,"extract":extraction.design,"reinforce":reinforce.design,"outpost":outpost.design,"survey":map_site,"power":power.design,"scrap":scrap.design,"rail":rail.design,"landing":landing.design,
          "rocket":rocket.design,"science":science.design,"chemistry":chemistry.design,
          "flight":flight.design,"cargo":cargo.pack,"bus":bus_attach.design,
          "extend":retrofit.design,"ring":retrofit.upgrade,"patch":retrofit.patch,"shuttle":shuttle.design,"railworks":rail_works.design,"rail_network":rail_network.design,"rail_share":rail_network.extend,"rail_junction":rail_junction.design,"rail_join":rail_corridor.design,
          "district":district.design,"reclaim":reclaim.design,"powered":powered.design,"compare":alternatives.design,"cold":cold.design,"cold_launch":cold_launch.design,
          "expand":expansion.design,"steady":measured_capacity.design,"measure":throughput.design,"dispatch":timed_delivery.design,"chain":chain.design,"reconcile":reconcile.design,
          "preheat":preheat.design,"railcheck":rail_audit.design,"diagnose":diagnose.design,"upgrade_check":upgrade_order.design,"salvage":salvage.design,"island":island.design,"commission":commission.design,"freight":freight.design,"dock":dock.design}


def _manifest(value):
    if not value:return []
    if isinstance(value,dict):
        return [dict(item=k,quality="normal",count=v)for k,v in sorted(value.items())if v]
    return value


def _inventory(q,inventory):
    d=q.get('design') or {}
    total=q.get('total_materials',q.get('materials',d.get('materials',{})))
    if q["kind"]=='flight':required=_manifest(q["manifest"])
    else:
        costs=Counter(total)
        starter=q.get("startup") or {}
        if isinstance(starter,dict)and starter.get('design'):
            costs.update(starter['design'].get('materials',{}))
        if q.get("fuel_return"):
            costs.update(starter["ingredients"])
        q["total_materials"]=dict(costs)
        required=_manifest(costs)
    if inventory is not None:
        held=Counter()
        for v in _manifest(inventory):
            name=I.plan.ref.resolve(v["item"])
            count=I.required(v["count"],name,integer=True,allow_zero=True,hi=1e12)
            grade=v.get("quality","normal")
            if grade not in I.QUALITY:raise ValueError("库存品质错误")
            held[name,grade]+=count
        missing=[]
        for v in required:
            n=v["count"]-held[v["item"],v["quality"]]
            if n>0:missing.append(dict(v,count=n))
        q["missing_materials"]=missing
    return required


def _inputs(q):
    requests=list(q.get("supply_jobs") or [])
    for k,n in (q.get("feed_per_min") or {}).items() if isinstance(q.get("feed_per_min"),dict) else []:
        if q.get("upstream",{}).get(k,{}).get("kind")=="made":
            requests.append(dict(kind="line",planet=q['planet'],item=k,per_min=n))
    for k,n in q.get("input_per_min",{}).items():
        if q.get("upstream",{}).get(k,{}).get("kind")=="made":
            requests.append(dict(kind="line",planet=q['planet'],item=k,per_min=n))
    return requests


def signature(v):
    return hashlib.sha256(json.dumps(v,sort_keys=True,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode("ascii")).hexdigest()


def _preflight(kind,a):
    if kind not in HANDLERS:raise ValueError("未知的规划任务。")
    if kind in ("reconcile","reinforce","preheat","railcheck","diagnose","upgrade_check") and "view" in a:
        if "observed"in a:raise ValueError("请只传一个现场视野。")
        a["observed"]=a.pop("view")
    if kind in retrofit.UPDATES and not a.get("bus"):
        old=a.get("existing")
        if isinstance(old,dict)and not ("area"in a or "view"in a or "place"in old)and ("views"in old or "grid"in old):
            a["view"]=a.pop("existing")
        if "view"in a and "existing"not in a and "area"not in a:
            v=a.pop("view")
            area,stored=retrofit.from_observation(v,kind,a.pop("survey_options",{}))
            for field in ("observed_spare","taken","supply","ports"):
                if field in v:stored[field]=v[field]
            a.update(area=area,existing=stored)
    if 'view' in a:
        if 'area'in a:raise ValueError("view 和 area 选择一项。")
        v=a.pop("view")
        opts=a.pop("survey_options",{})
        if not isinstance(v,dict) or not isinstance(opts,dict):raise ValueError("请提供实际视野和勘察参数对象。")
        if kind=="landing" and any(e.get("name")=="cargo-landing-pad" for e in v.get("entities",[])) and "existing_slots" not in a:
            raise ValueError("视野内已有着陆舱，请填写 existing_slots 复用现有容量。")
        a["area"]=(resource_site.site if kind in ("extract","outpost","railworks")else survey.site)(v,**opts)
    if "planet" in a:a["planet"]=I.world(a["planet"])
    if "researched"in a:a["researched"]=I.research(a["researched"])
    if "area"in a and a["area"]is not None:
        a["area"]=survey.normalize(a["area"])
        if kind=="landing" and a["area"].get("pad_seen") and "existing_slots" not in a:
            raise ValueError("组合视野内已有着陆舱，请确认 existing_slots 后复用。")
        if kind!="survey" and a["area"].get("truncated"):
            raise ValueError("实体观测不完整，请缩小视野后重新观测。")
        surface=a["area"].get("surface")
        if surface in I.resources.LOCAL:
            if kind!="survey" and a.get('planet',surface)!=surface:
                raise ValueError("勘察地表与目标星球不符。")
            if kind!="survey":a.setdefault('planet',surface)
    for opt in ("bus","existing","recipe_override","machine_override","supply","sinks","demand"):
        if kind=="measure" and opt=="sinks":continue
        if a.get(opt) is not None and not isinstance(a[opt],dict):raise ValueError(opt+" 应为对象。")
    for opt in ("compact","include_blueprint","allow_imports","round_trip","include_primer"):
        if a.get(opt)is not None and not isinstance(a[opt],bool):raise ValueError(opt+" 应为布尔值。")
    for opt in ("flow","side"):
        if a.get(opt) is not None and a[opt] not in I.DIR:raise ValueError("方向必须为 north、east、south 或 west。")
    if a.get("belt")is not None and a["belt"]not in I.plan.BELTS:raise ValueError("传送带规格错误。")
    if "origin" in a and a["origin"] is not None:a["origin"]=I.coord(a["origin"])
    if a.get('supply'):
        a["supply"]={I.plan.ref.resolve(k):I.required(n,k,allow_zero=True,hi=1e10)for k,n in a["supply"].items()}
    try:inspect.signature(HANDLERS[kind]).bind(**a)
    except TypeError as e:raise ValueError(f"{kind} 参数不匹配，{e}") from None


def _finish(q,kind,a,inventory,output):
    kind=q.get("kind",kind)
    checks=q["validation"]
    issues=checks.get("issues",[])
    d=q.get("design") or {}
    required=_inventory(q,inventory)
    needs=[]
    if q.get("missing_materials"):needs.append("materials")
    if q.get("copies",1)>1 and not q.get("placements"):needs.append("replicate")
    if q.get("imports_per_min"):needs.append("imports")
    if q.get("imported_machines"):needs.append("equipment")
    if q.get("provided_per_min"):needs.append("provided")
    if d.get('clear'):needs.append("clear")
    if a.get("area") and a["area"].get("observations"):
        site=a["area"]
        q["observations"]=site["observations"]
        if kind!="survey":needs.append("resurvey")
    if a.get("area") and a["area"].get("surface")=="vulcanus" and a["area"].get("territory_checked") is not True and kind!="survey":
        needs.append("territory")
    if a.get("area")and a["area"].get("service_routes"):q["service_routes"]=a["area"]["service_routes"]
    if d.get('heating',{}).get('uncovered'):needs.append("heating")
    if q.get("grids",0)>1 and not q.get("shore_storage"):needs.append("separate_power")
    if q.get("startup_shortfall"):needs.append("startup")
    if kind=="chemistry" and q.get("auto_prime"):needs.append("starter")
    if kind=="flight":needs.append("commission")
    if kind in ("commission","dock","dispatch","preheat","railcheck"):needs.append("review")
    if kind=="rocket"and q.get("loading_items"):needs+=["isolated_logistics","check_hub"]
    if kind=="freight":needs+=["site","commission","check_pad","check_hub","payload"]
    if kind=="cold_launch":needs+=["payload","check_hub"]
    if kind in ("cold","cold_launch") or (kind=="expand" and q.get("startup_per_block")):needs+=["bootstrap_heat","isolated_logistics","foundation"]
    if kind=="salvage" and q.get("storage")=="passive-provider-chest":needs.append("logistics")
    if kind=="island":needs+=["isolated_logistics","payload","check_hub"]
    if kind=="bus":needs+=["verify_downstream","verify_existing"]
    if kind=="landing":needs.append("check_pad")
    if kind=="reconcile":
        if q.get("link_back")or q.get("connections",{}).get("missing"):needs.append("reconnect")
        if q.get("rescan"):needs.append("observe")
        if q.get("batch",{}).get("remaining"):needs.append("continue")
        if q.get("planet")=="aquilo"and d.get("place"):needs.append("foundation")
    if kind=="outpost":
        needs+=["verify_resource","commission"]
        if q["planet"]=="aquilo":needs+=["bootstrap_heat","foundation"]
        if q["bootstrap"]:needs.append("starter")
        else:needs.append("power")
    if kind=="reinforce" and not q.get("satisfied"):
        needs+=["verify_existing","verify_resource","power","commission"]
    if kind=="extract":
        needs.append("verify_resource")
        if q["electricity"]["peak_mw"]>0:needs.append("power")
        if q["planet"]=="aquilo":needs+=["bootstrap_heat","foundation"]
    if kind=="powered":
        needs+=["commission"]
        if q.get("heat_distribution"):needs+=["bootstrap_heat","foundation"]
        if (q.get("bootstrap")or {}).get("initial_items"):needs.append("starter")
        if q.get("mode")=="lightning":needs.append("backup_power")
    if kind in ("district","reclaim","powered"):
        if q.get("transport"):needs.append("imports")
        if q.get("imported_machines_by_planet"):needs.append("equipment")
        if q.get("provided_by_planet"):needs.append("provided")
        if q.get("startup_fluids_by_planet"):needs.append("starter")
        for task in q.get("projects",[]):
            if task["kind"]=="rocket":
                needs+=["payload","check_hub"]
                if task["request"].get("loading_items"):needs+=["isolated_logistics"]
            if task["kind"]=="landing":needs.append("check_pad")
    if kind=="chain":
        needs+=["site","connect_inputs"]
        if q.get("transport"):needs.append("imports")
        if q.get("imported_machines_by_planet"):needs.append("equipment")
        if q.get("provided_by_planet"):needs.append("provided")
    if kind in ("shuttle","railworks"):
        needs.append("dedicated_track")
        needs.append("starter" if q.get("fuel_return") else "connect_inputs")
    if kind=="railworks":
        needs.append("verify_resource")
        if q.get("shore_storage"):needs.append("charge")
        needs.append("commission")
    if q.get("before_sha256") and kind!="upgrade_check" and "verify_existing" not in needs:needs.append("verify_existing")
    declared=bool((a.get("area")or {}).get("declared_clear"))
    if d.get('place') and (not a.get('area')or declared) and kind not in ('flight','reconcile','reinforce'):needs.append("site")
    if required and "researched" not in a:needs.append("technology")
    if a.get("researched") is None and required and "technology"not in needs:needs.append("technology")
    if required and inventory is None:needs.append("inventory")
    if d.get("place") and (q.get("feed_per_min")or q.get("input_per_min") or q.get("native_per_min")or q.get("packs_per_min")
                           or any(v.get("kind")=="input"for v in d.get("ports",[]))):
        needs.append("connect_inputs")
    q["supply_jobs"]=_inputs(q)
    # These are demand templates. They acquire no credit until actual
    # deposits, outlet belts, power and (on Aquilo) heat are identified.
    native=q.get("native_per_min") or {}
    if q.get("planet")in resource_site.WORLD and isinstance(native,dict):
        for item,amount in sorted(native.items()):
            if not isinstance(amount,(int,float))or amount<=0:continue
            try:method,_=resource_site.source(q["planet"],item)
            except ValueError:continue
            request=dict(kind="extract",planet=q["planet"],item=item,per_min=amount)
            q.setdefault("extraction_jobs",[]).append(dict(method=method,**{k:request[k]for k in ("item","planet","per_min")},
                needs="view",request=request))
    if q.get("supply_jobs"):needs.append("upstream")
    if "review"not in needs and any(i.get("level")=="warning" for i in issues):needs.append("review")
    needs=list(dict.fromkeys(needs))
    if not checks["ok"]:status="blocked"
    elif q.get("satisfied"):status="satisfied"
    elif q.get("source_only"):status="source"
    elif needs:status="conditional"
    else:status="planned"
    digest=signature({"kind":kind,"args":a,"inventory":inventory})
    q.update(schema=SCHEMA,request_sha256=digest,status=status,requires=needs,
             assumptions=dict(all_tech=kind not in ("survey","cargo","measure","dispatch","diagnose","preheat","railcheck","upgrade_check","commission","dock") and a.get("researched")is None,
                              measured_site=(a.get("area")is not None and not declared) or kind in ("reconcile","reinforce","preheat","railcheck","diagnose","upgrade_check")),
             execution=dict(mode="plan_only",writes_to_game=False,stages=q.get("steps",[])if checks["ok"]else []))
    if kind in ("chain","science")and q.get("freshness"):
        q["spoilage_trial"]=next((copy.deepcopy(row) for row in project_evidence.library()["records"]if row["kind"]=="science_model"),None)
    if kind in ("chain","freight"):
        q["evidence"]=project_evidence.campaign(q)
    if d.get("blueprint")or q.get("blueprint"):
        bp=d.get("blueprint")or q.get("blueprint")
        q['blueprint_sha256']=hashlib.sha256(bp.encode('ascii')).hexdigest()
        q["evidence"]=project_evidence.lookup(q)
        if kind=="railworks"and q.get("evidence"):
            clicks=[row["train_placement"]for row in q["evidence"]["records"]if row.get("train_placement")]
            if clicks and all(v==clicks[0]for v in clicks):
                q["train_placement"]=copy.deepcopy(clicks[0])
        if kind=="flight":q["trial_status"]=project_evidence.flight_progress(q)
    if kind=="powered" and checks["ok"]:
        pickup=project_evidence.pickup_check(q,a.get("pickup_slots"))
        if pickup:
            q["pickup_check"]=pickup
            if pickup["suggested_slots"]:
                q["steps"].append(f"按实测的间歇取货节奏，图外成品箱可预留 {pickup['suggested_slots']} 格，共容纳 {pickup['suggested_capacity']} 件。更改取货节奏后复测。")
            if pickup["status"]in ("short","unverified"):
                msg=("该格数的间歇取货实测未通过。请复核缓存和到货时间。" if pickup["selected"]else
                     "该格数没有匹配的间歇取货实测，请在成品出口重新计量。")
                issues.append(I.issue("pickup_slots",msg,"warning",slots=pickup["requested_slots"]))
                if "review"not in needs:needs.append("review")
                if q["status"]=="planned":q["status"]="conditional"
    score=project_evidence.assess(q)
    if score:
        q["rate_check"]=score
        match=next(r for r in q["evidence"]["records"] if r["case"]==score["case"])
        if match.get("startup_gap"):
            q["startup_gap"]=gap=match["startup_gap"]
            if gap["conservative_stock"]:
                unit="单位" if score["unit"]=="fluid_per_min" else "件"
                q.setdefault("steps",[]).append(f"若从第一刻开始等速交付，先备 {gap['conservative_stock']} {unit}成品，或预热后再接入下游。储备依据本次采样区间末尾到货估算。")
            if gap["full_per_min"]<score["requested"]:
                issues.append(I.issue("cold_start_delivery","稳态窗口与含启动全程分开核对。若按当前时长从开机持续供货，需预热或补充成品库存。","warning",**gap))
                if "review"not in needs:needs.append("review")
                if q["status"]=="planned":q["status"]="conditional"
        if score["requires_retest"]:
            unit={"launches_per_min":"箭/分","fluid_per_min":"流体单位/分"}.get(score["unit"],"件/分")
            delta="在试验允许偏差内，仍需确认余量。"if score["trial_passed"]else"未达到持续产量验收标准，先调整配置或增加上游供给。"
            issues.append(I.issue("trial_rate",f"匹配试验实收 {score['observed']:.4g} {unit}，目标 {score['requested']:.4g} {unit}。"+delta,"warning"))
            if "review"not in needs:needs.append("review")
            if q["status"]=="planned":q["status"]="conditional"
    if not checks["ok"]:
        if d:d.update(blueprint="",place=[],ports=[])
        q.pop("blueprint",None)
    if output!="full":
        def hide(obj):
            if isinstance(obj,list):
                for v in obj:hide(v)
            elif isinstance(obj,dict):
                for k in tuple(obj):
                    if k in ("blueprint","with_train_blueprint") or output=="summary" and k in ("place","coords","groups","plan","wires","tiles","area"):
                        obj.pop(k,None)
                    else:hide(obj[k])
        hide(q)
    return q


def plan(request=None,**kwargs):
    if request is not None and kwargs:raise ValueError("请传入单一规划请求。")
    r=kwargs if request is None else request
    if not isinstance(r,dict):raise ValueError("请提供项目对象。")
    a=copy.deepcopy(r)
    if "state" in a and a.get("kind")not in ("commission","dock"):
        import foreman
        state=a.pop("state")
        a=foreman.bind(a,state)
    kind=a.pop("kind",None)
    inventory=a.pop("inventory",None)
    output=a.pop("output","full")
    if output not in ("full","placements","summary"):raise ValueError("output 应为 full、placements 或 summary。")
    with LOCK:
        _preflight(kind,a)
        result=HANDLERS[kind](**a)
        if result.get("design")and result['validation']['ok']:
            import foreman
            point=foreman.placement(result['design'])
            if point:result["placement"]=point
        return _finish(result,kind,a,inventory,output)


def call(request):
    if isinstance(request,dict)and request.get("kind")=="next":
        import foreman
        return foreman.call(**{k:v for k,v in request.items() if k!="kind"})
    try:return plan(request)
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,RecursionError)as e:
        message=str(e) if isinstance(e,ValueError) else f"请求字段无效或缺失，{str(e)[:150]}"
        return dict(schema=SCHEMA,status="blocked",kind=request.get("kind")if isinstance(request,dict)else None,
                    validation=I.validation([I.issue("request",message)]),error=message,
                    execution=dict(mode="plan_only",writes_to_game=False,stages=[]))
