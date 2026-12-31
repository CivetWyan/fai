"""Survey and convert remote conveyor trunks while the original mine keeps producing."""
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.plan.scheduler import Job
from faiThink.planners import rail_conversion as plan
from faiThink.skills import rail_network as crew
from faiThink.skills.base import Step,direction,place,walk
from faiThink.skills.logistics_self import supply

UNDER="underground-belt"


def orders(wm,bus,store):
    from faiThink.plan.fortification import resident
    from faiThink.plan.progress import survey_in_progress
    from faiThink.skills.railway import cursor
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.me.get("remote_view") or not wm.complete or not wm.fresh("inv","self","view","world")):
        return []
    for p in wm.registry.projects.values():
        if not p.get("conversion") or not crew.project(wm,p):
            continue
        if p.get("changing") or cursor(wm) and p.get("held")==cursor(wm):
            return [Job("rail-handover",731,lambda:service(wm,bus,p),exclusive=True)]
        if p.get("auto_tick"):
            from faiThink.skills.train_order import monitor
            monitor(wm,p,passive=True)
            if p.get("retired_trunks"):
                continue
        if resident(wm) and wm.tick>=p.get("retry",0):
            return [Job("rail-convert",726,lambda:service(wm,bus,p))]
        return []
    if (not resident(wm) or not store or not bus.get("oil_connected") or survey_in_progress(bus)
            or not {"railway","automated-rail-transportation","electric-energy-distribution-1"}<=wm.done
            or wm.me.get("health",0)<.9*wm.me.get("max_health",250)):
        return []
    from faiThink.skills.military import slots,magazine_count
    if not slots(wm,"armor") or magazine_count(wm)<10:
        return []
    for pid,entry in bus.get("rail_previews",{}).items():
        if (entry.get("site") and pid not in wm.registry.projects and wm.tick>=entry.get("retry",0)
                and not any(e[1]=="unit" and dist(wm.pos,e[2:4])<=40 for e in wm.view.get("enemies",()))):
            return [Job("rail-convert",726,lambda:survey(wm,bus,entry,store))]
    return []


def survey(wm,bus,entry,store):
    from faiThink.plan.regional import survey_fields
    from faiThink.plan.director import observed_shift
    if not observed_shift(wm):
        return
    job,site=entry["job"],entry["site"]
    pid=job["pid"]
    if job not in plan.corridors(wm,bus):
        return
    try:
        points=plan.alignment(job,site)
        scans,step=survey_fields(wm,pid,points,"既有矿带改双线、独立站台和补给支线")
        if scans is None:
            entry["scanned"]=len(next(iter(wm.field_scans.values()),()))
            return step
        parts,spec=plan.surveyed(wm,bus,job,site,scans)
        from faiThink.skills import rail_transfer
        spans=rail_transfer.plans(wm,dict(spec,id=pid))
        transfer=wm.registry.register(pid,wm.surface,wm.tick,"rail-network",parts,**spec)
        rail_transfer.detach(wm,bus,transfer,spans,draft=True)
        for car in transfer["splices"]:
            wm.registry.projects[car["mine"]]["converting_to"]=pid
        bus.setdefault("dual_transfers",[]).append(pid)
        bus["rail_previews"].pop(pid)
        info=dict(length=spec["length"],rail=spec["rail_cost"],cars=len(spec["splices"]),
                  connections=len(parts),passes=len(spec["passes"]))
    except ValueError as exc:
        info=dict(reason=str(exc)[:220])
        entry.update(retry=wm.tick+3600,variant=entry.get("variant",0)+1,reason=info["reason"])
        entry.pop("site",None)
        bus["fence_check"]=wm.tick-14400
    wm.field_scans={}
    store.commit(wm.tick,"rail_conversion",dict(project=pid,**info),wm.mem)


