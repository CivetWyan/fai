"""Complete a physical mining drill, reuse its caster, and produce metallurgic packs."""
import math

from faiThink.core.registry import contents, position, slot_key
from faiThink.planners.metal import ORE, PACK, hard_site, science_plant
from faiThink.planners.site_select import Site
from faiThink.planners.vulcanus import power
from faiThink.skills.base import part, transfer, walk
from faiThink.skills.build import build_list
from faiThink.skills.electric import nearest_pole
from faiThink.skills.frontier import harvest, reachable
from faiThink.skills.logistics_self import fetch
from faiThink.skills.planet_grid import solar
from faiThink.skills.storage import capacity
from faiThink.skills.vulcanus import CARBIDE, ROCKS, batch, foundries, quota, supply_batch

DRILL = "big-mining-drill"
PLATE = "tungsten-plate"
PID = "vulcanus-hard-ore"


def store_rock(wm):
    """Leave byproducts in labelled, retrievable bins. Don't put the target ore away."""
    if wm.frames["inv"]["main"]["free"]>=9:
        return
    for item,keep in [("stone",0),("iron-ore",150),("copper-ore",100)]:
        excess = wm.stock[item]-keep
        if excess < 50:
            continue
        prefix = "surplus-"+wm.surface+"-"+item+"-"
        bins = [q for k,q in wm.registry.projects.items() if k.startswith(prefix)]
        p = None
        for q in sorted(bins,key=lambda b:math.dist(wm.pos,position(b["parts"][0]))):
            pos = position(q["parts"][0])
            old = wm.registry.owned.get(slot_key(wm.surface,pos))
            if q["status"]=="running" and wm.stock["wooden-chest"]>2 and math.dist(wm.pos,pos)>30:
                continue
            if q["status"]!="running" or (old and capacity(old)>0):
                p = q
                break
        if p is None:
            rows = Site(wm).locate([part("wooden-chest",0.5,0.5)],wm.pos,margin=1)
            if not rows:
                raise ValueError("矿物副产物缺少安全仓储地点")
            p = wm.registry.register(prefix+str(len(bins)+1),wm.surface,wm.tick,"storage",rows,material=item)
        if p["status"]!="running":
            ready,step = build_list(wm,p)
            if not ready:
                return step
            p.update(status="running",started=wm.tick)
        pos = position(p["parts"][0])
        row = wm.at(pos)
        if not row:
            return walk(wm,pos,"返回矿石暂存箱",project=p["id"])
        if wm.registry.owns(wm.surface,row) and capacity(row)>0:
            return transfer(wm,"insert",row,item,min(excess,capacity(row)*50),p["id"],"储存火山岩副产物")


def approach_field(wm,target):
    """Move on charted ground towards an ore edge. Keep track of local dead ends."""
    dist = reachable(wm)
    visits = wm.local.setdefault("ore_approach",{})
    limit = wm.cfg["executor"]["walk_segment"]-3
    choices = []
    for (x,y),length in dist.items():
        if length>limit or length<9 or x%2 or y%2:
            continue
        key = f"{x//12},{y//12}"
        pos = [x+0.5,y+0.5]
        score = math.dist(pos,target)+0.1*length+(45 if wm.tick-visits.get(key,-100000)<10000 else 0)
        choices.append((score,key,pos))
    if choices:
        _,key,pos = min(choices)
        visits[key] = wm.tick
        return walk(wm,pos,"勘探安全的钨矿边缘",project=PID)


