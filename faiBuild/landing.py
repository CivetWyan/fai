"""One planetary receiving pad. A drop request is an inventory target, not an hourly guarantee."""
import math

import cargo
import industry as I
import yard

BASE=80
BAY=I.EQUIPMENT['cargo-bay']['inventory_size_bonus']


def filters(items):
    return dict(sections=[dict(index=1,filters=[dict(index=i,name=v['item'],quality=v['quality'],
        comparator="=",count=v["count"]) for i,v in enumerate(items,1)])],request_from_buffers=True)


def design(requests,*,planet="fulgora",spare_slots=8,researched=None,existing_slots=None,
           origin=(0,0),area=None,flow="south",unload=None):
    world=I.world(planet)
    if world=='space-platform':raise ValueError("货物着陆舱只能放在地面。")
    goods=cargo.manifest(requests)
    if not goods:raise ValueError("需要至少一种地面接收物品。")
    if len(goods)>100:raise ValueError("单组请求范围过大，请分批设置。")
    issues=[]
    for v in goods:
        if not cargo.max_units(v['item']):
            issues.append(I.issue('cargo','无法接收这种物品。',item=v['item']))
    slots=cargo.usage(goods)[1]
    spare=I.required(spare_slots,"spare_slots",hi=2000,integer=True,allow_zero=True)
    needed=slots+spare
    observed=I.required(existing_slots,"existing_slots",hi=100000,integer=True)if existing_slots is not None else None
    count=math.ceil(max(0,needed-(observed or BASE))/BAY)
    outputs=[]
    if unload is not None:
        if observed is not None:raise ValueError("复用着陆舱时需要现场接口坐标，不能直接附加新出货臂。")
        if not isinstance(unload,(tuple,list))or not 1<=len(unload)<=4:raise ValueError("请指定 1 至 4 种需要自动卸货的物品。")
        available={v["item"]for v in goods if v["quality"]=="normal"}
        for item in unload:
            k=I.plan.ref.resolve(item)
            if k in outputs or k not in available:raise ValueError("自动卸货须对应唯一的普通品质请求。")
            outputs.append(k)
    spec=filters(goods)
    steps=["检查当前星球是否已有着陆舱，每个地表只使用一个。",
           "确认平台停稳、已开启投放且枢纽有可供货物，保留地面卸货余量。",
           "设置地面最低库存，连续观测枢纽库存、入舱实收及地面消耗。"]
    if world=="fulgora":
        steps.insert(1,"先确认着陆舱、扩展仓和卸货区均在避雷覆盖下，再接入请求。")
    d={}
    capacity=(observed or BASE)+count*BAY
    if observed is not None:
        if count:
            issues.append(I.issue("capacity","现有容量不足，按清单扩建已连接的扩展仓后再启用需求。","warning",bays=count))
        issues.append(I.issue("existing","复用现有着陆舱。合并新旧需求后需复核各自占用的格数。","info"))
    elif count>64:
        issues.append(I.issue("capacity","接收规模过大，建议分批接收并持续卸货。"))
    else:
        b=yard.Yard()
        b.add("cargo-landing-pad",0,0)
        # Keep the south face free for unloading. Every bay shares an
        # entire edge with the pad or the next-nearest connected bay.
        for i in range(count):
            j=i%6
            u=4*(i//6)
            x,y=[(0,-4-u),(4,-4-u),(-4-u,0),(-4-u,4),(8+u,0),(8+u,4)][j]
            b.add('cargo-bay',x,y)
        if world=="fulgora" and not count:
            b.add("lightning-rod",9,4)
        if outputs:
            b.forbid=set()
            for x,name in zip((1,3,5,7),outputs):
                b.add("bulk-inserter",x,8,0,filters=[name])
                for y in range(9,13):b.add("transport-belt",x,y,8)
                b.forbid.update(((x,13),(x,14)))
                b.port("output",name,(x,12),flow=8,note="专用卸货带。保持下游流通，统计独立出口实收。")
            steps.append("接通卸货机械臂和每条独立出口。对照地面实收、着陆舱和枢纽空位变化。")
        d=b.finish("cargo-landing-pad",world,I.research(researched),origin,area,flow=flow,
                   auto_heat=bool(outputs and world=='aquilo'))
        issues+=d["validation"]["issues"]
        if d.get("blueprint"):
            bp=yard.decode(d["blueprint"])
            next(e for e in bp['entities']if e['name']=='cargo-landing-pad')['request_filters']=spec
            next(e for e in d['place']if e['item']=='cargo-landing-pad')['request_filters']=spec
            d["blueprint"]=yard.encode(bp)
    return dict(kind='landing',planet=world,requests=goods,unload=outputs,request_filters=spec,required_slots=slots,spare_slots=spare,
                uses_existing=observed is not None,bays=count,capacity=capacity,validation=I.validation(issues),design=d,
                total_materials=({"cargo-bay":count}if count else {}) if observed is not None else d.get("materials",{}),
                notes=["按普通品质核算。需求量是接收站库存下限，持续供货还需要枢纽实际产出或外部补给。"],
                steps=steps,references=["https://wiki.factorio.com/Cargo_landing_pad"])
