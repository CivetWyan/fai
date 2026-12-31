"""Reoccupy a known gun emplacement before rebuilding a repeatedly overrun mine."""
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.plan.economy import hand_bill
from faiThink.skills.base import craft,walk
from faiThink.skills.military import TOWER,MAGAZINES,reserve,rounds,reload_tower


def armed(wm,post):
    return any((e:=wm.registry.owned.get(slot_key(wm.surface,position(r))))
               and e.get("project")==post["id"] and e.get("name")==TOWER and rounds(e)>=8
               for r in post["parts"])


def breaches(wm,bus):
    """Use the actual loss sites. The nearest nest can be on the sheltered side."""
    for a in wm.local.get("breaches",()):
        q=a["pos"]
        if (a.get("lost",0)<10 or a.get("waves",0)<2 or not 0<=wm.tick-a["tick"]<90000
                or not 145<=dist(q,wm.local["base"])<=500):
            continue
        for k in bus.get("jobs",()):
            p=wm.registry.projects.get(k)
            if (p and p.get("kind")=="belt-mine" and p.get("installed") and p.get("owner")=="self"
                    and p.get("surface")==wm.surface and p.get("status")!="abandoned"
                    and (center:=p.get("capacity",{}).get("center")) and dist(q,center)<=30):
                yield a,p
                break


def exposed(wm,bus):
    if ("gun-turret" not in wm.done or wm.me.get("health",0)<225
            or wm.queued and not wm.queued[TOWER] or wm.frames["inv"].get("opened")
            or max(reserve(wm,k) for k in MAGAZINES)<36):
        return
    guards=list(wm.registry.local(wm.surface,TOWER))
    mission=bus.get("mission",{})
    options=[]
    for a,mine in breaches(wm,bus):
        q=a["pos"]
        if (dist(q,wm.pos)>85 or any(dist(g["pos"],q)<=14 and rounds(g)>=8 for g in guards)
                or any(e[1] in ("unit","unit-spawner","turret") and dist(q,e[2:4])<45
                       for e in wm.view.get("enemies",()))):
            continue
        for pid,post in wm.registry.projects.items():
            if (not pid.startswith("guard-sector-") or post.get("owner")!="self"
                    or post.get("surface")!=wm.surface or post.get("kind")!="defense"
                    or post.get("status")=="abandoned" or not post.get("parts")
                    or wm.tick<max(post.get("check_after",0),bus.get("mission_retry",{}).get(pid,0))
                    or dist(position(post["parts"][0]),q)>14 or armed(wm,post)):
                continue
            r=post["parts"][0]
            pos=position(r)
            key=slot_key(wm.surface,pos)
            if r["item"]!=TOWER or post.get("confirmed",{}).get(key)!=TOWER:
                continue
            live=wm.registry.owned.get(key)
            if live and (live["project"]!=pid or live["name"]!=TOWER):
                continue
            if not live and not (wm.stock[TOWER] or wm.queued[TOWER]):
                # Keep an affordable first drill or a carried spare. Do not
                # require the entire lost mine to fit in the backpack at once.
                bill=hand_bill({TOWER:1,"electric-mining-drill":1},wm.stock,wm.done)
                if bill.locked or bill.missing:
                    continue
            options.append((pid!=mission.get("site"),not bool(live),dist(pos,q),dist(wm.pos,pos),pid))
    if options:
        *_,distance,pid=min(options)
        return pid,round(distance)


def restore(wm,p):
    """One live, loaded gun is the receipt. No long shopping trip from the outpost."""
    from faiThink.planners.defense import service
    pid=p["id"]
    pos=position(p["parts"][0])
    gun=wm.registry.owned.get(slot_key(wm.surface,pos))
    if gun:
        if gun["project"]!=pid or gun["name"]!=TOWER or rounds(gun)>=8:
            return
        if not wm.visible(pos):
            return walk(wm,pos,"核对受袭矿区的炮塔弹药",tol=5,project=pid)
        step=reload_tower(wm,gun,target=20)
    elif not wm.stock[TOWER] and not wm.queued[TOWER]:
        return craft(wm,TOWER,1,pid,"先恢复矿区迎敌侧的机枪火力")
    else:
        step=service(wm,p)
    if (step and step.name in ("place","walk_to","move_items","insert","mine","cut_tree")
            and dist(step.expect.get("destination") or step.expect.get("pos") or pos,pos)<16):
        return step
