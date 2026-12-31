"""Research schedule, pack origins and physical lab blocks."""
import math
import re
from collections import Counter

import cargo
import freshness
import industry as I
import yard

ORIGINS={
    "space-science-pack":"space-platform",
    "agricultural-science-pack":"gleba","metallurgic-science-pack":"vulcanus",
    "electromagnetic-science-pack":"fulgora","cryogenic-science-pack":"aquilo",
    "promethium-science-pack":"space-platform"}
PACKS=sorted({n for r in I.DATA["research"].values()for n,_ in r["ingredients"]})


def units(name,level=None):
    record=I.DATA['research'][name]
    if record.get("count"):
        return record["count"]
    if level is None:
        raise ValueError("可重复科技需要提供实际研究等级 level。")
    level=I.required(level,"level",integer=True,hi=1000)
    formula=record["count_formula"].replace(" ","")
    exp=re.fullmatch(r"([0-9.]+)\^\(?L(?:-([0-9]+))?\)?\*([0-9]+)",formula)
    linear=re.fullmatch(r"([0-9]+)\*\(L-([0-9]+)\)",formula)
    if exp:
        value=float(exp[1])**(level-int(exp[2]or 0))*int(exp[3])
    elif linear:
        value=int(linear[1])*(level-int(linear[2]))
    else:
        raise ValueError("暂不识别此研究公式")
    if value<1 or value>2**32-1:
        raise ValueError("指定等级超出游戏的有效研究量范围")
    return int(value)


def _block(name,n,packs,delivery,buffer):
    b=yard.Yard()
    w,h=I.geo.size(name)
    step=w+1
    for i in range(n):
        x=i*step
        b.add(name,x,0)
        if delivery=="bots":
            b.add("fast-inserter",x,-1,0)
            b.add("requester-chest",x,-2)
            if "agricultural-science-pack" in packs:
                b.add("fast-inserter",x+2,h,0,filters=["spoilage"])
                b.add("active-provider-chest",x+2,h+1)
        else:
            for j,item in enumerate(packs):
                far=j//2
                top=j%2==0
                arm="long-handed-inserter" if far else "inserter"
                b.add(arm,x+far,-1 if top else h,0 if top else 8)
    if delivery=="belt":
        for j,item in enumerate(packs):
            y=-2-j//2 if j%2==0 else h+1+j//2
            for x in range(-2,(n-1)*step+w):
                b.add("transport-belt",x,y,4)
            b.port("input",item,(-2,y),step=(-1,0),flow=4,note="每种科技包独立供料。")
    return b


def _requests(d,counts):
    if not d.get("blueprint"):return
    bp=yard.decode(d["blueprint"])
    filters=[dict(index=i+1,name=n,quality="normal",comparator="=",count=count) for i,(n,count) in enumerate(counts.items())]
    for e in bp["entities"]:
        if e["name"]=="requester-chest":
            e["request_filters"]=dict(sections=[dict(index=1,filters=filters)],trash_not_requested=True)
    for e in d["place"]:
        if e["item"]=="requester-chest":
            e["requests"]=counts
    d["blueprint"]=yard.encode(bp)


