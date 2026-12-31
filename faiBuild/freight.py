"""Silo-to-hub-to-landing planning on a repeating, directed route."""
from collections import Counter
import math
import cargo
import freshness
import industry as I
import rocket


def _materials(q):
    counts=Counter(q.get("total_materials",{}))
    if q['kind']=="flight":
        for entry in q["manifest"]:
            # Only ship quantities use the manifest. Platform quality is
            # preserved in a separate request and never silently downgraded.
            if entry['quality']!="normal":
                raise ValueError("当前整线只合并普通品质平台。高品质平台请单独规划。")
            counts[entry["item"]]+=entry["count"]
    return counts


def _demand(rates):
    if not isinstance(rates,dict)or not 1<=len(rates)<=60:
        raise ValueError("请填写 1 至 60 种每分钟实收目标。")
    out=Counter()
    for name,rate in rates.items():
        k=I.plan.ref.resolve(name)
        if k not in I.ITEMS or not cargo.max_units(k):
            raise ValueError("无法按普通货物装运 "+k)
        out[k]+=I.required(rate,k,hi=1e6)
    return dict(out)


def timings(route,trial,speed,pause,policy="estimate",overrides=None):
    """Budget each direction independently. Trial times do not include port handling."""
    if policy not in ("estimate","observed_floor"):
        raise ValueError("timing 只接受 estimate 或 observed_floor。")
    if overrides is None:overrides={}
    if not isinstance(overrides,dict):raise ValueError("leg_times 请按 起点>终点 填写秒数。")
    custom={k:I.required(v,"leg_times",hi=1e8)for k,v in overrides.items()}
    actual=(trial or {}).get("legs")or []
    parts=[]
    for i,leg in enumerate(route["legs"]):
        src,dst=leg["start"],leg["end"]
        key=src+">"+dst
        history=actual[i] if i<len(actual)else {}
        if history and (history["start"],history["end"])!=(src,dst):
            raise ValueError("航段记录不匹配。")
        observation=history.get("slowest_s")
        specified=custom.get(key)
        nominal=specified if specified is not None else leg["km"]/speed
        use=nominal if policy=="estimate"else max(nominal,observation or 0)
        parts.append(dict(start=src,end=dst,key=key,km=leg["km"],cruise_s=nominal,provided=specified is not None,
                          tested=bool(observation),slowest_s=observation,checks=history.get("checked_trials",0),
                          delay_s=pause,scheduled_s=use+pause,at_risk=bool(observation and observation>use+pause)))
    if set(custom)-{p["key"]for p in parts}:raise ValueError("leg_times 包含不存在的航段。")
    half=len(parts)//2
    if not half or len(parts)%2!=0:raise ValueError("航线必须包含完整的去程和回程。")
    return parts,sum(p["scheduled_s"]for p in parts[:half]),sum(p["scheduled_s"]for p in parts[half:])


