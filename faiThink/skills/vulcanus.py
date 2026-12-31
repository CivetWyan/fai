"""Vulcanus starter. Everything after landing comes from observed stocks or local resources."""
import math

from faiThink.core.registry import contents
from faiThink.planners.vulcanus import carbide, first_foundry, metallurgy_pair, steam_from_acid
from faiThink.skills.base import transfer, walk
from faiThink.skills.batch import observe
from faiThink.skills.build import build_list, relocate_bin
from faiThink.skills.electric import electric_mine, electric_site, nearest_pole
from faiThink.skills.frontier import explore, harvest, leave_pocket, reachable
from faiThink.skills.logistics_self import fetch
from faiThink.skills.oil import deposit, well
from faiThink.skills.planet_grid import solar

ACID = "sulfuric-acid-geyser"
ORE = "tungsten-ore"
CARBIDE = "tungsten-carbide"
ROCKS = ["huge-volcanic-rock","big-volcanic-rock","huge-volcanic-rock-hot","big-volcanic-rock-hot"]


def local_mine(wm,item):
    pid = wm.surface+"-"+item+"-mine"
    existing = wm.registry.projects.get(pid)
    if existing and existing.get("status")=="running":
        return True,None
    if not existing:
        if not any(r["name"]==item for r in wm.view.get("resources",[])):
            return False,explore(wm,[item],pid)
        if not wm.registry.projects.get("solar-"+pid+"-1"):
            site = electric_site(wm,item,smelt=False)
            if not site:
                return False,explore(wm,[item],pid)
            near = [site[0]["x"]+8,site[0]["y"]+5]
        else:
            near = wm.registry.projects["solar-"+pid+"-1"]["pole"]
        ready,step = solar(wm,near,1,district=pid)
        if not ready:
            return False,step
    step = electric_mine(wm,item,smelt=False,pid=pid)
    return wm.registry.projects.get(pid,{}).get("status")=="running",step


def quota(p, amounts):
    """Cumulative targets survive retries and withdrawals. Never pay a batch twice."""
    for f in p["inputs"]:
        key = f.get("key",f["item"])
        if key in amounts:
            f["batch"] = max(f["batch"],amounts[key])


def foundries(wm,shop,maker,count):
    if maker.get("completed_count",0)>=count:
        return True,None
    spent = wm.registry.projects.get("vulcanus-iron",{}).get("drill_receipt",{}).get("delivered",{}).get(CARBIDE,0)
    target = 50*count+spent
    if shop.get("withdrawn",0)<target and maker.get("delivered",{}).get(CARBIDE,0)<50*count:
        quota(shop,{"coal":2*target,ORE:2*target})
        if count<=2 and wm.stock[ORE]+shop.get("delivered",{}).get(ORE,0)<2*target:
            return False,harvest(wm,ROCKS,shop["id"],"采集下一批铸造厂需要的钨矿")
        ready,step = batch(wm,shop,target)
        if not ready:
            return False,step
    quota(maker,{"lubricant-barrel":math.ceil(count*20/50),"steel-plate":50*count,
                 "electronic-circuit":30*count,"refined-concrete":20*count,CARBIDE:50*count})
    ready,step = batch(wm,maker,count)
    if ready:
        maker["completed_count"] = count
    return ready,step


def supply_batch(wm,p):
    """Fill once, count only successful debits, and tolerate split loads."""
    paid = p.get("delivered",{})
    for feed in p["inputs"]:
        item = feed["item"]
        key = feed.get("key",item)
        owed = feed["batch"]-paid.get(key,0)
        if owed <= 0:
            continue
        load = min(owed,250)
        if item in ("coal","calcite") and load>wm.stock[item] and "electric-mining-drill" in wm.done:
            ready,step = local_mine(wm,item)
            if not ready:
                return step
            needed = load-wm.stock[item] + (5 if p["kind"]=="turbines" else 0)
            if step := fetch(wm,item,p["id"],count=needed,minimum=needed):
                return step
            mine = wm.registry.projects[wm.surface+"-"+item+"-mine"]
            if not wm.visible(mine["outlet"]):
                return walk(wm,mine["outlet"],"回到矿区收货",project=p["id"])
            return None
        if item==ORE and owed>wm.stock[item] and wm.registry.projects.get("vulcanus-iron"):
            from faiThink.skills.metal import ore_stock
            # Leave room for the products of breaking rocks and split long orders.
            ready,step = ore_stock(wm,min(owed,240),p["id"])
            if not ready:
                return step
        if not wm.stock[item]:
            if step := fetch(wm,item,p["id"],count=owed):
                return step
            if item in (ORE,"iron-ore","copper-ore"):
                return harvest(wm,ROCKS,p["id"],"从火山岩补充钨矿")
            if item in ("coal","calcite"):
                from faiThink.skills.gather import gather
                return gather(wm,item,owed,p["id"])
            wm.mem["shortage"] = {item:owed}
            return
        row = wm.at(feed["pos"])
        if not row:
            return walk(wm,feed["pos"],"把物资送到外星车间",project=p["id"])
        if wm.registry.owns(wm.surface,row):
            step = transfer(wm,"insert",row,item,min(wm.stock[item],owed),p["id"],"外星车间补给")
            step.expect["planet_feed"] = True
            step.expect["feed_key"] = key
            return step


