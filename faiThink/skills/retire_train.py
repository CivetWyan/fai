"""Withdraw a superseded shuttle at its home stop after a verified delivery on both new tracks."""
from math import dist

from faiThink.core.registry import contents,position,slot_key
from faiThink.skills import railway,freight
from faiThink.skills.base import Step,walk


def previous(wm,p):
    from faiThink.skills.rail_network import project
    old=wm.registry.projects.get(p.get("previous"))
    if (not old or not project(wm,p) or not p.get("produced_tick") or p["status"]!="running"
            or not p.get("auto_tick") or p.get("interrupted") or wm.me.get("driving")
            or old.get("owner")!="self" or old.get("surface")!=wm.surface
            or old.get("product")!=p.get("product") or not old.get("train_id")
            or old.get("train_id")==p.get("train_id") or len(set(old.get("cars",())))!=3
            or set(old["cars"]) & set(p["cars"])
            or old["id"] not in wm.mem["factory_bus"]["jobs"]
            or not (old.get("replaced_by")==p["id"] or freight.project(old))):
        return
    return old


def at_home(wm,old):
    """A station name or world-map icon alone never authorizes a schedule change."""
    n=3-len(old.get("recovered",()))
    if n<1:
        return
    ids=old["cars"][:n]
    tr=next((q for q in wm.view.get("trains",()) if q.get("carriage_units")==ids),None)
    if (not tr or tr.get("speed")!=0 or tr.get("group") or tr.get("schedule",{}).get("group")
            or n==3 and (tr["id"]!=old["train_id"] or not railway.train(wm,old))):
        return
    for car,unit in zip(old["rolling"],ids):
        e=wm.find(unit)
        if (not e or e.get("train_id")!=tr["id"] or e.get("name")!=car["item"]
                or dist(e["pos"],car["pos"])>0.6 or e.get("summary") or e.get("force")
                or e.get("driver") or e.get("passenger") or e.get("deconstruct")):
            return
    return tr


def next_action(wm,p,old):
    tr=at_home(wm,old)
    if not tr:
        return
    if not old.get("retired"):
        if (tr.get("manual") or tr.get("station")!=old["names"][1]
                or tr.get("state")!="wait_station"
                or [r.get("station") for r in tr.get("schedule",{}).get("records",())]!=old["names"]):
            return
        return Step("set_schedule_stopped",dict(kind=0,ident=tr["id"],stopped=True),
                    dict(kind="retire",previous=old["id"]),p["id"],"双线已送达，旧车留在卸货站排空","act")
    if (not tr.get("manual") or wm.frames["inv"]["main"].get("free",0)<6
            or wm.me.get("cursor") or tr.get("cargo")
            or any(contents(wm.find(u)) for u in tr["carriage_units"])):
        return
    unit=tr["carriage_units"][-1]
    e=wm.find(unit)
    if dist(e["pos"],wm.pos)>7:
        return walk(wm,e["pos"],"回收已卸空的旧编组",4,p["id"])
    return Step("pickup",dict(entity=unit),dict(kind="retire",previous=old["id"],name=e["name"],
                pos=e["pos"],unit=unit,count=wm.stock[e["name"]]),p["id"],"回收已停运的旧车厢或机车")


def permission(wm,p,step):
    old=previous(wm,p)
    if not old or step.name not in ("set_schedule_stopped","pickup") or next_action(wm,p,old)!=step:
        return "unverified replacement or retiring train"


def observed(wm,p,step):
    old=wm.registry.projects[step.expect["previous"]]
    if step.name=="set_schedule_stopped":
        tr=at_home(wm,old)
        return bool(tr and tr.get("manual") and tr["id"]==step.args["ident"])
    e=step.expect
    return bool(wm.complete and wm.visible(e["pos"]) and not wm.find(e["unit"])
                and wm.stock[e["name"]]>e["count"])


def acknowledge(wm,p,step):
    """Do not erase the rail receipt underneath a recovered vehicle."""
    old=wm.registry.projects[step.expect["previous"]]
    if step.name=="pickup":
        old.setdefault("recovered",[]).append(step.args["entity"])
        return
    archive=[r for r in old["parts"] if r.get("rail_line")==old["rail_line"]]
    parked=wm.registry.register("retired-"+old["district"],wm.surface,wm.tick,"retired-rail",archive,
                                previous=old["id"],replacement=p["id"])
    parked["status"]="retired"
    for r in archive:
        key=slot_key(wm.surface,position(r))
        if (e:=wm.registry.owned.get(key)) and e["project"]==old["id"]:
            e["project"]=parked["id"]
        if key in old.get("confirmed",{}):
            parked.setdefault("confirmed",{})[key]=old["confirmed"].pop(key)
    old.update(retired=wm.tick,freight=False,replaced_by=p["id"],
               parts=[r for r in old["parts"] if r.get("rail_line")!=old["rail_line"]])
    p["cutover"]=wm.tick


def propose(wm,p):
    old=previous(wm,p)
    if not old or len(old.get("recovered",()))==3:
        return
    if (not old.get("retired") and not all(wm.visible(c["pos"]) for c in old["rolling"])
            and (wm.tick>=p.get("revisit",0) or wm.tick<p.get("retire_until",0))):
        tr=next((t for t in wm.frames["world"].get("trains",()) if t["id"]==old["train_id"]
                and t["surface"]==wm.surface),None)
        pos=old["rolling"][1]["pos"]
        if tr and tr.get("station")==old["names"][1] and 18<dist(wm.pos,pos)<152:
            if wm.tick>=p.get("revisit",0):
                p.update(revisit=wm.tick+3900,retire_until=wm.tick+1500)
            return walk(wm,pos,"核验已被双线接替的卸货站",10,p["id"])
    if old.get("retired") and dist(wm.pos,old["rolling"][1]["pos"])>80:
        return
    return next_action(wm,p,old)
