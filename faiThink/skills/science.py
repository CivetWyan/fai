"""Commission electricity under load and keep science packs moving to the lab."""
import math

from faiThink.config import prototypes
from faiThink.core.registry import contents, slot_key
from faiThink.plan.milestones import PLAYBOOK, record
from faiThink.plan.research_planner import next_research, pack_demand
from faiThink.skills.base import transfer, walk
from faiThink.skills.logistics_self import collect, fetch, supply
from faiThink.skills.mining import maintenance
from faiThink.skills.power import lab_array, steam

RED = "automation-science-pack"
GREEN = "logistic-science-pack"


def feeder(wm, packs, collect=True, *, partial=False):
    center = wm.registry.projects.get("lab-center", {})
    lab = center if center.get("status") == "running" else wm.registry.projects["lab-1"]
    pid = lab["id"]
    row = wm.at(lab["feeder"])
    cfg = wm.cfg["factory"]
    last = row or wm.registry.owned.get(slot_key(wm.surface, lab["feeder"]), {})
    for pack in packs:
        if wm.stock[pack] and contents(last)[pack] < cfg["lab_stock"]:
            if not row:
                return walk(wm, lab["feeder"], "向科研区运送科研包", project=pid)
            if wm.registry.owns(wm.surface, row):
                return transfer(wm, "insert", row, pack, min(wm.stock[pack], 200), pid, "补充自动供瓶箱")
    if not collect:
        return None
    # After commissioning the central lab, carry several research cycles per trip.
    batch = 1 if partial else (30 if lab is center else cfg["feed_min"])
    for pack in packs:
        if contents(last)[pack] >= cfg["feed_min"]:
            # While the player was away a laboratory may have emptied its buffer.
            # Never let a stale reading suppress every future inspection.
            if (not row and pack in pack_demand(wm) and wm.tick-last.get("last",0)>5400):
                return walk(wm,lab["feeder"],"复核实验室余量",project=pid)
            continue
        suppliers = [p for p in wm.registry.projects.values()
                     if p["surface"]==wm.surface and p.get("product")==pack and p.get("outlet")]
        def amount(p):
            box = wm.at(p["outlet"]) or wm.registry.owned.get(slot_key(wm.surface,p["outlet"]),{})
            return contents(box)[pack]
        for p in sorted(suppliers,key=amount,reverse=True):
            chest = wm.at(p["outlet"])
            if not chest:
                old = wm.registry.owned.get(slot_key(wm.surface, p["outlet"]), {})
                if contents(old)[pack] >= batch or wm.tick-old.get("last", wm.tick) > 10800:
                    return walk(wm, p["outlet"], "查看科研包库存", project=p["id"])
            if chest and contents(chest)[pack] >= batch and wm.registry.owns(wm.surface, chest):
                return transfer(wm, "take", chest, pack, min(contents(chest)[pack], 200), p["id"], "从科研包收货箱转运")
    return None


def recover_red(wm):
    """Last resort during the starter phase. A queued technology is not a running lab."""
    lab = wm.registry.projects.get("lab-1")
    if (wm.surface!="nauvis" or not lab or lab.get("surface")!=wm.surface
            or wm.mem.get("factory_bus") or not wm.research_stalled or not wm.complete
            or wm.registry.projects.get("lab-center",{}).get("status")=="running"
            or wm.queued or not wm.fresh("self","view","inv") or RED not in wm.done):
        return
    tech = prototypes()["technologies"].get(wm.research.get("current"),{})
    ingredients = (tech.get("unit") or {}).get("ingredients",[])
    if {k for k,_ in ingredients}!={RED}:
        return
    if not wm.visible(lab["lab"]) or not wm.visible(lab["feeder"]):
        return walk(wm,lab["lab"],"科研停滞，回实验室检查供瓶",tol=5,project="lab-1")
    machine = wm.at(lab["lab"],"lab")
    box = wm.at(lab["feeder"],"wooden-chest")
    if not all(wm.registry.owns(wm.surface,r) and not r.get("summary") for r in (machine,box)):
        return
    if machine.get("status") in ("no_power","not_connected_to_electric_network"):
        wm.mem["waiting"]="实验室断电，检查蒸汽供电"
        return maintenance(wm,urgent=False,boilers_only=True)
    if machine.get("status")!="missing_science_packs":
        return
    if contents(box)[RED]:
        wm.mem["waiting"]="实验室缺红瓶，供瓶箱有库存，检查机械臂与电力"
        return
    if step:=feeder(wm,[RED],partial=True):
        return step
    # Only cover a small gap. Each new decision gives the actual production
    # line priority. Never hand-feed a permanent belt district.
    _,step=supply(wm,{RED:wm.cfg["factory"]["feed_min"]},"lab-1")
    if step and step.name=="craft":
        step.reason="实验室缺红瓶，临时补一小批恢复研究"
    return step


