"""Install ordinary productivity modules through surveyed, owned module slots."""
from math import dist

from faiThink.core.registry import contents,position,slot_key
from faiThink.skills.base import Step,craft,transfer
from faiThink.skills.batch import available

ITEM="productivity-module"
SITES={"silo-1":"rocket-silo","bus-chemical-labs":"lab"}


def free_slot(e):
    inv=e.get("modules") or {}
    rows=inv.get("slots",[])
    size=inv.get("size",0)
    if (type(inv.get("index")) is not int or inv["index"]<=0 or type(size) is not int or
            not 1<=size<=4 or inv.get("free",0)<=0 or not isinstance(rows,list)
            or len(rows)+inv["free"]!=size):
        return
    used={r[0] for r in rows}
    return next((i for i in range(1,size+1) if i not in used),None)


def module_step(pid,e):
    slot=free_slot(e)
    if not slot or not e.get("unit"):
        return
    args=dict(entity=e["unit"],item=ITEM,count=1,inventory_index=e["modules"]["index"],slot=slot)
    expect=dict(kind="module",pos=e["pos"],name=SITES[pid],item=ITEM)
    return Step("put_into_slot",args,expect,pid,"安装产能插件 · "+("发射井" if pid=="silo-1" else "科研实验室"))


def permission(wm,step):
    """Refuse even an owned production input, an occupied slot or a changed unit."""
    pid=step.project
    args=step.args
    p=wm.registry.projects.get(pid,{})
    if (pid not in SITES or step.channel!="do" or step.name!="put_into_slot"
            or wm.surface!="nauvis" or wm.players or wm.mem.get("shared")
            or wm.me.get("remote_view") or wm.me.get("cursor") or not wm.complete
            or not wm.fresh("self","inv","view","world") or p.get("owner")!="self"
            or p.get("surface")!=wm.surface or p.get("transport")!="belt"
            or p.get("status") not in ("commissioning","installed","running")
            or type(args.get("entity")) is not int or type(args.get("count")) is not int
            or type(args.get("slot")) is not int or type(args.get("inventory_index")) is not int
            or not wm.stock[ITEM]):
        return "module installation requires a stocked private workshop"
    e=wm.find(args["entity"])
    if (not e or e.get("name")!=SITES[pid] or e.get("ghost") or e.get("force") or e.get("deconstruct")
            or e.get("quality") not in (None,"normal") or not wm.registry.owns(wm.surface,e)
            or dist(wm.pos,e["pos"])>min(9,wm.me.get("reach") or 6)):
        return "module target unavailable"
    key=slot_key(wm.surface,e["pos"])
    if (wm.registry.owned[key]["project"]!=pid or p.get("confirmed",{}).get(key)!=SITES[pid]
            or not any(r["item"]==SITES[pid] and position(r)==e["pos"] for r in p["parts"])):
        return "module target is not the confirmed machine"
    intended=module_step(pid,e)
    if not intended or intended.args!=args or intended.expect!=step.expect:
        return "module slot does not match the machine"


def observed(wm,step):
    row=wm.find(step.args["entity"])
    inv=(row or {}).get("modules") or {}
    return bool(row and row.get("pos")==step.expect["pos"] and row.get("name")==step.expect["name"]
                and wm.registry.owns(wm.surface,row) and inv.get("index")==step.args["inventory_index"]
                and any(r[:3]==[step.args["slot"],ITEM,1] and (len(r)==3 or r[3]=="normal")
                        for r in inv.get("slots",())))


def commissioning(wm,silo,*,passing):
    """A bounded trip for a running launch silo, never for a laboratory."""
    return bool(passing and silo.get("departures") and not silo.get("packing")
                and wm.mem.get("goal")=="auto" and wm.mode=="normal"
                and not wm.mem.get("shortage") and wm.me.get("health",0)>=200)