def design(start,end,per_min,*,period_min=20,load_seconds=240,unload_seconds=90,
           leg_seconds=30,cruise_km_s=60,stock_periods=1,freshness_pct=None,
           spare_slots=8,hub=None,existing_slots=None,via=(),template=None,mode="auto",
           researched=None,origin_area=None,landing_area=None,allow_imports=True,offload=None,
           timing="estimate",leg_times=None,warmup_seconds=0):
    import projects
    src,dst=I.world(start),I.world(end)
    if src==dst or "space-platform"in (src,dst):raise ValueError("起讫点需要两个不同的行星地表。")
    rates=_demand(per_min)
    if not isinstance(allow_imports,bool):raise ValueError("allow_imports 应为布尔值。")
    techs=I.research(researched)
    interval=I.required(period_min,"period_min",hi=1440)
    period=interval*60
    load=I.required(load_seconds,"load_seconds",hi=86400)
    unload=I.required(unload_seconds,"unload_seconds",hi=86400)
    pause=I.required(leg_seconds,"leg_seconds",hi=86400,allow_zero=True)
    speed=I.required(cruise_km_s,"cruise_km_s",hi=1e4)
    reserve=I.required(stock_periods,"stock_periods",hi=20,integer=True)
    boxes=I.required(spare_slots,"spare_slots",hi=1e5,integer=True,allow_zero=True)
    batch={k:max(1,math.ceil(rate*interval-1e-9))for k,rate in rates.items()}
    targets={k:v*reserve for k,v in batch.items()}
    if offload is not None and not isinstance(offload,dict):
        raise ValueError("offload 应为平台副产物与目的地目标库存。")
    extra={}
    for k,n in (offload or {}).items():
        name=I.plan.ref.resolve(k)
        if name in extra or name in batch:raise ValueError("副产物不可与运货清单重复。")
        extra[name]=I.required(n,name,integer=True,hi=1e7)
    targets.update(extra)
    issues=[]
    if max(load,unload)>period:
        issues.append(I.issue("dwell","装卸时间超过班次间隔，会争用发射井或接收站。请延长班次间隔。"))
    if not isinstance(via,(tuple,list)):raise ValueError("途经航点应为列表。")
    ship=dict(kind="flight",mission="cargo",start=src,end=dst,via=list(via),round_trip=True,
              payload=batch,mode=mode,drop={**batch,**extra},cruise_km_s=speed,allow_imports=allow_imports,
              spare_slots=boxes)
    if hub is not None:ship["hub"]=hub
    if template:ship["template"]=template
    tasks=[]
    material={src:Counter(),dst:Counter()}
    def record(key,params,world,copies=1):
        if techs is not None:params['researched']=techs
        child=projects.plan(params)
        for v in child["validation"]["issues"]:
            if v['level']=='error':
                issues.append(I.issue("child","配套工程不可用，"+v['message'],id=key,source=v['code']))
        if child.get("imports_per_min") and not allow_imports:
            issues.append(I.issue("imports","发射区原料需要额外的跨星球输入。",id=key))
        if child.get("copies",1)!=1:raise ValueError("应按单组子任务重新分配工区。")
        m=_materials(child)
        material[world].update({k:v*copies for k,v in m.items()})
        tasks.append(dict(id=key,kind=params["kind"],planet=world,request=params,copies=copies,
                          blueprint_sha256=child.get("blueprint_sha256"),status=child["status"],
                          validation=child["validation"],requires=child["requires"]))
        return child
    # The two directions use the same itinerary and different turns at the endpoints.
    flight=record("carrier",ship,src)
    route=flight["route"]
    if extra:
        issues.append(I.issue("offload","目的地还会请求平台副产物。先确认不占用设备自供原料，保留整批货物的卸货空间。","warning"))
    if flight["template"].startswith("35c01058")and "calcite"not in targets:
        issues.append(I.issue("accumulation","此船的方解石会占用货仓。隔离服连续运输时空位明显减少，需另设接收站需求和消耗，跟踪每趟返航空位。","warning"))
    if dst not in route['stops'] or any(w in route["stops"][1:len(route["stops"])//2]for w in (src,dst)):
        raise ValueError("途经点包含重复起点或终点。")
    km=route["total_km"]/2
    legs,elapsed,inbound=timings(route,flight.get("trial_status"),speed,pause,timing,leg_times)
    warmup=I.required(warmup_seconds,"warmup_seconds",hi=1e8,allow_zero=True)
    if any(v["at_risk"]for v in legs):
        issues.append(I.issue("timing","有相同船型的实测航段耗时超过预算。可用 observed_floor 保留逐段较慢值，另计暖机。","warning",
                              legs=[x["key"]for x in legs if x["at_risk"]]))
    cycle=load+elapsed+inbound+unload
    fleet=max(1,math.ceil(cycle/period-1e-9))
    if fleet>1:
        counts=_materials(flight)
        material[src].update({k:v*(fleet-1)for k,v in counts.items()})
        tasks[-1]["copies"]=fleet
        issues.append(I.issue("fleet","往返时间超过班次间隔，需要错开发船。","warning",fleet=fleet))
    trips=flight["payload"]["launches"]
    if not trips:raise ValueError("当前班次没有可发射的货物。")
    # Do not credit partially built rockets or assume overlap of load cycles.
    # Use the same timing assumption as the replayable silo request.
    base=rocket.design(src)
    duration=base["interval_seconds_per_block"]
    usable=math.floor(load/duration+1e-8)
    if not usable:
        issues.append(I.issue("window","停站时间容不下一次完整的发射周期。",needed_seconds=duration))
    silos=math.ceil(trips/max(1,usable))
    if silos>5000 or fleet>2000:raise ValueError("班次规模过大，请降低单次目标或拆线。")
    peak=math.ceil(trips/silos)*60/max(load,duration)
    origin=dict(kind="rocket",planet=src,launches_per_min=peak,buffer_launches=1)
    if mode=="auto"and len(batch)<=4:
        origin["loading_items"]=sorted(batch)
    else:
        issues.append(I.issue("external_load","当前货单需另接装货设施，或按配货清单手动装运。","warning"))
    if origin_area is not None:origin["area"]=origin_area
    support=record("origin",origin,src,silos)
    dest=dict(kind="landing",planet=dst,requests=targets,spare_slots=boxes)
    if extra and existing_slots is None:dest["unload"]=sorted(extra)
    if existing_slots is not None:dest["existing_slots"]=existing_slots
    if landing_area is not None:dest["area"]=landing_area
    pad=record("destination",dest,dst)
    if extra and existing_slots is not None:
        issues.append(I.issue("unload","已复用目的地着陆舱，需要另行核对副产物的卸货臂和下游容量。","warning"))
    if pad.get("uses_existing")and pad["bays"]:
        issues.append(I.issue("pad","请先扩建现有接收站，再按实有容量复核。","warning",bays=pad["bays"]))
    if not flight.get("trial_status",{}).get("complete_round_trip_verified"):
        issues.append(I.issue("commission","这份施工图尚未核验相同航段顺序下的全程往返。装载与加速时间需另行实测。","warning"))
    # Oldest unit made just after the prior lot closed. Hold it through
    # collection, launch, outward travel, unloading and local consumption.
    arrival=period+load+elapsed+unload
    age=arrival+reserve*period
    state=freshness.shipments(batch,freshness_pct,age)
    during=freshness.shipments(batch,freshness_pct,arrival)
    for name,v in state.items():
        if v["expired"]:
            issues.append(I.issue("expiration","最早装箱的物品可能在用完前变质。请缩短班距、停站或地面缓存时间。",item=name))
        elif name==freshness.AG:
            issues.append(I.issue("freshness","农业科技包目标以实际瓶数计。科研规划需按使用时新鲜度折算。","warning"))
    # Actual arrival is a separate event from a successful rocket launch.
    # Peak = all assigned silos busy, mean = whole launches across the period.
    mean={k:round(trips*rocket.PARTS*n/interval,6)for k,n in rocket.FEEDS.items()}
    burst={k:round(n*silos,6) for k,n in support["feed_per_min"].items()}
    buffer={k:trips*rocket.PARTS*v for k,v in rocket.FEEDS.items()}
    order=dict(kind="chain",planet=src,orders={k:v/interval for k,v in batch.items()})
    if techs is not None:order["researched"]=techs
    if not allow_imports:order["allow_imports"]=False
    steps=["确认两端存货和接收站，核对平台空仓与启航补给。按班次清单准备货物和火箭原料。",
           "在起运星分别放置发射井，按清单建造平台。核对枢纽请求的起运星、最低发货量以及分组开关。确认请求已启用后再测整批入舱时间。",
           "确认该批货物已全部入舱，再按航点顺序试航。抵达并停稳后核对地面到货。",
           "确认实际卸货、清空返航占用和补给，逐段回到起运星。按最慢实测往返时间复核船数。"]
    flow=dict(timing=timing,legs=legs,return_s=round(inbound,3),warmup_s=warmup,
              first_delivery_s=round(warmup+load+elapsed+unload,3),interval_s=period,origin_s=load,destination_s=unload,leg_allowance_s=pause,cruise_km_s=speed,
              one_way_km=km,one_way_s=round(elapsed,3),cycle_s=round(cycle,3),fleet=fleet,
              slack_s=round(fleet*period-cycle,3),silos=silos,per_silo_per_visit=usable,
              launches_per_visit=trips,launches_per_min=round(trips/interval,6))
    hub_requests=[]
    if mode=="auto":
        for k,n in sorted(batch.items()):
            cap=cargo.max_units(k)
            hub_requests.append(dict(item=k,count=n,min_delivery=n%cap or cap,import_from=src))
    return dict(kind="freight",planet=src,start=src,end=dst,items_per_min=rates,per_trip=batch,service=flow,
                hub_requests=hub_requests,loading_items=support["loading_items"],robots_per_silo=support["robots_per_block"],
                delivered_per_min={k:round(n/interval,7)for k,n in batch.items()},stops=route["stops"],
                origin_components_per_min=mean,peak_components_per_min=burst,origin_buffer=buffer,
                pad_targets=targets,offload=extra,stock_periods=reserve,spare_slots=boxes,drop_slots=pad["required_slots"],
                cargo_slots=flight["payload"]["storage_slots"],hub_slots=flight["metrics"]["estimated_slots"],
                receiving=flight["payload"].get("receiving"),perishables=state,on_arrival=during,
                platform_sha256=flight.get("blueprint_sha256"),platform_trial=flight.get("trial_status"),
                materials_by_planet={k:dict(v)for k,v in material.items()},total_materials=dict(material[src]+material[dst]),
                peak_mw=support["peak_mw"]*silos,tasks=tasks,supply_jobs=[v["request"]for v in tasks]+[order],
                departure_authorized=False,steps=steps,validation=I.validation(issues),
                notes=["首批时间按地面已备货计算，暖机在开始装货前完成。往返分段估算，leg_times 只含在途时间，靠站余量另加。实测下限只取相同蓝图上完整通过复核的同向航段。",
                       "每个班次向上取整至整件、整箭。按独立任务列出一组蓝图，施工数量取项目中的组数。班次与往返用时按输入估算。",
                       "装货窗口包含发射和装卸，未提前抵扣已建成的火箭。来源星建材含平台建造物品，建造期的额外发射消耗另算。",
                       "地面按最低库存发请求。持续放货需要卸货和消耗，平台开机补给及往返物流另验。",
                       "易腐货物按最早生产批次预留一个收集周期，再加装运、单程航行、卸货和地面库存周期。仅按普通品质估算。"],
                references=["https://wiki.factorio.com/Space_platform_hub","https://wiki.factorio.com/Cargo_landing_pad",
                            "https://wiki.factorio.com/Spoilage_mechanics"])