def production_needed(wm, p):
    """After a throughput test, release delivery time to the next construction site."""
    item = p.get("product")
    tested = "M2.3" in wm.mem["finished"]
    if p.get("id")=="red":
        main = wm.registry.projects.get("red-main",{})
        if (main.get("started") and main.get("surface")==wm.surface
                and main["status"] in ("running","commissioning")
                and (tested or main.get("target", 0) > PLAYBOOK["M2.3"]["targets"][RED])):
            return False
    if item not in (RED, GREEN) or not tested:
        return True
    def stock(line):
        pos = line["outlet"]
        row = wm.at(pos) or wm.registry.owned.get(slot_key(wm.surface,pos),{})
        return contents(row)[item]
    lines = [line for line in wm.registry.projects.values() if line["surface"]==wm.surface
             and line.get("product")==item and line.get("outlet") and line.get("started")
             and line["status"] in ("commissioning","running")]
    # Only finished packs in our own output boxes count. Labs, future
    # deliveries and the character's inventory are deliberately excluded.
    return sum(stock(line) for line in lines)<600


def buffer_green(wm, line, mall):
    """Consolidate the first dry delivery as the main red line comes online."""
    from faiThink.skills.storage import pending_parts
    if "M2.3" in wm.mem["finished"]:
        line.pop("staging",None)
        return
    feed=next((f for f in line["inputs"] if f["item"]=="inserter"),None)
    if not feed or not line.get("started") or "inserter" not in mall.get("bins",{}):
        return
    def amount(pos):
        return contents(wm.at(pos) or wm.registry.owned.get(slot_key(wm.surface,pos),{}))["inserter"]
    ready=amount(feed["pos"])
    cfg=wm.cfg["factory"]
    margin=cfg["measure_s"]*(1+cfg["measure_windows"])/60
    goal=min(cfg["bulk_delivery"],math.ceil(feed["per_min"]*(margin+2)))
    if "staging" not in line:
        windows=line.get("windows",[])
        red=wm.registry.projects.get("red-main",{})
        first_run=not line.get("supplied") and red.get("started") and red["status"]!="degraded"
        if (ready>feed["per_min"] or
                (windows and windows[-1]["per_min"]>=PLAYBOOK["M2.3"]["targets"][GREEN]) or
                (not first_run and (len(windows)<cfg["measure_windows"] or
                 wm.tick-line.get("supplied",line["started"])<margin*3600))):
            return
        line["staging"]=dict(started=wm.tick,goal=goal)
    # Let a successful delivery end the hold even if its request was replayed.
    if ready>=goal*.8 or wm.tick-line["staging"]["started"]>margin*3600*4:
        line.pop("staging")
        line["supplied"]=wm.tick
        return
    usable=max(0,wm.stock["inserter"]-pending_parts(wm)["inserter"])
    if usable>=goal:
        pos=feed["pos"]
        if not wm.visible(pos):
            return walk(wm,pos,"整批配送绿瓶原料",project=line["id"])
        row=wm.at(pos)
        if wm.registry.owns(wm.surface,row):
            return transfer(wm,"insert",row,"inserter",goal,line["id"],"整批配送绿瓶原料")
        return
    pos=mall["bins"]["inserter"]["pos"]
    if amount(pos)>=min(100,goal-usable) and wm.frames["inv"]["main"]["free"]>=5:
        if not wm.visible(pos):
            return walk(wm,pos,"合并绿瓶原料批次",project=line["id"])
        row=wm.at(pos)
        if wm.registry.owns(wm.surface,row):
            return transfer(wm,"take",row,"inserter",min(goal-usable,amount(pos)),line["id"],"合并绿瓶原料批次")