def hard_mine(wm):
    projects = wm.registry.projects
    p = projects.get(PID)
    if not p:
        if wm.local.get("ore_rock_fallback"):
            return True,None
        deposits = list(wm.local["resources"].get(ORE,{}).values())
        if not deposits or not wm.stock[DRILL]:
            wm.local["ore_rock_fallback"] = wm.tick
            return True,None
        target = min(deposits,key=lambda r:math.dist(wm.local["base"],r["pos"]))["pos"]
        active = wm.local.setdefault("ore_approach_started",wm.tick)
        parts = hard_site(wm,target)
        if not parts or math.dist(position(parts[0]),wm.pos)>39:
            # Seeing only protected ore from several positions is sufficient to
            # switch to surface rocks. Don't circle an inaccessible field.
            visits = wm.local.get("ore_approach",{})
            surveyed = len(visits)>=12 and any(r["name"]==ORE for r in wm.view["resources"])
            if not surveyed and wm.tick-active<10800:
                step = approach_field(wm,position(parts[0]) if parts else target)
                if step:
                    return False,step
            wm.local["ore_rock_fallback"] = wm.tick
            return True,None
        pos = position(parts[0])
        ready,step = solar(wm,[pos[0]-10,pos[1]+6],1,district=PID)
        if not ready:
            return False,step
        source = projects["solar-"+PID+"-1"]["pole"]
        power(wm,parts,source)
        p = wm.registry.register(PID,wm.surface,wm.tick,"electric",parts,resource=ORE,product=ORE,
                                 drill=pos,outlet=position(parts[1]),burners=[])
    if p["status"]=="running":
        return True,None
    ready,step = build_list(wm,p)
    if not ready:
        return False,step
    drill,box = wm.at(p["drill"]),wm.at(p["outlet"])
    if not drill or not box:
        return False,walk(wm,p["outlet"],"核实钨矿产量",project=PID)
    if wm.registry.owns(wm.surface,box) and contents(box)[ORE] and drill.get("electric_net"):
        p.update(status="running",started=wm.tick)
        return True,None
    return False,None


def ore_stock(wm,amount,pid):
    diff = amount-wm.stock[ORE]
    if diff<=0:
        return True,None
    if step := fetch(wm,ORE,pid,count=diff,minimum=diff):
        return False,step
    mine = wm.registry.projects.get(PID)
    if mine and mine["status"]=="running":
        if not wm.visible(mine["outlet"]):
            return False,walk(wm,mine["outlet"],"从大型采矿机收货",project=mine["id"])
        if step := fetch(wm,ORE,pid,count=diff,minimum=min(50,diff)):
            return False,step
        # Supplement slow extraction with nearby surface rocks.
        if diff<=25:
            return False,None
    return False,harvest(wm,ROCKS,pid,"补采钨矿")


def switch_to_plates(wm,p):
    """Archive drill receipts before changing recipe and output counter."""
    if p["recipe"]==PLATE:
        return True,None
    if not wm.stock[DRILL]:
        step = fetch(wm,DRILL,p["id"],count=1)
        if step:
            return False,step
        if not wm.visible(p["outlet"]):
            return False,walk(wm,p["outlet"],"取回当地生产的大型采矿机",project=p["id"])
        raise ValueError("等待大型采矿机入库")
    if not wm.visible(p["machine"]):
        return False,walk(wm,p["machine"],"返回铁水车间",project=p["id"])
    for f in p["inputs"]:
        if f["item"] in ("iron-ore","calcite"):
            continue
        box = wm.at(f["pos"])
        if not wm.registry.owns(wm.surface,box) or contents(box):
            raise ValueError("更换配方前需确认原上料箱已清空")
    old = next((f for f in p["inputs"] if f["item"]=="electric-mining-drill"),None)
    if not old:
        raise ValueError("未找到原电力采矿机上料箱")
    p["drill_receipt"] = dict(qualified=p["qualified"],delivered=dict(p["delivered"]),
                              withdrawn=p.get("withdrawn",0))
    p["parts"][1]["recipe"] = PLATE
    p["inputs"] = [dict(item=ORE,batch=12,low=4,pos=old["pos"])]
    p.update(recipe=PLATE,product=PLATE,status="building",withdrawn=0,delivered={})
    for k in ("started","qualified","produced_tick","withdraw_tick","working_tick"):
        p.pop(k,None)
    return True,None


