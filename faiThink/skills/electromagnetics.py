"""Grow an island outpost from observed recycling yields, with durable batch receipts."""
import math
from collections import Counter

from faiThink.core.registry import contents
from faiThink.planners.electromagnetics import EM, ORE, PACK, PLATE, maker, oil_cell, plates
from faiThink.planners.fulgora import link_power
from faiThink.skills.base import walk
from faiThink.skills.build import build_list
from faiThink.skills.fulgora import collect, scrap_stock
from faiThink.skills.logistics_self import fetch
from faiThink.skills.vulcanus import batch, quota, supply_batch

RECOVERED = ("ice", ORE, "stone", "battery", "processing-unit", "steel-plate")


def take_inputs(wm,p):
    """Consolidate each order before walking back across the sea."""
    order = Counter()
    for f in p["inputs"]:
        item = f["item"]
        order[item] += max(0,f["batch"]-p.get("delivered",{}).get(f.get("key",item),0))
    for item,short in (order-wm.stock).items():
        if short<=0:
            continue
        if item in RECOVERED:
            # Spare a walk across the island for every individual ore.
            minimum = 3 if item==ORE and short>10 and scrap_stock(wm)[item]<short else 1
            step = collect(wm,item,short,p["id"],minimum)
        else:
            step = fetch(wm,item,p["id"],count=short)
        if step:
            return False,step
        wm.mem["shortage"] = {item:short}
        return False,None
    wm.mem.pop("shortage",None)
    return True,None


def run_cell(wm,p,orders,count):
    quota(p,orders)
    ready,step = take_inputs(wm,p)
    if not ready:
        return False,step
    return batch(wm,p,count)


def make_plates(wm,cell,amount):
    if cell["status"] in ("building","degraded"):
        ready,step = build_list(wm,cell)
        if not ready:
            return False,step
    batches = math.ceil(amount/5)
    return run_cell(wm,cell,{ORE:batches*2,"stone":batches,"ice":math.ceil(batches/2)},amount)


def production(wm):
    base = wm.local["base"]
    ps = wm.registry.projects
    cell = ps.get("fulgora-plates")
    if not cell:
        if math.dist(wm.pos,base)>25:
            return walk(wm,base,"勘察登陆岛的钬板工地",project="fulgora-plates")
        cell = plates(wm,base)
    shop = ps.get("fulgora-maker")
    if not shop or shop.get("completed_count",0)<4:
        # Produce one plant's worth of holmium at a time. The last load of
        # processing units comes from scrap, as the recyclers themselves cost some.
        for n in range(1,5):
            if shop and shop.get("completed_count",0)>=n:
                continue
            ready,step = make_plates(wm,cell,150*n)
            if not ready:
                return step
            if EM not in wm.done:
                return
            if not shop:
                shop = maker(wm,cell["machine"])
            ready,step = run_cell(wm,shop,{PLATE:n*150,"steel-plate":n*50,
                              "processing-unit":n*50,"refined-concrete":n*50},n)
            if not ready:
                return step
            shop["completed_count"] = n
    if shop.get("completed_count",0)<4:
        return
    if shop.get("withdrawn",0)<4:
        return fetch(wm,EM,shop["id"],count=4-shop.get("withdrawn",0))
    if not wm.local.get("em_workshop_ready"):
        ready,step = make_plates(wm,cell,815)
        if not ready:
            return step
        wm.local["em_workshop_ready"] = wm.tick
    return science_line(wm,cell,shop)


def requirements(cycles):
    """Cumulative machine input for normal-quality EM plants with +50% productivity."""
    caps = math.ceil(cycles*2/3)
    wires = math.ceil(2*caps/3)
    electrolyte = math.ceil((25*cycles+10*caps)/15)
    solution = math.ceil((25*cycles+10*electrolyte)/100)
    oil = math.ceil(5*wires/30)
    return (
        {PLATE:wires,"plastic-bar":wires,"copper-plate":wires,"ice":math.ceil(oil*30/20)},
        {PLATE:2*caps,"superconductor":2*caps,"battery":caps,"electronic-circuit":4*caps,
         "ice":math.ceil(solution/2),ORE:2*solution,"solution-stone":solution,
         "electrolyte-stone":electrolyte})


