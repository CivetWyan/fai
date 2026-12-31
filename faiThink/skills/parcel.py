"""Bootstrap a first landing pad when there is no ground logistics network yet."""
from faiThink.core.registry import contents
from faiThink.skills.base import Step, transfer, walk
from faiThink.skills.build import build_list
from faiThink.skills.landing import PAD, design
from faiThink.skills.launch import opened
from faiThink.skills.orbit import supplies, vessel
from faiThink.skills.passenger import grounded

POD = "cargo-pod-container"


def pods(wm):
    return {r["unit"]:r for r in wm.view["entities"] if r.get("name")==POD
            and r.get("type")=="temporary-container" and r.get("unit") and not r.get("ghost")}


def docked(wm,q,planet):
    if (not q or q["kind"]!="orbital" or not q.get("started") or wm.players or wm.mem.get("shared")
            or not wm.fresh("world","inv","self","view") or wm.me.get("physical_surface")!=planet):
        return
    ship = vessel(wm,q)
    if (ship and ship.get("location")==planet and ship.get("paused") and not ship.get("speed")
            and not ship.get("connection") and not ship["hub"].get("contents_truncated")):
        return ship


def hub_inventory(o):
    inv = next((r for r in o.get("inventories",[]) if r["name"]=="hub_main"),None)
    if not inv or "slots" not in inv:
        return None
    return sum(n for _,item,n,*_ in inv["slots"] if item==PAD)


def section(o,d):
    return next((r for r in o.get("requests",[]) if r["index"]==d["section"] and r.get("manual")
                 and not r.get("group") and r.get("multiplier",1)==1),None)


def request(d):
    return dict(slot=1,name=PAD,min=0,max=0,import_from=d["planet"])


def observed(wm,step):
    q = wm.registry.projects.get(step.project,{})
    d = q.get("parcel")
    gui = opened(wm)
    if not d or gui.get("unit")!=q["hub"]:
        return False
    sec = section(gui,d)
    if not sec:
        return False
    if step.name=="set_request_section_active":
        return sec.get("active")==step.args["active"] and sec["filters"]==[]
    return sec["filters"]==([request(d)] if step.name=="set_request" else [])


def action(q,name,args,reason,**expect):
    return Step(name,args,dict(parcel=True,**expect),q["id"],reason)


def change(wm,q,d,ship):
    """Leave the ship's existing request settings unchanged on completion."""
    gui = opened(wm)
    target = d["planet"]
    if wm.surface!=q["surface"] or not wm.me.get("remote_view"):
        if not grounded(wm,target):
            raise ValueError("需要在接收地查看飞船")
        return action(q,"remote_view",dict(platform=q["index"],x=0,y=0),"查看接驳站运单",
                      kind="remote",active=True,surface=q["surface"],pos=[0,0])
    if d.get("cleared"):
        if gui:
            return action(q,"close_gui",{},"关闭枢纽",kind="gui_closed")
        return action(q,"close_remote_view",{},"返回空投地点",kind="remote",active=False,surface=target)
    if gui.get("unit")!=q["hub"]:
        return action(q,"open_gui",dict(entity=q["hub"]),"核对平台手动请求区",kind="gui",unit=q["hub"])
    sec = section(gui,d)
    if (not sec or not gui.get("requests_enabled") or gui.get("name")!="space-platform-hub"
            or sec["filters"] not in ([],[request(d)])):
        raise ValueError("枢纽请求栏已变化，保留当前设置")
    n = hub_inventory(gui)
    if n is None or n!=contents(ship["hub"],"contents")[PAD]:
        return
    args = dict(entity="opened",section=sec["index"])
    if n==1 and not d.get("sent"):
        if not sec["active"]:
            if sec["filters"] or d["active"]:
                raise ValueError("人工关闭的请求栏")
            return action(q,"set_request_section_active",dict(args,active=True),"临时启用空白请求栏",
                          kind="parcel_order")
        if not sec["filters"]:
            return action(q,"set_request",dict(args,slot=1,item=PAD,count=0,max=0,import_from=target),
                          "向登陆点发出首座接驳站",kind="parcel_order")
    if n==0 and d.get("sent"):
        if sec["filters"]:
            return action(q,"clear_request",dict(args,slot=1),"清除已发货的请求",kind="parcel_order")
        if sec["active"]!=d["active"]:
            return action(q,"set_request_section_active",dict(args,active=d["active"]),
                          "还原请求栏开关",kind="parcel_order")


