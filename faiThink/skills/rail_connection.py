"""An observed one-train block possession for adding a pair of independent sidings."""
from collections import Counter
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.planners.rail_audit import reproduce
from faiThink.planners.rail_network import equipment
from faiThink.skills.base import Step,walk
from faiThink.skills.freight import matched,receipt
from faiThink.skills.train_order import train,next_order

LIMIT=14400


def original(wm,p):
    """Check the same train and unchanged backbone at every construction stage."""
    from faiThink.skills.rail_network import project
    parent=wm.registry.projects.get(p.get("shared_with"))
    if (not project(wm,p) or not project(wm,parent) or not parent.get("produced_tick")
            or not parent.get("auto_tick") or parent.get("shared_with") or parent.get("trial_fuel")
            or parent.get("extension",{}).get("project",p["id"])!=p["id"]
            or p.get("auto_tick") or wm.me.get("driving")):
        raise ValueError("正线未通过独立运行与产权核验")
    from faiThink.planners.rail_dispatch import from_seed
    seed,_,obsolete=from_seed(p["shared_seed"],p["shared_order"])
    if (parent["rails"]!=seed["rail"] or parent["stops"]!=seed["stops"] or
            seed["services"]!=[parent["service"]] or p["remove_signals"]!=obsolete
            or parent["signals"]!=[s for s in seed["signals"] if s not in parent.get("retired_signals",())]
            or any(s not in obsolete for s in parent.get("retired_signals",()))):
        raise ValueError("待接入的正线或保护信号已经改变")
    reproduce(p)
    return parent


def stopped(wm,p,parent):
    hold=p.get("switch_hold",{})
    if not hold or hold["train"]!=parent.get("train_id") or hold["cars"]!=parent.get("cars"):
        return False
    world=wm.frames["world"]
    tr=next((t for t in world.get("trains",()) if t["id"]==hold["train"] and
             t["surface"]==wm.surface),None)
    return bool(tr and tr.get("manual") and tr.get("speed")==0 and tr.get("pos")
                and dist(tr["pos"],hold["pos"])<.6 and world.get("t",0)>=hold["tick"])


def protected(wm,p):
    try:
        hold=p.get("switch_hold")
        return bool(hold and 0<=wm.tick-hold["tick"]<LIMIT and not p.get("release_early")
                    and stopped(wm,p,original(wm,p)))
    except (ValueError,KeyError):
        return False


def kit(wm,p):
    target=Counter(r["item"] for r in p["parts"] if not receipt(wm,p,position(r),r["item"]))
    target["rail"]=sum(r["cost"] for r in p["rails"] if not receipt(wm,p,position(r),r["item"]))
    return target


def toggle(wm,p,parent,hold):
    tr=train(wm,parent)
    pos=p["switch_hold"]["pos"] if not hold else next(r["engine"] for r in parent["stops"] if r["role"]=="drop")
    if not tr or not all(wm.find(i) for i in parent["cars"]):
        if dist(wm.pos,pos)>18:
            return walk(wm,pos,"现场核对共线施工的原车与站台",6,p["id"])
        return
    if (tr.get("manual")!=bool(not hold) or tr.get("speed")!=0 or tr.get("group")
            or hold and (tr.get("state")!="wait_station" or tr.get("station")!=parent["names"][1])
            or dist(wm.find(parent["cars"][0])["pos"],pos)>.6
            or any(e.get("driver") or e.get("passenger") or e.get("force")
                   for u in parent["cars"] if (e:=wm.find(u)))
            or next_order(parent,tr).name!="set_schedule_stopped"):
        return
    if not hold:
        from faiThink.skills.rail_safety import leave
        if step:=leave(wm,parent,p["id"]):
            return step
    return Step("set_schedule_stopped",dict(kind=0,ident=tr["id"],stopped=hold),
                dict(kind="junction",parent=parent["id"],pos=pos),p["id"],
                "原车在卸货站停稳，封锁共线接入段" if hold else "恢复原车沿既有双线运行","act")


def complete(wm,p):
    # Every new block signal must already be attached to a known piece.
    if not p.get("built") or not p.get("installed"):
        return False
    linked={e["unit"] for site in (p,wm.registry.projects[p["shared_with"]]) for r in site["rails"]
            if (e:=receipt(wm,site,position(r),r["item"]))}
    return not any(kit(wm,p).values()) and all(
        (e:=receipt(wm,p,position(r),r["item"])) and
        (q:=p["rail_checks"].get(r.get("role",str(position(r))),{})).get("unit")==e["unit"]
        and q.get("rails") and set(q["rails"])<=linked for r in p["signals"]+p["stops"])


