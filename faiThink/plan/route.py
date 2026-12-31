"""Advance one checked vessel from Nauvis to the selected planet, including recovery."""
from faiThink.plan.milestones import record
from faiThink.planners.expedition import cleared
from faiThink.skills.flight import flight
from faiThink.skills.passenger import grounded
from faiThink.skills.voyage import voyage


def selected(wm, requested=None):
    current=wm.mem.get("destination")
    if wm.mem.get("expedition"):
        return None
    # A launch order, passenger or pod can survive a process restart.
    for p in wm.registry.projects.values():
        if p.get("kind")!="orbital" or p.get("plan",{}).get("stage")!="inner":
            continue
        if (m:=p.get("mission")) and not m.get("returned"):
            current=m["planet"]
            break
    target=current or requested
    if target:
        wm.mem["destination"]=target
        if requested and target!=requested:
            wm.mem["waiting"]="已有航线，继续当前目的地 "+target
    return target


def shuttle_for(wm,target):
    return next((p for p in wm.registry.projects.values()
                 if p.get("kind")=="orbital" and p.get("plan",{}).get("stage")=="inner"
                 and p["plan"]["legs"][0]["end"]==target and
                 p.get("silo_id") in ("silo-1","silo-shuttle")),None)


def in_progress(wm,target):
    if not target:
        return False
    p=shuttle_for(wm,target)
    if not p:
        return False
    m=p.get("mission") or {}
    return not m.get("complete")


async def transfer(wm,store,target):
    """Own the entire interval through loading, a pod in flight and physical handover."""
    q=shuttle_for(wm,target)
    if not q or (not q.get("completed") and not q.get("mission")):
        wm.mem.update(milestone="M5.6",waiting="组装飞船并核验无人往返航线")
        if not cleared(wm.done,destination=target):
            wm.mem["waiting"]="等待飞船所需科技与目的地发现"
            return
        return await flight(wm,destination=target,contract=q["silo_id"] if q else "silo-shuttle")
    if "M5.6" not in wm.mem["finished"]:
        record(wm,store,"M5.6")
    m=q.get("mission",{})
    wm.mem["milestone"]={"vulcanus":"M6.1","fulgora":"M6.2","gleba":"M6.3"}[target]
    if not m.get("order",{}).get("provisioned"):
        wm.mem["waiting"]="分批发射登陆物资，核对枢纽实收"
    elif not grounded(wm,target):
        wm.mem["waiting"]="核对乘员位置、航程和着陆舱"
    else:
        wm.mem["waiting"]="建立接驳站并清点首批物资"
    step=await voyage(wm,target,trial=False)
    m=q.get("mission",{})
    if m.get("complete") and m.get("received") and grounded(wm,target):
        wm.mem.setdefault("landings",{})[target]=dict(tick=wm.tick,mission=m["id"],platform=q["index"])
        wm.mem["waiting"]="就地勘探，推进当地科研"
        store.commit(wm.tick,"planet_arrival",wm.mem["landings"][target],wm.mem)
    return step