def refill(wm, p):
    from faiThink.skills.storage import pending_parts
    if not production_needed(wm,p):
        return
    cfg = wm.cfg["factory"]
    reserve = pending_parts(wm)
    for feed in p["inputs"]:
        pos, item = feed["pos"], feed["item"]
        if p.get("staging") and item=="inserter":
            continue
        row = wm.at(pos)
        latest = row or wm.registry.owned.get(slot_key(wm.surface, pos), {})
        if not latest:
            continue
        elapsed = max(0, wm.tick - latest.get("last", wm.tick)) / 3600
        left = contents(latest)[item] - elapsed * feed["per_min"]
        # Once the mall is live, bring a full production buffer on long
        # trips for common stock, even when a few loose plates are in hand.
        bulk = "M2.2" in wm.mem["finished"] and item in (
            "iron-plate","copper-plate","transport-belt","inserter")
        limit = cfg["bulk_delivery"] if bulk else cfg["max_delivery"]
        threshold = min(limit, max(cfg["feed_min"],
                        math.ceil(feed["per_min"]*cfg["input_low_minutes"])))
        if left >= threshold:
            continue
        usable = max(0, wm.stock[item]-reserve[item])
        if item=="inserter" and wm.queued[item] and usable < min(threshold,100):
            continue
        if not usable or (bulk and usable<min(50,threshold) and
                          any(contents(src)[item]>=50 for src in wm.registry.sources(wm.surface,item,wm.pos))):
            if item in ("transport-belt", "inserter"):
                available = wm.registry.sources(wm.surface, item, wm.pos)
                if not any(contents(src)[item] >= min(40 if left<feed["per_min"] else 90, threshold)
                           for src in available):
                    continue
            qty = min(limit, math.ceil(feed["per_min"]*cfg["input_minutes"]))
            if action := collect(wm, item, p["id"], qty+reserve[item], min(cfg["plate_batch"], threshold),
                                 feed=feed,keep=reserve[item],
                                 capacity=math.ceil(feed["per_min"]*cfg["input_minutes"])):
                return action
            continue
        if not row:
            return walk(wm, pos, "返回供料口", project=p["id"])
        if wm.registry.owns(wm.surface, row):
            target = math.ceil(feed["per_min"]*cfg["input_minutes"])
            count = min(usable, limit, max(1, target-contents(row)[item]))
            return transfer(wm, "insert", row, item, count,
                            p["id"], "补充生产线原料")
    return None


def science_service(wm, preference=None):
    projects = wm.registry.projects
    active = [p for p in projects.values() if p.get("started") and p["status"]!="degraded"
              and (p.get("target") or p["kind"]=="landing")
              and p["surface"] == wm.surface and p.get("product", "").endswith("science-pack")]
    packs = list(dict.fromkeys(p["product"] for p in active))
    if not packs or "lab-1" not in projects:
        return
    goals = PLAYBOOK["M1.6"]["research"] + PLAYBOOK["M2.3"]["research"] + PLAYBOOK["M2.4"]["research"]
    goals += [name for m in PLAYBOOK.values() if m["phase"] >= 3 for name in m.get("research", [])]
    if "M5.4" in wm.mem["finished"]:
        from faiThink.planners.expedition import PROFILE
        goals += PROFILE["technologies"]
    if step := next_research(wm, goals, packs, preference):
        return step
    demand = pack_demand(wm)
    if demand and (step := feeder(wm, [pack for pack in packs if pack in demand])):
        return step
    # A secondary red line mustn't drain the ore stock while a primary
    # line is waiting for its entire input. Recheck low buffers first.
    def remaining(p):
        margins = []
        for f in p.get("inputs",[]):
            if not f.get("per_min"):
                continue
            row = wm.at(f["pos"]) or wm.registry.owned.get(slot_key(wm.surface,f["pos"]),{})
            margins.append(contents(row)[f["item"]]/f["per_min"])
        return min(margins,default=math.inf), -p.get("target",0)
    for p in sorted(active,key=remaining):
        if (p["product"] not in demand and p["status"] == "running"
                and any(q["status"] == "building" for q in projects.values())
                and "M2.2" not in wm.mem["finished"]):
            continue
        if step := refill(wm, p):
            return step


def lab_delivery(wm):
    """Finish a pack trip even when another production line needs supplies."""
    if "lab-1" not in wm.registry.projects:
        return
    packs = [name for name in pack_demand(wm) if wm.stock[name]]
    if packs:
        return feeder(wm,packs,collect=False)


