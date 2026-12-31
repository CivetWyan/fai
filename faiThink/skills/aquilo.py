"""Operate one small heated district on the landing floe."""
from faiThink.core.registry import contents, position
from faiThink.planners.aquilo import CRYO, ICEBERGS, PACK, PLATE, furnace, heat, workshop
from faiThink.skills.base import transfer, walk
from faiThink.skills.build import build_list
from faiThink.skills.frontier import harvest
from faiThink.skills.paving import pave


def own(wm,p,key):
    row=wm.at(p[key])
    if wm.registry.owns(wm.surface,row):
        return row
    return {}


def install(wm,p):
    if p["status"] in ("running","commissioning"):
        return True,None
    remote=p["id"]=="aquilo-science"
    if remote and not p.get("paved"):
        from faiThink.skills.ice_survey import clear_site, prepare
        if step:=clear_site(wm,p):
            return False,step
        if not wm.stock["ice-platform"]:
            from faiThink.skills.paving import OCEAN, coverage, ground
            if any(ground(wm,c) in OCEAN for c in coverage(p)):
                return False,ore(wm,p["id"])
    ready,step=pave(wm,p)
    if not ready:
        if remote:
            step=prepare(wm,p,step)
        return ready,step
    ready,step=build_list(wm,p)
    if ready:
        p.update(status="commissioning",installed=wm.tick)
    return ready,step


def bring(wm,p,row,item,n,key=None):
    if n<=0 or not wm.registry.owns(wm.surface,row):
        return
    if not wm.stock[item]:
        raise ValueError("玄冥星库存不足 "+item)
    step=transfer(wm,"insert",row,item,min(n,wm.stock[item]),p["id"],"低温工区补给 "+item)
    step.expect.update(planet_feed=True,feed_key=key or item)
    return step


def ore(wm,pid):
    return harvest(wm,ICEBERGS,pid,"采集浮冰上的锂和冰")


def smelt(wm,p,total,spare=0):
    """Collect on-site lithium before reserving space in the furnace."""
    pid=p["id"]
    ready,step=install(wm,p)
    if not ready:
        return False,step
    made=p.get("received",0)
    if made>=total:
        return True,None
    due=total-p.get("delivered",{}).get("lithium",0)
    if due>0 and wm.stock["lithium"]<min(40,due)+spare:
        return False,ore(wm,pid)
    row=own(wm,p,"machine")
    if not row:
        return False,walk(wm,p["machine"],"回锂板炉",project=pid)
    output=contents(row,"output")[PLATE]
    if output and (output>=20 or made+output>=total):
        action=transfer(wm,"take",row,PLATE,output,pid,"取回锂板")
        action.expect["ice_product"]=True
        return False,action
    if not contents(row,"fuel")["solid-fuel"] and row.get("status")!="working":
        return False,bring(wm,p,row,"solid-fuel",6)
    if due>0 and contents(row,"input")["lithium"]<50:
        return False,bring(wm,p,row,"lithium",min(40,due))
    return False,None


def preheated(wm,p):
    """Only installed, connected equipment and observed thawing can pass this gate."""
    rows=[wm.at(position(d)) for d in p["parts"]]
    if not all(wm.registry.owns(wm.surface,e) and not e.get("frozen") and e.get("status")!="frozen"
               for e in rows):
        p.pop("stable",None)
        return False
    hot=[e.get("temp",0) for e in rows if e["name"]=="heat-pipe"]
    hot_source=own(wm,p,"hot")
    melt=own(wm,p,"melt")
    steam=own(wm,p,"engine")
    if (not hot or min(hot)<30 or hot_source.get("temp",0)<500 or not melt.get("electric_net") or
            steam.get("electric_net")!=melt["electric_net"] or steam.get("status")!="working"
            or melt.get("status") in ("no_power","low_power") or not contents(steam,"fluid")["steam"]):
        p.pop("stable",None)
        return False
    t=wm.view["t"]
    p["thermal"]=dict(tick=t,minimum=min(hot),network=melt["electric_net"],
                      steam=contents(steam,"fluid")["steam"],engine=steam["unit"])
    if t-p.setdefault("stable",t)<3600:
        return False
    p.update(status="running")
    p.setdefault("qualified",t)
    return True


def keep_hot(wm,p):
    tower=own(wm,p,"hot")
    melt=own(wm,p,"melt")
    fuel=own(wm,p,"fuel_box")
    ice=own(wm,p,"ice_box")
    pid=p["id"]
    if not (tower and melt and fuel and ice):
        return walk(wm,p["hot"],"核对供热设备",project=pid)
    sent=p.get("delivered",{})
    if not sent.get("ignition"):
        return bring(wm,p,tower,"rocket-fuel",10,"ignition")
    if not sent.get("first-ice"):
        return bring(wm,p,melt,"ice",20,"first-ice")
    if (contents(fuel)["rocket-fuel"]<5 and wm.stock["rocket-fuel"] and
            tower.get("temp",0)<590):
        return bring(wm,p,fuel,"rocket-fuel",12)
    if (not contents(tower,"fuel")["rocket-fuel"] and tower.get("status")=="no_fuel" and
            wm.stock["rocket-fuel"]):
        return bring(wm,p,tower,"rocket-fuel",10,"ignition")
    if contents(ice)["ice"]<20 and wm.stock["ice"]:
        return bring(wm,p,ice,"ice",50)
    if contents(ice)["ice"]<12 and not wm.stock["ice"]:
        return ore(wm,pid)


