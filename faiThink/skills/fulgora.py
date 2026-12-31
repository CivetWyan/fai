"""Use scrap on Fulgora. Measure actual sorted stock; recycling yields are stochastic."""
import math
from collections import Counter

from faiThink.config import prototypes
from faiThink.core.registry import contents, slot_key
from faiThink.planners.fulgora import link_power, salvage_site
from faiThink.planners.site_select import Site
from faiThink.skills.base import Step, footprint, part, transfer, walk
from faiThink.skills.build import build_list
from faiThink.skills.frontier import explore

ORE = "holmium-ore"
PRODUCT = "electromagnetic-science-pack"


def plants(wm):
    return [p for p in wm.registry.projects.values() if p["surface"]==wm.surface
            and p["kind"]=="salvage" and p["status"]!="abandoned"]


def bins(wm):
    for p in plants(wm):
        for pos in p["outlets"]:
            stored = wm.registry.owned.get(slot_key(wm.surface,pos))
            if stored:
                yield wm.at(pos) or stored


def scrap_stock(wm):
    total = Counter()
    for e in bins(wm):
        total.update(contents(e))
    return total


def collect(wm,item,amount,pid,minimum=1):
    if amount<=0:
        return
    rows = list(bins(wm))
    rows.sort(key=lambda e: (-contents(e)[item],math.dist(e["pos"],wm.pos)))
    for e in rows:
        pos = e["pos"]
        if wm.visible(pos):
            if wm.registry.owns(wm.surface,e) and contents(e)[item]>=min(minimum,amount):
                return transfer(wm,"take",e,item,min(contents(e)[item],amount),pid,"从回收区取 "+item)
        elif contents(e)[item] or wm.tick-e.get("last",0)>3600:
            return walk(wm,pos,"盘点回收区的 "+item,project=pid)


def slots(box):
    data = prototypes()["items"]
    return sum(math.ceil(n/data[item]["stack_size"]) for item,n in contents(box).items() if item in data)


