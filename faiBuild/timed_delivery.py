"""Replay dated orders against exclusive receipts. No assumed output between samples."""
from bisect import bisect_left, bisect_right
from functools import lru_cache
import gzip
import hashlib
import json
import math

import gleba
import industry as I
import project_evidence
import throughput


@lru_cache(maxsize=1)
def _counters(path,stamp,size):
    with gzip.open(path,"rt",encoding="utf8") as f:
        return json.load(f)


def _series(key):
    path=project_evidence.INDEX.with_name("receipt_samples.json.gz")
    try:
        st=path.stat()
        rows=_counters(path,st.st_mtime_ns,st.st_size)[key]
    except (OSError,KeyError,ValueError,EOFError) as exc:
        raise ValueError("缺少匹配的收货记录，请重新生成实测索引或提交现场测量。") from exc
    token=hashlib.sha256(json.dumps(rows,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    if token!=key:raise ValueError("收货记录与试验指纹不符。")
    return rows


def _profiles(source):
    import projects
    launch={"district","island","cold_launch"}
    if not isinstance(source,dict) or source.get("kind") not in launch|{"powered","steady","reclaim","line","measure","outpost","extract","railworks"}:
        raise ValueError("source 需要有独立收货记录的生产、发射或现场测量请求。")
    if source["kind"]=="measure":
        if source.get("exclusive") is not True:
            raise ValueError("发货核对需要独立收货点，不能把地表总产量作为交付量。")
        opts={k:v for k,v in source.items() if k!="kind"}
        q=throughput.design(**opts)
        if not q["validation"]["ok"]:raise ValueError("现场收货记录没有通过检查。")
        # Carry measured net deltas, never credit stock that predates the first reading.
        rows=[[0,0]]
        for r in q["intervals"]:
            rows.append([r["end"]-q["first_tick"],round(rows[-1][1]+r["amount"],6)])
        return q,[("field",rows)]
    q=projects.plan(dict(source,output="summary"))
    if not q["validation"]["ok"]:
        raise ValueError("上游工厂尚未通过规划校验。")
    trials=(q.get("evidence")or {}).get("records",[])
    if q["kind"] in launch:
        if q.get("copies",1)!=1:
            raise ValueError("多组发射区需单独验收合计到货，不能直接相加。")
        trials=[r for r in trials if r.get("receiving")=="orbit" and r.get("receipt_sha256")]
        if q["kind"]=="island":
            trials=[r for r in trials if abs(r["requested"]-q["launches_per_min"])<=1e-8]
        if q["kind"]=="cold_launch":
            trials=[r for r in trials if r.get("dedicated_force")]
        loads={(r["load_item"],r["batch"]) for r in trials}
        if len(loads)!=1:
            raise ValueError("缺少独立、同条件、同载荷的轨道收货记录。请核对发射区及载荷。")
        item,batch=loads.pop()
        q=dict(q,item=item,receiving="orbit",batch=batch)
    profiles=[(r["case"],_series(r["receipt_sha256"])) for r in trials if r.get("receipt_sha256")]
    if not profiles:raise ValueError("无同图、同供料和同启动条件的收货时间记录。请用 measure 提交独立出口的累计读数。")
    return q,profiles


def _ticks(v,label,zero=True):
    seconds=I.required(v,label,hi=1e9,allow_zero=zero)
    ticks=round(seconds*60)
    if abs(ticks-seconds*60)>1e-5:raise ValueError(label+" 需落在整游戏刻上。")
    return ticks


def _seconds(ticks):
    return None if ticks is None else round(ticks/60,9)


def _orders(orders,amount):
    if not isinstance(orders,list) or not 1<=len(orders)<=1000:
        raise ValueError("orders 需要 1 到 1000 笔发货要求。")
    events={}
    n=0
    for row in orders:
        if not isinstance(row,dict) or set(row)-{"at_s","count","every_s","repeat"}:
            raise ValueError("每笔发货使用 at_s、count，可选 every_s 和 repeat。")
        due=_ticks(row.get("at_s"),"交货时间")
        count=amount(row.get("count"),"到货数量")
        copies=I.required(row.get("repeat",1),"重复次数",integer=True,hi=1000)
        n+=copies
        if n>1000:raise ValueError("展开后超过 1000 批，请分段核对。")
        if ("every_s" in row)!=(copies>1):raise ValueError("周期订单同时指定 every_s 和大于 1 的 repeat。")
        period=_ticks(row["every_s"],"发货间隔",False) if copies>1 else 0
        for i in range(copies):
            at=due+i*period
            events[at]=round(events.get(at,0)+count,6)
    return sorted(events.items())


def replay(rows,events,stock,reserve,transit):
    """Conservative at any deadline. Only count the last confirmed reading at or before it."""
    if len(rows)<2 or tuple(rows[0])!=(0,0) or any(
            a[0]>=b[0] or a[1]>b[1] for a,b in zip(rows,rows[1:])):
        raise ValueError("到货记录需要从零起算，时间前进且累计量不能回退。")
    ticks,counts=zip(*rows)
    schedule=[]
    total=0
    extra=0
    wait=0
    for due,amount in events:
        total=round(total+amount,6)
        need=round(total+reserve-stock,6)
        t=due-transit
        i=bisect_right(ticks,t)-1
        low=counts[max(i,0)]
        high=(0 if t<=0 else low if ticks[i]==t else
              counts[i+1] if i+1<len(ticks) else None)
        shortage=round(max(0,need-low),6)
        extra=max(extra,shortage)
        at=bisect_left(counts,need-1e-8)
        ready=0 if need<=0 else ticks[at]+transit if at<len(ticks) else None
        if wait is not None:wait=max(wait,ready-due) if ready is not None else None
        state=("covered" if not shortage else "beyond_trace" if high is None else
               "missed" if high+1e-8<need else "between_samples")
        schedule.append(dict(at_s=_seconds(due),count=amount,cumulative=total,confirmed=low,
                             possible=high,balance=round(stock+low-total,6),stock_gap=shortage,
                             status=state,ready_s=_seconds(ready),past_end=t>ticks[-1]))
    return dict(orders=schedule,extra_stock=extra,delay_s=_seconds(wait),duration_s=_seconds(ticks[-1]),
                total_received=counts[-1],readings=len(rows))


def _compare(source,alternatives,orders,options):
    """Evaluate complete, exclusive supply choices. Never sum competing blueprints."""
    if not isinstance(alternatives,list)or not 1<=len(alternatives)<=8:
        raise ValueError("alternatives 应提供一至八个完整的备选上游请求。")
    if source.get("kind")=="measure":
        raise ValueError("现场读数没有共同开机时刻，不能直接比较冷启动。")
    results=[]
    table=[]
    anchor=None
    for i,job in enumerate([source,*alternatives]):
        if not isinstance(job,dict)or job.get("kind")!=source.get("kind"):
            raise ValueError("请使用相同工程类型的上游方案。")
        if job.get("kind") in ("extract","outpost","railworks"):
            for k,default in (("area",None),("view",None),("productivity_pct",0),("horizon_min",60),
                              ("reserve_policy","conservative"),("survey_options",{})):
                if job.get(k,default)!=source.get(k,default):raise ValueError("请按同一地点、保障时长与采矿条件比较。")
        if job.get("kind")=="railworks":
            for k,default in (("power_mode","external"),("quiet_seconds",180),("fuel","solid-fuel"),("fuel_mode","external")):
                if job.get(k,default)!=source.get(k,default):raise ValueError("请按同样的铁路供电与机车供料条件比较。")
        try:answer=design(job,orders,**options)
        except ValueError as exc:
            if not i:raise
            table.append(dict(index=i,usable=False,reason=str(exc)))
            continue
        receipt=tuple(answer[x]for x in ("planet","item","quality","receiving","receipt_basis","received_per_batch"))
        if anchor is None:anchor=receipt
        if receipt!=anchor:raise ValueError("候选方案必须在同一星球、收货环节、物品、品质和计量起点下对比。")
        delay=answer["start_earlier_s"]
        gap=answer["additional_stock"]
        outside=any(r["past_end"]for r in answer["orders"])
        score=(not answer["covered"],outside,gap,delay if delay is not None else math.inf,i)
        table.append(dict(index=i,usable=True,source_sha256=answer["source_sha256"],trials=len(answer["experiments"]),
            covered=answer["covered"],first_uncovered_s=answer["first_uncovered_s"],additional_stock=gap,
            start_earlier_s=delay,past_end=outside,feed_per_min=answer["source_feed_per_min"],
            tank_count=answer["outlet_tank_count"],rail=answer.get("rail_source")))
        results.append((score,answer))
    score,best=min(results,key=lambda v:v[0])
    best.update(selected_source_index=score[-1],candidates=table)
    best["notes"].append("候选方案独立核算。优先按期交货、覆盖全部时间，再依次比较所需补货、提前开机时间。并列保留前项。不同上游的用料和占地仍需分别核对。")
    return best


def design(source,orders,*,stock=0,reserve=0,transit_s=0,cargo_item=None,alternatives=None):
    if alternatives is not None:
        if not isinstance(source,dict):raise ValueError("需要完整的上游请求。")
        return _compare(source,alternatives,orders,dict(stock=stock,reserve=reserve,transit_s=transit_s,cargo_item=cargo_item))
    q,profiles=_profiles(source)
    item=q["item"]
    if cargo_item is not None and (not isinstance(cargo_item,str) or I.plan.ref.resolve(cargo_item)!=item):
        raise ValueError("指定货物与实收记录不一致，不能直接替代另一种货物。")
    if gleba.spoils(item):raise ValueError("货物会变质。请用收货端新鲜度和逐批失效时间核算，不能长期累计。")
    fluid=I.plan.is_fluid(item)
    def amount(v,label,zero=False):
        n=I.required(v,label,hi=1e10,allow_zero=zero,integer=not fluid)
        if round(n,6)!=n:raise ValueError("流体数量最多保留六位小数。")
        return n
    opening=amount(stock,"收货点期初库存",True)
    floor=amount(reserve,"交货后保留量",True)
    lag=_ticks(transit_s,"运输时长")
    events=_orders(orders,amount)
    trials=[dict(case=case,**replay(rows,events,opening,floor,lag))for case,rows in profiles]
    # Every matching trial counts, including a cold start that stalled.
    schedule=[]
    for group in zip(*(v["orders"]for v in trials)):
        order=min(group,key=lambda r:r["confirmed"]).copy()
        urgency=("missed","beyond_trace","between_samples","covered")
        order["status"]=min((r["status"]for r in group),key=urgency.index)
        order["possible"]=min((r["possible"]for r in group if r["possible"] is not None),default=None)
        order["ready_s"]=None if any(r["ready_s"] is None for r in group) else max(r["ready_s"] for r in group)
        order["past_end"]=any(r["past_end"] for r in group)
        schedule.append(order)
    deficit=max(v["extra_stock"]for v in trials)
    if not fluid:deficit=math.ceil(deficit-1e-8)
    delay=None if any(v["delay_s"] is None for v in trials) else max(v["delay_s"]for v in trials)
    first=next((r for r in schedule if r["status"]!="covered"),None)
    issues=[]
    if first:
        issues.append(I.issue("deadline","部分批次的累计到货没有覆盖交货要求。缺口按截至当时已确认的收货量计算。","warning"))
    if any(r["past_end"]for r in schedule):
        issues.append(I.issue("past_end","存在超出记录时长的时点，只计已知存量。后续产量未作外推。","warning"))
    if any(r["status"]=="between_samples"for r in schedule):
        issues.append(I.issue("sampling","交货时点在两次读数之间。加密收货采样可缩小缺口估计。","warning"))
    steps=["核实期初库存、预留量和运输时长，再按交货表逐批核对独立收货点。"]
    rail_info=None
    if q["kind"]=="railworks":
        t=q["delivery"]
        rail_info=dict(wagons=t["wagons"],limit=t["departure_items"],mineral=q["freight_item"],
                       full="depart_at"not in t,power=q["power_mode"],fuel=q["fuel"],fuel_mode=q["fuel_mode"],layout=q["dock_layout"],
                       stations=q["stations"],start=q["start"],end=q["end"])
        steps.insert(0,"开矿时刻为零点，计入装货、行车、卸料和后续加工时间。备好机车燃料，另行消纳各路副产物。")
        if q.get("fuel_return"):
            steps.insert(0,"每台机车先补 8 个固体燃料，运行后检查废料回送带和两台机车补料。")
        if q.get("shore_storage"):
            steps.insert(0,"仅按两岸蓄电池已充足的记录排期。先观察雷雨和两端电量，充电等待不在本表内。")
    if q["kind"]=="extract":
        steps.insert(0,"本组从矿区首个实收读数开始排期，已扣除初始存量。采掘和保温已启动，冷启动需另外预留时间。")
    if q.get("receiving")=="orbit":
        steps.insert(0,f"仅按轨道平台收到的 {item} 排期，每批实收 {q['batch']} 件。另备外供载荷及对应接收平台。")
    if deficit:
        steps.append(f"若维持交货时间，按记录补足 {deficit:g} 期初库存。")
        if delay is not None:steps.append(f"若不补库存，可提前 {delay:g} 秒开机，或让整组交货时间顺延相同时长。")
        else:steps.append("现有记录内未收齐最后所需数量。继续观测，暂不承诺顺延时长。")
    brief=[{k:v for k,v in r.items() if k!="orders"}for r in trials]
    return dict(kind="dispatch",item=item,planet=q["planet"],quality=q.get("quality","normal"),fluid=fluid,
                source_kind=q["kind"],source_sha256=q.get("blueprint_sha256"),rail_source=rail_info,
                source_feed_per_min=q.get("feed_per_min")or {},
                outlet_tank_count=sum(v.get("buffer")=="storage-tank" and v.get("item")==item
                                      for v in (q.get("design")or{}).get("ports",[])),
                receipt_basis="after_baseline" if q["kind"]in ("extract","measure")else "charged_mine"if q.get("shore_storage")else "trial_start",
                receiving=q.get("receiving","outlet"),received_per_batch=q.get("batch") if q.get("receiving")=="orbit" else None,
                source_first_tick=q.get("first_tick"),experiments=brief,stock=opening,reserve=floor,
                transit_s=_seconds(lag),orders=schedule,total=schedule[-1]["cumulative"],
                first_uncovered_s=first["at_s"]if first else None,covered=not first,additional_stock=deficit,
                start_earlier_s=delay,validation=I.validation(issues),steps=steps,
                notes=["从试验启动或现场首个有效读数起算。期初库存只计一次，预留量在每次交货后核对。",
                       "按同条件各次记录中的较低确认量排期。假定库存可保存、运力和仓容足够，运输时长固定。",
                       "到货确认时间取首次达到累计需求的采样时刻。历史回放不保证未来供货。"])
