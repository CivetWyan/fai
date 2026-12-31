"""Transfer only the named colony manifest. Reconcile hub, pad and backpack at each step."""
from collections import Counter

from faiThink.core.registry import contents
from faiThink.skills.base import Step, transfer, walk
from faiThink.skills.flight import records
from faiThink.skills.landing import PAD, editable, has_order
from faiThink.skills.launch import opened
from faiThink.skills.orbit import vessel
from faiThink.skills.passenger import grounded


def consignment(q):
    m = q.get("mission") or {}
    return m.get("home_delivery") or m


def context(wm,q):
    m = consignment(q)
    if (not m or wm.players or wm.mem.get("shared") or not grounded(wm,m["planet"])
            or not wm.fresh("self","view","inv","world")):
        return
    p = wm.registry.projects.get("landing-"+m["planet"])
    ship = vessel(wm,q)
    if (not p or not ship or not q.get("parcel",{}).get("installed")
            or ship.get("speed") or ship.get("connection") or records(ship)
            or ship.get("location")!=m["planet"] or ship["hub"].get("contents_truncated")):
        return
    row = wm.at(p["outlet"],PAD)
    if not row:
        return
    if (not wm.registry.owns(wm.surface,row) or row["unit"]!=m.get("pad_unit",q["parcel"]["unit"])
            or not editable(row) or "..." in contents(row)):
        raise ValueError("无法核实接驳站身份、请求区或物品栏")
    return m,ship,row


def observed(wm,step):
    q = wm.registry.projects.get(step.project,{})
    state = context(wm,q)
    if not state:
        return False
    m,ship,row = state
    if step.name=="set_schedule_stopped":
        return ship.get("paused")==step.args["stopped"]
    key = step.expect["item"]
    order = m["orders"][key]
    if step.name=="set_request":
        return has_order(row,order)
    sec = editable(row)
    return sec["index"]==order["section"] and all(f["slot"]!=order["slot"] for f in sec["filters"])


def directive(wm,q,m,ship,row):
    pid = q["id"]
    slots = editable(row)
    orders = m["orders"]
    preserved = m.get("prior",[])
    if any(f not in slots["filters"] for f in preserved):
        raise ValueError("接驳站原有请求发生了变化")
    for f in slots["filters"]:
        if f in preserved:
            continue
        o = orders.get(f["name"])
        if not o or f["slot"]!=o["slot"] or not has_order(row,o):
            raise ValueError("接驳站存在非本次航程的请求")
    landed = contents(row)
    from faiThink.skills.pack_loop import retained
    earlier=retained(wm,m,row["unit"])
    allowed = {f["name"] for f in preserved} | {k for k,n in earlier.items() if landed[k]<=n}
    if any(n>orders.get(k,{}).get("count",0) for k,n in landed.items() if k not in allowed):
        raise ValueError("接驳站存在清单以外的货物")
    received = {k:wm.stock[k]-m.get("before",{}).get(k,0) for k in orders}
    if any(n<0 or n+landed[k]>orders[k]["count"] for k,n in received.items()):
        raise ValueError("本次领取数量与运单不符")
    need = [k for k,o in orders.items() if landed[k]+received[k]<o["count"]]
    for k in need:
        o = orders[k]
        if not has_order(row,o):
            if (o["entity"]!=row["unit"] or o["section"]!=slots["index"] or received[k]
                    or k not in m["kit"] or m["kit"][k]!=o["count"]):
                raise ValueError("卸货请求与接驳站或货单不符")
            return Step("set_request",o.copy(),dict(kind="unload",item=k),pid,"接收 "+k)
    if opened(wm).get("unit")==row["unit"] and (need or len(slots["filters"])==len(preserved)):
        return Step("close_gui",{},dict(kind="gui_closed"),pid,"关闭接驳站面板")
    # The game suspends pad logistics on paused platforms. There must be zero
    # destinations before enabling transfers and no departure before pickup.
    if ship.get("paused")==bool(need):
        return Step("set_schedule_stopped",dict(kind=1,ident=ship["index"],stopped=not need),
                    dict(kind="unload"),pid,"允许空航线卸货" if need else "收货完成后停稳飞船","act")
    if need:
        return
    for k,o in reversed(list(orders.items())):
        if has_order(row,o):
            args = dict(entity=o["entity"],section=o["section"],slot=o["slot"])
            return Step("clear_request",args,dict(kind="unload",item=k),pid,"清除已交付的 "+k+" 请求")
    for k,o in orders.items():
        if landed[k]+received[k]!=o["count"]:
            raise ValueError("舱单与背包数量不一致")
        if landed[k] and m.get("kind")!="export":
            return transfer(wm,"take",row,k,landed[k],pid,"领取建站物资 "+k)


def permission(wm,step):
    q = wm.registry.projects.get(step.project,{})
    try:
        state = context(wm,q)
        if state and state[0].get("orders") and directive(wm,q,*state)==step:
            return None
    except ValueError:
        pass
    return "unverified planetary cargo request"


def unload(wm,q):
    m = consignment(q)
    p = wm.registry.projects.get("landing-"+m["planet"])
    if not p or not grounded(wm,m["planet"]) or not wm.complete:
        return
    if not wm.visible(p["outlet"]):
        return walk(wm,p["outlet"],"前往接驳站核对清单",project=p["id"])
    state = context(wm,q)
    if not state:
        return
    _,ship,row = state
    items = {k:n for k,n in m["kit"].items() if k!=PAD}
    if not m.get("orders"):
        sec = editable(row)
        saved = sec["filters"] if m.get("kind")=="export" else []
        from faiThink.skills.pack_loop import retained
        earlier=retained(wm,m,row["unit"])
        reserved = {f["name"] for f in saved} | {k for k,n in earlier.items() if contents(row)[k]<=n}
        if (not ship.get("paused") or sec["filters"]!=saved or set(items)&reserved
                or set(contents(row))-reserved or Counter(items)-contents(ship["hub"],"contents")
                or any(wm.stock[k] for k in items) and m.get("kind") not in ("return_silo","export")):
            raise ValueError("等待核实完整在轨货物和空接驳站")
        m["before"] = {k:wm.stock[k] for k in items}
        m["prior"] = list(saved)
        start = max([0]+[f["slot"] for f in saved])+1
        m["orders"] = {k:dict(entity=row["unit"],section=sec["index"],slot=i,item=k,count=n)
                       for i,(k,n) in enumerate(items.items(),start)}
        m["requested"] = wm.tick
    step = directive(wm,q,*state)
    delivered = contents(row) if m.get("kind")=="export" else wm.stock-Counter(m.get("before",{}))
    if not step and all(delivered[k]==n for k,n in items.items()):
        if not any(contents(ship["hub"],"contents")[k] for k in items):
            m.update(received=wm.tick,receipt=dict(items))
    elif not step and wm.tick-m["requested"]>36000:
        raise ValueError("等待接驳站实收整份清单，保留已发运记录")
    return step
