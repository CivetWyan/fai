"""Use a bounded home visit to start a rocket workshop and collect its output."""
from math import dist

from faiThink.core.registry import contents
from faiThink.skills.arsenal import ROCKET
from faiThink.skills.base import Step
from faiThink.skills.logistics_self import fetch
from faiThink.skills.military import load_slot, prepare, reserve, slots, stow


def loaded_rounds(wm):
    launcher_slot=next((i for i,k,*_ in slots(wm,"guns") if k==ROCKET),None)
    return sum(n for i,k,n,*_ in slots(wm,"ammo") if k=="rocket" and i==launcher_slot)


def firing_speed(wm):
    return max((n for n in range(1,8) if "weapon-shooting-speed-"+str(n) in wm.done),default=0)


def lost_screen(wm,target=None):
    """Remember a lost firing line at this cluster, including older campaign receipts."""
    from faiThink.planners.sortie import FIELD
    for raid in reversed(wm.local.get("raids",())):
        if (raid.get("cleared") or not 0<=wm.tick-raid["end"]<108000
                or target is not None and dist(raid["target"],target)>38):
            continue
        project=wm.registry.projects.get(FIELD+str(raid.get("start")),{})
        if (project.get("status")=="degraded" and len(project.get("confirmed",{}))>=2
                and project.get("owner")=="self" and project.get("surface")==wm.surface):
            return raid


def speed_upgrade(wm,target=None):
    """Do not repeat the same volley with the same exposed cover."""
    if not {"rocketry","military-science-pack","weapon-shooting-speed-2"}<=wm.done:
        return
    raid=lost_screen(wm,target)
    if not raid:
        return
    speed=firing_speed(wm)
    # Both upgrades use stocked military labs and require no blue science.
    if speed<4 and speed<=raid.get("speed",2):
        return "weapon-shooting-speed-"+str(speed+1)


def standoff(wm,target,home,*,engaged=False):
    """Evaluate the actual firing point and retreat corridor, including worms behind the spawn."""
    from faiThink.planners.fire_path import clearance
    supply=loaded_rounds(wm)
    if supply<(2 if engaged else 8) or dist(home,target)<42:
        return
    reach=34
    point=[t+(h-t)*reach/dist(home,target) for t,h in zip(target,home)]
    guards=0
    for row in wm.local.get("nests",{}).values():
        pos=row["pos"]
        name=row["name"]
        if name.endswith("-worm-turret"):
            limit={"small":28,"medium":32,"big":39,"behemoth":49}.get(name.split("-")[0],49)
            if clearance(home,point,pos)<limit:
                return
        elif name.endswith("-spawner") and pos!=target:
            if clearance(home,point,pos)<31:
                return
            guards+=dist(pos,target)<38
    if guards>7 or guards>=3 and supply<(4 if engaged else 16):
        return
    return point


def launcher(wm):
    """Use one spare slot and conventional rockets only. Preserve the loaded SMG."""
    pid="sortie-kit"
    guns={i:k for i,k,*_ in slots(wm,"guns")}
    ammo={i:k for i,k,*_ in slots(wm,"ammo")}
    if (slot:=next((i for i,k in guns.items() if k==ROCKET),None)):
        return load_slot(wm,slot,("rocket",),40,pid)
    if not wm.stock[ROCKET]:
        return prepare(wm,ROCKET,1,pid,"为清巢制作火箭筒")
    slot=next((i for i in (1,2,3) if i not in guns),None)
    if not slot:
        slot=next((i for i,k in guns.items() if k in ("pistol","shotgun","combat-shotgun")),None)
    if not slot:
        return
    if slot in ammo and ammo[slot]!="rocket":
        return stow(wm,"ammo",slot,ammo[slot],pid)
    if slot in guns:
        return stow(wm,"guns",slot,guns[slot],pid)
    return Step("equip",dict(item=ROCKET),dict(kind="equipped",slot="guns"),pid,"装备火箭筒")


async def supply(wm,store):
    from faiThink.plan import district,progress,space_program
    from faiThink.plan.extensions import survey
    bus=wm.mem.get("factory_bus",{})
    if (not bus.get("oil_connected") or "rocketry" not in wm.done or "rocket-silo" not in wm.done
            or not wm.local.get("raids") or wm.mode!="normal" or wm.mem.get("goal")!="auto"
            or wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or not wm.complete
            or not wm.fresh("inv","view","world") or wm.me.get("remote_view") or wm.queued
            or wm.local.get("sortie") or wm.local.get("staging_raid") or wm.mem.get("expedition")
            or wm.mem.get("cargo") or dist(wm.pos,wm.local["base"])>145 or district.power_damage(wm)
            or wm.tick<bus.get("ordnance_after",0)
            or any(e[1]=="unit" and dist(e[2:4],wm.pos)<42 for e in wm.view.get("enemies",()))):
        return
    if wm.tick-bus.get("ordnance_start",wm.tick)>5400:
        bus.pop("ordnance_start",None)
        bus["ordnance_after"]=wm.tick+7200
        return
    if "rocket" not in bus["stages"]:
        if (progress.workshop_order(wm,bus) or bus.get("survey",{}).get("rocket",0)>=4
                or progress.survey_in_progress(bus)):
            return
        bus.setdefault("ordnance_start",wm.tick)
        return await survey(wm,store,"rocket")
    if any(wm.registry.projects[k].get("installed") is None for k in bus["stages"]["rocket"]):
        bus.pop("ordnance_start",None)
        return
    try:
        ready,step=space_program.materials(wm,"rocket")
    except ValueError:
        bus["ordnance_after"]=wm.tick+10800
        return
    if not ready:
        bus.setdefault("ordnance_start",wm.tick)
        return step
    total=reserve(wm,"rocket")
    if total<12:
        if not any(contents(e)["rocket"]>=12-total for e in wm.registry.sources(wm.surface,"rocket",wm.pos)):
            bus.pop("ordnance_start",None)
            return
        step=fetch(wm,"rocket","sortie-kit",count=40,minimum=12-total)
    else:
        step=launcher(wm)
    if step:
        bus.setdefault("ordnance_start",wm.tick)
        return step
    bus.pop("ordnance_start",None)
