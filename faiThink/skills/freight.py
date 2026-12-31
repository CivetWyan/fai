"""Build and commission one private mineral shuttle in observed, reachable sections."""
from math import dist

from faiThink.core.registry import contents,position,slot_key
from faiThink.planners.rail_freight import SIGNAL,STOP,TRACK,point
from faiThink.skills.base import Step,direction,footprint,walk
from faiThink.skills.logistics_self import supply
from faiThink.skills import railway


def project(p):
    return bool(p and p.get("kind")=="belt-mine" and p.get("freight") and p.get("owner")=="self"
                and p.get("regional_mine") and p.get("surface")=="nauvis" and p.get("reserve_ore")
                and p.get("rail_line")==p.get("district") and p.get("status")!="abandoned")


def rails(p):
    if not project(p):
        return p["rails"]
    rows=[r for r in p["parts"] if r["item"]==TRACK]
    return sorted(rows,key=lambda r:dist(position(r),p["origin"]))


def receipt(wm,p,pos,item):
    row=wm.registry.owned.get(slot_key(wm.surface,pos))
    return row if (row and row["project"]==p["id"] and row["name"]==item and row.get("unit")) else None


def matched(wm,p,e):
    return (wm.registry.owns(wm.surface,e) and receipt(wm,p,e["pos"],e["name"])
            and not e.get("force") and not e.get("deconstruct") and not e.get("upgrade_to"))


def own_carriage(wm,e):
    """Moving stock cannot have a static tile receipt. Bind all three unit numbers."""
    if (wm.players or wm.mem.get("shared") or not wm.complete or not wm.fresh("world","view")
            or e.get("force") or e.get("ghost") or not e.get("unit") or not e.get("train_id")):
        return False
    for p in wm.registry.projects.values():
        if (p.get("surface")!=wm.surface or p.get("owner")!="self" or e["unit"] not in p.get("cars",())
                or p.get("status")=="abandoned" or e.get("driver") or e.get("passenger")):
            continue
        if p.get("kind")=="rail-network":
            from faiThink.skills.train_order import train
            tr=train(wm,p)
            if (tr and tr["id"]==e["train_id"] and p["rolling"][p["cars"].index(e["unit"])]["item"]==e["name"]):
                return True
        if p.get("retired") and p.get("replaced_by") and p.get("kind")=="belt-mine":
            from faiThink.skills.retire_train import at_home
            tr=at_home(wm,p)
            if tr and tr.get("manual") and e["unit"] in tr["carriage_units"]:
                return True
    for pid in wm.mem.get("factory_bus",{}).get("jobs",()):
        p=wm.registry.projects.get(pid)
        if (not project(p) or p["surface"]!=wm.surface or not p.get("auto_tick")
                or e["train_id"]!=p.get("train_id") or e["unit"] not in p.get("cars",())):
            continue
        tr=railway.train(wm,p)
        if (tr and not tr.get("manual") and tr["id"]==e["train_id"]
                and p["rolling"][p["cars"].index(e["unit"])]["item"]==e["name"]):
            return True
    return False


def segment(p,first,count):
    rows=rails(p)
    if (type(first)!=int or type(count)!=int or first<0 or not 1<=count<=8
            or first+count>len(rows) or p["track"]["count"]!=len(rows)):
        return []
    selected=rows[first:first+count]
    for i,r in enumerate(selected,first):
        if (position(r)!=point(p["origin"],p["heading"],2*i)
                or r.get("rail_line")!=p["rail_line"] or direction(r["direction"])!=p["track"]["direction"]):
            return []
    return selected


def arguments(p,first,count):
    return dict(start=point(p["origin"],p["heading"],2*first-1),direction=p["track"]["direction"],count=count)


def permitted(wm,p,step):
    from faiThink.social.ownership import may_build
    order=step.expect
    first,count=order.get("first"),order.get("count")
    parts=segment(p,first,count)
    cursor=wm.me.get("cursor") or {}
    return (parts and wm.fresh("inv","view","self","world") and p.get("held")==cursor.get("name")=="rail"
            and cursor.get("count",0)>=count and cursor.get("quality") in (None,"normal")
            and step.args==arguments(p,first,count) and order["kind"]=="track"
            and order.get("pos")==position(parts[0]) and not wm.me.get("remote_view")
            and all(dist(wm.pos,position(r))<=wm.me.get("build_distance",0)-.3
                    and not wm.at(position(r),ghosts=True) and not receipt(wm,p,position(r),TRACK)
                    for r in parts)
            and may_build(wm,{t for r in parts for t in footprint(r)}))


