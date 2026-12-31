"""Self-supply and storage. Recompute outstanding quantities after each observation."""
import math
from collections import Counter

from faiThink.config import prototypes

from faiThink.core.registry import contents, position, slot_key
from faiThink.plan.economy import hand_bill
from faiThink.skills.base import craft, transfer, walk
from faiThink.skills.gather import gather

RAW = ("coal", "stone", "wood", "iron-ore", "copper-ore")


def construction_quantity(wm, project, source, item, requested):
    """Use one trip for outstanding placements and parts consumed in the hand queue."""
    line=wm.registry.projects.get(project,{})
    if (item=="pipe" and source.get("project")=="defense-engines" and line.get("kind")=="flame"
            and line.get("front") and line.get("owner")=="self" and wm.surface==line.get("surface")=="nauvis"
            and not wm.players and not wm.mem.get("shared") and not wm.mem.get("cargo")
            and wm.frames["inv"]["main"]["free"]>wm.cfg["executor"]["free_slots"]+3):
        pending=Counter(r["item"] for r in line["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned)
        unpaid=pending_materials(wm,pending)
        demand=hand_bill(unpaid,wm.stock,wm.done,factory={"pipe"}).missing["pipe"]
        buffer=32 if line.get("installed") and wm.mem.get("goal")=="auto" else 0
        return max(requested,min(200,max(buffer-wm.stock[item],demand)))
    if (item not in ("transport-belt", "inserter") or source.get("project") != "bus-tools"
            or wm.players or wm.mem.get("shared") or wm.surface != "nauvis"
            or project not in wm.mem.get("factory_bus", {}).get("jobs", ())
            or wm.frames["inv"]["main"]["free"] <= wm.cfg["executor"]["free_slots"] + 1):
        return requested
    stage = wm.registry.projects[project].get("stage")
    pending = Counter()
    for pid in wm.mem["factory_bus"]["jobs"]:
        p = wm.registry.projects[pid]
        if (p.get("stage") != stage or p["surface"] != wm.surface
                or p["status"] not in ("planned", "building", "degraded")):
            continue
        for r in p["parts"]:
            if slot_key(wm.surface, position(r)) not in wm.registry.owned:
                pending[r["item"]] += 1
    data = prototypes()
    stock = wm.stock
    queue = wm.queued
    demand = pending[item] - stock[item]
    for name, n in pending.items():
        recipe = data["recipes"].get(name)
        if not recipe:
            continue
        qty = sum(r["amount"] for r in recipe["ingredients"] if r["name"] == item)
        if qty:
            from faiThink.plan.economy import yield_per
            batches = math.ceil((n-stock[name]) / yield_per(recipe, name))
            demand += qty * max(0, batches-queue[name])
    chest=wm.registry.projects.get("bus-tools",{}).get("bins",{}).get(item,{})
    capacity=min(3,chest.get("limit",1),max(1,wm.frames["inv"]["main"]["free"]-wm.cfg["executor"]["free_slots"]))
    return max(requested, min(capacity*data["items"][item]["stack_size"]-stock[item], demand))


def builder_stack(wm,project,source,item,count):
    """Use full stacks of frequently reused parts only from capped personal bins."""
    bus=wm.mem.get("factory_bus",{})
    rail=wm.registry.projects.get(project,{})
    building_network=(rail.get("kind")=="rail-network" and rail.get("owner")=="self"
                      and rail.get("surface")==wm.surface and rail.get("status")=="building")
    if ("blue" not in bus.get("stages",{}) or not (project in bus.get("jobs",()) or building_network)
            or wm.players or wm.mem.get("shared") or wm.surface!="nauvis"
            or wm.mem.get("cargo") or wm.mem.get("expedition")
            or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]+5):
        return count
    bins={"bus-tools":("transport-belt","inserter","iron-gear-wheel"),
          "bus-materials":("iron-plate","copper-plate"),
          "bus-metals":("steel-plate","stone-brick"),"bus-pickup-regional-steel-plate":("steel-plate",),
          "defense-engines":("pipe",),"builder-circuits":("electronic-circuit",),
          "bus-pickup-electronic-circuit":("electronic-circuit",)}
    if item not in bins.get(source.get("project"),()):
        return count
    # Do not increase the request for a material already well stocked,
    # or demand entire stacks if a nearly empty bin can finish the order.
    stack=prototypes()["items"][item]["stack_size"]
    if wm.stock[item]>=stack or contents(source)[item]<=count:
        return count
    return max(count,min(stack*((count+stack-1)//stack),contents(source)[item]))


def workshop_pickup(wm,p,*,in_reach=False):
    """One supply stop near the current route can cover the next several belt sections."""
    bus=wm.mem.get("factory_bus",{})
    stage=p.get("stage")
    if (not stage or p.get("installed") or wm.surface!="nauvis" or wm.mem.get("goal")!="auto"
            or not bus.get("oil_connected") or wm.players or wm.mem.get("shared")
            or wm.mem.get("cargo") or wm.mem.get("expedition") or not wm.complete
            or wm.me.get("remote_view") or not wm.fresh("inv","view","world")
            or wm.frames["inv"]["main"].get("free",0)<=wm.cfg["executor"]["free_slots"]+8
            or wm.tick-wm.mem.get("under_attack",-1500)<900 or wm.mode!="normal"
            or any(v[1]=="unit" and math.dist(v[2:4],wm.pos)<44 for v in wm.view.get("enemies",()))):
        return
    from faiThink.planners.industry_bus import LINES
    ids=bus.get("stages",{}).get(stage,())
    if stage not in LINES or p["id"] not in ids:
        return
    bins=[]
    radius=min(8,wm.me.get("reach",10)-1) if in_reach else 26
    for pid in ("defense-engines","bus-metals","bus-materials","bus-tools","builder-circuits",
                "bus-pickup-regional-steel-plate"):
        shop=wm.registry.projects.get(pid,{})
        if (shop.get("owner")!="self" or shop.get("surface")!=wm.surface or shop.get("transport")!="belt"
                or shop.get("status") not in ("running","installed")):
            continue
        for item,spec in shop.get("bins",{}).items():
            q=spec.get("pos")
            if not q or not spec.get("limit") or (gap:=math.dist(wm.pos,q))>radius or not wm.visible(q):
                continue
            row=wm.at(q)
            if (not row or row.get("type")!="container" or not wm.registry.owns(wm.surface,row)
                    or wm.registry.owned[slot_key(wm.surface,q)]["project"]!=pid
                    or row.get("usable_slots")!=spec["limit"] or contents(row)[item]<10):
                continue
            bins.append((gap,pid,item,row))
    if not bins:
        return
    pending=Counter()
    for pid in ids:
        site=wm.registry.projects[pid]
        if (site["status"] not in ("planned","building","degraded") or site.get("installed")
                or site.get("stage")!=stage or site.get("transport")!="belt"
                or site.get("owner")!="self" or site["surface"]!=wm.surface):
            continue
        pending.update(r["item"] for r in site["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned)
    if pending.total()<36:
        return
    parts={"transport-belt","pipe","inserter","iron-gear-wheel","electronic-circuit"}
    need=hand_bill(pending_materials(wm,pending),wm.stock,wm.done,factory=parts).missing
    for _,pid,item,row in sorted(bins,key=lambda v:v[0]):
        minimum=10 if item in ("pipe","steel-plate","copper-plate","stone-brick") else 30
        if need[item]<minimum:
            continue
        stack=prototypes()["items"][item]["stack_size"]
        amount=min(contents(row)[item],math.ceil(need[item]/stack)*stack,
                   (3 if item in ("transport-belt","iron-plate") else 2 if item=="pipe" else 1)*stack)
        if amount>=minimum:
            return transfer(wm,"take",row,item,amount,p["id"],"顺路备齐同一产线的施工用 "+item)


def on_the_way(wm,p):
    """A nearby stock bin can serve the next build order on the same trip."""
    bus=wm.mem.get("factory_bus",{})
    if (not p.get("stage") or "blue" not in bus.get("stages",{}) or wm.players or wm.mem.get("shared")
            or wm.surface!="nauvis" or p["id"] not in bus["jobs"]
            or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]+5):
        return
    shop=wm.registry.projects.get("bus-tools",{})
    if shop.get("status") not in ("running","installed"):
        return
    if step:=workshop_pickup(wm,p):
        return step
    # A lab or a drill can consume more gears and circuits than the next
    # belt batch. Collect them once on the way out of the builder district.
    for item,minimum in (("transport-belt",65),("inserter",30),("electronic-circuit",30),
                         ("iron-gear-wheel",30)):
        bin_id="builder-circuits" if item=="electronic-circuit" else "bus-tools"
        source=wm.registry.projects.get(bin_id,{})
        if source.get("status") not in ("installed","running"):
            continue
        pos=source.get("bins",{}).get(item,{}).get("pos")
        if not pos or math.dist(wm.pos,pos)>25:
            continue
        row=wm.at(pos)
        if not wm.registry.owns(wm.surface,row):
            continue
        volume=contents(row)[item]
        if volume<minimum:
            continue
        if item in ("electronic-circuit","iron-gear-wheel"):
            if wm.stock[item]>=prototypes()["items"][item]["stack_size"] or wm.mem.get("expedition"):
                continue
            pending=Counter(r["item"] for pid in bus["jobs"]
                            if (q:=wm.registry.projects[pid]).get("stage")==p["stage"]
                            and q["status"] in ("building","degraded","planned")
                            for r in q["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned)
            need=hand_bill(pending_materials(wm,pending),wm.stock,wm.done,
                           factory=("transport-belt","inserter","electronic-circuit","iron-gear-wheel")).missing[item]
            if need>=minimum:
                need=builder_stack(wm,p["id"],dict(row,project=bin_id),item,min(need,100))
        else:
            need=construction_quantity(wm,p["id"],{"project":"bus-tools"},item,0)
        if need>=minimum:
            return transfer(wm,"take",row,item,min(need,volume),p["id"],"顺路收取本阶段建材 "+item)


def fetch(wm, item, project, count=None, minimum=1):
    hold=wm.mem.get("pickup_detour",{})
    if (hold.get("project")==project and hold.get("surface")==wm.surface and
            hold.get("item")==item and 0<hold.get("until",0)-wm.tick<=1800):
        return
    sources = wm.registry.sources(wm.surface, item, wm.pos)
    def volume(e):
        return contents(e, "output")[item] + contents(e)[item]

    def score(e):
        # Prefer a full bin to a four-tile shortcut and a trip carrying one plate.
        return math.dist(e["pos"], wm.pos) - min(100, volume(e)) * 0.7

    for src in sorted(sources, key=score):
        if volume(src) < minimum and (wm.visible(src["pos"]) or
                wm.tick - src["last"] < 60*60 or src.get("project") == project
                or src.get("status") in ("no_minable_resources", "no_fuel")):
            continue
        if not wm.visible(src["pos"]):
            step=walk(wm, src["pos"], f"前往 {item} 收货点", project=project)
            step.expect["pickup_item"]=item
            # A scheduler can resolve repeated opposite walks without
            # mistaking their intermediate waypoints for the actual source.
            if count and src.get("unit"):
                step.expect["pickup_order"]=dict(item=item,count=count,minimum=minimum,
                    unit=src["unit"],source=src["pos"],before=wm.stock[item])
            return step
        entity = wm.at(src["pos"], src["name"])
        if wm.registry.owns(wm.surface, entity) and volume(entity) >= minimum:
            if count is not None:
                count = construction_quantity(wm, project, src, item, count)
                count = builder_stack(wm,project,src,item,count)
            n = min(volume(entity), count) if count is not None else None
            return transfer(wm, "take", entity, item, n, project, f"收取 {item}")
    return None


def continue_delivery(wm):
    """Keep a known delivery bound to its intended inlet across long walks and restarts."""
    cargo = wm.mem.get("cargo")
    if not cargo:
        return None
    pid, item = cargo["project"], cargo["item"]
    if (wm.surface == cargo["surface"] and pid in wm.registry.projects
            and 0 <= wm.tick - cargo["tick"] < wm.cfg["factory"]["delivery_timeout_ticks"]):
        destination = cargo.get("destination")
        need = cargo["amount"] - wm.stock[item]
        if need > 0 and not cargo.get("returning"):
            action = fetch(wm, item, pid, count=need, minimum=min(need, cargo["minimum"]))
            if action:
                return action
            if wm.stock[item] < cargo["minimum"]:
                if step := acquire(wm, item, need, pid):
                    return step
        if destination and wm.stock[item] > cargo["keep"]:
            p = wm.registry.projects[pid]
            feed = next((f for f in p.get("inputs",[]) if f["item"] == item
                         and f["pos"] == destination and f.get("index") == cargo["feed_index"]),None)
            if feed and p["surface"] == wm.surface and p["status"] in ("running","commissioning","installed"):
                cargo["returning"] = True
                if not wm.visible(destination):
                    return walk(wm,destination,"向指定原料箱送货",project=pid)
                row = wm.at(destination)
                if wm.registry.owns(wm.surface,row) and row["name"] in (
                        "wooden-chest","iron-chest","steel-chest","passive-provider-chest","requester-chest"):
                    qty = min(cargo["amount"],wm.stock[item])-cargo["keep"]
                    qty = min(qty,cargo["capacity"]-contents(row)[item])
                    if qty > 0:
                        action = transfer(wm,"insert",row,item,qty,pid,"完成指定原料箱配送")
                        action.expect["delivery_tick"] = cargo["tick"]
                        if p["kind"] == "mall":
                            action.expect["mall_feed"] = feed["index"]
                        return action
    wm.mem.pop("cargo", None)
    return None


def collect(wm, item, project, amount, minimum, *, feed=None, keep=0, capacity=None):
    wm.mem["cargo"] = dict(item=item, surface=wm.surface, project=project, amount=amount,
                           tick=wm.tick, minimum=minimum)
    if feed is not None:
        wm.mem["cargo"].update(destination=feed["pos"],feed_index=feed.get("index"),
                               keep=keep,capacity=capacity or amount-keep)
    return continue_delivery(wm)


def acquire(wm, item, count, project):
    batch = max(wm.cfg["factory"]["plate_batch"], min(count, wm.cfg["factory"]["max_delivery"]))
    action = fetch(wm, item, project, count=batch, minimum=min(count, wm.cfg["factory"]["feed_min"]))
    if action:
        return action
    if item in RAW:
        return gather(wm, item, count, project)
    if item in ("iron-plate", "copper-plate", "steel-plate", "stone-brick"):
        for p in wm.registry.projects.values():
            if (p.get("product") == item and p["surface"] == wm.surface and
                    p["status"] in ("running","commissioning","installed")):
                dest = p.get("outlet") or p.get("furnace")
                if not dest or wm.visible(dest):
                    continue
                old=wm.registry.owned.get(slot_key(wm.surface,dest))
                # A different job may have just inspected the empty furnace.
                # Crossing the edge of the view is not evidence of refilling.
                if (not old or old["project"]!=p["id"] or wm.tick-old["last"]<3600
                        or old.get("status") in ("no_fuel","no_minable_resources","no_power")):
                    continue
                return walk(wm, dest, f"检查 {item} 生产", project=project)
    return None


def workshop_bill(wm,targets,*,portable=()):
    factory=set()
    if wm.mem.get("factory_bus") and wm.surface=="nauvis":
        for p in wm.registry.projects.values():
            if (p.get("kind")=="pickup" and p.get("surface")==wm.surface and
                    p.get("status") in ("running","installed") and p["id"].startswith("bus-pickup-")):
                factory.update(p["bins"])
    return hand_bill(targets,wm.stock,wm.done,factory=factory.difference(portable))


def pending_materials(wm, targets):
    """A queued final product is paid for. It cannot be installed until observed."""
    from faiThink.plan.economy import yield_per
    unpaid=Counter(targets)
    for recipe,count in wm.queued.items():
        if recipe in unpaid and (info:=prototypes()["recipes"].get(recipe)):
            unpaid[recipe]-=int(count*yield_per(info,recipe))
    return +unpaid


def local_batch(wm,project,item,need,trip):
    """Finish a few missing connectors here if the stockroom is a long trip away."""
    if (item not in ("transport-belt","pipe","inserter") or wm.queued or wm.players or
            wm.mem.get("shared") or trip.name not in ("walk_to","take") or
            "blue" not in wm.mem.get("factory_bus",{}).get("stages",{}) or
            wm.stock["iron-plate"]<=60 or not 0<need<=18):
        return
    pos=trip.expect.get("destination") or trip.expect.get("pos")
    # Compare the distance to the stockroom, even on a short first leg.
    if not pos or math.dist(wm.pos,pos)<37:
        return
    if trip.name=="take" and trip.args.get("count",0)>max(30,need*2):
        return
    reserve=wm.stock.copy()
    reserve["iron-plate"]-=60
    bill=hand_bill({item:reserve[item]+need},reserve,wm.done)
    if (bill.missing or not bill.crafts[item] or bill.seconds>12 or
            bill.crafts[item]>wm.cfg["executor"]["max_craft"]):
        return
    return craft(wm,item,bill.crafts[item],project,"就地补齐收尾建材 "+item)


def paid_batch(wm,targets,project,portable):
    """Start a bounded lot from uncommitted items while travelling for other goods."""
    if wm.queued or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]+2:
        return
    from faiThink.plan.economy import by_hand,yield_per
    # Keep one copy of each already-packed product out of the ingredient pool.
    required=Counter(targets)
    available=wm.stock-required
    for item,n in (required-wm.stock).items():
        recipe=prototypes()["recipes"].get(item)
        if not by_hand(recipe) or not yield_per(recipe,item) or item not in portable:
            continue
        count=min(wm.cfg["executor"]["max_craft"],math.ceil(n/yield_per(recipe,item)))
        while count:
            paid=hand_bill({item:count*yield_per(recipe,item)},available,wm.done)
            if not paid.missing and not paid.locked and (paid.seconds<=36 or count==1):
                return craft(wm,item,count,project,"用现货补做因上游停产缺少的装船尾件")
            count-=1


def supply(wm, targets, project, *, portable=()):
    """Return (ready, next action). False with no action means production is still pending."""
    stock = wm.stock
    if all(stock[k] >= n for k, n in targets.items()):
        wm.mem.pop("shortage", None)
        return True, None
    bus = wm.mem.get("factory_bus", {})
    building = wm.surface == "nauvis" and project in bus.get("jobs", ())
    if wm.queued:
        targets=pending_materials(wm,targets)
    elif portable and (step:=paid_batch(wm,targets,project,portable)):
        return False,step
    for item, count in targets.items():
        if item in portable:
            continue
        need = count-stock[item]
        if need <= 0:
            continue
        # The new belts from one assembler can appear faster than the chest
        # GUI closes. Don't perform dozens of one-belt transfers in a row.
        minimum = min(need, {"transport-belt":16,"inserter":6}.get(item,1)) if building else 1
        if step := fetch(wm, item, project, count=need, minimum=minimum):
            if building and (short:=local_batch(wm,project,item,need,step)):
                return False,short
            return False, step
    if building and not wm.queued:
        # Existing capped outputs are useful for indirect ingredients too.
        # Keep handcrafting available when the workshop is starved.
        tools = ("electronic-circuit", "iron-gear-wheel", "inserter", "transport-belt", "pipe")
        parts = hand_bill(targets,stock,wm.done,factory=tools).missing
        for item in tools:
            if parts[item] < 10 or item in targets:
                continue
            count=min(100,parts[item])
            if item in ("electronic-circuit","iron-gear-wheel") and wm.frames["inv"]["main"]["free"]>8:
                count=max(count,100-stock[item])
            if step := fetch(wm,item,project,count=count,minimum=10):
                return False,step
    bill = workshop_bill(wm,targets,portable=portable)
    wm.mem["shortage"] = dict(bill.missing)
    if wm.queued:
        return False, None
    for item, n in bill.missing.items():
        if step := acquire(wm, item, n, project):
            return False, step
    if not bill.missing:
        for item, n in bill.crafts.items():
            return False, craft(wm, item, min(n, wm.cfg["executor"]["max_craft"]), project, f"备料 {item}")
    return False, None