def progress(wm,shop,maker,p):
    if "tungsten-steel" not in wm.done:
        return
    ready,step = switch_to_plates(wm,p)
    if not ready:
        return step
    if not p.get("qualified"):
        ready,step = batch(wm,p,1)
        if not ready:
            return step
    if PACK not in wm.done:
        return
    ready,step = hard_mine(wm)
    if not ready:
        return step
    ready,step = foundries(wm,shop,maker,4)
    if not ready:
        return step
    line = wm.registry.projects.get("vulcanus-science")
    if not line:
        target = [-22+maker["machine"][0],35+maker["machine"][1]]
        if math.dist(wm.pos,target)>20:
            return walk(wm,target,"确认铸造厂和熔岩岸之间的走廊",project="vulcanus-science")
        line = science_plant(wm,target,nearest_pole(wm,target))
    if line["status"] in ("building","degraded","installed"):
        ready,step = build_list(wm,line)
        if not ready:
            return step
        line.update(status="commissioning")
    return produce(wm,shop,p,line)


def plate_quota(plates, count):
    """Keep the melting cell supplied even after switching the other foundry's recipe."""
    if plates["recipe"]!=PLATE or not plates.get("drill_receipt"):
        raise ValueError("缺少原铸造车间交接记录")
    batches = math.ceil(count/1.5)
    # The first drill cost 200 molten iron. Budget no productivity on the fluid side.
    melts = math.ceil((200+10*batches)/500)
    original = plates["drill_receipt"]["delivered"]
    for item,i,amount in (("iron-ore",5,50*melts),("calcite",7,melts)):
        if not any(f["item"]==item for f in plates["inputs"]):
            feed = plates["parts"][i]
            if feed["item"]!="steel-chest":
                raise ValueError("原铁水车间的上料箱已变更")
            plates["inputs"].append(dict(item=item,batch=0,low=1,pos=position(feed)))
        quota(plates,{item:max(0,amount-original.get(item,0))})
    quota(plates,{ORE:4*batches})


def produce(wm,shop,plates,line):
    """Stock materials in bulk. Deliver in lots small enough for the local supply."""
    pid = line["id"]
    paid = line.setdefault("delivered",{})
    box = wm.at(line["outlet"])
    if wm.registry.owns(wm.surface,box) and contents(box)[PACK]:
        line.setdefault("started",wm.view["t"])
        line.setdefault("produced_tick",wm.view["t"])
        wm.registry.measure(wm,line,wm.cfg["factory"])
    portions = line.setdefault("portions",0)
    if portions>=line.get("prepared",0):
        target = portions+32
        needed = 220+12*target
        quota(shop,{"coal":needed*2,ORE:needed*2})
        if shop.get("withdrawn",0)<needed:
            ready,step = batch(wm,shop,needed)
            if not ready:
                return step
            return fetch(wm,CARBIDE,pid,count=needed-shop.get("withdrawn",0))
        if plates.get("withdrawn",0)<8*target:
            plate_quota(plates,8*target)
            ready,step = batch(wm,plates,8*target)
            if not ready:
                return step
            return fetch(wm,PLATE,pid,count=8*target-plates.get("withdrawn",0))
        quota(line,{"calcite":math.ceil(target*4*200/250)+4})
        if step := supply_batch(wm,line):
            return step
        if paid.get("calcite",0)<line["inputs"][0]["batch"]:
            return
        line["prepared"] = target
    if not wm.visible(line["outlet"]):
        return walk(wm,line["outlet"],"核对冶金科研包",project=pid)
    if wm.tick-line.get("last_portion",-100000)<900:
        return
    quota(line,{CARBIDE:12*(portions+1),PLATE:8*(portions+1)})
    if step := supply_batch(wm,line):
        return step
    if all(paid.get(f["item"],0)>=f["batch"] for f in line["inputs"]):
        line.update(portions=portions+1,last_portion=wm.tick)