def pickup(wm,q,d):
    options = [r for k,r in pods(wm).items() if k not in d["old_pods"]]
    if len(options)>1:
        raise ValueError("落点附近有多个新货舱，无法确认归属")
    if not options:
        return
    row = options[0]
    gui = opened(wm)
    if gui.get("unit")!=row["unit"]:
        return action(q,"open_gui",dict(entity=row["unit"]),"检查新落地的货舱",kind="gui",unit=row["unit"])
    inv = gui.get("inventories",[])
    if (gui.get("name")!=POD or len(inv)!=1 or inv[0].get("slots")!=[[1,PAD,1]]
            or inv[0].get("name")!="chest" or wm.stock[PAD]):
        raise ValueError("货舱与接驳站发货记录不匹配")
    step = transfer(wm,"take",row,PAD,1,q["id"],"取出首座接驳站")
    step.expect["parcel"] = True
    return step


def permission(wm,step):
    q = wm.registry.projects.get(step.project,{})
    d = q.get("parcel")
    if not d or step.channel!="do" or d.get("received"):
        return "no pending drop"
    ship = docked(wm,q,d["planet"])
    if not ship:
        return "wrong platform, orbit or passenger"
    try:
        if d.get("cleared") and grounded(wm,d["planet"]):
            expected = pickup(wm,q,d) if d.get("sent") else None
        else:
            expected = change(wm,q,d,ship)
    except ValueError:
        return "changed drop instructions"
    if not expected or expected!=step:
        return "unconfirmed landing parcel"


def land_pad(wm,q,planet):
    """One receipt for dispatch, one for pickup, and one for the installed building."""
    ship = docked(wm,q,planet)
    if not ship:
        return False,None
    d = q.get("parcel")
    if not d:
        if not grounded(wm,planet) or not wm.complete or wm.stock[PAD]:
            return False,None
        hub = ship["hub"]
        if (hub.get("requests_truncated") or not hub.get("requests_enabled") or
                contents(hub,"contents")[PAD]!=1 or any(r["name"]==PAD for r in wm.view["entities"])):
            raise ValueError("需要独立落点和一座在轨接驳站")
        free = [r for r in hub.get("requests",[]) if r["manual"] and not r.get("group") and
                not r.get("filters") and r.get("multiplier",1)==1]
        if not free:
            raise ValueError("没有独立的空白手动请求区")
        d = q["parcel"] = dict(planet=planet,section=free[0]["index"],active=free[0]["active"],
                              old_pods=list(pods(wm)),at=wm.tick,site=wm.pos)
    if d["planet"]!=planet:
        raise ValueError("已有未处理的接驳站运单")
    if not d.get("cleared") or wm.me.get("remote_view"):
        gui = opened(wm)
        sec = section(gui,d) if gui.get("unit")==q["hub"] else None
        if sec and sec["filters"]==[request(d)]:
            d.setdefault("ordered",wm.tick)
            if hub_inventory(gui)==0 and not contents(ship["hub"],"contents")[PAD]:
                d.setdefault("sent",wm.tick)
        if (d.get("sent") and sec and not sec["filters"] and sec["active"]==d["active"]):
            d.setdefault("cleared",wm.tick)
        return False,change(wm,q,d,ship)
    if not grounded(wm,planet) or not wm.complete:
        return False,None
    if not d.get("received"):
        if not d.get("sent") or wm.stock[PAD]:
            raise ValueError("接驳站取货回执缺失")
        step = pickup(wm,q,d)
        if not step and not wm.visible(d["site"]):
            step = walk(wm,d["site"],"返回空投区",project=q["id"])
        if not step and wm.tick-d["sent"]>5400:
            raise ValueError("等待接驳站货舱进入视野，禁止重复发货")
        return False,step
    p = design(wm,d["site"])
    ready,step = build_list(wm,p)
    if not ready:
        return False,step
    row = wm.at(p["outlet"],PAD)
    if not wm.registry.owns(planet,row):
        return False,walk(wm,p["outlet"],"核实接驳站",project=p["id"])
    p.update(status="running",started=p.get("started",wm.tick))
    d.update(installed=wm.tick,unit=row["unit"])
    return True,None


def trial(wm):
    q = next((r for r in wm.registry.projects.values() if r["kind"]=="orbital" and r.get("completed")
              and r["plan"]["stage"]=="inner"),None)
    if not q:
        raise ValueError("需要已经往返的内行星飞船")
    ship = docked(wm,q,"nauvis")
    if not ship:
        return
    silo = wm.registry.projects[q["silo_id"]]
    order = q.setdefault("parcel_launch",dict(id=q["id"],origin="nauvis",plan=dict(material={PAD:1})))
    if not order.get("provisioned"):
        ready,step = supplies(wm,silo,order,ship)
        if not ready:
            return step
    ready,step = land_pad(wm,q,"nauvis")
    if ready:
        wm.mem["goal_complete"] = True
    return step
