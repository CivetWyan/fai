"""Evaluate a player-owned platform's live telemetry against a proposed route.
No remote calls, no schedule mutations and no automatic clearance for travel.
"""
from collections import Counter
import math
import cargo
import industry as I


def _ship(state,platform):
    if not isinstance(state,dict):raise ValueError("请提供 faiDo 的 world 或 state.world 快照。")
    world=state.get("world",state)
    candidates=world.get("platforms")or []
    if not isinstance(candidates,list):raise ValueError("platforms 应为平台列表。")
    choices=[q for q in candidates if platform is None or
             isinstance(platform,str)and platform==q.get("name")or
             type(platform)is int and platform==q.get("index")]
    if len(choices)!=1:raise ValueError("平台未找到或不唯一，请明确 platform 索引。")
    return choices[0]


def _observe(s):
    drive=s.get("drive")or {}
    tick=drive.get("t",s.get("t"))
    if tick is None:raise ValueError("缺少平台当次观测的游戏刻。")
    t=I.required(tick,"t",integer=True,hi=1e16,allow_zero=True)
    dist=I.required(s.get("distance")or 0,"distance",hi=1e12,allow_zero=True)
    speed=I.required(s.get("speed")or 0,"speed",lo=-1e7,allow_zero=True)
    return dict(t=t,index=s.get("index"),surface=s.get("surface"),name=s.get("name"),
                state=s.get("state"),location=s.get("location"),connection=s.get("connection"),
                speed=speed,distance=dist)


def _check_drive(d):
    integer=lambda k:I.required(d.get(k),k,integer=True,allow_zero=True,hi=1e8)
    total=integer("total")
    pairs=integer("paired")
    if pairs>total:raise ValueError("推进器就绪数超过总数。")
    rows=d.get("pairs")or []
    if len(rows)>total or (not d.get("truncated")and len(rows)!=total):raise ValueError("推进器明细与数量不符。")
    f=I.required(d.get("fuel"),"fuel",hi=1e12,allow_zero=True)
    o=I.required(d.get("oxidizer"),"oxidizer",hi=1e12,allow_zero=True)
    waiting=[]
    positions=set()
    complete=0
    seen=[0,0]
    for row in rows:
        pt,a,b,*_=row
        if len(pt)!=2 or tuple(pt)in positions:raise ValueError("推进器位置不完整或重复。")
        positions.add(tuple(pt))
        a,b=[I.required(v,"fluid",allow_zero=True)for v in (a,b)]
        seen[0]+=a
        seen[1]+=b
        if a>=.01 and b>=.01:complete+=1
        else:waiting.append(dict(at=pt,fuel=a,oxidizer=b))
    if not complete<=pairs<=complete+total-len(rows) or seen[0]>f+.01*(total+1) or seen[1]>o+.01*(total+1):
        raise ValueError("推进液明细与汇总不符，请重新观测。")
    return dict(paired=pairs,total=total,unpaired=waiting,fuel=f,oxidizer=o,ghosts=integer("ghosts"),
                damaged=integer("damaged"),truncated=bool(d.get("truncated")))


def _thermal(d,manifest,add):
    expected=Counter()
    for v in manifest:expected[v["item"]]+=v["count"]
    obs=d.get("thermal")
    want=expected["fusion-reactor"]
    if not obs:
        if want:add("observe","缺少聚变堆和发电机的冷却剂、等离子体读数。")
        return None
    t={k:I.required(obs.get(k),k,hi=1e12,allow_zero=True,integer=k in ("reactors","generators","operating","nuclear"))
       for k in ("reactors","generators","operating","nuclear","cold","hot","plasma","max_c")}
    if t["operating"]>t["reactors"]:raise ValueError("运行中的聚变堆数量超过总数。")
    actual=[t[k] for k in ("reactors","generators","nuclear")]
    if actual!=[want,expected["fusion-generator"],expected["nuclear-reactor"]]:
        add("hull","实际反应堆或发电机数量与施工清单不一致。")
    t["charged"]=t["cold"]+t["hot"]+t["plasma"]>0
    t["statuses"]=obs.get("statuses")or {}
    if want:
        if not t["charged"]:
            add("coolant","设备内没有检测到氟酮或等离子体。检查倒桶、初装供电与管网。")
        elif not t["plasma"] and not t["operating"]:
            add("startup","已检测到氟酮，尚未发现运行中的聚变堆或等离子体。核对负载、电力和燃料后再次取样。")
    return t

