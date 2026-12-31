"""Choose a reproducible rocket district from measured input and orbital receipt records."""
import copy
import hashlib
import industry as I
import project_evidence
import timed_delivery


def _limits(raw,integer):
    if not isinstance(raw,dict):raise ValueError("请按物品名称填写原料流量或可用设备件数。")
    limits={}
    for item,v in raw.items():
        name=I.plan.ref.resolve(item)
        if name in limits:raise ValueError("同一物料或设备重复设置。")
        if name not in I.plan.I and not I.plan.is_fluid(name):
            raise ValueError("无法识别物料或设备 "+item)
        limits[name]=I.required(v,item,hi=1e12,allow_zero=True,integer=integer)
    return limits


def _candidate(r,rate,supply,equipment,margin,by,allow_imports):
    feed=r["metered_per_min"]
    needed=r["equipment_needed"]
    decline=[]
    floor=min(r["window_per_min"],r["launches_per_min"])
    if not r["passed"] or floor+1e-9<rate*(1+margin/100):
        decline.append(dict(code="delivery",required=rate*(1+margin/100),measured=floor))
    if by is not None and (r.get("first_batch_s") is None or r["first_batch_s"]>by+1e-9):
        decline.append(dict(code="late",required=by,measured=r.get("first_batch_s")))
    for item,n in feed.items():
        if item in supply and n>supply[item]+1e-6:
            decline.append(dict(code="supply",item=item,required=n,available=supply[item],gap=round(n-supply[item],6)))
    for item,n in needed.items():
        count=equipment.get(item,0) if allow_imports else 0
        if n>count:decline.append(dict(code="equipment",item=item,required=n,available=count,gap=n-count))
    return dict(case=r["case"],entity_count=r["entity_count"],equipment_needed=dict(needed),
                metered_per_min=dict(feed),first_batch_s=r.get("first_batch_s"),seconds=r["seconds"],
                interval_per_min=r["launches_per_min"],window_per_min=r["window_per_min"],credit_per_min=floor,
                reason=decline,selected=False,verified=False)


def choose(pack,site,goal,settings):
    if not isinstance(settings,dict) or set(settings)-{"equipment","supply","first_by_s","margin_pct","objective"}:
        raise ValueError("launch_fit 可设置 equipment、supply、first_by_s、margin_pct、objective。")
    if not isinstance(goal,dict) or goal.get("kind")!="rocket" or set(goal)!={"kind","launches_per_min"}:
        raise ValueError("实测发射区选型的 goal 使用 kind=rocket 和 launches_per_min。")
    rate=I.required(goal["launches_per_min"],"launches_per_min")
    world=I.world(site["planet"])
    margin=I.required(settings.get("margin_pct",0),"margin_pct",allow_zero=True,hi=100)
    due=settings.get("first_by_s")
    if due is not None:due=I.required(due,"first_by_s",allow_zero=True)
    objective=settings.get("objective","entities")
    if objective not in ("entities","cadence","first"):
        raise ValueError("objective 请选择 entities、cadence 或 first。")
    equipment=_limits(settings.get("equipment",{}),True)
    supply=_limits(settings.get("supply",{}),False)
    goal=dict(goal,launches_per_min=rate)
    rows=[r for r in project_evidence.library()["records"] if r.get("kind")=="district"
          and r.get("scope")=="metered_delivery" and r["world"]==world and r.get("goal")==goal
          and r.get("repeat_request") and r.get("receiving")=="orbit" and r["load_item"]=="iron-plate"
          and r["batch"]==1000 and r.get("receipt_sha256")]
    if not rows:
        raise ValueError("没有同星球、同设计频率的限供发射记录。可去掉 launch_fit 自行规划，玄冥星可用 cold_launch。")
    diff=set(supply)-set().union(*(r["metered_per_min"]for r in rows))
    if diff:raise ValueError("当前发射区没有对应的原料入口 "+"、".join(sorted(diff)))
    offers=[(_candidate(r,rate,supply,equipment,margin,due,site["allow_imports"]),r)for r in rows]
    def priority(pair):
        p=pair[0]
        metric=dict(entities=p["entity_count"],cadence=-p["credit_per_min"],first=p["first_batch_s"])
        return bool(p["reason"]),metric[objective],p["entity_count"],p["first_batch_s"],p["case"]
    offers.sort(key=priority)
    audit=dict(objective=objective,margin_pct=margin,first_by_s=due,supply=supply,equipment=equipment,
               options=[v for v,r in offers],selected=None,external_load=dict(item="iron-plate",count=1000))
    warnings=[]
    if not isinstance(site["allow_imports"],bool):raise ValueError("allow_imports 应为布尔值。")
    for candidate,record in offers:
        if candidate["reason"]:continue
        options=copy.deepcopy(record["repeat_request"].get("line_options"))
        try:
            proposal=pack(**site,goal=goal,line_options=options)
        except ValueError as exc:
            candidate["reason"].append(dict(code="site",detail=str(exc)))
            continue
        d=proposal.get("design") or {}
        if not proposal["validation"]["ok"] or not d.get("blueprint"):
            candidate["reason"].append(dict(code="site",detail="指定区域未通过排布或接驳校验。"))
            continue
        digest=hashlib.sha256(d["blueprint"].encode("ascii")).hexdigest()
        proof=project_evidence.lookup(dict(proposal,blueprint_sha256=digest)) or {}
        matched=[r for r in proof.get("records",[]) if r["scope"]=="metered_delivery"]
        if (not any(s["case"]==record["case"] for s in matched)
                or proposal.get("imported_machines_by_planet",{}).get(world,{})!=candidate["equipment_needed"]):
            candidate["reason"].append(dict(code="changed",detail="现场布局或入口已改变，需要重新测量。"))
            continue
        # If more than one run exists for this exact candidate, never let
        # the fastest override a slower or failed repeat.
        if any(_candidate(s,rate,supply,equipment,margin,due,site["allow_imports"])["reason"]for s in matched):
            candidate["reason"].append(dict(code="repeat"))
            continue
        # The arrival timestamp must be reproducible from the raw receipts.
        for s in matched:
            ledger=timed_delivery._series(s["receipt_sha256"])
            arrival=next((t for t,count in ledger if count>=s["batch"]),None)
            if (arrival is None or abs(arrival/60-s["first_batch_s"])>1e-6
                    or ledger[-1][1]!=s["received"] or any(n%s["batch"] for _,n in ledger)):
                raise ValueError("无法从到货记录复原整批载荷。")
        candidate.update(selected=True,verified=True)
        audit.update(selected=candidate["case"],line_options=options,
                     unchecked_supply=sorted(set(candidate["metered_per_min"])-set(supply)))
        proposal["launch_fit"]=audit
        proposal["notes"].append("按限供发射记录选型。未填上限的原料需另行确认产能。以外接电力、每箭外供 1000 铁板并由轨道平台收货为测试条件。")
        proposal["steps"].insert(0,"先核对发射用设备、原料、载荷以及电力，再复查轨道收货条件。")
        return proposal
    warnings.append(I.issue("launch_fit","没有同时满足场地、进口设备、限供和到货条件的同图记录。请核对候选方案的具体缺口。"))
    return dict(kind="district",planet=world,goal=goal,launch_fit=audit,
                validation=I.validation(warnings),steps=[],notes=[])
