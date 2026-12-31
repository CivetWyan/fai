"""Read an active freight order at three locations. Never perform a write.

The active request and section are different switches. An acknowledged
launch is separate from a hub receipt or a landing receipt.
"""
import cargo
import commission
import industry as I
import throughput


def _tick(v):
    return I.required(v,"tick",integer=True,allow_zero=True,hi=1e16)


def _view(raw,planet,kind,ids,now,age):
    if raw is None:return [],"没有现场观测"
    view=raw.get("view",raw)
    if view.get("surface")!=planet:raise ValueError("物流端点不在指定星球。")
    if not 0<=now-_tick(view.get("t"))<=age:return [],"现场快照已过期或时间顺序错误"
    rows=view.get("entities")or []
    if not isinstance(rows,list)or view.get("truncated")or view.get("entities_truncated")or view.get("entities_total",0)>len(rows):
        return [],"观测范围内的实体没有列全"
    found={}
    for row in rows:
        if row.get("type")!=kind or row.get("ghost"):continue
        key=throughput._identity(row.get('unit'))
        if ids and key not in ids:continue
        if row.get("force")not in (None,"player") or row.get("upgrade_to")or row.get("deconstruct"):
            return [],"物流端点不属于当前阵营或正在改造"
        if key in found:raise ValueError("观测中有重复的物流端点。")
        found[key]=row
    if not found or ids and set(found)!=set(ids):return [],"没有找到指定的物流端点"
    return list(found.values()),None


def _requests(entity,orders,label,find):
    expected={x["item"]:x for x in orders}
    raw=entity.get("requests"if label=="hub"else "request_sections")
    caption="平台枢纽"if label=="hub"else"着陆舱"
    loc=dict(source=label,unit=entity.get("unit"))
    if raw=={}:raw=[]
    if not isinstance(raw,list)or entity.get("requests_truncated",True)or type(entity.get("requests_enabled")) is not bool:
        find("observe",caption+"需要完整的物流分组和开关快照。",**loc)
        return []
    if not entity["requests_enabled"]:find("disabled",caption+"的物流请求未开启。",**loc)
    found={k:[]for k in expected}
    sections=set()
    for group in raw:
        idx=throughput._identity(group.get("index"))
        if idx in sections:raise ValueError("请求分组编号重复。")
        sections.add(idx)
        filters=group.get("filters")
        if filters=={}:filters=[]
        if not isinstance(filters,list):raise ValueError("请求分组缺少完整内容。")
        for row in filters:
            name=row.get("name")
            if name not in expected or row.get("quality","normal")!="normal":continue
            if row.get("type","item")!="item"or row.get("comparator","=")!="=":continue
            found[name].append((group,row))
    checked=[]
    for name,want in expected.items():
        detail=dict(item=name,**loc)
        matches=found[name]
        if not matches:
            find("request",caption+"没有对应的普通品质请求。",expected=want,**detail)
            continue
        if len(matches)!=1:
            find("duplicate",caption+"有多个对应分组，原有用途需单独核对。",**detail)
            continue
        sec,current=matches[0]
        detail.update(section=sec["index"],slot=current.get("slot"))
        amount=I.required(current.get("min",0),"min",allow_zero=True,integer=True,hi=2**32)
        observed=dict(count=amount,min_delivery=current.get('min_delivery'),import_from=current.get('import_from'))
        checked.append(dict(**detail,expected=want,observed=observed,active=sec.get('active')))
        if sec.get("multiplier",1)!=1:find("multiplier",caption+"的物流组有额外倍率，须核对生效数量。",**detail)
        if sec.get("active")is not True:
            # Never turn on a named/shared group or one containing someone
            # else's orders. Return a suggested action only for an exact match.
            suggestion=None
            if (sec.get('active')is False and sec.get("manual")is True and not sec.get("group")
                and len(sec["filters"])==1 and sec.get("multiplier",1)==1 and amount==want["count"]
                and current.get("max")is None and entity["requests_enabled"]
                and entity.get("unit") and all(want.get(k)==observed[k]for k in ("min_delivery","import_from"))):
                suggestion=dict(cmd="do",args=dict(name="set_request_section_active",args=dict(entity=entity["unit"],section=sec["index"],active=True)))
            find("inactive",caption+"对应的物流请求分组未启用。先核对分组内容，再启用并重新观测。",
                 suggestion=suggestion,**detail)
        if amount!=want["count"]or current.get("max")is not None:
            find("quantity",caption+"的请求量或上限与本班次不同。",expected=want["count"],actual=amount,**detail)
        if label=="hub":
            if current.get("import_from")!=want.get("import_from"):
                find("origin","枢纽请求的起运星与本次货单不一致。",expected=want["import_from"],**detail)
            if current.get("min_delivery")!=want.get("min_delivery"):
                find("minimum","最小发货量与本次货单不一致，部分装运可能等待凑整。",expected=want["min_delivery"],**detail)
    return checked


