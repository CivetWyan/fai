"""Mass-, stack- and slot-aware orbital manifests using the local runtime data."""
from collections import Counter
import math

import industry as I

MAX_GRAMS=I.DATA["constants"]["lift_grams"]
SLOTS=I.DATA["constants"]["rocket_slots"]


def manifest(items):
    if isinstance(items,dict):
        items=[dict(item=k,count=v)for k,v in items.items()]
    if not isinstance(items,(list,tuple)) or len(items)>2000:
        raise ValueError("货单需要物品和数量，最多 2000 项")
    result=Counter()
    for r in items:
        item=I.plan.ref.resolve(r['item'])
        grade=r.get("quality","normal")
        if grade not in I.QUALITY or item not in I.ITEMS:
            raise ValueError(f"未知物品或品质 {item} {grade}")
        q=I.required(r["count"],item,hi=100000000,integer=True,allow_zero=True)
        if q:
            result[item,grade]+=q
    return [dict(item=k,quality=g,count=n)for (k,g),n in sorted(result.items())]


def max_units(item):
    d=I.ITEMS[item]
    grams=d['grams']
    if grams<=0 or item in ('rocket-part','space-platform-hub'):
        return 0
    return min(math.floor(MAX_GRAMS/grams),SLOTS*d["stack"])


def usage(items):
    g=0
    s=0
    for r in items:
        p=I.ITEMS[r["item"]]
        s+=math.ceil(r["count"]/p["stack"])
        g+=r["count"]*p["grams"]
    return g,s


def _load(items,copies=1):
    grams,slots=usage(items)
    if grams>MAX_GRAMS+1e-6 or slots>SLOTS or not copies:
        raise AssertionError("超出火箭载荷")
    return dict(copies=copies,kg=round(grams/1000,6),slots=slots,items=items)


def _mixed(valid):
    # Aggregate identical, already full payloads. Only remainders require
    # a bin search; a quality change always occupies a separate stack.
    rows=[]
    rem=[]
    for r in valid:
        n=max_units(r["item"])
        count,extra=divmod(r["count"],n)
        if count:
            rows.append(_load([dict(r,count=n)],count))
        if extra:
            rem.append(dict(r,count=extra))
    bins=[]
    for r in sorted(rem,key=lambda v:-usage([v])[0]):
        left=r["count"]
        p=I.ITEMS[r["item"]]
        for box in bins:
            grams,slots=usage(box)
            take=min(math.floor((MAX_GRAMS-grams)/p['grams']), (SLOTS-slots)*p['stack'],left)
            if take>0:
                box.append(dict(r,count=take))
                left-=take
            if not left:
                break
        if left:
            bins.append([dict(r,count=left)])
    rows.extend(_load(box) for box in bins)
    return rows


def receive(loads,hub,spare=0):
    """Admit only whole rocket loads. Respect item quality and already occupied slots."""
    if not isinstance(hub,dict):raise ValueError("hub 需要当前平台枢纽的库存快照。")
    slots=I.required(hub.get("slots"),"slots",hi=10**7,integer=True)
    contents=hub.get("contents")
    clipped=contents is None
    if isinstance(contents,list):
        clipped=any(r and r[0]=="..."for r in contents if isinstance(r,(list,tuple)))
        contents=[dict(item=r[0],count=r[1],quality=r[2]if len(r)>2 else "normal")
                  if isinstance(r,(list,tuple))else r for r in contents if not isinstance(r,(list,tuple))or r[0]!="..."]
    stock=manifest(contents or {})
    used=usage(stock)[1]
    free=hub.get('empty_slots')
    if free is None and clipped:raise ValueError("缺少可用空格数量或完整库存。")
    free=slots-used if free is None else I.required(free,"empty_slots",integer=True,hi=slots,allow_zero=True)
    if free<0 or free+used>slots:raise ValueError("已有库存与枢纽空位数不一致。")
    # If the inventory is fragmented or the detail list is incomplete,
    # leave existing partial stacks untouched in the estimate.
    compact=not clipped and free+used==slots
    spare=I.required(spare,"spare_slots",hi=10**7,integer=True,allow_zero=True)
    available=max(0,free-spare)
    current=Counter({(r["item"],r["quality"]):r["count"]for r in stock})if compact else Counter()
    def slots_for(items,copies):
        return sum(math.ceil((n*copies+current[k])/I.ITEMS[k[0]]["stack"])-
                   math.ceil(current[k]/I.ITEMS[k[0]]["stack"])for k,n in items.items())
    extra=accepted=0
    blocked=None
    for batch in loads:
        items=Counter()
        for r in batch["items"]:items[r["item"],r["quality"]]+=r["count"]
        copies=batch["copies"]
        new=slots_for(items,copies)
        if not blocked:
            if extra+new<=available:accepted+=copies
            else:
                l,h=0,copies
                while l+1<h:
                    mid=(l+h)//2
                    if extra+slots_for(items,mid)<=available:l=mid
                    else:h=mid
                accepted+=l
                blocked=dict(launch=accepted+1,items=batch["items"],
                             missing_slots=extra+slots_for(items,l+1)-available)
        extra+=new
        for k,n in items.items():current[k]+=n*copies
    shortage=max(0,extra+spare-free)
    return dict(slots=slots,empty_slots=free,spare_slots=spare,used_slots=slots-free,
                needed_empty_slots=extra,shortage=shortage,complete_loads=accepted,
                capacity_ok=not shortage,first_blocked=blocked,compact_stacks=compact,
                capacity_source="observed"if "empty_slots"in hub else "packed_estimate",
                additional_bays=math.ceil(shortage/I.EQUIPMENT["cargo-bay"]["inventory_size_bonus"]))


