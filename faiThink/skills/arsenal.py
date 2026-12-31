"""Keep an SMG loaded, use the other two slots for the best supplied specialists."""
import math

from faiThink.skills.base import Step
from faiThink.skills.military import GUN, load_slot, prepare, reserve, select, slots, stow

FLAME="flamethrower"
ROCKET="rocket-launcher"
TESLA="teslagun"
SHELL="shotgun-shell"
BLACK="military-science-pack"
# Order matters. Rockets use single-target ammunition exclusively.
WEAPONS={
    FLAME:("flamethrower",("flamethrower-ammo",),20),
    ROCKET:("rocketry",("rocket",),30),
    TESLA:("tesla-weapons",("tesla-ammo",),20),
    "combat-shotgun":("military-4",("piercing-shotgun-shell",SHELL),30),
    "shotgun":("military",("piercing-shotgun-shell",SHELL),30),
}


def loaded(wm,weapon):
    for i,name,*_ in slots(wm,"guns"):
        if name==weapon and any(j==i and n and key in WEAPONS[weapon][1]
                                for j,key,n,*_ in slots(wm,"ammo")):
            return i


def restock(wm):
    """Never spend a gun slot on an empty weapon or wait for an unavailable chemical."""
    if not reserve(wm,GUN) or wm.queued:
        return
    pid="arsenal"
    guns={i:g for i,g,*_ in slots(wm,"guns")}
    ammo={i:key for i,key,*_ in slots(wm,"ammo")}
    preferred=[]
    order=list(WEAPONS)
    if wm.surface!="nauvis":
        order=[TESLA,FLAME,ROCKET,"combat-shotgun","shotgun"]
    for gun in order:
        tech,options,goal=WEAPONS[gun]
        if tech not in wm.done and not reserve(wm,gun):
            continue
        if gun.endswith("shotgun") and (BLACK not in wm.done or "combat-shotgun" in preferred):
            continue
        slot=next((i for i,g in guns.items() if g==gun),None)
        if slot:
            if step:=load_slot(wm,slot,options,goal,pid):
                return step
        for item in options:
            if item.startswith("piercing-") and "military-3" not in wm.done:
                continue
            n=reserve(wm,item)
            if n<goal:
                if step:=prepare(wm,item,wm.stock[item]+min(goal-n,10),pid,"补充专用弹药 "+item):
                    return step
            if n:
                break
        if not any(reserve(wm,key) for key in options):
            continue
        if not reserve(wm,gun):
            if step:=prepare(wm,gun,1,pid,"制作专用武器 "+gun):
                return step
            continue
        preferred.append(gun)
        if slot is None:
            free=next((i for i in (1,2,3) if i not in guns),None)
            if not free:
                replace=[i for i,g in guns.items() if g not in preferred and g in (*WEAPONS,"pistol")]
                if not replace:
                    return
                free=max(replace,key=lambda i:order.index(guns[i]) if guns[i] in order else 99)
            if free in ammo and ammo[free] not in options:
                return stow(wm,"ammo",free,ammo[free],pid)
            if free in guns:
                return stow(wm,"guns",free,guns[free],pid)
            return Step("equip",dict(item=gun),dict(kind="equipped",slot="guns"),pid,"装备 "+gun)
        if len(preferred)==2:
            return


def clear_arc(wm,target,reach,spread):
    """Include the spray beyond the first bug. Skip shared games and blind sectors."""
    if wm.players or wm.mem.get("shared") or not wm.complete:
        return False
    distance=math.dist(wm.pos,target)
    if not distance:
        return False
    dx,dy=[(x-y)/distance for x,y in zip(target,wm.pos)]
    if not wm.visible([wm.pos[0]+reach*dx,wm.pos[1]+reach*dy]):
        return False
    for row in wm.view.get("entities",[]):
        if not row.get("pos") or row.get("type") in ("item-entity","corpse","resource","fire","stream"):
            continue
        x,y=[a-b for a,b in zip(row["pos"],wm.pos)]
        along=x*dx+y*dy
        if -1<along<=reach+2 and abs(x*dy-y*dx)<2.5+spread*max(0,along):
            if row.get("type")=="character" and math.hypot(x,y)<.5:
                continue
            return False
    return True


def burst(wm,target,gun,reason,pid,count,timeout):
    slot=loaded(wm,gun)
    if slot is None:
        return
    if wm.me.get("gun_index")!=slot:
        return select(slot,pid,"切换武器 · "+reason)
    pos=target[2:4]
    args=dict(target=pos,timeout=timeout,hold_position=True)
    expect=dict(kind="enemy",name=target[0],pos=pos,count=count)
    if gun==ROCKET:
        args["worm_only" if target[0]=="small-worm-turret" and target[1]=="turret" else "spawner_only"]=True
        expect["stationary"]=True
        expect["health"]=target[4] if len(target)>4 else None
    return Step("shoot",args,expect,pid,reason)


def swarm(wm,attackers,hp):
    if (not attackers or hp<wm.cfg["reflex"]["caution_hp"] or wm.mode!="normal"
            or any(r[1]!="unit" for r in attackers)):
        return
    from faiThink.reflex.reflex import strength
    weight=sum(strength(r[0]) for r in attackers)
    target=min(attackers,key=lambda r:math.dist(wm.pos,r[2:4]))
    d=math.dist(wm.pos,target[2:4])
    if weight>hp*32 or d<5:
        return
    group=len(attackers)>=2
    for gun,reach,reason in ((FLAME,14,"喷火枪压制虫群"),(TESLA,23,"特斯拉枪连锁清虫"),
                             ("combat-shotgun",12,"战斗霰弹枪清虫"),("shotgun",11,"霰弹枪清虫")):
        if not loaded(wm,gun) or d>reach or not group:
            continue
        if gun==FLAME and (wm.surface!="nauvis" or not clear_arc(wm,target[2:4],17,.16)):
            continue
        if gun.endswith("shotgun") and (weight>10*hp or not clear_arc(wm,target[2:4],18,.30)):
            continue
        return burst(wm,target,gun,reason,"reflex",len(attackers),1.2 if gun==FLAME else 2)


def bombard(wm,nest,pid):
    if (nest[1]!="unit-spawner" or not 18<=math.dist(wm.pos,nest[2:4])<=35
            or any(r[1]=="unit" and math.dist(wm.pos,r[2:4])<18 for r in wm.view.get("enemies",[]))):
        return
    return burst(wm,nest,ROCKET,"在掩护下连续发射火箭拆巢",pid,1,5)
