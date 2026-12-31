"""Short, receipt-checked right-hand track drags and wagon-specific commissioning."""
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.io.faibuild import FaiBuild
from faiThink.skills import railway
from faiThink.skills.base import Step,craft,walk
from faiThink.skills.freight import receipt
from faiThink.skills.logistics_self import supply


def project(wm,p):
    return bool(p and p.get("kind")=="rail-network" and p.get("traffic")=="right" and
                p.get("surface")==wm.surface=="nauvis" and p.get("owner")=="self" and
                p.get("status")!="abandoned" and not wm.players and not wm.mem.get("shared") and
                not wm.me.get("remote_view") and wm.complete and wm.fresh("inv","self","view","world"))


def segment(p,first,count):
    if (type(first)!=int or type(count)!=int or not 1<=count<=8 or first<0 or
            first+count>len(p["rails"])):
        return []
    rows=p["rails"][first:first+count]
    args=arguments(rows)
    computed,_,_=FaiBuild()._call("rail_network","expand",args["start"],args["direction"],args["steps"])
    return rows if computed==rows else []


def arguments(rows):
    return dict(start=rows[0]["start"],direction=rows[0]["heading"],steps=[r["step"] for r in rows])


def order(p,step):
    e=step.expect
    return segment(p,e.get("first"),e.get("count"))


def open_piece(wm,p,r):
    """Re-lay a destroyed piece over its own aligned ghost, never another planned rail."""
    from faiThink.social.ownership import own_rebuild
    pos=position(r)
    e=wm.at(pos,ghosts=True)
    if not e:
        return True
    if (not own_rebuild(wm,p["id"],e,r["item"]) or "dir" not in e or e.get("deconstruct")
            or wm.at(pos) or not wm.visible(pos)):
        return False
    return (e["dir"]-r["direction"])%(8 if r["item"]=="straight-rail" else 16)==0


def ground_ok(wm,p,step):
    from faiThink.social.ownership import may_build
    rows=order(p,step)
    hand=wm.me.get("cursor") or {}
    if (not rows or hand.get("name")!="rail" or hand.get("quality") not in (None,"normal")
            or p.get("held")!="rail" or hand["count"]<sum(r["cost"] for r in rows)
            or step.args!=arguments(rows) or step.expect.get("kind")!="track"
            or step.expect.get("pos")!=position(rows[0])):
        return False
    from rail_network import clearance
    return (all(dist(wm.pos,position(r))<=wm.me["build_distance"]-.3 and open_piece(wm,p,r)
                and slot_key(wm.surface,position(r)) not in wm.registry.owned for r in rows)
            and may_build(wm,set().union(*(clearance(r) for r in rows))))


def laid(wm,p,step):
    rows=order(p,step)
    return bool(rows and all((e:=wm.at(position(r),r["item"])) and e.get("unit") and not e.get("force")
                and (e.get("dir",-32)-r["direction"])%(8 if r["item"]=="straight-rail" else 16)==0 for r in rows))


def acknowledge(wm,p,step):
    if step.name=="lay_ground_track":
        for r in order(p,step):
            wm.registry.installed(wm.surface,wm.at(position(r),r["item"]),p["id"],wm.tick)
        p["last_rail"]=wm.tick
        p.pop("batch_start",None)
    else:
        railway.acknowledge(wm,step)


def permission(wm,p,step):
    if not project(wm,p):
        return "not an observed private railway"
    held=railway.cursor(wm)
    if p.get("shared_with") and not p.get("connected") and step.name!="stow_hand":
        from faiThink.skills.rail_connection import protected
        if step.name not in ("hold","lay_ground_track") or p.get("laid") or not protected(wm,p):
            return "shared trunk not protected for track construction"
    if step.name=="stow_hand":
        if held and held==p.get("held") and step.expect==dict(kind="cursor",value=None) and not step.args:
            return
    elif step.name=="hold":
        i=len(p.get("cars",()))
        item=("rail" if not p.get("laid") else p["rolling"][i]["item"]
              if p.get("built") and i<len(p["rolling"]) else None)
        if (not held and not wm.me.get("cursor_ghost") and item and step.expect==dict(kind="cursor",value=item)
                and any(r[0]==step.args.get("slot") and r[1]==item and (len(r)<4 or r[3]=="normal")
                        for r in wm.frames["inv"]["main"]["slots"])):
            return
    elif step.name=="lay_ground_track":
        if ground_ok(wm,p,step):
            return
    elif p.get("built"):
        from faiThink.skills.train_order import allowed
        if allowed(wm,p,step):
            return
    return "not the next order on this right-hand railway"


def unfinished(wm,p):
    return [i for i,r in enumerate(p["rails"]) if not receipt(wm,p,position(r),r["item"])]