def batch(wm,p,required=1):
    if p["status"] not in ("running","commissioning"):
        if step := relocate_bin(wm,p):
            return False,step
        built,step = build_list(wm,p)
        if not built:
            return False,step
        p.update(status="commissioning",started=wm.tick)
    if step := supply_batch(wm,p):
        return False,step
    if any(p.get("delivered",{}).get(f.get("key",f["item"]),0)<f["batch"] for f in p["inputs"]):
        return False,None
    # A verified withdrawal is a durable receipt. Insisting on seeing the
    # empty output box again can turn a long supply trip into a shuttle
    # between the two edges of the character's view.
    if p["status"]=="running" and required>0 and p.get("withdrawn",0)>=required:
        return True,None
    if not wm.visible(p["outlet"]):
        return False,walk(wm,p["outlet"],"核对外星产出",project=p["id"])
    observe(wm,p)
    row = wm.at(p["outlet"])
    if (wm.registry.owns(wm.surface,row) and
            contents(row)[p["product"]]+p.get("withdrawn",0)>=required):
        p["status"] = "running"
        p.setdefault("qualified",wm.tick)
        return True,None
    return False,None


def bootstrap(wm,trial=False):
    projects = wm.registry.projects
    local = wm.local
    pid = "vulcanus-well"
    if wm.surface != "vulcanus" or not wm.complete or not wm.fresh("view","inv"):
        return
    from faiThink.skills.metal import store_rock
    if step := store_rock(wm):
        return step
    if not local.get("acid_field"):
        choice = deposit(wm,ACID)
        if not choice:
            if step := leave_pocket(wm,reachable(wm),pid):
                return step
            return explore(wm,[ACID],pid)
        local["acid_field"] = choice
    target = local["acid_field"]
    if pid not in projects or projects[pid]["status"]!="running":
        ready,step = solar(wm,[target[0]+7,target[1]+9],2)
        if not ready:
            return step
        source = nearest_pole(wm,target)
        if not source or not (wm.visible(source) and wm.visible(target)):
            return walk(wm,target,"勘察硫酸间歇泉",project=pid)
        local.setdefault("targets",{})[pid] = target
        ready,step = well(wm,source,pid,ACID)
        if not ready:
            return step
    pump = projects[pid]
    shop = projects.get("vulcanus-carbide")
    if not shop:
        if math.dist(wm.pos,target)>35:
            return walk(wm,target,"选择碳化钨工地",project=pid)
        shop = carbide(wm,pump,nearest_pole(wm,target))
    if not shop.get("qualified"):
        if wm.stock[ORE]+shop.get("delivered",{}).get(ORE,0)<100:
            return harvest(wm,ROCKS,shop["id"],"为首台铸造厂备钨矿")
        ready,step = batch(wm,shop,50)
        if not ready:
            return step
    if "foundry" not in wm.done:
        return
    maker = projects.get("vulcanus-foundry")
    if not maker:
        maker = first_foundry(wm,shop["machine"],nearest_pole(wm,shop["machine"]))
    if not maker.get("qualified"):
        ready,step = batch(wm,maker)
        if not ready:
            return step
    if "electric-mining-drill" not in wm.done:
        return local_research(wm,maker["machine"])
    if "big-mining-drill" not in wm.done or not trial:
        ready,step = foundries(wm,shop,maker,2)
        if not ready:
            return step
    if "big-mining-drill" in wm.done:
        if trial:
            wm.mem["goal_complete"] = True
            return
        return industrialize(wm,pump,shop,maker)