def remaining(parent,p):
    return [s for s in p["remove_signals"] if s not in parent.get("retired_signals",())]


def permission_step(wm,p):
    parent=original(wm,p)
    if not p.get("switch_hold"):
        if p.get("connected") or parent.get("status")!="running" or parent.get("interrupted"):
            return
        if kit(wm,p)-wm.stock:
            return
        if not parent.get("extension"):
            from faiThink.planners.rail_dispatch import verified
            verified(wm,parent)
        return toggle(wm,p,parent,True)
    if not stopped(wm,p,parent):
        return
    if wm.tick-p["switch_hold"]["tick"]>=LIMIT or p.get("release_early"):
        return toggle(wm,p,parent,False)
    if not complete(wm,p):
        return
    pending=remaining(parent,p)
    if not pending:
        return toggle(wm,p,parent,False)
    row=min(pending,key=lambda d:dist(position(d),wm.pos))
    pos=position(row)
    if not wm.visible(pos) or dist(wm.pos,pos)>7:
        return walk(wm,pos,"复核新增信号后移除旧分段信号",4,p["id"])
    e=wm.at(pos,row["item"])
    verified=parent.get("rail_checks",{}).get(str(pos),{})
    if (not matched(wm,parent,e) or e.get("dir")!=row["direction"] or e.get("unit")!=verified.get("unit")
            or not e.get("rails") or set(e["rails"])!=set(verified["rails"])):
        raise ValueError("保留发生变化的既有信号")
    return Step("pickup",dict(entity=e["unit"]),
                dict(kind="junction",parent=parent["id"],pos=pos,unit=e["unit"],name=e["name"],
                     count=wm.stock[e["name"]]),p["id"],"按共线变更清单回收已替换的原信号")


def permission(wm,p,step):
    try:
        if step.name in ("pickup","set_schedule_stopped") and permission_step(wm,p)==step:
            return
    except (ValueError,KeyError):
        pass
    return "unverified shared railway modification"


def observed(wm,p,step):
    expected=step.expect
    parent=wm.registry.projects[expected["parent"]]
    if step.name=="pickup":
        return bool(wm.complete and wm.visible(expected["pos"]) and not wm.find(expected["unit"]) and
                    wm.stock[expected["name"]]>expected["count"])
    tr=train(wm,parent)
    return bool(tr and tr["id"]==step.args["ident"] and tr.get("manual")==step.args["stopped"]
                and (not step.args["stopped"] or tr.get("speed")==0))


def acknowledge(wm,p,step):
    parent=wm.registry.projects[step.expect["parent"]]
    if step.name=="pickup":
        pos=step.expect["pos"]
        row=next(d for d in remaining(parent,p) if position(d)==pos)
        parent.setdefault("retired_signals",[]).append(row)
        parent["signals"].remove(row)
        parent["parts"].remove(equipment(dict(signals=[row],stops=[],equipment=[]))[0])
        key=slot_key(wm.surface,pos)
        parent["confirmed"].pop(key,None)
        wm.registry.owned.pop(key,None)
        parent["rail_checks"].pop(str(pos),None)
        return
    if step.args["stopped"]:
        p["switch_hold"]=dict(tick=wm.tick,train=parent["train_id"],cars=parent["cars"][:],pos=step.expect["pos"])
        parent.update(extension=dict(project=p["id"],seed=p["shared_seed"],order=p["shared_order"]))
        return
    p.pop("switch_hold",None)
    p.pop("release_early",None)
    if complete(wm,p) and not remaining(parent,p):
        p["connected"]=wm.tick
    else:
        p["retry"]=wm.tick+5400


def control(wm,p):
    """Keep the main line intact. Never launch the newcomer while the old train is held."""
    parent=original(wm,p)
    hold=p.get("switch_hold")
    if not hold:
        # Do not spend the original service's dwell waiting on raw materials.
        targets=kit(wm,p)
        if targets-wm.stock:
            from faiThink.skills.logistics_self import supply
            step=supply(wm,targets,p["id"])[1]
            if step and step.name=="craft":
                from faiThink.skills.district import short_batch
                return short_batch(wm,step)
            return step
        return permission_step(wm,p)
    if not stopped(wm,p,parent):
        return
    if (wm.tick-hold["tick"]>=LIMIT or p.get("release_early") or complete(wm,p)):
        return permission_step(wm,p)
    from faiThink.skills.rail_network import construct
    try:
        return construct(wm,p,protected=True)
    except ValueError:
        p["release_early"]=True
        return permission_step(wm,p)