def _storage_change(previous,ship,fre,elapsed):
    """Compare like stages, excluding the slots occupied by the manifest itself."""
    hub=ship.get("hub")or {}
    other=previous.get("hub")or {}
    if not hub.get("unit") or hub["unit"]!=other.get("unit"):
        raise ValueError("两次观测的枢纽不同，需要重建观测基线。")
    if not hub.get("slots")or other.get("slots")!=hub.get("slots"):return None
    def snapshot(h):
        if "empty_slots"not in h or "contents"not in h:return None
        v=cargo.receive([],h)
        if not v["compact_stacks"]:return None
        rows={}
        manifest=0
        for row in h["contents"]:
            name,n=row[:2]
            grade=row[2] if len(row)>2 else "normal"
            slots=(n+I.ITEMS[name]["stack"]-1)//I.ITEMS[name]["stack"]
            if grade=="normal"and name in fre["per_trip"]:manifest+=slots
            else:rows[name,grade]=(n,slots)
        return v["empty_slots"]+manifest,rows
    a,z=snapshot(other),snapshot(hub)
    if not a or not z:return None
    available=z[0]-fre["cargo_slots"]-fre["spare_slots"]
    growth=[]
    for (item,grade),(count,slots) in z[1].items():
        old,was=a[1].get((item,grade),(0,0))
        if slots>was:
            growth.append(dict(item=item,quality=grade,delta=count-old,extra_slots=slots-was,count=count))
    growth.sort(key=lambda v:(-v["extra_slots"],v['item']))
    change=a[0]-z[0]
    return dict(start_free=other["empty_slots"],end_free=hub["empty_slots"],net_slots_used=change,
                seconds=round(elapsed/60,2),full_load_spare=available,largest_increases=growth[:8],
                same_orbit=bool(previous.get('location')and previous.get('location')==ship.get('location')),
                note="已剔除货单本身所占格数。按同一枢纽的两次库存比较，工作缓冲、未卸副产物和其他来货都会影响结果。")


def _receipt(target,landing,receipts,now,age,since,find):
    if receipts is None:return {}
    if not isinstance(receipts,dict)or set(receipts)-set(target["per_trip"]):
        raise ValueError("请按本次物料分别提供着陆舱收货快照。")
    if since is None:raise ValueError("验收当班收货时请指定去程装货前的 cycle_tick。")
    since=_tick(since)
    reports={}
    for name,n in target["per_trip"].items():
        if name not in receipts:continue
        data=receipts[name]
        checked=throughput.design(name,data["samples"],planet=target['end'],batch_size=n,
                                  exclusive=data.get("exclusive",False),sinks=[landing["pos"]])
        if checked['verified_units']!=[landing["unit"]]:raise ValueError("着陆舱已更换，请重新计量。")
        if not since<=checked["first_tick"]<checked["last_tick"]<=now or now-checked["last_tick"]>age:
            raise ValueError("收货样本与本班次时间不符或已过期。")
        verified=checked["exclusive"] and checked["received"]>=n
        reports[name]=dict(verified=verified,received=checked["received"],required=n,
                           exclusive=checked["exclusive"],first_tick=checked["first_tick"],last_tick=checked["last_tick"])
        if not checked["exclusive"]:find("shared","着陆舱另有来货或归属未确认，不能计入本班次。",item=name)
    return reports