def ground(wm,p):
    from faiThink.skills.gather import clear
    from faiThink.plan.economy import hand_bill
    pid=p["id"]
    rows=p["rails"]
    missing=unfinished(wm,p)
    held=railway.cursor(wm)
    if held and held!=p.get("held"):
        raise ValueError("其他手持物品不参与铁路施工")
    if not missing:
        p["rail_left"]=0
        p.setdefault("laid",wm.tick)
        if held=="rail":
            return railway.stow(p)
        return
    p.pop("laid",None)
    p.pop("built",None)
    first=missing[0]
    r=rows[first]
    remaining=sum(rows[i]["cost"] for i in missing)
    p["rail_left"]=remaining
    if held and (held!="rail" or wm.me["cursor"]["count"]<r["cost"]):
        return railway.stow(p)
    if not held:
        stock=wm.stock["rail"]
        target=dict(rail=min(remaining,240))
        if (dist(wm.pos,wm.local["base"])<105 and dist(wm.pos,position(r))>100 and not wm.queued
                and wm.frames["inv"]["main"]["free"]>8 and stock<target["rail"]
                and wm.tick-p.setdefault("batch_start",wm.tick)<5200):
            from faiThink.skills.logistics_self import fetch
            needs=hand_bill(target,wm.stock,wm.done).missing
            for item in ("steel-plate","iron-plate","stone"):
                n=needs[item]
                if n and (step:=fetch(wm,item,pid,count=max(n,70),minimum=min(n,25))):
                    return step
        if not wm.queued and stock<target["rail"]:
            bill=hand_bill(target,wm.stock,wm.done)
            if not bill.locked and not bill.missing and (n:=bill.crafts["rail"]):
                return craft(wm,"rail",min(n,wm.cfg["executor"]["max_craft"]),pid,"预制双线铁路和回环弯轨")
            # Start paying for the span even when a few pieces from the
            # other end cannot be funded yet. Craft while travelling.
            if stock<40 and target["rail"]>=40:
                small=hand_bill({"rail":40},wm.stock,wm.done)
                if not small.locked and not small.missing and (n:=small.crafts["rail"]):
                    return craft(wm,"rail",min(n,wm.cfg["executor"]["max_craft"]),pid,"先备可负担的铁路段")
        if stock<r["cost"]:
            if wm.queued["rail"] and dist(wm.pos,position(r))>7:
                return walk(wm,position(r),"带在制轨道前往双线工地",3,pid)
            return supply(wm,target,pid)[1]
    reach=wm.me["build_distance"]-.3
    if dist(wm.pos,position(r))>reach or not wm.visible(position(r)):
        if held:
            return railway.stow(p)
        near=next((position(rows[i]) for i in reversed(missing[:3]) if dist(position(r),position(rows[i]))<=5),
                  position(r))
        return walk(wm,near,"检查双线路基和转弯净空",2,pid)
    if not held:
        FaiBuild()
        from rail_network import clearance
        close=[rows[i] for i in missing[:5] if dist(wm.pos,position(rows[i]))<=reach]
        if action:=clear(wm,set().union(*(clearance(d) for d in close)),pid):
            return action
        slot=max((r for r in wm.frames["inv"]["main"]["slots"] if r[1]=="rail"
                  and (len(r)<4 or r[3]=="normal")),key=lambda r:r[2],default=None)
        if not slot:
            raise ValueError("需要普通品质铁路")
        return Step("hold",dict(slot=slot[0]),dict(kind="cursor",value="rail"),pid,"拿取本段双线轨道")
    chosen=[]
    left=wm.me["cursor"]["count"]
    for i in missing[:8]:
        d=rows[i]
        if (first+len(chosen)!=i or left<d["cost"] or dist(wm.pos,position(d))>reach
                or not wm.visible(position(d)) or not open_piece(wm,p,d)
                or (chosen and (chosen[-1]["end"]!=d["start"] or chosen[-1]["after"]!=d["heading"]))):
            break
        chosen.append(d)
        left-=d["cost"]
    if not chosen:
        p["retry"]=wm.tick+3000
        return railway.stow(p)
    return Step("lay_ground_track",arguments(chosen),
                dict(kind="track",first=first,count=len(chosen),pos=position(r)),pid,
                f"双线右行铺轨 · 剩 {remaining} 根轨道","act")


def construct(wm,p,*,protected=False):
    if not project(wm,p):
        return
    if p.get("shared_with") and not p.get("connected") and not protected:
        from faiThink.skills import rail_connection as joint
        if railway.cursor(wm)=="rail" and p.get("held")=="rail" and not joint.protected(wm,p):
            return railway.stow(p)
        return joint.control(wm,p)
    if not p.get("laid") or unfinished(wm,p):
        step=ground(wm,p)
        if step or not p.get("laid"):
            return step
    if railway.cursor(wm)=="rail" and p.get("held")=="rail":
        return railway.stow(p)
    if not p.get("installed") or p["status"] in ("degraded","building"):
        from faiThink.skills.district import construct as fit
        action=fit(wm,p)
        if action or p["status"]!="installed":
            return action
    if p.get("conversion") and not p.get("cars"):
        from faiThink.skills.district import construct as feeder
        for car in p["splices"]:
            for key in dict.fromkeys((car["mine"],car["link"])):
                origin=wm.registry.projects[key]
                if not origin.get("installed"):
                    action=feeder(wm,origin)
                    if action or not origin.get("installed"):
                        return action
    from faiThink.skills.train_order import commission
    return commission(wm,p)
