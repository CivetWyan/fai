"""Calculate delivered throughput at explicit collection points, independently of map-wide statistics."""
import industry as I
import plan


def _position(value):
    if not isinstance(value,(list,tuple))or len(value)!=2:raise ValueError("收货点需要两个坐标。")
    return tuple(I.required(v,"坐标",-1e7,1e7,allow_zero=True)for v in value)


def _identity(unit):
    if type(unit) is not int or unit<=0:raise ValueError("收货实体缺少有效编号，无法核对是否被更换。")
    return unit


def _inventory(rows,item,grade):
    if rows=={}:return 0  # Lua's empty list may serialize as an empty object.
    if not isinstance(rows,list):raise ValueError("缺少收货库存明细。")
    count=0
    for row in rows:
        if not isinstance(row,(list,tuple))or len(row)not in (2,3):raise ValueError("库存明细格式错误。")
        if row[0]=="...":raise ValueError("收货库存清单被截断。")
        if row[0]==item and (row[2] if len(row)>2 else "normal")==grade:
            count+=I.required(row[1],"库存",integer=True,allow_zero=True,hi=1e12)
    return count


def startup_gap(series,goal):
    """Stock needed to cover a constant withdrawal in the observed interval.

    The sample-end bound counts the current receipt. The conservative
    estimate treats that receipt as arriving after the whole interval.
    Amounts are cumulative and include no initial inventory credit.
    """
    import math
    start,base=series[0][:2]
    received=series[-1][1]-base
    duration=(series[-1][0]-start)/60
    low=high=0
    peak=first=None
    for prev,row in zip(series,series[1:]):
        seconds=(row[0]-start)/60
        need=goal*seconds/60
        if first is None and row[1]>base:first=round(seconds,3)
        low=max(low,need-(row[1]-base))
        lag=need-(prev[1]-base)
        if lag>high:
            high=lag
            peak=seconds
    return dict(target_per_min=goal,duration_s=round(duration,4),
                first_observed_s=first,full_per_min=round(received*60/duration,6),
                observed_deficit=round(low,6),conservative_stock=math.ceil(high-1e-8),
                peak_by_s=round(peak,3) if peak is not None else None,
                net_change=round(received-goal*duration/60,6),
                longest_interval_s=round(max(b[0]-a[0]for a,b in zip(series,series[1:]))/60,4))


def _tank(v,item):
    rows=v.get("fluids")
    if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],(list,tuple)):
        raise ValueError("需要储罐本体的完整液位观测。")
    row=rows[0]
    if not row or row[0]!=1:raise ValueError("储罐容器索引异常。")
    if len(row)==1:return 0
    if len(row)<3 or row[1]!=item:raise ValueError("储罐里出现了其他流体或缺少液位。")
    return I.required(row[2],"液位",hi=1e9,allow_zero=True)


def _count(view,points,item,grade,world,tick,fluid=False):
    import survey
    composite="views" in view
    if composite:
        _,view=survey.capture(view)
    else:view=survey.expand_view(view)
    if view.get("tick",view.get("t",tick))!=tick:
        raise ValueError("视野观测时间与样本游戏刻不符。")
    if view.get("surface")!=world:raise ValueError("收货点快照的地表不匹配。")
    if (view.get("truncated")or view.get("entities_truncated")or
        (view.get("entities_total")or 0)>len(view.get("entities")or [])):
        raise ValueError("收货点快照有截断。")
    found=set()
    stock=0
    ids={}
    unique=set()
    for v in view.get("entities",[]):
        pt=tuple(v.get("pos",()))
        if pt not in points:continue
        accepted=("storage-tank",)if fluid else ("container","logistic-container","cargo-landing-pad")
        if v.get("type") not in accepted or v.get("ghost"):continue
        if v.get("force") not in (None,"player") or v.get("deconstruct") or v.get("upgrade_to"):
            raise ValueError("收货箱不属于当前阵营或正在改造。")
        if pt in found:raise ValueError("收货点快照包含重复实体。")
        if composite and v["observed_tick"]!=tick:raise ValueError("收货箱需要在同一采样刻有实测库存。")
        if v.get("summary"):raise ValueError("收货箱缺少库存详情，请单独观测。")
        inv=v.get("items")
        if inv is None and not fluid:raise ValueError("需要包含 items 的收货箱观测。")
        found.add(pt)
        unit=_identity(v.get("unit_number",v.get("unit")))
        if unit in unique:raise ValueError("重复的收货实体编号。")
        unique.add(unit)
        ids[pt]=(v.get("name"),unit)
        stock+=_tank(v,item) if fluid else _inventory(inv,item,grade)
    if len(found)!=len(points):raise ValueError("视野没有覆盖全部指定收货点。")
    return stock,ids