def on_route(wm):
    """Fit the launch silo on visits even during unrelated belt repair."""
    from faiThink.plan.silo_stock import silo_order
    from faiThink.plan.progress import safe_shift,survey_in_progress
    bus=wm.mem.get("factory_bus",{})
    silo=silo_order(wm)
    if (not silo or not silo.get("installed") or silo.get("packing")
            or wm.frames.get("inv",{}).get("opened") or survey_in_progress(bus)
            or wm.mem.get("flame_infill") or bus.get("infill_order")
            or not safe_shift(wm,bus) or wm.mem.get("shortage")):
        return
    # Only a confirmed machine with a free slot warrants the detour.
    if not any(free_slot(e) and e["project"]=="silo-1" and dist(wm.pos,e["pos"])<85
               and 0<=wm.tick-e.get("last",0)<7200 for e in wm.registry.local(wm.surface,"rocket-silo")):
        return
    step=install(wm,passing=True)
    if not step:
        return
    failure=wm.mem.get("failures",{}).get(step.key,{})
    if wm.tick-failure.get("tick",-10800)>=10800:
        return step


def install(wm,*,passing=False):
    """Use ready chips on local visits. Construction, flight and grid repairs take precedence."""
    sites=wm.registry.projects
    silo=sites.get("silo-1",{})
    launched=commissioning(wm,silo,passing=passing)
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.mem.get("expedition")
            or wm.mem.get("cargo") or wm.me.get("remote_view") or wm.me.get("cursor")
            or not wm.complete or not wm.fresh("self","world","view","inv")
            or wm.mem.get("power",{}).get("capacity_kw",0)<(21000 if launched else 25000) or not available(wm,ITEM)
            or not launched and wm.tick-wm.mem.get("under_attack",-10000)<1200):
        return
    from faiThink.plan.regional import brownout
    if brownout(wm):
        return
    if silo.get("status") not in ("commissioning","installed","running"):
        return
    targets=[]
    for pid,name in SITES.items():
        if passing and pid!="silo-1":
            continue
        if sites.get(pid,{}).get("status") not in ("commissioning","installed","running"):
            continue
        for e in wm.registry.local(wm.surface,name):
            if e["project"]==pid and free_slot(e):
                targets.append((pid!="silo-1",dist(wm.pos,e["pos"]),e["unit"],pid,e))
    if not targets:
        return
    stock=wm.stock
    # The silo goes first until
    # all four slots are visibly occupied, then laboratories on the way.
    if stock[ITEM]:
        for lab,d,_,pid,e in sorted(targets):
            if d>(78 if launched else 16) or not wm.visible(e["pos"]) or (lab and not targets[0][0]):
                continue
            live=wm.find(e["unit"])
            if not live or not (action:=module_step(pid,live)):
                continue
            failed=wm.mem.get("failures",{}).get(action.key,{})
            if wm.tick-failed.get("tick",-99999)<10800:
                continue
            if d>6 or not permission(wm,action):
                if not launched or d<=6 or detour(wm,silo):
                    return action
    if wm.queued or stock[ITEM]>=min(4,sum(t[-1]["modules"]["free"] for t in targets)):
        return
    if wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]+2:
        return
    for chip in ("advanced-circuit","electronic-circuit"):
        target=(10+5*min(4,targets[0][-1]["modules"]["free"]) if launched else 10)
        if stock[chip]>=target:
            continue
        binid="bus-pickup-"+chip
        depot=sites.get(binid,{})
        pos=depot.get("bins",{}).get(chip,{}).get("pos")
        if (pos and dist(wm.pos,pos)<=(65 if launched else 14 if passing else 7) and depot.get("status") in ("running","installed")
                and depot.get("owner")=="self" and depot.get("surface")==wm.surface):
            row=wm.at(pos)
            if (wm.registry.owns(wm.surface,row) and contents(row)[chip]>=(80 if passing else 40) and
                    (not launched or dist(wm.pos,pos)<=6 or detour(wm,silo)) and
                    wm.registry.owned[slot_key(wm.surface,pos)]["project"]==binid):
                return transfer(wm,"take",row,chip,40,binid,"顺路领取插件元件 "+chip)
        return
    if passing and (stock["electronic-circuit"]<25 or stock["advanced-circuit"]<15):
        return
    if min(t[1] for t in targets)<(85 if passing else 45):
        count=max(1,targets[0][-1]["modules"]["free"]-stock[ITEM]) if launched else 1
        return craft(wm,ITEM,count,targets[0][3],"预制产能插件")


def detour(wm,silo):
    since=wm.tick-silo.get("upgrade_visit",-18000)
    if since>=18000:
        silo["upgrade_visit"]=wm.tick
        return True
    return 0<=since<3600