def laid(wm,p,step):
    rows=segment(p,step.expect.get("first"),step.expect.get("count"))
    return bool(rows and all((e:=wm.at(position(r),TRACK)) and e.get("unit")
                 and not e.get("force") and e.get("dir",-1)%8==direction(r["direction"])%8 for r in rows))


def build_rails(wm,p):
    """Lease the cursor only for this measured span, never throughout a depot trip."""
    rows=rails(p)
    missing=[i for i,r in enumerate(rows) if not receipt(wm,p,position(r),TRACK)]
    held=railway.cursor(wm)
    if held and held!=p.get("held"):
        raise ValueError("保留其他手持物品")
    if not missing:
        p.setdefault("laid",wm.tick)
        if held=="rail":
            return True,railway.stow(p)
        return False,None
    p.pop("laid",None)
    if held and held!="rail":
        return True,railway.stow(p)
    first=missing[0]
    if not held:
        stock=wm.stock["rail"]
        if not wm.queued and stock<min(18,len(missing)):
            from faiThink.plan.economy import hand_bill
            from faiThink.skills.base import craft
            target={"rail":min(len(missing),160)}
            bill=hand_bill(target,wm.stock,wm.done)
            if not bill.missing and not bill.locked and (n:=bill.crafts["rail"]):
                return True,craft(wm,"rail",min(n,wm.cfg["executor"]["max_craft"]),p["id"],"沿途预制下一捆直轨")
        if not stock:
            if wm.queued["rail"] and dist(wm.pos,position(rows[first]))>7:
                return True,walk(wm,position(rows[min(len(rows)-1,first+2)]),"带着在制直轨接续路基",3,p["id"])
            _,step=supply(wm,{"rail":min(len(missing),160)},p["id"])
            return True,step
    if (not wm.visible(position(rows[first])) or dist(wm.pos,position(rows[first]))>7):
        if held:
            return True,railway.stow(p)
        end=next((i for i in missing if i>first and i-first>=2),first)
        near=position(rows[min(end,first+2)])
        return True,walk(wm,near,"沿货运线检查下一段路基",3,p["id"])
    if not held:
        slot=max((r for r in wm.frames["inv"]["main"]["slots"] if r[1]=="rail"
                  and (len(r)<4 or r[3]=="normal")),key=lambda r:r[2],default=None)
        if not slot:
            raise ValueError("铁路需要普通品质轨道")
        return True,Step("hold",dict(slot=slot[0]),dict(kind="cursor",value="rail"),
                         p["id"],"拿取本段直轨")
    count=0
    limit=min(8,wm.me["cursor"]["count"])
    for i in missing[:limit]:
        r=rows[i]
        if i!=first+count or dist(wm.pos,position(r))>wm.me.get("build_distance",0)-.3:
            break
        if wm.at(position(r),ghosts=True) or not wm.visible(position(r)):
            break
        count+=1
    if count<1:
        return True,railway.stow(p)
    step=Step("lay_straight_track",arguments(p,first,count),
              dict(kind="track",first=first,count=count,pos=position(rows[first])),
              p["id"],"铺设并核对货运线直轨","act")
    return True,step