def make(wm,p,count):
    pid=p["id"]
    if p.get("received",0)>=count:
        return True,None
    ready,step=install(wm,p)
    if not ready:
        return False,step
    row=own(wm,p,"machine")
    if not row:
        return False,walk(wm,p["machine"],"检查低温装配",project=pid)
    finished=contents(row,"output")[CRYO]
    if finished:
        step=transfer(wm,"take",row,CRYO,finished,pid,"取回低温工厂")
        step.expect["ice_product"]=True
        return False,step
    for key,n in ((PLATE,20),("processing-unit",20),("superconductor",20),("refined-concrete",40)):
        paid=p.get("delivered",{}).get(key,0)
        if paid<count*n:
            return False,bring(wm,p,row,key,min(n,count*n-paid))
    return False,None


def opening(wm,trial=False):
    if not wm.complete or not wm.fresh("view","inv","research") or wm.surface!="aquilo":
        return
    ps=wm.registry.projects
    grid=ps.get("aquilo-core") or heat(wm)
    if not grid:
        return ore(wm,"aquilo-clear")
    smelter=ps.get("aquilo-smelt") or furnace(wm,grid)
    ready,step=smelt(wm,smelter,20)
    if not ready:
        return step
    if CRYO not in wm.done:
        return
    ready,step=install(wm,grid)
    if not ready:
        return step
    plant=ps.get("aquilo-maker") or workshop(wm,grid)
    ready,step=install(wm,plant)
    if not ready:
        return step
    count=1 if trial else 3
    if plant.get("received",0)<count:
        if count>1:
            ready,step=smelt(wm,smelter,count*20)
            if not ready:
                return step
        if step:=keep_hot(wm,grid):
            return step
        ready=preheated(wm,grid)
        if not ready and not grid.get("qualified"):
            return
        ready,step=make(wm,plant,count)
        if not ready:
            return step
    if PACK not in wm.done:
        return
    if trial:
        wm.mem["goal_complete"]=True
        return
    return production(wm,grid,smelter,plant)


def production(wm,grid,smelter,plant):
    from faiThink.skills.ice_survey import discover
    wm.local.setdefault("cold_ready",wm.tick)
    p=wm.registry.projects.get("aquilo-science")
    if not p:
        p,step=discover(wm)
        if not p:
            return step
    if not p.get("reserved"):
        # The first 60 plates went into the three plants. Keep enough
        # lithium separate for coolant and measure an actual production run.
        ready,step=smelt(wm,smelter,145,spare=13)
        if not ready:
            return step
        if wm.stock["lithium"]<13 or wm.stock["ice"]<365 or wm.stock["ice-platform"]<p["platforms"]:
            return ore(wm,p["id"])
        p["reserved"]=wm.tick
    ready,step=install(wm,p)
    if not ready:
        return step
    if step:=keep_hot(wm,p):
        return step
    if not p.get("qualified") and not preheated(wm,p):
        return
    return feed_laboratory(wm,p)


def feed_laboratory(wm,p):
    pid=p["id"]
    line=own(wm,p,"machine")
    source=own(wm,p,"synthesis")
    split=own(wm,p,"split")
    box=own(wm,p,"outlet")
    if not (line and source and split and box):
        return walk(wm,p["cooling"],"巡检低温车间",project=pid)
    if contents(box)[PACK]:
        p.setdefault("started",wm.view["t"])
        p.setdefault("produced_tick",wm.view["t"])
        wm.registry.measure(wm,p,wm.cfg["factory"])
    if any(e.get("frozen") or e.get("status")=="frozen" for e in (line,source,split)):
        p.pop("stable",None)
        p.pop("qualified",None)
        p["status"]="commissioning"
        return
    ice=contents(split,"output")["ice"]
    if ice>=20 or (ice and split.get("status")=="full_output"):
        return transfer(wm,"take",split,"ice",ice,pid,"取出分离器副产冰")
    paid=p.get("delivered",{})
    for key in ("solid-fuel","lithium"):
        left=12-paid.get(key,0)
        if left>0:
            return bring(wm,p,source,key,left)
    for key,total,low,target in ((PLATE,85,8,45),("ice",255,18,50)):
        left=total-paid.get("pack-"+key,0)
        have=contents(line,"input")[key]
        if left>0 and have<=low:
            return bring(wm,p,line,key,min(left,target-have),"pack-"+key)