def _aboard(state,platform,item,quality,tick):
    import commission
    ship=commission._ship(state,platform)
    hub=ship.get("hub")or {}
    if not hub.get("unit") or "contents"not in hub or ship.get("deletion"):
        raise ValueError("平台枢纽不可用或缺少库存和实体编号。")
    stamps=[ob["t"]for ob in (state.get("world",state),ship,ship.get("drive")or {})if "t" in ob]
    if not stamps or any(t!=tick or type(t)is not int for t in stamps):
        raise ValueError("平台观测时间缺失或与样本游戏刻不符。")
    key=_identity(ship.get("index"))
    return _inventory(hub["contents"],item,quality),{key:("space-platform-hub",_identity(hub["unit"]))}


def batches(series,size):
    """A partial load carries over. Count each integer crossing only once."""
    start=series[0][0]
    initial=series[0][1]
    n=0
    partial=0
    when=[]
    ambiguous=False
    for u,v in zip(series,series[1:]):
        if v[1]<=u[1]:continue
        complete=int((v[1]-initial+1e-8)//size)
        if complete>n:
            when.append((u[0],v[0],complete-n))
            ambiguous|=complete>n+1
            n=complete
        if abs(v[1]-initial-n*size)>1e-7:partial+=1
    span=(when[-1][1]-when[0][1])if len(when)>1 else None
    per_min=3600*(n-1)/span if span and not ambiguous else None
    lower=3600*(n-1)/(when[-1][1]-when[0][0]) if per_min else None
    return dict(size=size,complete=n,remainder=round(max(0,series[-1][1]-initial-n*size),7),
                first_seconds=round((when[0][1]-start)/60,3)if when else None,
                partial_changes=partial,combined_readings=ambiguous,events=len(when),
                recent_events=[dict(tick=t,batches=c)for _,t,c in when[-20:]],
                batches_per_min=round(per_min,7)if per_min is not None else None,
                lower_batches_per_min=round(lower,7)if lower is not None else None)


def cadence(series):
    """All positive increments have the same size, and at least three full intervals were observed."""
    changes=[(u[0],v[0],v[1]-u[1])for u,v in zip(series,series[1:])if v[1]>u[1]]
    if len(changes)<4:return None
    size=changes[0][2]
    if any(abs(t[2]-size)>1e-6 for t in changes[1:]):return None
    first,last=changes[0],changes[-1]
    span=last[1]-first[1]
    count=len(changes)-1
    if max(v[1]-v[0]for v in changes)*count*4>span:return None
    intervals=[(b[1]-a[1])/60 for a,b in zip(changes,changes[1:])]
    n=size*count*3600
    return dict(events=len(changes),batch=size,intervals=count,min_seconds=round(min(intervals),3),
                max_seconds=round(max(intervals),3),mean_seconds=round(span/(60*count),3),
                per_min=round(n/span,7),lower_per_min=round(n/(last[1]-first[0]),7),
                upper_per_min=round(n/(last[0]-first[1]),7)if last[0]>first[1]else None)


def feed_balance(samples,start,mid,end,batch,needs,goal,issues,capacity):
    """Independent inlet counters cap estimates inflated by depleting stock."""
    if not isinstance(needs,dict) or not 1<=len(needs)<=64:
        raise ValueError("inputs_per_batch 需要列出每批消耗的各项原料数量。")
    normalized={}
    for item,value in needs.items():
        if not isinstance(item,str) or (item not in I.ITEMS and not plan.is_fluid(item)):
            raise ValueError("无法识别原料 "+str(item))
        normalized[item]=I.required(value,item,lo=1e-12,hi=1e12)
    needs=normalized
    samples=[dict(s)for s in samples]
    keys=set(needs)
    has_stock='buffers' in samples[0]
    limits={}
    if capacity is not None:
        if not isinstance(capacity,dict)or not has_stock or not set(capacity)<=keys:
            raise ValueError("buffer_capacity 需要对应原料库存。")
        limits={n:I.required(v,n,hi=1e15)for n,v in capacity.items()}
    for i,s in enumerate(samples):
        s['tick']=int(float(s["tick"]))
        for field in ('supplied','buffers'):
            if field=='buffers'and not has_stock and field not in s:continue
            if (field=='buffers'and not has_stock) or not isinstance(s.get(field),dict) or set(s[field])!=keys:
                raise ValueError("原料计数 supplied、可选库存 buffers 与 inputs_per_batch 须逐项对应。")
            s[field]={n:I.required(v,n,hi=1e15,allow_zero=True)for n,v in s[field].items()}
            for n,v in s[field].items():
                if field=='supplied'and i and v<samples[i-1][field][n]:
                    raise ValueError(n+" 累计供料计数回退，请从重置后重新采样。")
                if field=='buffers'and n in limits and v>limits[n]:raise ValueError(n+" 库存超过声明容量。")
                if field=='buffers'and i:
                    p=samples[i-1]
                    if v-p[field][n]>s['supplied'][n]-p['supplied'][n]+1e-6:
                        raise ValueError(n+" 库存增加量超过了同期累计供料，请补全入库计数。")
    rows={s["tick"]:s for s in samples}
    a,z=rows[start],rows[end]
    m=rows[mid]if mid is not None else a
    report=[]
    for n,qty in sorted(needs.items()):
        def rate(x,y):
            return (y['supplied'][n]-x['supplied'][n])*3600/(y['tick']-x['tick'])
        full=rate(a,z)
        recent=rate(m,z)
        limited=min(full,recent)*batch/qty
        delta=remaining=duration=None
        if has_stock:
            remaining=z['buffers'][n]
            delta=remaining-m['buffers'][n]
            if delta<0:duration=remaining*(z["tick"]-m["tick"])/(-delta*3600)
        wait=0
        full_pct=0
        empty_pct=0
        if has_stock:
            # Weight states by time, not by the number of times a UI happened
            # to poll the same stock level. A full destination can throttle
            # observed input while the source has plenty of spare capacity.
            for x,y in zip(samples,samples[1:]):
                if x["tick"]<m["tick"]:continue
                dt=y["tick"]-x["tick"]
                if x["buffers"][n]<=1e-7:wait+=dt
                if n in limits and x["buffers"][n]>=limits[n]-1e-7:full_pct+=dt
            empty_pct=round(100*wait/(z['tick']-m['tick']),3)
            full_pct=round(100*full_pct/(z['tick']-m['tick']),3)
        report.append(dict(item=n,units_per_batch=qty,per_min=round(full,7),recent_per_min=round(recent,7),
                           empty_pct=empty_pct if has_stock else None,full_pct=full_pct if n in limits else None,
                           capacity=limits.get(n),blocked_by_buffer=bool(full_pct>0 and not wait),
                           remaining=remaining,buffer_change=delta,minutes_at_drain=round(duration,3)if duration is not None else None,
                           supports_per_min=round(limited,7),required_per_min=goal*qty/batch if goal else None))
    slow=min(report,key=lambda v:v["supports_per_min"])
    if any(v["minutes_at_drain"]is not None for v in report):
        issues.append(I.issue("drawdown","后段有原料库存下降。剩余时间按这段净消耗估计，间歇补货时需复查。","warning"))
    candidates=[v for v in report if not v["blocked_by_buffer"] and
                (not has_stock or v["empty_pct"] or v["buffer_change"]<0)]
    starved=min(candidates,key=lambda v:v["supports_per_min"],default=None)
    if any(v["blocked_by_buffer"]for v in report):
        issues.append(I.issue("backpressure","后段有接收箱满载且未见空箱，入口流量可能受下游限制。优先复查见底或持续消耗库存的原料。","warning"))
    return dict(batch_size=batch,lowest_meter=slow["item"],limiting_item=starved["item"]if starved else None,
                supports_per_min=slow["supports_per_min"],materials=report)


def design(item,samples,*,planet="nauvis",sinks=None,quality="normal",exclusive=False,per_min=None,settle_seconds=0,
           batch_size=None,platform=None,inputs_per_batch=None,buffer_capacity=None,tanks=None):
    """Samples use an outlet counter, or stock with cumulative removals and unrelated deposits."""
    target=plan.ref.resolve(item)
    world=I.world(planet)
    if target not in I.ITEMS and not plan.is_fluid(target):raise ValueError("未知的收货物料 "+target)
    if quality not in I.QUALITY or (plan.is_fluid(target) and quality!="normal"):raise ValueError("收货品质无效。")
    if not isinstance(exclusive,bool):raise ValueError("exclusive 应明确表明收货点是否仅来自待测产线。")
    if not isinstance(samples,list)or not 2<=len(samples)<=10000:raise ValueError("需要 2 到 10000 个有 tick 的出口读数。")
    liquid=plan.is_fluid(target)
    if tanks is not None and (not liquid or not tanks or sinks is not None):
        raise ValueError("流体储罐请用 tanks 单独指定，固体收货箱使用 sinks。")
    if sinks and liquid:raise ValueError("请用 tanks 指定储罐中心坐标。")
    locations=tanks or sinks or []
    points={_position(t)for t in locations}
    if len(points)!=len(locations):raise ValueError("收货点重复。")
    goal=I.required(per_min,"per_min",hi=1e10)if per_min is not None else None
    settle=I.required(settle_seconds,"settle_seconds",hi=1e7,allow_zero=True)
    if platform is not None and (world!="space-platform" or points or plan.is_fluid(target)):
        raise ValueError("平台枢纽请指定 space-platform 及平台编号，与地面收货点分开。")
    batch=I.required(batch_size,"batch_size",integer=True,hi=1e9) if batch_size is not None else None
    observed=[]
    before=None
    form=None
    def amount(x):return I.required(x,"计数",hi=1e15,allow_zero=True)
    for s in samples:
        if s.get("planet",world)!=world or s.get("item",target)!=target or s.get("quality",quality)!=quality:
            raise ValueError("不同星球、物料或品质的读数不能合并。")
        kind=[k for k in ("received","stock","view","world") if k in s]
        if len(kind)!=1 or form and form!=kind[0]:raise ValueError("每个样本需统一选用 received、stock、view 或 world。")
        form=kind[0]
        if points and form!="view":raise ValueError("指定收货箱坐标时请提供 view 快照。")
        tick=I.required(s.get("tick"),"tick",hi=1e16,integer=True,allow_zero=True)
        if (form=="world")!=(platform is not None):
            raise ValueError("平台收货请提供 platform 以及每个样本的 world 快照。")
        if form=="world":
            stock,ids=_aboard(s["world"],platform,target,quality,tick)
            if before is not None and ids!=before:raise ValueError("平台或枢纽已更换，需重新采样。")
            before=ids
        elif form=="view":
            if s["view"].get("t",tick)!=tick:raise ValueError("视野观测时间与样本游戏刻不符。")
            if not points:raise ValueError("请用 sinks 标出要计入的收货箱中心。")
            stock,ids=_count(s["view"],points,target,quality,world,tick,fluid=liquid)
            if before is not None and ids!=before:raise ValueError("收货实体被替换，需要重新开始采样。")
            before=ids
        else:stock=amount(s[form])
        removed=amount(s.get("removed",0))
        added=amount(s.get("added",0))
        if form=="received" and (removed or added):raise ValueError("直接累计实收时不能再次叠加库存调整。")
        row=(tick,stock+removed-added,removed,added)
        if observed:
            last=observed[-1]
            if tick<=last[0]:raise ValueError("样本 tick 必须严格递增。")
            if any(row[i]<last[i]for i in (1,2,3)):
                raise ValueError("库存下降或计数器重置。请补齐累计取走量 removed、外部存入量 added 或从重置后重新采样。")
        observed.append(row)
    start=observed[0][0]+settle*60
    points_used=[x for x in observed if x[0]>=start]
    if len(points_used)<2:raise ValueError("排除预热期后还需要至少两个出口读数。")
    a,z=points_used[0],points_used[-1]
    minutes=(z[0]-a[0])/3600
    net=z[1]-a[1]
    avg=net/minutes
    segments=[dict(start=u[0],end=v[0],amount=round(v[1]-u[1],6),per_min=round(3600*(v[1]-u[1])/(v[0]-u[0]),6))
              for u,v in zip(points_used,points_used[1:])]
    issues=[]
    credit=0
    recent=None
    halves=[]
    if len(points_used)>2:
        mid=min(points_used[1:-1],key=lambda r:abs(2*r[0]-a[0]-z[0]))
        for u,v in ((a,mid),(mid,z)):
            halves.append((v[1]-u[1])*3600/(v[0]-u[0]))
        recent=halves[1]
    if not exclusive:
        issues.append(I.issue("shared","未确认收货点的产线归属，当前只报告库存变化，不抵扣扩建需求。","warning"))
    if not halves or min(mid[0]-a[0],z[0]-mid[0])<3600:
        issues.append(I.issue("window","建议预热后再观察两个至少各一分钟的窗口，低速或间歇物流需要更长。","warning"))
    elif exclusive:
        credit=min(halves)
        if credit<avg*.85:
            issues.append(I.issue("unstable","两个时间窗的交付量差异较大，按较低的一段核算可用产能。","warning"))
    cycle=cadence(points_used)
    lots=batches(points_used,batch) if batch else None
    if lots and lots['combined_readings']:
        issues.append(I.issue("sampling","一个采样间隔跨过多批，只统计完整批数，不推断单批到货时间。","warning"))
    supply=None
    if inputs_per_batch is not None:
        supply=feed_balance(samples,a[0],mid[0]if halves else None,z[0],batch or 1,inputs_per_batch,goal,issues,buffer_capacity)
        if supply['supports_per_min']+1e-7<credit:
            credit=supply["supports_per_min"]
            issues.append(I.issue("stock_credit","交付量超过了上游持续补给量，按供料折算上限抵扣产能。","warning",
                                  item=supply["lowest_meter"]))
    elif buffer_capacity is not None or any('supplied'in s or 'buffers'in s for s in samples):
        raise ValueError("提供原料计数时需要指定 inputs_per_batch。")
    target_hit=None if goal is None else credit+1e-7>=goal
    gap=startup_gap(observed,goal) if exclusive and goal is not None else None
    if tanks:
        issues.append(I.issue("tank_scope","只统计指定罐体的净流入。相连管道会均衡液位，需看整段变化并累计实际抽出和外部补入。","info"))
    steps=["只记录本次产线出口或专属收货箱。外部补入和人工取走必须分别累计，不能直接采用全图生产统计。",
           "覆盖预热、稳定运行和至少一次物流周期，检查成品箱是否满载、原料是否断供。"]
    if gap:steps.append("若开始观测时就要匀速交付，按完整记录估算成品储备。保守量按每段末尾才入库计算，缩短采样间隔可以减小误差。")
    if tanks:steps[0]="单独观察指定储液罐。只计入本线收货，记录连续累计抽出和另行补入的数量。"
    if supply:steps.append("原料计数从相同入口累计。根据每批用量和全程、后段两档补给量，取较低值限制可抵扣产能。")
    return dict(kind="measure",planet=world,item=target,quality=quality,exclusive=exclusive,source=form,
                first_tick=a[0],last_tick=z[0],minutes=round(minutes,5),samples_used=len(points_used),
                excluded=len(observed)-len(points_used),received=round(net,5),observed_per_min=round(avg,6),
                recent_per_min=round(recent,6)if recent is not None else None,windows=[round(v,6)for v in halves],cadence=cycle,batches=lots,
                input_balance=supply,credited_per_min=round(credit,6),per_min=goal,target_met=target_hit,intervals=segments,
                changes_per_min=round(avg-goal,6) if goal is not None else None,
                startup_gap=gap,tanks=[list(p)for p in sorted(points)]if tanks else [],
                sinks=[list(p)for p in sorted(points)]if not tanks else [],platform=next(iter(before))if platform is not None else None,
                verified_units=sorted(s[1]for s in (before or {}).values()),
                validation=I.validation(issues),steps=steps,
                notes=["按 3600 游戏刻计一分钟。扩建仅抵扣已声明为独立供货并覆盖两个有效窗口的较低交付量。"])
