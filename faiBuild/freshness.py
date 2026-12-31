"""Age normal-quality shipments from a declared freshness at the start of the window."""
import gleba
import industry as I

AG='agricultural-science-pack'


def window(item,start_pct=100,age_seconds=0):
    spec=gleba.SPOIL.get(item)
    if not spec or not spec.get("ticks"):raise ValueError("该物料未定义变质时间。")
    fraction=I.required(start_pct,"freshness_pct",hi=100)/100
    age=I.required(age_seconds,"age_seconds",allow_zero=True,hi=1e10)
    ttl=spec["ticks"]/60
    remaining=fraction*ttl-age
    at_use=remaining/ttl
    return dict(item=item,starting_pct=round(100*fraction,6),age_seconds=age,
                shelf_life_seconds=ttl,remaining_seconds=round(max(0,remaining),6),
                at_use_pct=round(max(0,at_use)*100,7),expired=remaining<=0,
                consumption_factor=1/at_use if item==AG and at_use>0 else None)


def shipments(items,freshness_pct,max_age):
    values={}if freshness_pct is None else freshness_pct
    if not isinstance(values,dict):raise ValueError("请按物品指定起运新鲜度。")
    values={I.plan.ref.resolve(k):v for k,v in values.items()}
    perishable={name for name in items if name in gleba.SPOIL}
    if set(values)-perishable:raise ValueError("请只为本次运送的易腐物料指定起始新鲜度。")
    return {k:window(k,values.get(k,100),max_age)for k in sorted(perishable)}