def relieve_output(wm):
    """Reserve a few stacks in the lab while proving simultaneous red and green production."""
    from faiThink.skills.storage import capacity
    if "M2.3" in wm.mem["finished"]:
        return
    projects = wm.registry.projects
    lab = projects.get("lab-center",{})
    if lab.get("status")!="running":
        lab = projects.get("lab-1",{})
    if not lab:
        return
    pos = lab["feeder"]
    target = wm.at(pos) or wm.registry.owned.get(slot_key(wm.surface,pos),{})
    if not target or target.get("summary") or capacity(target)<3:
        return
    for pid in ("red-main","green"):
        line = projects.get(pid)
        if not line or not line.get("started") or line["status"]=="degraded":
            continue
        pack = line["product"]
        row = wm.at(line["outlet"])
        record = row or wm.registry.owned.get(slot_key(wm.surface,line["outlet"]),{})
        amount = contents(record)[pack]
        if contents(target)[pack]>=1800 or record.get("name")!="wooden-chest":
            continue
        if wm.stock[pack] and (amount>=2000 or wm.stock[pack]>200):
            if not wm.visible(pos):
                return walk(wm,pos,"预存科研包",project=lab["id"])
            if wm.registry.owns(wm.surface,target):
                return transfer(wm,"insert",target,pack,min(600,wm.stock[pack]),lab["id"],"预存科研包")
        if amount>=2600 and wm.frames["inv"]["main"]["free"]>=6:
            if not wm.visible(line["outlet"]):
                return walk(wm,line["outlet"],"检查即将装满的科研箱",project=pid)
            if wm.registry.owns(wm.surface,row):
                return transfer(wm,"take",row,pack,600,pid,"为持续生产腾出收货箱空间")


async def first_science(wm, store, tactics, research_preference=None):
    projects = wm.registry.projects
    completed = wm.mem["finished"]
    if "M1.6" in completed:
        return True, None
    if "M1.4" not in completed:
        wm.mem["milestone"] = "M1.4"
    ready, step = steam(wm)
    if not ready:
        return False, step
    plant = projects["steam-1"]
    pole = plant["pole"]
    if "lab-1" not in projects and not wm.visible(pole):
        return False, walk(wm, pole, "定位科研区", project="lab-1")
    if "lab-1" not in projects or projects["lab-1"]["status"] not in ("installed", "running"):
        ready, step = lab_array(wm, pole)
        if not ready:
            return False, step
    lab = projects["lab-1"]
    if record(wm, store, "M1.4"):
        plant["status"] = "running"
    if "M1.5" not in completed:
        wm.mem["milestone"] = "M1.5"
    if RED not in wm.done:
        return False, None
    if "automation" not in wm.done:
        if step := next_research(wm, ["automation"], [RED]):
            return False, step
        if not wm.mem.get("first_lab_fed"):
            cost = pack_demand(wm)[RED] or 10
            ready, step = supply(wm, {RED: cost}, "lab-1")
            if not ready:
                return False, step
            step = feeder(wm, [RED], False)
            if step and step.name == "insert":
                step.effects["first_lab_fed"] = True
            return False, step
        if record(wm, store, "M1.5"):
            lab["status"] = "running"
        # Use research time to stage plates for automation.
        for item, n in (("iron-plate", 100), ("copper-plate", 50)):
            if wm.stock[item] < n and (step := fetch(wm, item, "lab-1", minimum=10)):
                return False, step
        return False, maintenance(wm, urgent=False)
    wm.mem["milestone"] = "M1.6"
    milestone = PLAYBOOK["M1.6"]
    from faiThink.plan.district import TECH
    if step := next_research(wm, [*TECH,*milestone["research"]], [RED], research_preference):
        return False, step
    if step := feeder(wm, [RED]):
        return False, step
    if "red" not in projects and (not wm.visible(lab["pole"]) or math.dist(wm.pos, lab["pole"]) > 35):
        return False, walk(wm, lab["pole"], "勘察红瓶工地", project="red")
    step = await tactics.line("red", RED, milestone["targets"][RED], "iron-plate,copper-plate", lab["pole"])
    if step:
        return False, step
    if "red" in projects and projects["red"].get("started"):
        if record(wm, store, "M1.5"):
            lab["status"] = "running"
        if record(wm, store, "M1.6"):
            return True, None
        red=projects["red"]
        if red.get("rates",{}).get("measured",0)>=5 and not wm.visible(lab["lab"]):
            return False,walk(wm,lab["lab"],"核实实验室研究进度",project="lab-1")
        if red.get("baseline") and not wm.research.get("current"):
            wm.mem["waiting"]="检查红瓶产出和下一项科研"
        if wm.mem.get("goal")=="auto":
            from faiThink.plan.district import stage_materials
            if step:=stage_materials(wm):
                return False, step
        return False, maintenance(wm, urgent=False)
    return False, None