def _stock(hub,required,reserve,unloaded=()):
    counts=Counter()
    clipped="contents"not in hub
    for item in hub.get("contents",[]):
        if not isinstance(item,(tuple,list))or len(item)<2:raise ValueError("枢纽物品清单格式不符。")
        if item[0]=="...":
            clipped=True
            continue
        counts[item[0],item[2]if len(item)>2 else "normal"]+=I.required(item[1],"count",integer=True,allow_zero=True,hi=1e9)
    want=Counter()
    for load in required:
        for v in load["items"]:want[v['item'],v['quality']]+=v["count"]*load["copies"]
    for v in unloaded:
        k=v['item'],v['quality']
        want[k]=max(0,want[k]-v['count'])
    for v in cargo.manifest(reserve):want[v['item'],v['quality']]+=v["count"]
    missing=[dict(item=k,quality=g,count=n-counts[k,g])for (k,g),n in sorted(want.items())if counts[k,g]<n]
    return missing,clipped


def _progress(v,leg,previous):
    if not v["connection"]or not leg:return None
    pair=next((r for r in I.DATA["routes"]if {r["start"],r["end"]}=={leg["start"],leg["end"]}),None)
    if not pair or v["connection"]!="-".join((pair["start"],pair["end"])):return None
    def at(row):
        d=I.required(row["distance"],"distance",allow_zero=True,hi=1)
        directed=(d if leg["start"]==pair["start"]else 1-d)*pair["km"]
        if leg.get("partial")and leg["start"]=="shattered-planet":
            # The reverse leg starts at the requested turning distance, not
            # at the far end of the four-million-kilometre connection.
            return leg["km"]-d*pair["km"]
        return directed
    km=at(v)
    r=dict(km=round(km,3),remaining_km=round(max(0,leg["km"]-km),3),leg_km=leg["km"])
    if not previous or previous["connection"]!=v["connection"]:return r
    # Each snapshot is rounded. Require both elapsed time and a visible
    # change in location before estimating speed over the sampling window.
    seconds=(v["t"]-previous["t"])/60
    if seconds<5:return r
    delta=km-at(previous)
    r.update(seconds=round(seconds,2),delta_km=round(delta,3),mean_km_s=round(delta/seconds,3))
    if delta>0:r["estimate_s"]=math.ceil(r["remaining_km"]*seconds/delta)
    return r