def design(target,state,*,platform,leg=1,source_view=None,pad_view=None,silo_units=None,pad_unit=None,cycle_tick=None,
           receipts=None,now_tick=None,max_age=900,previous=None,expected_order=None,reserve=None,minimum_propellant=None):
    """Check one ship in one freight service. All observations are supplied by the caller."""
    import projects
    if not isinstance(target,dict)or target.get("kind")!="freight"or "state"in target:
        raise ValueError("请固定完整的 freight 运输计划。")
    fre=projects.plan(dict(target,output="full"))
    if not fre['validation']['ok']:raise ValueError("原运输计划存在未解决的错误。")
    if expected_order and fre['request_sha256']!=expected_order:raise ValueError("班次目标已修改，请重新核对。")
    world=state.get("world",state)
    if platform is None:raise ValueError("请指定唯一平台。")
    ship=commission._ship(state,platform)
    hub=ship.get("hub")or {}
    t=_tick(world.get("t"))
    if (ship.get("drive")or {}).get("t",t)!=t:raise ValueError("平台观测时间不一致。")
    now=_tick(now_tick if now_tick is not None else t)
    age=_tick(max_age)
    findings=[]
    def find(stage,message,**details):
        findings.append(dict(stage=stage,message=message,**details))
    flight=next(x["request"] for x in fre["tasks"]if x["id"]=="carrier")
    nav=commission.design(flight,state,platform=platform,leg=leg,previous=previous,
                          reserve=reserve,spare_slots=fre["spare_slots"],minimum_propellant=minimum_propellant,
                          expected_blueprint=fre["platform_sha256"],now_tick=now,max_age=age)
    trend=None
    if previous is not None:
        prior=commission._ship(previous,ship["index"])
        trend=_storage_change(prior,ship,fre,t-commission._observe(prior)["t"])
    if not 0<=now-t<=age:find("observe","平台观测已过期，请刷新 world。")
    if not ship.get("index")or not hub.get("unit"):find("observe","需确认平台与枢纽的实体编号。")
    if ship.get("deletion"):find("deletion","平台已进入删除倒计时。")
    if nav["stage"]in ("observe","construction","repair","route","hull"):
        find(nav["stage"],nav["action"])
    location=ship.get("location")
    start=location==fre["start"]
    end=location==fre["end"]
    if not fre["hub_requests"]:find("manual","货单需要人工分配装运，不能按整组自动请求验收。")
    if not fre["loading_items"]:find("loader","需另外落实发射井与装货网络。")
    if silo_units is not None:
        if not isinstance(silo_units,list)or not silo_units or len(set(silo_units))!=len(silo_units):
            raise ValueError("请列出独立发射井编号。")
        silo_units=[throughput._identity(x)for x in silo_units]
    if pad_unit is not None:pad_unit=throughput._identity(pad_unit)
    silos,err=_view(source_view,fre["start"],"rocket-silo",silo_units,now,age)
    if (start or source_view is not None)and err:find("origin_view","起运地"+err+"。",planet=fre["start"])
    if silos and len(silos)!=fre["service"]["silos"]:find("silos","发射井数量与班次计划不符，请按实体编号限定范围。",expected=fre["service"]["silos"])
    silo_info=[]
    for e in silos:
        status=e.get("silo_status")
        dst=e.get("request_platform")
        if e.get("use_transitional_requests")is not True:
            find("silo","井口缺少已开启自动平台请求的观测。",unit=e["unit"])
        if dst and dst!=ship.get("index"):
            find("occupied","发射井正在为其他平台服务，复查班次和可用装货窗口。",unit=e["unit"],assigned=dst)
        silo_info.append(dict(unit=e["unit"],status=status,parts=e.get('parts'),platform=dst))
    checked=_requests(hub,fre["hub_requests"],"hub",find)if fre["hub_requests"]else []
    landings,err=_view(pad_view,fre["end"],"cargo-landing-pad",[pad_unit]if pad_unit else None,now,age)
    if (start or end or pad_view is not None or receipts is not None)and err:
        find("landing_view","目的地"+err+"。",planet=fre["end"])
    missing={}
    aboard={}
    ground={}
    if "contents"not in hub or nav["clipped"]:find("observe","枢纽库存未列全。")
    else:
        for name,n in fre['per_trip'].items():
            aboard[name]=throughput._inventory(hub['contents'],name,"normal")
            if aboard[name]<n:missing[name]=n-aboard[name]
    reports={}
    headroom=None
    if landings:
        if len(landings)!=1:raise ValueError("目的地应有唯一的着陆舱。")
        landing=landings[0]
        orders=[dict(item=k,count=v)for k,v in fre["pad_targets"].items()]
        checked+=_requests(landing,orders,"pad",find)
        reports=_receipt(fre,landing,receipts,now,age,cycle_tick,find)
        if "items"not in landing or "slots"not in landing:
            find("observe","着陆舱缺少库存和仓位信息。")
        else:
            amounts={}
            for name,n in fre["per_trip"].items():
                qty=throughput._inventory(landing['items'],name,"normal")
                ground[name]=qty
                pending=max(0,n-reports.get(name,{}).get("received",0)) if end else n
                if pending:
                    amounts[name]=pending
                    if fre["pad_targets"][name]-qty<pending and (start or end and aboard.get(name)):
                        find("backlog","着陆舱库存较高，请先出库或确认实际消耗，当前缺口小于剩余交货量。",item=name,count=qty)
            for name,goal in fre.get("offload",{}).items():
                qty=throughput._inventory(landing['items'],name,"normal")
                ground[name]=qty
                if goal>qty:amounts[name]=goal-qty
            headroom=cargo.receive(cargo.pack(amounts)["loads"],dict(landing,contents=landing['items']),fre["spare_slots"])
            if headroom["shortage"]:find("capacity","剩余着陆舱空间不足以接收整批。",shortage=headroom["shortage"])
    delivered=bool(reports)and all(reports.get(k,{}).get("verified")for k in fre["per_trip"])
    if start and nav["past_drop"]and nav["arrived"]:
        if not delivered:find("receipt","已返回起运星，仍需核对上一班地面实收。")
    elif start and missing:
        find("load","等待本班货物全部装入枢纽。",missing=missing)
    if end:
        if any(aboard.values()):find("unload","到达目的地，等待枢纽把货物送到地面。")
        if not delivered:find("receipt","需要本班次的地面着陆舱实收读数。",required=fre["per_trip"])
    if nav["stage"]not in ("review","arrived","transit","station","observe","construction","repair","route","hull","deletion"):
        find(nav["stage"],nav["action"])
    priority=("observe","origin_view","landing_view","deletion","repair","construction","route","hull")
    findings.sort(key=lambda v:0 if v["stage"]in priority else 1)
    issues=[]
    if (trend and trend["seconds"]>=60 and trend["same_orbit"]and trend["net_slots_used"]>=5
            and trend["largest_increases"]):
        cause=trend["largest_increases"][0]
        issues.append(I.issue("accumulation","扣除货单后，返航时可用仓位仍在减少。检查副产物下船和落地后的持续消纳。","warning",
                              item=cause["item"],slots=trend["net_slots_used"]))
    if findings:
        first=findings[0]
        issues.append(I.issue(first["stage"],first["message"],"warning"))
    elif end and delivered:
        find("received","已核对本班货物到达地面。复查返程补给与下一航段。")
    elif start and nav["arrived"] and delivered:
        find("returned","已返航并核对本班实收，下一班需重新记录装货前的库存。")
    elif nav["stage"]=="transit":
        find("transit","处于计划航段，继续记录里程、推进液和船体变化。")
    else:find("review","复查装卸与航段条件，继续按计划试航。")
    for finding in findings:
        if not start or any(v is not finding and v["stage"]not in ("load","supplies")for v in findings):
            finding.pop('suggestion',None)
    head=findings[0]
    return dict(kind="dock",storage_change=trend,planet="space-platform",platform=nav["platform"],stage=head['stage'],
                action=head["message"],findings=findings,leg=nav["leg"],original_sha256=fre["request_sha256"],
                platform_sha256=fre["platform_sha256"],service=fre["service"],checked_requests=checked,
                per_trip=fre["per_trip"],aboard=aboard,ground=ground,missing_load=missing if not nav['past_drop']else {},
                receipts=reports,delivery_verified=delivered,receiving=headroom,silos=silo_info,progress=nav["progress"],
                propulsion=nav["propulsion"],balance=nav["balance"],endurance=nav["endurance"],navigation=nav["stage"],
                departure_authorized=False,validation=I.validation(issues),steps=[head["message"]],
                notes=["只读核对单个平台和指定班次。已抵达、已投送、收齐一批和整线持续达产分别验收。",
                       "仅为匹配的单项独立分组给出启用建议。先确认面板、实体编号、货单和权限，再由调用方决定并重新获取现场数据。",
                       "地面验收按同一着陆舱库存的增量计算，起运前记录基线，取货和其他来源分别累计。"])
