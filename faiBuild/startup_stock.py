"""One-time stock at physical production inlets, separate from generator startup."""
from collections import Counter,defaultdict

import industry as I
import port_budget


def recommendation(plan):
    """Allow burner start-up without subsidising steady fuel demand."""
    furnaces=Counter()
    for s in plan.get("stages",[]):
        for fuel in (s.get("fuel_per_min")or {}):
            if s["machine"] in ("stone-furnace","steel-furnace"):
                furnaces[fuel]+=s["machines"]
    return {key:8*n+16 for key,n in sorted(furnaces.items()) if n>0}


def distribute(ports,amounts,*,block=None):
    if not isinstance(amounts,dict):raise ValueError("首次投料请按物料填写数量。")
    by=defaultdict(list)
    for i,p in enumerate(ports):
        if p.get("kind")!="input" or p.get("initial"):continue
        if block is not None and p.get("block")!=block:continue
        if p.get("feed_per_min",0)>0:by[p["item"]].append((i,p))
    stock={}
    branches=[]
    for key,count in sorted(amounts.items()):
        item=I.plan.ref.resolve(key)
        if item not in by:raise ValueError("生产区没有此连续进料口 "+item)
        if item in stock:raise ValueError("重复的首次投料物品 "+item)
        fluid=I.plan.is_fluid(item)
        n=I.required(count,item,integer=not fluid,hi=1e7,allow_zero=True)
        if not n:continue
        stock[item]=n
        split=port_budget.apportion(n,[p["feed_per_min"]for i,p in by[item]],digits=5 if fluid else 0)
        for (i,p),quantity in zip(by[item],split):
            if not quantity:continue
            amount=quantity if fluid else int(quantity)
            p.update(first_fill=amount)
            branches.append(dict(index=i,item=item,amount=amount,fluid=fluid,feed_from=p.get("feed_from"),
                                 block=p.get("block"),consumer=p.get("consumer")))
    return dict(first_fill=stock,first_fill_ports=sorted(branches,key=lambda b:b["index"]))