def verify_terminals(wm,p):
    """Bind actual station names and opposing signals to receipts for this track."""
    ordered=rails(p)
    checks=p.setdefault("rail_checks",{})
    # Approach the far stop first if the worker is already at the mine.
    targets=[]
    for i,pos in enumerate(p["stops"]):
        key="stop"+str(i)
        old=receipt(wm,p,pos,STOP)
        end=receipt(wm,p,position(ordered[-1 if i else 0]),TRACK)
        if not old or not end:
            raise ValueError("待恢复货运站或站台轨道")
        if wm.visible(pos):
            e=wm.at(pos,STOP)
            if not matched(wm,p,e) or not e.get("station") or e.get("rail")!=end["unit"]:
                raise ValueError("货运站并未接在专用轨道上")
            checks[key]=dict(unit=e["unit"],rail=end["unit"],station=e["station"])
        q=checks.get(key,{})
        if q.get("unit")!=old["unit"] or q.get("rail")!=end["unit"]:
            targets.append(pos)
    linked={e["unit"] for r in ordered if (e:=receipt(wm,p,position(r),TRACK))}
    for i,pos in enumerate(p["signals"]):
        key="signal"+str(i)
        old=receipt(wm,p,pos,SIGNAL)
        if not old:
            raise ValueError("待恢复货运信号")
        if wm.visible(pos):
            e=wm.at(pos,SIGNAL)
            r=next(r for r in p["parts"] if r["item"]==SIGNAL and position(r)==pos)
            if (not matched(wm,p,e) or not e.get("rails") or not set(e["rails"])<=linked
                    or e.get("dir")!=direction(r["direction"])):
                raise ValueError("信号未对准货运轨道")
            checks[key]=dict(unit=e["unit"],rails=e["rails"])
        q=checks.get(key,{})
        if q.get("unit")!=old["unit"] or not set(q.get("rails",()))<=linked:
            targets.append(pos)
    if targets:
        return walk(wm,min(targets,key=lambda pos:dist(pos,wm.pos)),"核对实铺轨道、车站与信号",4,p["id"])
    names=[checks["stop1"]["station"],checks["stop0"]["station"]]
    if len(set(names))!=2 or (p.get("names") and p["names"]!=names):
        raise ValueError("货运站重名或时刻表的车站已变")
    p.update(names=names,built=wm.tick)


def delivered(wm,p):
    """Require an automatic train and ore on its own discharge, not merely working drills."""
    if not p.get("auto_tick") or len(p.get("cars",()))!=3 or not wm.complete:
        return False
    tr=railway.train(wm,p)
    if not tr or tr.get("manual") or tr.get("id")!=p.get("train_id"):
        return False
    if tr.get("station")!=p["names"][1]:
        return False
    wagon=wm.find(p["cars"][1])
    if not wagon or wagon["name"]!="cargo-wagon" or dist(wagon["pos"],p["rolling"][1]["pos"])>1.2:
        return False
    sample=wm.at(p["outlet"],"transport-belt")
    if not matched(wm,p,sample):
        return False
    cargo=[k for lane in sample.get("belt",{}).values() for k,n in lane if n>0]
    return bool(cargo and set(cargo)=={p["reserve_ore"]})


def commission(wm,p):
    pid=p["id"]
    if step:=verify_terminals(wm,p):
        return step
    i=len(p.get("cars",[]))
    if railway.cursor(wm) and railway.cursor(wm)!=p.get("held"):
        raise ValueError("保留其他手持物品")
    if railway.cursor(wm) and (i==3 or railway.cursor(wm)!=p["rolling"][i]["item"]):
        return railway.stow(p)
    if i<3:
        if not i and not railway.cursor(wm):
            ready,step=supply(wm,{"locomotive":2,"cargo-wagon":1},pid)
            if not ready:
                return step
        car=p["rolling"][i]
        return railway.prepare(wm,p,car["item"],1,car["pos"])
    tr=railway.train(wm,p)
    if p.get("auto_tick"):
        if tr and tr.get("state")=="no_path":
            raise ValueError("往返货运中断，检查车站和信号")
        p.update(status="installed",installed=wm.tick)
        return
    if not tr:
        if not all(wm.visible(d["pos"]) for d in p["rolling"]):
            return walk(wm,p["rolling"][1]["pos"],"核对矿车编组",5,pid)
        raise ValueError("未确认两端车头和货运车厢")
    if not all(contents(wm.find(unit) or {},"fuel")["coal"] for unit in (p["cars"][0],p["cars"][2])):
        wm.mem["waiting"]="等待工业煤带给两端车头加煤"
        return
    p.update(primed=wm.tick,train_id=tr["id"])
    return railway.dispatch(wm,p,tr)
