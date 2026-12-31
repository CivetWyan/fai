"""Distribute each shared import exactly once, even across multiple modules."""
from collections import defaultdict
import math


def apportion(total,weights,digits=5):
    """Largest remainders with stable ties. No rounding surplus on the last port."""
    if not weights or not all(math.isfinite(w)and w>=0 for w in weights):raise ValueError("无效的入口权重。")
    factor=10**digits
    units=round(total*factor)
    if units<0:raise ValueError("供给不能为负数。")
    if not sum(weights):weights=[1]*len(weights)
    scale=sum(weights)
    exact=[units*w/scale for w in weights]
    base=[math.floor(x) for x in exact]
    extra=units-sum(base)
    for i in sorted(range(len(base)),key=lambda i:base[i]-exact[i])[:extra]:
        base[i]+=1
    return [n/factor for n in base]


def assign(ports,plan):
    """Annotate only external inputs. In-line intermediates have no import share."""
    by=defaultdict(list)
    budgets=plan.get("input_budget")or {}
    for i,p in enumerate(ports):
        if p["kind"]=="input"and p["item"]in budgets:by[p["item"]].append((i,p))
    loops=plan.get("ore_lines")or {}
    result=[]
    for name,group in by.items():
        budget=budgets[name]
        net=budget["net"]
        method="single" if len(group)==1 else "recipe"
        weights=[p.get("demand_per_min")for _,p in group]
        if any(p.get("ore_module")in loops for _,p in group):
            method="cultivation"
            # The non-ore loop also eats fruit. Subtract the true ore budget
            # once before sharing the rest among the main line's inputs.
            groups=defaultdict(list)
            for k,(_,p)in enumerate(group):groups[p.get("ore_module")].append(k)
            allocations={n:loops[n]["base_inputs"].get(name,0)for n in groups if n in loops}
            allocations[None]=max(0,net-sum(allocations.values()))
            for module,positions in groups.items():
                local=[weights[k]or 0 for k in positions]
                if any(v<=0 for v in local):local=[1]*len(local)
                for k,w in zip(positions,local):
                    weights[k]=allocations.get(module,0)*w/sum(local)
        elif len(group)>1 and any(w is None or w<=0 for w in weights):
            method="estimate"
            weights=[1]*len(group)
        weights=[w or 0 for w in weights]
        for (i,p),raw,gross,part in zip(group,apportion(net,weights),
               apportion(budget["recommended"],weights),apportion(1,weights,9)):
            consumer=p.get("ore_module")or p.get("consumer")or plan.get("target")
            info=dict(consumer=consumer,net_per_min=raw,feed_per_min=gross,feed_share=part,allocation=method)
            p.update(info)
            result.append(dict(index=i,item=name,fluid=bool(p.get("fluid")),**info))
    return sorted(result,key=lambda x:x["index"])


def weight_reserve(ports,weight):
    """Prioritize the fruit lost in the perishable main loop. Only the
    discretionary reserve may move, never the nominal recipe demands."""
    eligible=False
    for item in ("yumako","jellynut"):
        entries=[p for p in ports if p.get("kind")=="input" and p["item"]==item and "net_per_min"in p]
        if not any(p.get("ore_module")for p in entries) or not any(not p.get("ore_module")for p in entries):continue
        eligible=True
        spare=sum(p["feed_per_min"]-p["net_per_min"]for p in entries)
        if spare<.000005:continue
        weights=[p["net_per_min"]*(1 if p.get("ore_module") else weight)for p in entries]
        for p,extra in zip(entries,apportion(spare,weights)):
            p["feed_per_min"]=round(p["net_per_min"]+extra,5)
            p["allocation"]="weighted_reserve"
        for p,part in zip(entries,apportion(1,[p["feed_per_min"]for p in entries],9)):
            p["feed_share"]=part
    if not eligible:raise ValueError("余量权重仅适用于主环和培养区共用果实的句芒星工厂。")


def locations(ports):
    return [dict(index=i,item=p['item'],consumer=p['consumer'],feed_from=p.get('feed_from'),
                 terminal=p.get("belt")or p.get("pipe"),fluid=bool(p.get("fluid")),
                 feed_per_min=p["feed_per_min"],net_per_min=p["net_per_min"],
                 feed_share=p["feed_share"],allocation=p["allocation"])for i,p in enumerate(ports)
            if "feed_share"in p and p.get("kind")=="input"]