def passage(wm,bus,p,span):
    """Remove only our exact straight run, with both replacement mouths in hand."""
    link=wm.registry.projects.get(span["link"],{})
    tunnel=span.get("underground",UNDER)
    wall=bool(span.get("district") and p is bus.get("wall_crossing"))
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or not wm.complete or not wm.fresh("world","self","view","inv")):
        return
    if (link.get("surface")!=wm.surface or link.get("owner")!="self" or not (wall or link.get("installed"))
            or link.get("transport")!="belt" or link.get("status") in ("abandoned","retired")):
        raise ValueError("下穿皮带身份不一致")
    marks=span["marks"]
    final=plan.replace_span(link["parts"],span)
    if not p.get("changing"):
        if wm.stock[tunnel]<2:
            return supply(wm,{tunnel:2},p["id"])[1]
        if wm.frames["inv"]["main"].get("free",0)<4:
            return
    if max(dist(wm.pos,q) for q in marks)>8 or not all(wm.visible(q) for q in marks):
        return walk(wm,marks[len(marks)//2],"确认设施下穿段的两端位置",tol=2,project=p["id"])
    if any(e[1]=="unit" and dist(wm.pos,e[2:4])<42 for e in wm.view.get("enemies",())):
        return
    removals=[]
    ends=[]
    for n,q in enumerate(marks):
        row=wm.at(q,ghosts=True)
        owned=wm.registry.owned.get(slot_key(wm.surface,q),{})
        if not row:
            if not p.get("changing"):
                raise ValueError("下穿点缺少原皮带")
            continue
        if (not wm.registry.owns(wm.surface,row) or owned.get("project")!=link["id"]
                or row.get("dir")!=direction(span["direction"]) or row.get("deconstruct") or row.get("force")
                or row.get("upgrade_to") or wall and row["name"]==plan.BELT and row.get("unit")!=span["units"][n]):
            raise ValueError("下穿点产权或方向变化")
        if row["name"]==plan.BELT:
            removals.append(row)
        elif row["name"]==tunnel and n in (0,len(marks)-1) and p.get("changing"):
            ends.append(q)
        else:
            raise ValueError("下穿点实体变化")
    if removals:
        if wm.stock[tunnel]+len(ends)<2:
            return supply(wm,{tunnel:2-len(ends)},p["id"])[1]
        p["changing"]=dict(link=link["id"],at=p.get("changing",{}).get("at",wm.tick))
        row=removals[0]
        return Step("pickup",dict(entity=row["unit"]),dict(kind="absent",pos=row["pos"],name=plan.BELT),
                    link["id"],"收回自有短直带，安装设施下穿段")
    if wm.stock[tunnel]+len(ends)<2:
        return supply(wm,{tunnel:2-len(ends)},p["id"])[1]
    for q in (marks[0],marks[-1]):
        if q not in ends:
            part=next(r for r in final if position(r)==q)
            return place(part,link["id"],"恢复下穿段的原供料带")
    for q,other in ((marks[0],marks[-1]),(marks[-1],marks[0])):
        row=wm.at(q,tunnel)
        if (not row or row.get("io")!=("input" if q==marks[0] else "output")
                or (row.get("pair") or {}).get("pos")!=other):
            raise ValueError("下穿地下带未配对")
    for q in marks[1:-1]:
        for attr in ("confirmed","missing_units"):
            link.get(attr,{}).pop(slot_key(wm.surface,q),None)
    link["parts"]=final
    bus["count"]=bus.get("count",0)+2-len(marks)
    span["installed"]=wm.tick
    p.pop("changing",None)


def service(wm,bus,p):
    if not crew.project(wm,p):
        return
    for span in p.get("passes",()):
        if not span.get("installed"):
            return passage(wm,bus,p,span)
    if not p.get("auto_tick"):
        return crew.construct(wm,p)
    from faiThink.skills.train_order import monitor
    if action:=monitor(wm,p):
        return action
    if p.get("produced_tick") and not p.get("retired_trunks"):
        from faiThink.skills.rail_transfer import take_back
        return take_back(wm,bus,p)