def make_room(wm):
    """Move bulky noncritical items to dedicated storage before either output fills up."""
    pending = wm.local.get("salvage_move")
    if pending:
        pid = pending["pid"]
        item = pending["item"]
        amount = min(pending["count"],wm.stock[item]-pending["before"])
        if amount<=0:
            wm.local.pop("salvage_move")
        else:
            p = wm.registry.projects[pid]
            box = wm.at(p["outlet"])
            if not wm.visible(p["outlet"]):
                return walk(wm,p["outlet"],"回收物入库",project=pid)
            if wm.registry.owns(wm.surface,box):
                return transfer(wm,"insert",box,item,amount,pid,"暂存回收副产物")
            wm.local.pop("salvage_move")
    if wm.frames["inv"]["main"]["free"]<4:
        return
    for row in bins(wm):
        box = wm.at(row["pos"])
        if not wm.registry.owns(wm.surface,box) or box.get("summary") or slots(box)<36:
            continue
        stock = contents(box)
        data = prototypes()["items"]
        candidates = ("iron-gear-wheel","solid-fuel","concrete","copper-cable","advanced-circuit")
        item = max(candidates,key=lambda k:stock[k]//data[k]["stack_size"])
        size = data[item]["stack_size"]
        if stock[item]<size:
            continue
        for i in range(3):
            pid = "salvage-storage-"+str(box["unit"])+"-"+str(i)
            p = wm.registry.projects.get(pid)
            if not p:
                if not wm.stock["steel-chest"]:
                    return
                rows = Site(wm).locate([part("steel-chest",.5,.5)],box["pos"],radius=12)
                if not rows:
                    return
                p = wm.registry.register(pid,wm.surface,wm.tick,"surplus",rows,
                        outlet=[rows[0]["x"],rows[0]["y"]])
            if p["status"]!="running":
                ready,step = build_list(wm,p)
                if not ready:
                    return step
                p.update(status="running",started=wm.tick)
            store = wm.at(p["outlet"])
            if not wm.registry.owns(wm.surface,store) or store.get("summary"):
                continue
            stacks = min(10,stock[item]//size,48-slots(store),wm.frames["inv"]["main"]["free"]-2)
            if stacks<=0:
                continue
            wm.local["salvage_move"] = dict(pid=pid,item=item,count=stacks*size,before=wm.stock[item])
            return transfer(wm,"take",box,item,stacks*size,pid,"腾出回收出料空间")


def supplement(wm):
    """Use spare drills for slow orders, leaving the science site equipment intact."""
    group = plants(wm)
    for p in group[4:]:
        if p["status"]!="running":
            return commission(wm,p)
    if (len(group)<4 or len(group)>=6 or wm.stock["electric-mining-drill"]<1
            or wm.stock["accumulator"]<150 or wm.stock["medium-electric-pole"]<20
            or wm.stock["fast-inserter"]<12 or wm.stock["steel-chest"]<12
            or wm.stock["stone-brick"]<36 or wm.stock["processing-unit"]<6
            or wm.stock["steel-plate"]<28 or wm.stock["iron-gear-wheel"]<40
            or wm.tick-wm.local.get("assessed_scrap",-50000)<7200):
        return True,None
    if not any(wm.visible(q["machine"]) for q in group):
        return True,None
    if wm.stock["concrete"]<20:
        if step := collect(wm,"concrete",20-wm.stock["concrete"],"fulgora-plates"):
            return False,step
        return True,None
    wm.local["assessed_scrap"] = wm.tick
    p = salvage_site(wm,len(group)+1)
    if not p:
        return True,None
    if len(p["drills"])>wm.stock["electric-mining-drill"]:
        del wm.registry.projects[p["id"]]
        return True,None
    return commission(wm,p)


def commission(wm,p):
    if p["status"] in ("building","installed","degraded"):
        ready,step = build_list(wm,p)
        if not ready:
            return False,step
        p.update(status="commissioning",started=wm.tick)
    if not all(wm.visible(pos) for pos in p["outlets"]+[p["machine"]]):
        return False,walk(wm,p["machine"],"检查废料回收机",project=p["id"])
    machine = wm.at(p["machine"])
    if not wm.registry.owns(wm.surface,machine) or not machine.get("electric_net"):
        return False,None
    if not all(wm.registry.owns(wm.surface,r:=wm.at(pos)) and r.get("electric_net")==machine["electric_net"]
               for pos in p["drills"]):
        return False,None
    output = Counter()
    for pos in p["outlets"]:
        row = wm.at(pos)
        if not wm.registry.owns(wm.surface,row) or "..." in contents(row):
            return False,None
        output.update(contents(row))
    if not output or output["scrap"]:
        return False,None
    p.update(status="running",first_products=dict(output),network=machine["electric_net"])
    p.setdefault("qualified",wm.tick)
    return True,None


def starting_chips(wm,pid):
    """Recover just enough components by hand to bootstrap mechanical recycling."""
    item="processing-unit"
    need=6-wm.stock[item]
    if need<=0 or wm.stock["recycler"]:
        return
    if step:=collect(wm,item,need,pid):
        return step
    if wm.queued:
        wm.mem["waiting"]="回收废料，准备第一台回收机"
        return
    n=min(40,wm.stock["scrap"])
    if n:
        return Step("craft",dict(recipe="scrap-recycling",count=n,wait=False),
                    dict(kind="stock",item="scrap",before=wm.stock["scrap"],delta=-1),pid,
                    "就地回收废料，获取回收机所需蓝电路")
    if any(p["name"]=="scrap" for p in wm.view.get("resources",[])):
        return Step("mine",dict(target="scrap",count=20,timeout=80),
                    dict(kind="stock",item="scrap",before=0,delta=1),pid,"采掘雷神星废料")
    return explore(wm,["scrap"],pid)


def recycle(wm,count):
    waiting = False
    for i in range(1,count+1):
        pid = "fulgora-recovery-"+str(i)
        p = wm.registry.projects.get(pid)
        if p and p["status"]=="running":
            continue
        if p and not p.get("confirmed") and all(wm.visible(pos) for pos in p["drills"]):
            patch = {(x,y) for r in wm.view["resources"] if r["name"]=="scrap" for x,y,_ in r["tiles"]}
            if any(not patch.intersection(footprint(d)) for d in p["parts"]
                   if d["item"]=="electric-mining-drill"):
                del wm.registry.projects[pid]
                wm.mem["plan_version"]+=1
                p = None
        if not p:
            p = salvage_site(wm,i)
            if not p:
                return False,explore(wm,["scrap"],pid)
        if p["status"]=="building" and not wm.at(p["machine"]) and not wm.stock["recycler"] and wm.stock["processing-unit"]<6:
            return False,starting_chips(wm,pid)
        ready,step = commission(wm,p)
        if not ready:
            if step or p["status"]!="commissioning":
                return False,step
            waiting = True
    return not waiting,None


def reinforce(wm):
    pid = "fulgora-island-grid"
    p = wm.registry.projects.get(pid)
    if not p:
        group = plants(wm)
        centre = group[0]["machine"]
        close = [v for v in group if math.dist(v["machine"],centre)<40]
        if math.dist(wm.pos,centre)>20:
            return False,walk(wm,centre,"勘察废料岛储能位置",project=pid)
        rows = link_power(wm,close)
        if not rows:
            return True,None
        p = wm.registry.register(pid,wm.surface,wm.tick,"storage-grid",rows)
    if p["status"]!="running":
        ready,step = build_list(wm,p)
        if not ready:
            return False,step
        p.update(status="running",started=wm.tick)
    if wm.stock["scrap"]:
        for unit in plants(wm):
            for d in unit["parts"][-6:]:
                if d["item"]=="steel-chest" and [d["x"],d["y"]] not in unit["outlets"]:
                    row = wm.at([d["x"],d["y"]])
                    if wm.registry.owns(wm.surface,row) and not (set(contents(row))-{"scrap"}):
                        return False,transfer(wm,"insert",row,"scrap",wm.stock["scrap"],pid,"回收宝库废料")
    return True,None


def bootstrap(wm,trial=False):
    if wm.surface!="fulgora" or not wm.complete or not wm.fresh("view","inv"):
        return
    if "recycling" not in wm.done:
        return
    ready,step = recycle(wm,1)
    if not ready:
        return step
    if trial:
        if "holmium-processing" in wm.done and (wm.stock[ORE] or scrap_stock(wm)[ORE]):
            wm.mem["goal_complete"] = True
        return
    if not wm.local.get("recycling_online"):
        ready,step = recycle(wm,3)
        if not ready:
            return step
        wm.local["recycling_online"] = wm.tick
    if not wm.local.get("scrap_grid"):
        if "fulgora-recovery-4" in wm.registry.projects or (
                wm.stock["electric-mining-drill"]>=2 and wm.stock["iron-gear-wheel"]>=40
                and wm.stock["concrete"]>=20 and sum(len(p["drills"]) for p in plants(wm))<6):
            if "fulgora-recovery-4" in wm.registry.projects or salvage_site(wm,4):
                ready,step = recycle(wm,4)
                if not ready:
                    return step
        ready,step = reinforce(wm)
        if not ready:
            return step
        wm.local["scrap_grid"] = wm.tick
    if "holmium-processing" not in wm.done:
        return
    if step := make_room(wm):
        return step
    if (wm.mem.get("shortage") or {}).get(ORE,0)>=12 or any(
            p["status"]!="running" for p in plants(wm)[4:]):
        ready,step = supplement(wm)
        if not ready:
            return step
    from faiThink.skills.electromagnetics import production
    return production(wm)
