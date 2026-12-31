"""One capped magazine reserve downstream of the science takeoffs."""
from math import dist

from faiThink.core.registry import position, slot_key
from faiThink.planners.bus_blocks import BELT,IRON,turn,tile
from faiThink.planners.branches import reserve,foundation,outlets_to_protect
from faiThink.planners.site_select import Site,spiral
from faiThink.skills.base import DELTAS, part, direction
from faiThink.skills.military import AMMO
SOURCE="bus-second-link-second-iron-plate-iron-plate"
RETURN="bus-kiln-link-iron-junction-iron-plate"
POLE="small-electric-pole"

def layout(wm):
    """Prefer the second iron supply. Its approach may have no room for a machine."""
    site=Site(wm)
    bus=wm.mem["factory_bus"]
    site.busy.update(reserve(bus.get("spares", [])) | outlets_to_protect(foundation(wm), []))
    poles=[e["pos"] for e in wm.registry.local(wm.surface,POLE) if e.get("electric_net")]
    possible=[]
    for pid in (SOURCE,RETURN):
        source=wm.registry.projects.get(pid)
        if (source and source["status"] in ("running","installed")
                and source["surface"]==wm.surface and source["owner"]=="self"):
            possible.extend((pid,r) for r in source["parts"] if r["item"]==BELT and r.get("material")==IRON)
    for pid,r in sorted(possible,key=lambda pair:(pair[0]!=SOURCE,dist(wm.pos,position(pair[1])))):
        row=wm.at(position(r),BELT)
        old=wm.registry.owned.get(slot_key(wm.surface,position(r)),{})
        if (not wm.registry.owns(wm.surface,row) or old.get("project")!=pid
                or row.get("dir")!=direction(r["direction"])):
            continue
        x,y=position(r)
        for face,(u,v) in DELTAS.items():
            if (face==turn(r["direction"],2) or not site.free(tile([x-u,y-v]))):
                continue
            cx,cy=x-3*u,y-3*v
            arm=part("inserter",x-u,y-v,face)
            machine=part("assembling-machine-1",cx,cy,recipe=AMMO)
            if not site.fits([machine,arm]):
                continue
            for after in (face,turn(face,1),turn(face,3)):
                a,b=DELTAS[after]
                output=part("inserter",cx-2*a,cy-2*b,after)
                pickup=part("wooden-chest",cx-3*a,cy-3*b,limit=1)
                parts=[pickup,output,machine,arm]
                if not site.fits(parts):
                    continue
                power=poles.copy()
                for d in (machine,arm,output):
                    tx,ty=position(d)
                    if any(max(abs(xx-tx),abs(yy-ty))<=2 for xx,yy in power):
                        continue
                    post=next((p for dx,dy in spiral(2) if any(dist([tx+dx,ty+dy],q)<=7.5 for q in power)
                               and site.fits(parts+[p:=part(POLE,tx+dx,ty+dy)])),None)
                    if not post:
                        break
                    parts.append(post)
                    power.append(position(post))
                else:
                    return parts,position(r)


def priority(wm):
    """Finish a nearby reserve during a reload or a factory repair."""
    bus=wm.mem.get("factory_bus",{})
    shop=wm.registry.projects.get("bus-pickup-"+AMMO)
    if shop:
        if shop["status"] not in ("building","degraded"):
            return 577
        active=wm.mem.get("active_job",{})
        fetching=(active.get("name")=="magazines" and wm.tick-active.get("at",0)<5400)
        return 722 if fetching or dist(wm.pos,shop["anchor"])<90 else 577
    if (bus.get("station_guard") and wm.tick>=bus.get("ammo_retry",0)
            and "second" in bus.get("stages",{}) and dist(wm.pos,wm.local["base"])<80):
        return 722
    return 577


def supply_post(wm):
    """Only open after a serious breach, never hold the factory for a siting problem."""
    bus=wm.mem.get("factory_bus",{})
    pid="bus-pickup-"+AMMO
    p=wm.registry.projects.get(pid)
    if p:
        if p["status"] not in ("installed","running"):
            from faiThink.skills.district import construct
            return construct(wm,p)
        return
    source=wm.registry.projects.get(SOURCE,{})
    if (not wm.complete or wm.surface!="nauvis" or not bus.get("station_guard")
            or wm.tick<bus.get("ammo_retry",0) or wm.queued
            or source.get("status") not in ("installed","running")
            or "automation" not in wm.done or not wm.fresh("view","inv")):
        return
    # Prefer an existing stack and a nearby builder chest during a shortage.
    if not any(wm.visible(pos) for pos in source["bbox"]):
        return
    if wm.stock[IRON]<50:
        if dist(wm.pos,wm.local["base"])<60 and not any(wm.registry.projects[k]["status"]=="degraded"
                for k in ("bus-iron-plate","bus-second-iron-plate") if k in wm.registry.projects):
            from faiThink.skills.logistics_self import fetch
            return fetch(wm,IRON,pid,count=100,minimum=50)
        return
    bus["ammo_retry"]=wm.tick+5400
    candidate=layout(wm)
    if not candidate:
        return
    parts,feed=candidate
    bins={AMMO:dict(pos=position(parts[0]),arm=1,index=0,limit=1)}
    p=wm.registry.register(pid,wm.surface,wm.tick,"pickup",parts,transport="belt",
                         bins=bins,anchor=position(parts[2]),feed=feed,label="自动弹匣支线")
    from faiThink.skills.district import construct
    return construct(wm,p)