def isolate_header(wm,line):
    """Re-route only an unfilled, blocked header from an earlier layout."""
    from faiThink.skills.base import Step, DELTAS, place
    from faiThink.core.registry import position, slot_key
    if (wm.players or wm.mem.get("shared") or not wm.complete or line.get("delivered")
            or line.get("started") or wm.stock["pipe-to-ground"]<2):
        return
    rows=line["parts"]
    pipes=[d for d in rows if d.get("fluid")=="electrolyte"]
    if len(pipes)!=10 or any(d["item"]!="pipe" for d in pipes):
        return
    a,b,c=pipes[-4:-1]
    pid=line["id"]
    if not line.get("bypass"):
        key=place(c,pid,"").key
        if wm.mem["failures"].get(key,{}).get("failure")!="blocked":
            return
        line["bypass"]=wm.tick
    for d in (b,a,c):
        pos=position(d)
        if not wm.visible(pos):
            return walk(wm,pos,"核对断开的电解液管线",project=pid)
        row=wm.at(pos,ghosts=True)
        if not row:
            continue
        if (row["name"]!="pipe" or not wm.registry.owns(wm.surface,row) or row.get("fluid")
                or row.get("summary") or wm.registry.owned[slot_key(wm.surface,pos)]["project"]!=pid):
            raise ValueError("不能调整已有流体或无归属记录的管道")
        return Step("pickup",dict(entity=row["unit"]),dict(kind="absent",pos=pos,name="pipe"),
                    pid,"回收未通液的短管，绕开相邻车间的液体接口")
    for d,other in ((a,b),(c,b)):
        out=next(k for k,v in DELTAS.items() if v==(d["x"]-other["x"],d["y"]-other["y"]))
        d.update(item="pipe-to-ground",direction=out)
    rows.remove(b)
    for d in (a,b,c):
        line.get("confirmed",{}).pop(slot_key(wm.surface,position(d)),None)
    wm.mem["plan_version"]+=1


def science_line(wm,cell,shop):
    ps = wm.registry.projects
    pid = "fulgora-science"
    line = ps.get(pid)
    if not line:
        near = [wm.local["base"][0]-14,wm.local["base"][1]-7]
        if math.dist(wm.pos,near)>30:
            return walk(wm,near,"勘察重油海岸",project=pid)
        line = oil_cell(wm,near,final=True)
    wire = ps.get("fulgora-conductor") or oil_cell(wm,line["machine"],final=False)
    grid = ps.get("fulgora-laboratory-grid")
    if not grid:
        extra = min(38,wm.stock["accumulator"]-120)
        rows = link_power(wm,[cell,shop,line,wire],extra_rods=7,extra_batteries=max(0,extra))
        if not rows:
            raise ValueError("请检查电磁车间至钬板厂的供电走廊")
        grid = wm.registry.register("fulgora-laboratory-grid",wm.surface,wm.tick,"storage-grid",rows)
    if step:=isolate_header(wm,line):
        return step
    for p in (grid,wire,line):
        if p["status"] in ("building","degraded"):
            ready,step = build_list(wm,p)
            if not ready:
                return step
            if p is grid:
                p.update(status="running",started=wm.tick)
    if not line.get("charged"):
        first,second = requirements(120)
        if not wire.get("qualified"):
            ready,step = run_cell(wm,wire,first,second["superconductor"])
            if not ready:
                return step
        quota(line,second)
        ready,step = take_inputs(wm,line)
        if not ready:
            return step
        if step := supply_batch(wm,line):
            return step
        if any(line.get("delivered",{}).get(k,0)<v for k,v in second.items()):
            return
        line["charged"] = wm.tick
    if not line["parts"][0].get("recipe"):
        pos = line["capacitors"]
        if not wm.visible(pos):
            return walk(wm,pos,"核对超级电容产量",project=pid)
        row = wm.at(pos)
        if (not wm.registry.owns(wm.surface,row) or PACK not in wm.done or
                contents(row)["supercapacitor"]<120):
            return
        line["parts"][0]["recipe"] = PACK
        line["status"] = "building"
        return
    if not wm.visible(line["outlet"]):
        return walk(wm,line["outlet"],"盘点电磁科研包",project=pid)
    row = wm.at(line["outlet"])
    if wm.registry.owns(wm.surface,row) and contents(row)[PACK]:
        line.setdefault("produced_tick",wm.view["t"])
        line.setdefault("started",wm.view["t"])
        wm.registry.measure(wm,line,wm.cfg["factory"])
    if wm.tick-line.get("last_lot",-100000)<1560:
        return
    paid = line.get("delivered",{}).get("accumulator",0)
    lot = line.setdefault("lot",0)
    if lot>=30:
        return
    quota(line,{"accumulator":4*(lot+1)})
    if step := supply_batch(wm,line):
        return step
    if paid>=4*(lot+1):
        line.update(last_lot=wm.tick,lot=lot+1)
