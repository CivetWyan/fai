"""Rebuild only after observing a whole lost consist, never on a missing local view."""
from math import dist

from faiThink.core.registry import position
from faiThink.skills.freight import receipt
from faiThink.skills.base import Step,walk

STOCK=("locomotive","cargo-wagon","fluid-wagon")


def remember(wm,hit):
    log=wm.local.setdefault("rail_losses",[])
    event=dict(name=hit["name"],pos=hit["pos"],tick=hit["tick"])
    if event not in log:
        log.append(event)
        log.sort(key=lambda r:r["tick"])
        del log[:-64]


def losses(wm,p):
    # A destroyed train can stop a little short of the platform. Match
    # actual alert positions and the pitch, not the station's nominal slots.
    reports=[r for r in wm.local.get("rail_losses",()) if p["auto_tick"]<r["tick"]<=wm.tick
             and r.get("claimed") in (None,p["id"])]
    for lead in reversed(reports):
        if lead["name"]!="locomotive" or not any(
                dist(lead["pos"],position(r))<=5 for r in p["rails"]):
            continue
        found=[lead]
        for car in p["rolling"][1:]:
            match=next((hit for hit in reports if hit["name"]==car["item"] and hit not in found
                        and abs(hit["tick"]-lead["tick"])<=14400
                        and 4<=dist(hit["pos"],found[-1]["pos"])<=10),None)
            if not match:
                break
            found.append(match)
        if len(found)==len(p["rolling"]):
            return found
    return []


def missing(wm,p):
    world=wm.frames["world"]
    trains=world.get("trains")
    if (not p.get("train_id") or not p.get("auto_tick") or not isinstance(trains,list)
            or len(trains)>=50 or not world.get("t") or not wm.fresh("world","view")
            or p.get("owner")!="self" or wm.players or wm.mem.get("shared")
            or p.get("surface")!=wm.surface or p.get("kind")!="rail-network"
            or not p.get("cars") or len(p["cars"])!=len(p["rolling"])):
        return False
    if (any(r["id"]==p["train_id"] for r in trains)
            or any(wm.find(unit) for unit in p["cars"])):
        p.pop("absent_since",None)
        return False
    stamp=world["t"]
    since=p.setdefault("absent_since",stamp)
    return stamp-since>=360 and bool(losses(wm,p))


def inspect(wm,p):
    """Require empty visible wreck sites before releasing any rolling stock receipts."""
    if not missing(wm,p):
        return
    hits=losses(wm,p)
    for hit in hits:
        pos=hit["pos"]
        if not wm.visible(pos):
            return walk(wm,pos,"核实整列报损位置及残留车辆",6,p["id"])
        if any(e["name"] in STOCK and dist(e["pos"],pos)<5 for e in wm.view.get("entities",())):
            p["retry"]=wm.tick+1200
            return
    for hit in hits:
        hit["claimed"]=p["id"]
    history=p.setdefault("lost_trains",[])
    data={k:p.pop(k) for k in ("cars","train_id","primed","auto_tick","started","produced_tick","receipt",
        "refuel","manifests","visits","traffic_log","absent_since","interrupted","inspect_after","held") if k in p}
    history.append(dict(**data,tick=wm.tick,wrecks=hits,names=list(p["names"])))
    del history[:-4]
    p.update(replacing=wm.tick,status="degraded" if p["status"] in ("building","degraded") else "installed")
    p.pop("built",None)


def check_needed(wm,p):
    if not p.get("built") or p.get("absent_since"):
        return True
    for r in p.get("stops",[])+p.get("signals",[]):
        pos=position(r)
        entry=receipt(wm,p,pos,r["item"])
        seen=p.get("rail_checks",{}).get(r.get("role",str(pos)),{})
        if not entry or entry["unit"]!=seen.get("unit"):
            return True
    return False


def restore_stop(wm,p,r):
    """Reopen the exact replacement we built. Restore no existing or foreign stop."""
    from faiThink.skills.rail_network import project
    from faiThink.skills.freight import matched
    if (not project(wm,p) or r not in p["stops"] or r["item"]!="train-stop"
            or r["role"] not in ("load","drop","fuel") or not p.get("names")):
        return
    key=r["role"]
    old=p.get("rail_checks",{}).get(key,{})
    name=p["names"][("load","drop","fuel").index(key)]
    pos=position(r)
    target=wm.at(pos,r["item"])
    track=receipt(wm,p,r["track"],"straight-rail")
    available=wm.frames["world"].get("station_names") or []
    if (not name or not old.get("unit") or old.get("name")!=name or not matched(wm,p,target)
            or not track or target.get("rail")!=track["unit"] or target.get("dir")!=r["direction"]
            or target.get("unit")==old["unit"] or not target.get("station")
            or name in available or target["station"] not in available or len(available)>=200
            or any(target["station"] in q.get("names",()) for q in wm.registry.projects.values()
                   if q.get("kind")=="rail-network" and q["surface"]==wm.surface)
            or any(target["station"]==record.get("station") for tr in wm.frames["world"].get("trains",())
                   for record in tr.get("schedule",{}).get("records",()))):
        return
    if dist(pos,wm.pos)>min(8,wm.me.get("reach",0)-1):
        return walk(wm,pos,"接近重建站台，核对原站名",4,p["id"])
    unit=target["unit"]
    gui=wm.frames["inv"].get("opened") or {}
    if not gui:
        return Step("open_gui",dict(entity=unit),dict(kind="gui",unit=unit),p["id"],"打开已重建的本站")
    if gui.get("unit")==unit:
        return Step("change_train_stop_station",dict(name=name,flag=False),
                    dict(kind="station_name",unit=unit,pos=pos,station=name),p["id"],
                    "恢复原站名，保留所有列车时刻表和补给中断","act")


def authorized(wm,p,step):
    return (step.name=="change_train_stop_station" and step.channel=="act"
            and any(step==restore_stop(wm,p,r) for r in p.get("stops",())))


def replacement_name(wm,p,old,role,stop):
    """A new consist may adopt a verified rebuilt stop when no other service uses the old name."""
    idx=("load","drop","fuel").index(role)
    if (not p.get("replacing") or p.get("auto_tick") or p.get("cars") or p.get("shared_with")
            or p.get("extension") or not old or old.get("name")!=p["names"][idx]
            or old["unit"]==stop["unit"] or stop["station"] in p["names"]
            or any(stop["station"] in q.get("names",()) for q in wm.registry.projects.values()
                   if q.get("kind")=="rail-network" and q.get("surface")==wm.surface)):
        return False
    available=wm.frames["world"].get("station_names") or []
    return (len(available)<200 and old["name"] not in available and stop["station"] in available
            and not any(record.get("station") in (old["name"],stop["station"])
                        for tr in wm.frames["world"].get("trains",())
                        for record in tr.get("schedule",{}).get("records",())))