def pack(items, *, mode="auto",hub=None,spare_slots=0):
    """Automatic requests use dedicated loads. Mixed manifests require manual sending."""
    if mode not in ("auto","mixed"):
        raise ValueError("装货方式须为 auto 或 mixed")
    items=manifest(items)
    issues=[]
    valid=[]
    auto=[]
    for r in items:
        item=r["item"]
        cap=max_units(item)
        if not cap:
            issues.append(I.issue("cargo",f"{item} 不能用普通货运火箭装运。",item=item))
            continue
        valid.append(r)
        copies,last=divmod(r["count"],cap)
        if copies:
            auto.append(_load([dict(r,count=cap)],copies))
        if last:
            auto.append(_load([dict(r,count=last)]))
    groups=_mixed(valid) if mode=="mixed" else auto
    g,s=usage(valid)
    if any(r['item']=='space-platform-starter-pack' for r in valid):
        groups.sort(key=lambda b:b["items"][0]["item"]!="space-platform-starter-pack")
    count=sum(v["copies"]for v in groups)
    spare=I.required(spare_slots,"spare_slots",hi=10**7,integer=True,allow_zero=True)
    receiving=receive(groups,hub,spare)if hub is not None else None
    if receiving is not None:
        if not receiving["capacity_ok"]:
            issues.append(I.issue("capacity","枢纽剩余仓位不足。请先卸货、分批发运或接通扩展舱。",missing=receiving["shortage"]))
        if receiving["capacity_source"]!="observed":
            issues.append(I.issue("packed","未提供实际空位数，按同品质物资整理堆叠估算。发送前复查实际空位。","warning"))
        elif not receiving["compact_stacks"]:
            issues.append(I.issue("clipped","明细不完整或仓储分散。保守地只使用已确认的空位。","warning"))
    return dict(kind="cargo",mode=mode,receiving=receiving,spare_slots=spare,kg_per_launch=MAX_GRAMS//1000,slots_per_launch=SLOTS,
                total_kg=round(g/1000,6),storage_slots=s,launches=count,automatic_launches=sum(v["copies"]for v in auto),
                lower_bound=max(math.ceil(g/MAX_GRAMS),math.ceil(s/SLOTS)),loads=groups,
                validation=I.validation(issues),
                notes=["按品质分堆。按单物品自动发运时，尾单需要调低最小发射量或补足一箭。"
                       if mode=="auto" else "拼装货物需手动按清单装填和发射，结果为可行装载方案，不保证最少箭数。"])


def rates(per_min, *, cadence_min=None):
    """Continuous rate at full loads, or integer dispatches on a fixed cadence."""
    rows=[]
    total=0.
    if cadence_min is not None:
        cadence_min=I.required(cadence_min,"cadence_min",hi=1440)
    for name,rate in per_min.items():
        k=I.plan.ref.resolve(name)
        v=I.required(rate,name,allow_zero=True)
        if v==0:
            continue
        if k not in I.ITEMS or not max_units(k):
            raise ValueError(f"{k} 无法直接运送，请先转换为可装运物品。")
        cap=max_units(k)
        n=v/cap if not cadence_min else math.ceil(v*cadence_min/cap-1e-10)/cadence_min
        total+=n
        rows.append(dict(item=k,items_per_launch=cap,per_min=v,launches_per_min=round(n,8),
                         full_load_minutes=round(cap/v,6)))
    return dict(items=rows,launches_per_min=round(total,8),cadence_min=cadence_min)
