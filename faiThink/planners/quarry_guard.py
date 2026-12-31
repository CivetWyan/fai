"""Reopen an ore approach guarded by one surviving small worm."""
from math import dist

from faiThink.planners import ordnance, sortie
from faiThink.planners.field_path import clearance, hazards
from faiThink.skills import arsenal, military
from faiThink.skills.base import walk


WORM="small-worm-turret"


def cover(wm,*,fresh=False):
    for e in wm.registry.local(wm.surface,military.TOWER):
        if (military.rounds(e)>=10 and e.get("health",400)>=.65*(e.get("max_health") or 400)
                and wm.registry.projects.get(e["project"],{}).get("owner")=="self"
                and (not fresh or 0<=wm.tick-e.get("last",-600)<240)):
            yield e["pos"]


def isolated(wm,target):
    return (any(r["pos"]==target and r["name"]==WORM for r in wm.local["nests"].values())
            and all(p==tuple(target) or dist(p,target)>=46 for p in hazards(wm)))


def objective(wm):
    from faiThink.plan.feed_repair import deposits, links
    from faiThink.plan.regional import deposits as options, STONE_MIN
    from faiThink.core.registry import position
    if ordnance.loaded_rounds(wm)<8 or "concrete" not in wm.mem["factory_bus"].get("stages",{}):
        return
    groups=list(deposits(wm,"stone"))
    if len(groups)!=1 or len(groups[0])<4 or any(
            d.get("status")!="no_minable_resources" and
            (d["project"]=="bus-mine-stone" or wm.registry.projects[d["project"]].get("regional_mine"))
            for d in groups[0]):
        return
    if sum(d.get("status")!="no_minable_resources" for d in groups[0])>3:
        return
    ports=[position(r) for r in links(wm,"stone",0)]
    if not ports or options(wm,"stone",ports,STONE_MIN):
        return
    posts=list(cover(wm))
    for r in wm.local["nests"].values():
        target=r["pos"]
        if (r["name"]!=WORM or not isolated(wm,target) or
                any(dist(a["target"],target)<2 and wm.tick-a["end"]<54000 for a in wm.local.get("raids",()))):
            continue
        # A valid mine outlet must be reachable once this single obstacle goes.
        if not any(row.get("count",0)>=50 and row.get("amount",0)>=STONE_MIN and dist(row["pos"],target)<35
                   and any(95<=dist(row["pos"],p)<=320 and all(q==tuple(target) or
                       clearance(row["pos"],p,q)>=46 for q in hazards(wm)) for p in ports)
                   for row in wm.local.get("resources",{}).get("stone",{}).values()):
            continue
        for home in sorted(posts,key=lambda p:dist(p,wm.local["base"])):
            if not 45<=dist(home,target)<=100:
                continue
            point=ordnance.standoff(wm,target,home)
            if point and any(30<=dist(p,target)<=38 and dist(point,p)<9 for p in posts):
                return dict(target=target,home=home,start=wm.tick,worm=True,ranged=True)


def prepare(wm,kit,cancel):
    target,home=kit["target"],kit["home"]
    point=ordnance.standoff(wm,target,home)
    if (not point or not isolated(wm,target) or home not in cover(wm)
            or not any(dist(p,point)<9 for p in cover(wm))):
        return cancel("矿区敌情或掩护已变化，暂停清障")
    if wm.stock[military.PACK]<2:
        return military.prepare(wm,military.PACK,2,"sortie-kit","准备矿区清障维修包") or cancel("缺少维修包")
    if wm.stock["raw-fish"]<5:
        return military.fish(wm) or cancel("清障前缺少急救补给")
    if dist(wm.pos,home)>10:
        return walk(wm,home,"在后方炮塔集合，核对矿区退路",tol=6,project="sortie-kit")
    wm.local.pop("staging_raid",None)
    wm.local["sortie"]=dict(kit,start=wm.tick,deadline=wm.tick+4200,scout=False,
                            deaths=len(wm.mem["deaths"]),pid=sortie.FIELD+str(wm.tick),load=16)
    return sortie.advance(wm)


def firing_tile(wm,point,target):
    """The ideal point can be inside the very gun providing cover."""
    from math import floor
    if wm.tile(point)==".":
        return point
    if not wm.visible(point):
        return point
    from faiThink.skills.egress import component
    x,y=map(floor,point)
    choices=[[i+.5,j+.5] for i in range(x-5,x+6) for j in range(y-5,y+6)
             if wm.tile((i,j))=="." and 31<=dist((i+.5,j+.5),target)<=33.7]
    if not choices:
        return
    steps=component(wm,tuple(map(floor,wm.pos)),limit=5500)
    return min((p for p in choices if tuple(map(floor,p)) in steps),
               key=lambda p:dist(p,point)+.25*dist(p,wm.pos),default=None)


def engage(wm,mission):
    target=mission["target"]
    seen=wm.complete and wm.fresh("view") and wm.visible(target)
    worm=next((e for e in wm.view.get("enemies",()) if e[0]==WORM and e[1]=="turret"
               and dist(e[2:4],target)<1),None)
    if seen and not worm:
        if mission.get("contact"):
            mission["cleared"]=wm.tick
            return sortie.retreat(wm,"已在视野内确认矿区小型沙虫消失")
        return sortie.retreat(wm,"未在矿区发现原目标")
    point=ordnance.standoff(wm,target,mission["home"],engaged=bool(mission.get("contact")))
    if (not point or not isolated(wm,target) or dist(wm.pos,target)<30 or
            any(e[1] in ("unit","turret","unit-spawner") and e!=worm and
                min(dist(e[2:4],point),dist(e[2:4],target))<46 for e in wm.view.get("enemies",()))):
        return sortie.retreat(wm,"矿区有其他威胁或缺少安全射程")
    point=firing_tile(wm,point,target)
    if not point:
        return sortie.retreat(wm,"射击位置被占，无法找到安全落脚点")
    if dist(wm.pos,point)>1.5 or dist(wm.pos,target)>35:
        last=mission.get("approach",{})
        if last and dist(last["from_pos"],wm.pos)<.5 and dist(last["to"],point)<.5:
            return sortie.retreat(wm,"无法接近射击点，返回防线")
        mission["approach"]=dict(from_pos=wm.pos,to=point)
        return walk(wm,point,"沿已有炮塔掩护前往矿区射击点",tol=.6,project=mission["pid"])
    if not (seen and worm and dist(wm.pos,target)<=35 and any(dist(p,wm.pos)<9 for p in cover(wm,fresh=True))):
        return sortie.retreat(wm,"无法确认掩护或射界，停止清障")
    mission["contact"]=True
    return (arsenal.burst(wm,worm,arsenal.ROCKET,"在炮塔掩护下定点击毁矿区小型沙虫",mission["pid"],1,5)
            or sortie.retreat(wm,"缺少火箭弹"))