def design(technology="rocket-silo",units_per_min=10,*,planet="nauvis",lab="auto",level=None,
           delivery="auto",speed_bonus_pct=0,productivity_pct=0,buffer_seconds=60,researched=None,
           area=None,flow="south",origin=(0,0),supply=None,remaining_units=None,
           freshness_pct=100,age_seconds=0):
    world=I.world(planet)
    if technology not in I.tech.T:
        raise ValueError("找不到科技名称，请使用科技的内部名称。")
    known=I.research(researched)
    tech=I.tech.Tech(known)
    prior=I.tech.T[technology].get("prerequisites",[])
    locked=sorted(set(prior)-tech.researched)if known is not None else []
    issues=[]
    if locked:
        issues.append(I.issue("prerequisites","还有前置科技未完成。",required=locked))
    if technology not in I.DATA["research"]:
        return dict(kind="science",planet=world,technology=technology,trigger=I.tech.T[technology].get("trigger"),
                    steps=["这是事件触发科技，请满足解锁条件并重新读取已完成科技。"],
                    validation=I.validation(issues+[I.issue("trigger","该科技无需按科技包规划实验室。","info")]))
    data=I.DATA['research'][technology]
    needed=units(technology,level)
    if remaining_units is not None:
        needed=I.required(remaining_units,"remaining_units",hi=needed)
    target=I.required(units_per_min,"units_per_min",hi=100000)
    bonus=1+I.required(speed_bonus_pct,"speed_bonus_pct",hi=5000,allow_zero=True)/100
    productivity=1+I.required(productivity_pct,"productivity_pct",hi=5000,allow_zero=True)/100
    buffer=I.required(buffer_seconds,"buffer_seconds",hi=900)
    if lab=="auto":
        lab="biolab" if world=="nauvis" and tech.entity("biolab") else "lab"
    if lab not in ("lab","biolab") or (lab=="biolab" and world!="nauvis"):
        raise ValueError("生物实验室只能在新地星使用。")
    if world=="space-platform":
        raise ValueError("本方案需要行星上的实验室和供料网络。")
    info=I.EQUIPMENT[lab]
    drain=info.get("science_pack_drain_rate_percent",100)/100
    speed=info["researching_speed"]*bonus
    one=60*speed*productivity/data['time']
    demand=dict(data["ingredients"])
    per_unit={k:v*drain/productivity for k,v in demand.items()}
    packing=None
    if freshness.AG in per_unit:
        packing=freshness.window(freshness.AG,freshness_pct,age_seconds)
        if packing["expired"]:raise ValueError("预计使用前农业科技包已变质，请缩短等待或改用更新鲜的批次。")
        per_unit[freshness.AG]*=packing["consumption_factor"]
    elif freshness_pct!=100 or age_seconds!=0:
        raise ValueError("该科技不使用农业科技包。")
    raw={k:v*target for k,v in per_unit.items()}
    achieved=target
    for name,limit in (supply or {}).items():
        k=I.plan.ref.resolve(name)
        if k not in demand:
            raise ValueError(f"本研究不使用 {k}")
        achieved=min(achieved,I.required(limit,name,allow_zero=True)/per_unit[k])
    if achieved<target:
        issues.append(I.issue("science_supply","按最稀缺的科技包下调研究速度。","warning" if achieved>0 else "error",
                              requested_per_min=target,available_per_min=achieved))
    count=max(1,math.ceil(achieved/one-1e-9))
    copies=math.ceil(count/8)
    size=math.ceil(count/copies)
    if delivery=="auto":
        delivery="bots" if len(demand)>4 or ("agricultural-science-pack" in demand and tech.entity("requester-chest")) else "belt"
    if delivery not in ("bots","belt") or delivery=="belt" and len(demand)>4:
        raise ValueError("单排输送带方案最多四种科技包，更多种类可使用物流机器人。")
    total_arm=one*sum(per_unit.values())/60
    if delivery=="bots" and total_arm>2.25:
        issues.append(I.issue("arm","单只快速机械臂可能无法承担加速后的全部补货。","warning"))
    if delivery=="belt" and one*max(per_unit.values())/60>.8:
        issues.append(I.issue("arm","普通机械臂的预估补货速度偏低，请实测或改用物流补货。","warning"))
    doses={k:max(1,math.ceil(one*v*buffer/60)) for k,v in per_unit.items()}
    if delivery=="bots" and sum(math.ceil(v/I.ITEMS[k]['stack'])for k,v in doses.items())>48:
        issues.append(I.issue("buffer","单箱请求量超过容量，请降低 buffer_seconds。"))
    b=_block(lab,size,demand,delivery,doses)
    d=b.finish("科研 · "+technology,world,known,origin,area,flow=flow,auto_heat=world=="aquilo")
    if delivery=="bots":
        _requests(d,doses)
    issues+=d['validation']['issues']
    if copies>1 and area is not None:
        issues.append(I.issue("repeat_region","指定区域目前仅定位第一组实验室。","warning",remaining=copies-1))
    packs={k:round(v*achieved,7)for k,v in per_unit.items()}
    origins={k:ORIGINS.get(k,"nauvis")for k in packs}
    shipping={}
    steps=["核对前置科技、研究等级与速度加成。","先把每一种科技包送到实验室，再切换研究并记录进度。"]
    if delivery=="bots":
        steps.insert(1,"把请求箱纳入同一物流网络，并检查机器人、充电和科技包供应。")
    if "agricultural-science-pack" in packs:
        issues.append(I.issue("freshness",f"农业科技包使用时按 {packing['at_use_pct']:.3g}% 新鲜度，消耗按满新鲜度的 {packing['consumption_factor']:.3g} 倍估算。请计入生产、装货、航行、排队、缓存和实验室消耗时间。","warning"))
        if packing['remaining_seconds']<buffer:
            issues.append(I.issue("expiry","预计剩余保质期短于补货缓冲，请缩短补货周期。","warning"))
    for w in set(origins.values())-{world,"space-platform"}:
        shipping[w]=cargo.rates({k:v for k,v in packs.items()if origins[k]==w})
    if known is not None and technology in tech.researched and "count_formula" not in data:
        issues.append(I.issue("completed","这项非重复科技已完成。","warning"))
    return dict(kind="science",planet=world,technology=technology,lab=lab,labs=size*copies,copies=copies,
                min_labs=count,lab_units_per_min=one,achievable_units_per_min=round(achieved,6),
                total_units=needed,seconds_per_unit=data['time'],estimated_minutes=round(needed/achieved,5)if achieved else None,
                pack_drain=drain,required_per_min=raw,packs_per_min=packs,freshness=packing,
                batch={k:math.ceil(v*needed-1e-9)for k,v in per_unit.items()},origins=origins,interplanetary=shipping,
                supply_jobs=[dict(kind="line",planet=w,item=k,per_min=v) for k,v in packs.items() if v and
                             (w:=origins[k]) and k!="promethium-science-pack"]+
                            ([dict(kind="flight",mission="promethium",requires=["turn_km"])]if "promethium-science-pack" in packs else []),
                delivery=delivery,requests_per_lab=doses if delivery=="bots" else {},
                total_materials={k:v*copies for k,v in d["materials"].items()},
                peak_mw=round(I.power_draw(d["place"])["peak_mw"]*copies,6),steps=steps,
                notes=["科技包制造和运输单独排产，按推荐产地拆单。加成需以存档实际研究和已安装模组为准。",
                       "实验室满速潜力按设备计算，研究时间按给定的持续科技包供应计算。"],
                design=d,validation=I.validation(issues))