def design(target,state,*,platform=None,leg=1,previous=None,expected_blueprint=None,
           reserve=None,spare_slots=0,now_tick=None,max_age=600,minimum_propellant=None):
    """Read a single directed leg. The caller advances the one-based cursor after each receipt."""
    import projects
    if not isinstance(target,dict) or target.get("kind")!="flight" or "state"in target:
        raise ValueError("请提供固定的 flight 目标。")
    q=projects.plan(dict(target,include_blueprint=True,output="full"))
    if not q["validation"]["ok"]or not q.get("blueprint_sha256"):raise ValueError("原平台项目未通过规划检查。")
    if expected_blueprint and expected_blueprint!=q["blueprint_sha256"]:raise ValueError("参考平台蓝图已经变化，请核对版本。")
    stages=q["route"]["legs"]
    i=I.required(leg,"leg",integer=True,hi=max(1,len(stages)))
    route=stages[i-1] if stages else None
    ship=_ship(state,platform)
    obs=_observe(ship)
    world=q["route"]["stops"][0] if not route else route["start"]
    issues=[]
    findings=[]
    def add(stage,message,**extra):
        findings.append(dict(stage=stage,message=message,**extra))
    old=None
    old_drive=None
    if previous is not None:
        prior=_ship(previous,obs["index"]if obs["index"]is not None else platform)
        old=_observe(prior)
        if prior.get("drive"):old_drive=_check_drive(prior["drive"])
        if (old["index"],old["name"],old["surface"])!=(obs["index"],obs["name"],obs["surface"]) or old['t']>=obs['t']:
            raise ValueError("前后快照必须来自同一平台，且游戏刻严格递增。")
    if now_tick is not None:
        age=I.required(now_tick,"now_tick",integer=True,hi=1e16,allow_zero=True)-obs["t"]
        limit=I.required(max_age,"max_age",hi=1e10,integer=True,allow_zero=True)
        if not 0<=age<=limit:add("observe","当前快照与指定游戏刻不一致或已过期。",age=age)
    if ship.get("deletion"):add("deletion","平台已进入删除倒计时，请停止该任务。")
    if not ship.get("hub"):add("observe","缺少枢纽库存和仓位数据。")
    if "damaged_tiles"not in ship:add("observe","缺少受损地板数量。")
    elif ship["damaged_tiles"]:add("repair","发现受损地板。",tiles=ship["damaged_tiles"])
    if ship.get("weight")!=q["starter"]["weight_kg"]:
        add("hull","平台重量与施工副本不符，核对地板、枢纽和残留虚影。",expected=q["starter"]["weight_kg"],actual=ship.get("weight"))
    drive=None
    target_count=sum(e["count"]for e in q["manifest"]if e["item"]=="thruster")
    if not ship.get("drive"):add("observe","需要更新平台视野，缺少逐台推进器的读数。")
    else:
        drive=_check_drive(ship['drive'])
        if drive["ghosts"]:add("construction","还有未建成的实体或地板虚影。",count=drive["ghosts"])
        if drive["damaged"]:add("repair","推进器仍有损伤。",count=drive["damaged"])
        if target_count!=drive["total"] or ship.get("thrusters",drive["total"])!=drive["total"]:
            add("hull","实际推进器数量与设计清单不一致。",expected=target_count,actual=drive["total"])
    thermal=_thermal(ship.get("drive")or {},q["manifest"],add)
    budget=None
    if minimum_propellant is not None and not route:
        raise ValueError("驻留方案无需指定出航储量。")
    threshold=I.required(minimum_propellant,"minimum_propellant",hi=1e9,allow_zero=True)if minimum_propellant is not None else None
    if drive and route and q["propulsion"]:
        engine=q['propulsion']
        rate=engine["per_fluid_per_second"]
        fuel=min(drive["fuel"],drive["oxidizer"])
        seconds=route["km"]/q["route"]["assumed_speed_km_s"] if q["route"].get("assumed_speed_km_s")else None
        budget=dict(limiting="fuel" if drive["fuel"]<=drive["oxidizer"]else "oxidizer",
                    min_stock=fuel,requested_reserve=threshold,
                    reserve_met=fuel>=threshold if threshold is not None else None,
                    fill_pct=engine["fill_pct"],per_fluid_per_second=rate,seconds_at_setting=round(fuel/rate,3),
                    leg_seconds=round(seconds,3)if seconds is not None else None,
                    needed_without_production=math.ceil(rate*seconds)if seconds is not None else None,
                    covers_without_production=fuel>=rate*seconds if seconds is not None else None)
    progress=_progress(obs,route,old)
    balance=None
    if old_drive and drive and old_drive["total"]==drive["total"]:
        elapsed=(obs["t"]-old["t"])/60
        changes={k:round(drive[k]-old_drive[k],3)for k in ("fuel","oxidizer")}
        balance=dict(delta=changes,seconds=round(elapsed,3),
                     per_second={k:round(n/elapsed,5)for k,n in changes.items()},
                     min_change=round(min(drive["fuel"],drive["oxidizer"])-min(old_drive["fuel"],old_drive["oxidizer"]),3))
    location=obs["location"]
    arriving_edge=bool(route and route["partial"]and route["end"]=="solar-system-edge")
    arrived=bool(route and (not route["partial"]or arriving_edge)and location==route["end"])
    travel=bool(progress is not None and not arrived)
    if not arrived and not travel and world!=location:
        add("route","所在轨道或航段与指定任务不符，请核对航点顺序。",expected=world)
    if travel and arriving_edge and progress["km"]<0:
        add("overshoot","已在折返点以外，请按实际距边缘里程重新核对返程时间和补给。")
    if travel and route["partial"]and not arriving_edge and progress["km"]>=route["km"]:
        add("turn","已达到计划折返点，核对实际任务和回程补给。")
    if travel and progress.get("delta_km",1)<=0 and progress.get("seconds",0)>=30:
        if balance and min(balance["delta"].values())>1:
            add("refill","平台暂无正向进展，两种推进液的库存都在上升。核对航点和补给条件，再观察能否自行恢复前进。")
        elif drive and min(drive["fuel"],drive["oxidizer"])<.1:
            add("drift","连续观测未能确认向目标前进，至少一种推进液接近耗尽。先检查采集、制水与推进液生产。")
        else:add("drift","连续观测未能确认向目标前进，核对实际方向和速度。")
    if route and not arrived and drive and drive["total"]:
        if drive["paired"]<drive["total"]:
            if min(drive["fuel"],drive["oxidizer"])<.01:
                add("propellant","至少一种推进液尚未进入储罐或推进器，先核对生产与供给。")
            elif not drive["paired"]:
                add("distribution","两种推进液都有库存，但没有一台推进器同时具备两种液体。请核对管网、泵和出发条件。")
            else:add("distribution","部分推进器未同时读到两种液体。检查各支路和控制条件。")
    if budget and budget["reserve_met"]is False and not arrived:
        add("reserve","至少一种推进液低于本航段要求的库存。",minimum=threshold,stock=budget["min_stock"])
    hub=ship.get("hub")or {}
    required=q["payload"]["loads"] if not arrived else []
    if reserve is None:
        reserve={k:1 for k in q["metrics"]["commissioning_supplies"]}
        if thermal and thermal["charged"]:reserve.pop("fluoroketone-cold-barrel",None)
    drop=q.get("drop")or {}
    # A request for an outward delivery must not be repeated on an empty return.
    past_drop=any(segment["end"]==drop.get("planet")and not segment["partial"]for segment in stages[:i-1])
    missing,clipped=_stock(hub,required,reserve,drop.get("requests",[])if past_drop else ())
    receiving=None
    if hub.get("slots")and ("contents"in hub or "empty_slots"in hub):
        delivery=cargo.pack(missing)
        receiving=cargo.receive(delivery["loads"],hub,spare_slots)
        if receiving["shortage"]:add("capacity","装入缺少的货物与储备后，枢纽剩余格数不足。",shortage=receiving["shortage"])
    elif hub:add("observe","缺少已连接货舱的实际仓位。")
    if missing:
        if clipped:add("observe","枢纽清单不完整，无法判断缺货数量。")
        else:add("supplies","在枢纽核对待运货物与开机储备。已消耗或装入设备的物品按未在库处理。")
    if not findings:
        if arrived:add("arrived","已在目标轨道。核对实际卸货和船体后再推进航段。")
        elif travel:add("transit","平台处于指定航段。继续记录里程、物流和到货。")
        elif not route:add("station","驻留位置匹配。按地面实收和平台库存变化验收。")
        else:add("review","基础观测已满足。核对电力、运行消耗、航程与完整船体。")
    head=findings[0]
    if head['stage'] not in ("arrived","transit","station","review"):
        issues.append(I.issue(head["stage"],head['message'],"warning"))
    if budget and not arrived and budget["covers_without_production"] is False:
        issues.append(I.issue("endurance","在指定充盈度下持续推进的库存小于整段所需，须核对途中补产与限流。","warning"))
    restricted=not q["metrics"]["automatic_candidate"]
    if restricted:
        why="这艘船仅用于单独试验，不能自动排入运输任务。请核对受损航段、设备兼容性和启动条件。"
        add("trial",why)
        issues.append(I.issue("trial",why,"warning"))
        if head["stage"]=="review":head["message"]=why
    return dict(kind="commission",trial_only=restricted,balance=balance,endurance=budget,past_drop=past_drop,planet="space-platform",platform=obs,leg=i,segment=route,
                stage=head["stage"],action=head["message"],findings=findings,arrived=arrived,progress=progress,
                propulsion=drive,thermal=thermal,receiving=receiving,missing=missing,clipped=clipped,mission=q["mission"],
                original_sha256=q["blueprint_sha256"],departure_authorized=False,validation=I.validation(issues),
                steps=[head["message"]],notes=["每次只核对指定的一段航程。轨道位置和平台质量无法证明每个实体均按原图建成。",
                    "推进液汇总只含储罐和推进器。每台都有两种液体只表明通路有供料。未指定备件余量时每种仅核对一件。已观察到热循环工质时不再要求额外的冷氟酮桶。",
                    "到达目标轨道和完成货物交付分别验收。此接口只读，不会修改航线或放行。"])