def turbines(wm,pump):
    target = pump["tap"]
    pid = "vulcanus-turbines"
    p = wm.registry.projects.get(pid)
    if not p:
        if not wm.visible(target) or math.dist(wm.pos,target)>35:
            return False,walk(wm,target,"勘察中和发电工地",project=pid)
        p = steam_from_acid(wm,pump,nearest_pole(wm,target))
    if p["status"]=="running":
        return True,None
    if p["status"]!="commissioning":
        if step := relocate_bin(wm,p):
            return False,step
        ready,step = build_list(wm,p)
        if not ready:
            return False,step
        p.update(status="commissioning",started=wm.tick)
    if step := supply_batch(wm,p):
        return False,step
    if not p.get("delivered"):
        return False,None
    if not all(wm.visible(pos) for pos in p["turbines"]):
        return False,walk(wm,p["machine"],"核对汽轮机供汽和并网情况",project=pid)
    plant = wm.at(p["machine"])
    if not wm.registry.owns(wm.surface,plant) or not plant.get("electric_net"):
        return False,None
    for pos in p["turbines"]:
        r = wm.at(pos)
        if (not wm.registry.owns(wm.surface,r) or r.get("electric_net")!=plant["electric_net"]
                or not contents(r,"fluid")["steam"]):
            return False,None
    p.update(status="running",network=plant["electric_net"],qualified=wm.view["t"])
    return True,None


def industrialize(wm,pump,shop,maker):
    ready,step = turbines(wm,pump)
    if not ready:
        return step
    p = wm.registry.projects.get("vulcanus-iron")
    if not p:
        near = maker["machine"]
        if not wm.visible(near) or math.dist(wm.pos,near)>36:
            return walk(wm,near,"勘察浇铸车间",project=maker["id"])
        p = metallurgy_pair(wm,near,nearest_pole(wm,near))
    if not p.get("qualified") and not p.get("drill_receipt"):
        quota(shop,{"coal":240,ORE:240})
        if shop.get("withdrawn",0)<120:
            ready,step = batch(wm,shop,120)
            if not ready:
                return step
        ready,step = batch(wm,p)
        if not ready:
            return step
    from faiThink.skills.metal import progress
    return progress(wm,shop,maker,p)


def local_research(wm,near):
    """Recover a missing red-science prerequisite even if the home surface is unreachable."""
    from faiThink.plan.research_planner import next_research
    from faiThink.planners.power_poles import electrify
    from faiThink.planners.site_select import Site
    from faiThink.skills.base import part
    from faiThink.core.registry import position
    from faiThink.skills.batch import cell
    from faiThink.skills.gather import gather
    from faiThink.skills.logistics_self import supply
    red = "automation-science-pack"
    tech = "electric-mining-drill"
    pid = wm.surface+"-local-lab"
    p = wm.registry.projects.get(pid)
    if not p:
        if not wm.visible(near):
            return walk(wm,near,"寻找本地实验室位置",project=pid)
        template = [part("lab",0.5,0.5),part("inserter",0.5,-1.5,"north"),
                    part("wooden-chest",0.5,-2.5)]
        parts = Site(wm).locate(template,near,margin=1)
        if not parts:
            raise ValueError("没有本地实验室位置")
        electrify(wm,parts,parts[:2],nearest_pole(wm,near))
        p = wm.registry.register(pid,wm.surface,wm.tick,"lab",parts,
                                 inputs=[dict(item=red,batch=25,pos=position(parts[2]))])
    ready,step = build_list(wm,p)
    if not ready:
        return step
    if step := next_research(wm,[tech],[red]):
        return step
    needed = 25-p.get("delivered",{}).get(red,0)
    if needed<=0:
        return
    smelter_id = wm.surface+"-copper"
    if wm.stock[red]<needed and wm.stock["copper-plate"]<needed-wm.stock[red] and not wm.queued:
        smelter = wm.registry.projects.get(smelter_id)
        if not (smelter or wm.stock["coal"]):
            if not any(r["name"]=="coal" for r in wm.view["resources"]):
                return explore(wm,["coal"],pid)
            return gather(wm,"coal",8,pid)
        if not wm.visible(near):
            return walk(wm,near,"返回当地冶炼区",project=pid)
        if smelter:
            box = wm.at(smelter["outlet"])
            if box and contents(box)["copper-plate"]>=needed-wm.stock[red]:
                return fetch(wm,"copper-plate",pid,count=needed-wm.stock[red])
        return cell(wm,"copper-plate",30,pid=smelter_id,near=near,target=25)
    ready,step = supply(wm,{red:needed},pid)
    if ready:
        return supply_batch(wm,p)
    return step
