"""Construct one frozen district in affordable batches using only player inputs."""
from collections import Counter
from math import dist

from faiThink.core.registry import contents, position, retire_drill, slot_key
from faiThink.config import prototypes
from faiThink.plan.economy import hand_bill
from faiThink.skills.base import Step, approach, craft, direction, footprint, place, walk
from faiThink.skills.belt_runs import staging, straight
from faiThink.skills.build import DIRECTIONAL
from faiThink.skills.gather import clear, extra_timber
from faiThink.skills.logistics_self import fetch, pending_materials, supply, workshop_bill
from faiThink.social.ownership import own_rebuild


def survey(wm, p):
    """Do not count a ghost, a changed unit or a misplaced underground end."""
    from faiThink.planners.fluid_guard import needs_orientation
    missing, fixes = [], []
    pid = p["id"]
    # Build the machine and connect belts first. An unresearched recipe
    # cannot be set, and must not keep the rest of the bus from being built.
    pending = set()
    if p.get("stage") == "blue":
        from faiThink.plan.economy import unlocks
        available = unlocks(wm.done)
        pending = {r["recipe"] for r in p["parts"] if r.get("recipe")
                   and r["recipe"] not in available and not prototypes()["recipes"][r["recipe"]].get("enabled")}
        if pending:
            p["pending_recipes"] = sorted(pending)
        else:
            p.pop("pending_recipes", None)
    for part in p["parts"]:
        recipe = part.get("recipe")
        if recipe in pending:
            recipe = None
        pos, item = position(part), part["item"]
        key = slot_key(wm.surface,pos)
        old = wm.registry.owned.get(key)
        if not old and item == "electric-mining-drill" and p["kind"] == "belt-mine":
            # The drill can run dry off-screen. Only an exact rejection for
            # a previously verified slot is equivalent to seeing depletion.
            failed = wm.mem["failures"].get(place(part,pid,"").key, {})
            if (failed.get("failure") == "invalid" and
                    (failed.get("error") or "").startswith("no resource in the electric-mining-drill mining area")):
                retire_drill(wm,p,pos)
            if key in p.get("dry_slots", {}):
                continue
        if not wm.visible(pos):
            if not old:
                missing.append(part)
            elif old["project"] != pid or old["name"] != item:
                raise ValueError(f"{pid} 已登记的工位有冲突 {pos}")
            elif ((recipe and old.get("recipe") != recipe)
                  or (part.get("type") and old.get("io") != part["type"])
                  or (part.get("limit") and old.get("usable_slots") != part["limit"])):
                fixes.append(walk(wm,pos,"核对总线上的设备",project=pid))
            continue
        row = wm.at(pos,item if item=="straight-rail" else None,ghosts=True)
        if not row or own_rebuild(wm,pid,row,item):
            missing.append(part)
            continue
        if not old or row["name"]!=item or old["project"]!=pid or not wm.registry.owns(wm.surface,row):
            raise ValueError(f"{pid} 工位被占用 {pos}，保留现有建筑")
        entity = dict(entity=row.get("unit") or dict(name=item,pos=pos))
        if part.get("limit") and row.get("usable_slots")!=part["limit"]:
            fixes.append(Step("limit_chest",dict(entity,slots=part["limit"]),
                         dict(kind="property",pos=pos,field="usable_slots",value=part["limit"]),
                         pid,"限制自用建材库存"))
        elif part.get("type") and item.endswith("underground-belt"):
            if row.get("io")!=part["type"] or row.get("dir")!=direction(part["direction"]):
                fixes.append(Step("pickup",entity,dict(kind="absent",pos=pos,name=item),pid,"重新配对地下带"))
            elif part.get("partner") and wm.visible(part["partner"]):
                peer=wm.at(part["partner"],item)
                if peer and (row.get("pair") or {}).get("pos")!=part["partner"]:
                    fixes.append(Step("pickup",entity,dict(kind="absent",pos=pos,name=item),pid,"解除错接的地下带"))
        elif needs_orientation(part,row):
            turns=(direction(part["direction"])-row["dir"])%16//4
            fixes.append(Step("rotate",dict(entity,times=turns),
                         dict(kind="property",pos=pos,field="dir",value=direction(part["direction"])),
                         pid,"对准组装机进液口"))
        elif (row.get("type") in DIRECTIONAL or item in ("chemical-plant","oil-refinery","flamethrower-turret","pipe-to-ground","pump")) and "dir" in row and row["dir"]!=direction(part["direction"]):
            fixes.append(Step("rotate",entity,dict(kind="property",pos=pos,field="dir",
                        value=(row["dir"]+4)%16),pid,"校正总线朝向"))
        elif recipe and row.get("recipe")!=recipe:
            fixes.append(Step("set_recipe",dict(entity,recipe=part["recipe"]),
                         dict(kind="property",pos=pos,field="recipe",value=part["recipe"]),pid,"设定产线配方"))
    p["remaining"]=len(missing)
    return missing, min(fixes,key=lambda a:dist(wm.pos,a.expect["pos"]),default=None)


def clear_of_fire(wm,rows):
    """Keep the order intact but delay marks in an active fire or acid pool."""
    if wm.surface!="nauvis":
        return rows
    fires=[e["pos"] for e in wm.view.get("entities",()) if e.get("type")=="fire" and e.get("pos")]
    fires.extend(e[2:4] for e in wm.view.get("enemies",()) if e[1]=="fire")
    if not fires:
        return rows
    gap=max(6,wm.cfg["social"]["keep_distance"])
    return [r for r in rows if not any(dist((x+.5,y+.5),f)<gap for x,y in footprint(r) for f in fires)]


def order(wm, parts):
    """Use a bounded pack list. Never require a whole factory in the inventory."""
    need=Counter()
    stock=wm.stock
    for r in parts:
        need[r["item"]]+=1
        if sum(need.values())>=120:
            break
    # A pair of starter drills needs minutes to fill a 200+ plate order.
    # Count observed, ready plates, then allow only a short wait for more.
    iron_limit=300
    if wm.mem.get("factory_bus") and not wm.registry.projects.get("bus-iron-plate",{}).get("produced_tick"):
        ready=sum(contents(e,"output")["iron-plate"]+contents(e)["iron-plate"]
                  for e in wm.registry.sources(wm.surface,"iron-plate",wm.pos)
                  if wm.tick-e["last"]<=3600)
        iron_limit=min(300,max(24,ready))
    while sum(need.values())>1:
        bill=hand_bill(need,stock,wm.done)
        if (bill.missing["iron-plate"]<=iron_limit and bill.missing["copper-plate"]<=160 and
                bill.missing["stone"]<=150 and bill.seconds<=140):
            break
        # Keep a contiguous prefix, including a single expensive machine.
        need=Counter(r["item"] for r in parts[:max(1,sum(need.values())*2//3)])
    return need


def short_batch(wm, step):
    """Get the first usable machine promptly, including its intermediate crafts."""
    item = step.args["recipe"]
    count = step.args["count"]
    per = step.expect["amount"] // count
    while count > 1 and workshop_bill(wm, {item: wm.stock[item]+count*per}).seconds > 24:
        count = max(1, count//2)
    if count < step.args["count"]:
        return craft(wm, item, count, step.project, step.reason)
    return step


def approach_order(wm, p, eligible):
    """Travel to the next actual job while crafting. Never place an item on credit."""
    queued = wm.queued
    pending = [r for r in eligible if queued[r["item"]] and p["shopping"].get(r["item"])]
    if not pending:
        return
    part = min(pending, key=lambda r:dist(wm.pos,position(r)))
    pos = position(part)
    pid = p["id"]
    # A nearby repair can actually be finished. Do not recall the
    # repairer just to approach a not-yet-crafted turret a second time.
    current=wm.mem.get("active_job",{})
    if (current.get("name") in ("repair-near","repair-post","repair-base","save-battery")
            and 0<=wm.tick-current.get("last",0)<900 and dist(wm.pos,pos)<36
            and not wm.stock[part["item"]]):
        return
    action = place(part,pid,"")
    fail = wm.mem["failures"].get(action.key)
    if fail and wm.tick-fail["tick"] < wm.cfg["executor"]["avoid_ticks"]:
        return
    if not wm.visible(pos):
        return walk(wm,pos,"制作设备途中前往施工段",project=pid)
    near = approach(wm,action)
    if near.name == "walk_to":
        return near


def procure(wm,p,missing):
    job=p.get("shopping")
    if job and (previous:=p.pop("shopping_left",None)):
        used = Counter(previous) - Counter(r["item"] for r in missing)
        job = p["shopping"] = dict(Counter(job) - used)
        if not job:
            p.pop("shopping",None)
            return True,None
    if not job:
        job=p["shopping"]=dict(order(wm,missing))
    if (job.get("electric-mining-drill",0)>1 and (p.get("installed") is not None or p.get("reserve_ore"))
            and p.get("resource")=="iron-ore" and wm.stock["iron-plate"]<100):
        job["electric-mining-drill"]=1
    left=Counter(r["item"] for r in missing)
    p["shopping_left"] = {k:left[k] for k in job}
    targets=Counter(job) & left
    unpaid=pending_materials(wm,targets)
    bill=workshop_bill(wm,unpaid)
    if (bill.missing["wood"] and not wm.queued and wm.surface=="nauvis" and
            any(dist(q,wm.pos)<=22 for q in wm.view.get("trees",()))):
        # Finish the cut, even if a distant gear bin just refilled.
        from faiThink.skills.gather import timber
        step=timber(wm,p["id"])
        if step and step.name=="mine":
            return False,step
    if not bill.missing["wood"] and (step:=extra_timber(wm,p["id"])):
        return False,step
    # Collect building supplies while a queue is active. Furnace withdrawals
    # are for construction only, never an input to a production line.
    # Finish a shopping trip before chasing the newest reading of a different
    # furnace. In particular, observation windows change while crossing a map.
    trip=p.pop("collecting",None)
    for item in sorted(bill.missing,key=lambda k:k!=trip):
        qty=bill.missing[item]
        if item not in ("iron-plate","copper-plate","stone","stone-brick","steel-plate"):
            continue
        if step:=fetch(wm,item,p["id"],count=max(100,qty),minimum=min(20,qty)):
            if step.name=="walk_to":
                p["collecting"]=item
            wm.mem["shortage"]=dict(bill.missing)
            return False,step
    if wm.queued and unpaid != targets:
        wm.mem["shortage"]=dict(bill.missing)
        return False,None
    ready,step=supply(wm,targets,p["id"])
    if step and step.name=="craft":
        step=short_batch(wm,step)
    if ready:
        p.pop("shopping",None)
        p.pop("shopping_left",None)
    elif not step and bill.locked:
        wm.mem["waiting"]="等待科技解锁 " + ", ".join(sorted(bill.locked)[:2])
    return ready,step


def builder_chest(wm,p):
    """A new one-tile withdrawal chest may use available iron instead of a wood trip."""
    if (p["kind"]!="pickup" or wm.surface!="nauvis" or wm.players or wm.mem.get("shared")
            or wm.stock["wood"]>=2 or wm.stock["wooden-chest"] or wm.queued["wooden-chest"]
            or p.get("owner")!="self"):
        return
    from faiThink.skills.batch import available
    stock=wm.stock
    # A dedicated late-game pickup only needs one capped chest. Leave
    # enough iron for a repair kit instead of crossing the desert for wood.
    reserve=12 if ("blue" in wm.mem.get("factory_bus",{}).get("stages",{})
                   and p.get("transport")=="belt" and not any(dist(wm.pos,t)<24
                   for t in wm.view.get("trees",()))) else 42
    iron=next(r["amount"] for r in prototypes()["recipes"]["iron-chest"]["ingredients"]
              if r["name"]=="iron-plate")
    affordable=stock["iron-chest"]
    if available(wm,"iron-chest"):
        affordable+=max(0,(stock["iron-plate"]-reserve)//iron)
    affordable-=sum(r["item"]=="iron-chest" and slot_key(wm.surface,position(r)) not in wm.registry.owned
                    for r in p["parts"])
    if affordable<=0:
        return
    for r in p["parts"]:
        if r["item"]!="wooden-chest" or not r.get("limit"):
            continue
        pos=position(r)
        key=slot_key(wm.surface,pos)
        if (key in wm.registry.owned or key in p.get("confirmed",{}) or
                not wm.visible(pos) or wm.at(pos,ghosts=True)):
            continue
        r["item"]="iron-chest"
        p.pop("shopping",None)
        p.pop("shopping_left",None)
        affordable-=1
        if not affordable:
            break


def substitute_poles(wm,p,missing):
    """When timber is distant, use paid metal poles on the same empty 1x1 marks."""
    small,medium="small-electric-pole","medium-electric-pole"
    feed=(p.get("kind")=="enclosure-feed" and p.get("transport")=="pipe" and not p.get("installed")
          and wm.mem.get("goal")=="auto" and wm.mem.get("factory_bus",{}).get("oil_connected")
          and p.get("perimeter") in wm.mem["factory_bus"].get("enclosures",{})
          and p.get("surface")==wm.surface and not wm.mem.get("cargo") and not wm.mem.get("expedition"))
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or p.get("owner")!="self" or not (feed or p.get("transport")=="belt") or not wm.complete
            or "electric-energy-distribution-1" not in wm.done or wm.queued
            or not wm.fresh("self","world","inv","view")):
        return
    rows=[r for r in missing if r["item"]==small]
    stock=wm.stock
    # One piece of wood pays for two poles. Replace only the unfunded
    # remainder so one missing tree cannot send a repair crew across a lake.
    rows=rows[stock[small]+2*stock["wood"]:]
    workshop=(p.get("kind")=="belt-line" and not p.get("installed") and wm.mem.get("goal")=="auto"
              and wm.mem.get("factory_bus",{}).get("oil_connected") and p["id"] in wm.mem["factory_bus"]["jobs"]
              and not wm.mem.get("cargo") and not wm.mem.get("expedition"))
    if not rows or len(rows)>(48 if workshop else 24):
        return
    # A destruction ghost only accepts its original model. Remember that
    # observation on the walk to a grove, or the newly hidden ghost will
    # cause a steel-pole inspection to recall the builder on every leg.
    blocked=p.get("pole_obstructions",{})
    for r in rows:
        pos=position(r)
        key=slot_key(wm.surface,pos)
        if wm.visible(pos):
            if wm.at(pos,ghosts=True) or wm.tile(pos)!=".":
                blocked[key]=wm.tick
            else:
                blocked.pop(key,None)
    if blocked:
        p["pole_obstructions"]={k:t for k,t in blocked.items() if 0<=wm.tick-t<21600}
        if any(slot_key(wm.surface,position(r)) in p["pole_obstructions"] for r in rows):
            return
    amount=len(rows)
    nearest_tree=float("inf")
    if stock[medium]<amount and wm.view.get("trees"):
        from faiThink.skills.gather import safe_route
        safe=safe_route(wm,"wood")
        nearest_tree=min((dist(wm.pos,t) for t in wm.view["trees"]
                          if dist(wm.pos,t)<72 and safe(t) and not wm.at(t)
                          and t not in wm.local.get("wood_trip",{}).get("cut",())),default=float("inf"))
        if nearest_tree<24:
            return
    bill=hand_bill({medium:amount},stock,wm.done)
    # A short grid can be several poles on a separate order. Keep ten
    # iron plates for tools when the entire remaining grid is affordable.
    grid=(p["id"].endswith("-grid") and all(r["item"] in (small,medium) for r in p["parts"]))
    feeder=(p.get("kind")=="district" and p.get("stage") and (amount==1 or grid)
            and not p["stage"].startswith("regional-") and len(p.get("parts",()))<=8)
    small_tap=(amount==1 and p.get("stage")=="blue-iron-feed" and len(p.get("parts",()))<=4
               or feeder and wm.mem.get("goal")=="auto" and not p.get("installed")
               and wm.mem.get("factory_bus",{}).get("oil_connected")
               and p["id"] in wm.mem["factory_bus"]["jobs"])
    reserve=10 if small_tap or feed else 26
    supply_trip=((workshop or small_tap) and wm.mem.get("goal")=="auto" and not p.get("installed")
                 and not wm.mem.get("cargo") and not wm.mem.get("expedition"))
    if (supply_trip and p.get("shopping",{}).get(small)
            and not bill.locked and set(bill.missing)<={"steel-plate"} and stock[medium]<amount
            and stock["iron-plate"]>=reserve+2*amount and stock["steel-plate"]<2*amount+4
            and wm.frames["inv"]["main"]["free"]>wm.cfg["executor"]["free_slots"]+4
            and not any(e[1]=="unit" and dist(wm.pos,e[2:4])<44 for e in wm.view.get("enemies",()))):
        # A worker scouting the desert may pass our own steel bins long
        # after the workshop leaves the view. Pick up only from a visible
        # bin. Require another inspection at the site before substituting.
        need=2*amount+4-stock["steel-plate"]
        bins=wm.registry.sources(wm.surface,"steel-plate",wm.pos)
        for e in sorted(bins,key=lambda src:(not wm.visible(src["pos"]),dist(wm.pos,src["pos"]))):
            if (e["project"] not in ("bus-metals","bus-pickup-regional-steel-plate")
                    or contents(e)["steel-plate"]<need):
                continue
            if not wm.visible(e["pos"]):
                # Last known stock is enough to choose a destination, never
                # to take the material. A stale or inaccessible bin may not
                # displace timber gathering again until the next shift.
                if (not 0<=wm.tick-e["last"]<=10800 or dist(e["pos"],wm.pos)>192
                        or nearest_tree<72):
                    continue
                trip=p.get("steel_survey",{})
                if not 0<=wm.tick-trip.get("start",-10800)<7200:
                    trip=p["steel_survey"]=dict(start=wm.tick,unit=e["unit"])
                if trip["unit"]!=e["unit"] or wm.tick-trip["start"]>=2400:
                    continue
                step=walk(wm,e["pos"],"前往已登记钢材箱核实电杆备料",project=p["id"])
                step.expect.update(pickup_item="steel-plate",pickup_order=dict(
                    item="steel-plate",count=100,minimum=need,unit=e["unit"],source=e["pos"],
                    before=stock["steel-plate"]))
                return step
            from faiThink.skills.base import transfer
            row=wm.at(e["pos"],e["name"])
            if (row and row.get("type")=="container" and wm.registry.owns(wm.surface,row)
                    and contents(row)["steel-plate"]>=need):
                return transfer(wm,"take",row,"steel-plate",min(100,contents(row)["steel-plate"]),
                                p["id"],"用车间库存钢材替代远途采木")
    if (bill.missing or bill.locked or (stock[medium]<amount and
            (stock["iron-plate"]<reserve+2*amount or stock["steel-plate"]<2*amount+4))):
        return
    positions=[position(r) for r in rows]
    if any(slot_key(wm.surface,pos) in wm.registry.owned for pos in positions):
        return
    if not all(wm.visible(pos) for pos in positions):
        # A builder may already be scouting when the last steel is collected.
        # Return to a compact private workshop and verify every mark in view.
        # A launch workshop's one-pole grid or takeoff is a separate
        # district. Check that mark before making a round trip for one tree.
        workshop=(p.get("kind")=="belt-line" or small_tap or feeder) and not p.get("installed")
        repair=p.get("installed") and all(
            p.get("confirmed",{}).get(slot_key(wm.surface,pos))==small for pos in positions)
        packed=(not p.get("installed") and p.get("stage","").startswith("regional-")
                and stock[medium]>=amount and p.get("stage") in
                wm.mem.get("factory_bus",{}).get("station_departures",{}))
        # A 55-tile row can be verified in a single five-chunk view.
        # Use a real central work mark instead of the first pole at one end.
        focus=positions[0]
        if workshop and not all(dist(focus,q)<36 for q in positions):
            focus=min(positions,key=lambda pt:max(dist(pt,q) for q in positions))
        if (wm.mem.get("goal")=="auto" and (packed or (workshop or repair) and p.get("shopping",{}).get(small))
                and wm.mem.get("factory_bus",{}).get("oil_connected")
                and p["id"] in wm.mem["factory_bus"].get("jobs",()) and not wm.mem.get("cargo")
                and not wm.mem.get("expedition") and dist(wm.pos,focus)>12
                and all(dist(focus,q)<36 for q in positions)):
            return walk(wm,focus,"钢材充足，返回车间核对电杆位置",tol=6,project=p["id"])
        return
    # A medium pole covers the complete original square and reaches every
    # planned neighbour. Keep the conservative wire reach in subsequent audits.
    for r in rows:
        r["item"]=medium
    p.pop("shopping",None)
    p.pop("shopping_left",None)


def station_order(wm,p,missing):
    """Group components for one remote construction trip across a multi-site order."""
    stage=p.get("stage","")
    if not stage.startswith("regional-"):
        return []
    ids=wm.mem.get("factory_bus",{}).get("stages",{}).get(stage,[])
    if not stage.startswith("regional-station"):
        # Smelting and the coal tap are at the consumer. Pack only the
        # distant drills, power line and the long belt back to that site.
        ids=[pid for pid in ids if pid in ("bus-"+stage+"-grid","bus-mine-"+stage)
             or pid.startswith("bus-"+stage+"-link-mine-"+stage+"-")]
    if p["id"] not in ids:
        return []
    sites=[wm.registry.projects[k] for k in ids if k in wm.registry.projects]
    sites=[q for q in sites if q["surface"]==wm.surface and q.get("installed") is None
           and q["status"] in ("planned","building")]
    if not sites or sites[0] is not p:
        return []
    return missing+[r for q in sites[1:] if q["status"]=="planned" for r in q["parts"]]


def field_ammo(wm,p):
    """Carry a reserve for two new guns when departing from a stocked workshop."""
    from faiThink.skills.military import AMMO,AP,reserve
    if ("military" not in wm.done or wm.queued or wm.surface!="nauvis" or wm.players
            or wm.mem.get("shared") or not wm.complete or dist(wm.pos,wm.local["base"])>95
            or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]+2
            or any(reserve(wm,m)>=50 for m in (AP,AMMO))):
        return
    for m in (AP,AMMO):
        if wm.registry.projects.get("bus-pickup-"+m,{}).get("status") not in ("running","installed"):
            continue
        if not any(wm.visible(e["pos"]) and contents(e)[m]>=50
                   for e in wm.registry.sources(wm.surface,m,wm.pos)):
            continue
        step=fetch(wm,m,p["id"],count=100,minimum=50)
        if step and step.name=="take":
            step.reason="出发前领取远端哨位弹药"
            return step


def pack_poles(wm,p,target):
    """Price steel alternatives for an outbound trip. Only substitute on a verified empty site."""
    small,medium="small-electric-pole","medium-electric-pole"
    if (not target[small] or p.get("owner")!="self" or wm.mem.get("goal")!="auto"
            or not wm.mem.get("factory_bus",{}).get("oil_connected")
            or "electric-energy-distribution-1" not in wm.done
            or not wm.fresh("view","world","inv","self") or wm.players or wm.mem.get("shared")
            or not wm.complete or wm.me.get("remote_view") or wm.queued or p.get("installed")
            or not p.get("stage","").startswith("regional-")):
        return target
    stock=wm.stock
    n=target[small]-stock[small]-2*stock["wood"]
    if not 0<n<=24 or any(dist(wm.pos,t)<24 for t in wm.view.get("trees",())):
        return target
    total=target[medium]+n
    if stock[medium]<total and (stock["iron-plate"]<26+2*total or stock["steel-plate"]<2*total+4):
        return target
    bill=hand_bill({medium:total},stock,wm.done)
    if bill.locked or bill.missing:
        return target
    price=target.copy()
    price[small]-=n
    price[medium]+=n
    return +price


def field_belts(wm,p,target):
    """Cut another short paid batch while the builder lays the previous stack."""
    belt,iron="transport-belt","iron-plate"
    stock=wm.stock
    if (wm.queued or not p.get("field_departure") or wm.surface!="nauvis" or wm.players
            or wm.mem.get("shared") or wm.mem.get("cargo") or wm.mem.get("expedition")
            or dist(wm.pos,wm.local["base"])<100 or stock[belt]>48
            or target[belt]-stock[belt]<24 or any(stock[k]<n for k,n in target.items() if k!=belt)
            or not wm.complete or not wm.fresh("self","world","view","inv")
            or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]+2
            or not any(r["item"]==belt and dist(wm.pos,position(r))<48 for r in p["parts"])):
        return
    # Keep plates for emergency ammunition and repairs. Include the gears
    # carried out from the factory in the exact handcraft bill.
    budget=stock.copy()
    budget[iron]=max(0,budget[iron]-24)
    n=min((target[belt]-stock[belt])//2,wm.cfg["executor"]["max_craft"])
    while n>=4:
        bill=hand_bill({belt:stock[belt]+2*n},budget,wm.done)
        if not bill.missing and not bill.locked:
            return short_batch(wm,craft(wm,belt,n,p["id"],"铺设途中续制回程矿带"))
        n//=2


def drill_batch(wm,p,missing):
    """Send an affordable load of drills down a finished trunk without shrinking the mine."""
    item="electric-mining-drill"
    if (p.get("kind")!="belt-mine" or not p.get("reserve_ore") or p.get("installed")
            or not p.get("regional_mine") or p.get("owner")!="self" or p.get("surface")!=wm.surface
            or p.get("transport")!="belt" or wm.mem.get("goal")!="auto" or wm.queued or wm.stock[item]
            or not p.get("confirmed") or len(missing)<2 or any(r["item"]!=item for r in missing)
            or wm.frames["inv"]["main"]["free"]<3 or wm.me.get("remote_view")
            or not wm.complete or not wm.fresh("view","self","inv","world")):
        return
    # Leave repair stock for the trip. An unfunded batch falls back to
    # ordinary procurement. It cannot put an impossible 48-drill order first.
    stock=Counter(wm.stock)
    stock["iron-plate"]=max(0,stock["iron-plate"]-30)
    for count in range(min(12,len(missing),wm.cfg["executor"]["max_craft"]),0,-1):
        bill=hand_bill({item:count},stock,wm.done)
        if bill.locked:
            return
        if not bill.missing:
            step=short_batch(wm,craft(wm,item,count,p["id"],"分批装满已通带、通电的矿场"))
            p["shopping"]={item:step.args["count"]}
            p["shopping_left"]={item:len(missing)}
            p.pop("collecting",None)
            return step


def mining_kit(wm,p,missing):
    """Spend one shopping trip on a remote seam, then craft en route to the drills."""
    if (p.get("installed") is not None or wm.surface!="nauvis" or wm.players
            or wm.mem.get("shared") or wm.mem.get("cargo") or wm.mem.get("expedition")):
        return
    station=station_order(wm,p,missing)
    if not station and p.get("field_departure") and (step:=drill_batch(wm,p,missing)):
        return step
    if not station and (not p.get("regional_mine") or len(missing)<24):
        return
    pid=p["id"]
    stock=wm.stock
    target=pending_materials(wm,Counter(r["item"] for r in station or missing))
    if station:
        target=pack_poles(wm,p,target)
    if target["electric-mining-drill"] and (step:=field_ammo(wm,p)):
        return step
    if station:
        # Replenish only at the initial departure. Later blocks share
        # the kit but must never summon the builder back for a top-up.
        crew=wm.mem["factory_bus"].get("station_departures",{})
        if p["stage"] in crew:
            p.setdefault("field_departure",crew[p["stage"]])
        # A raid can undo most of an unfinished plant. Re-price a large
        # remaining order when the builder is already back at the depot.
        # A shared departure still covers every block of the same trip.
        if (p.get("field_departure") and wm.tick-p["field_departure"]>=36000
                and len(missing)>=40 and dist(wm.pos,wm.local["base"])<105
                and not wm.queued and not wm.players):
            crew.pop(p["stage"],None)
            for key in wm.mem["factory_bus"]["stages"][p["stage"]]:
                site=wm.registry.projects.get(key,{})
                if site.get("installed") is None:
                    for flag in ("field_departure","loading_since","shopping","shopping_left","collecting"):
                        site.pop(flag,None)
    if not p.get("field_departure"):
        # The same belt stacks buy underground pairs as well as the main
        # run. A full belt chest is more useful than a second trip for wire.
        start=p.setdefault("loading_since",wm.tick)
        if (wm.tick-start<10800 and
                wm.frames["inv"]["main"]["free"]>wm.cfg["executor"]["free_slots"]+7):
            from faiThink.skills.gather import timber
            kit=hand_bill(target,stock,wm.done,factory=("transport-belt",))
            wood=kit.missing["wood"]
            if wood and (step:=timber(wm,pid)):
                return step
            if not wood and (step:=extra_timber(wm,pid)):
                return step
            pickups=[("transport-belt",40),("electronic-circuit",10),("iron-gear-wheel",20)]
            if station:
                pickups.append(("pipe",32))
            for item,minimum in pickups:
                raw=hand_bill(target,stock,wm.done,factory=(item,)).missing[item]
                take=max(100,raw) if item=="electronic-circuit" else raw
                if raw and (step:=fetch(wm,item,pid,count=take,minimum=min(minimum,raw))):
                    return step
            bill=hand_bill(target,stock,wm.done)
            for item in ("iron-plate","copper-plate"):
                need=bill.missing[item]
                if need and (step:=fetch(wm,item,pid,count=max(100,need),minimum=min(30,need))):
                    return step
            # A quarry can be on the far side of a survey window. Do
            # not spend the entire dispatch window there without belts.
            if station and kit.missing["stone"] and wm.tick-start<7200:
                from faiThink.skills.gather import gather
                need=kit.missing["stone"]
                if step:=fetch(wm,"stone",pid,count=need) or gather(wm,"stone",need,pid):
                    return step
        # A missing supply is not an instruction to stand at the chest.
        # Use what is on hand and fall back to ordinary procurement.
        p["field_departure"]=wm.tick
        if station:
            wm.mem["factory_bus"].setdefault("station_departures",{})[p["stage"]]=wm.tick
    if wm.queued:
        return
    # Assemble poles and tunnel mouths before the run, paying for belts
    # consumed inside other recipes. Preserve plates if the kit is short.
    bill=hand_bill(target,stock,wm.done)
    if bill.locked:
        return
    if (p.get("freight") and p.get("laid") and target["electric-mining-drill"]>=8
            and dist(wm.pos,wm.local["base"])<108 and bill.missing
            and wm.frames["inv"]["main"]["free"]>wm.cfg["executor"]["free_slots"]+8
            and wm.tick-p.setdefault("terminal_kit",wm.tick)<4800):
        # The first trip can spend hundreds of plates on the line. Before
        # going back to the deposit, restock from nearby, observed chests.
        for item,minimum in (("electronic-circuit",25),("iron-gear-wheel",40),
                             ("iron-plate",60),("copper-plate",40)):
            need=hand_bill(target,stock,wm.done,factory=(item,)).missing[item]
            if need<minimum or not any(wm.visible(e["pos"]) and contents(e)[item]>=minimum
                                       for e in wm.registry.sources(wm.surface,item,wm.pos)):
                continue
            step=fetch(wm,item,pid,count=need,minimum=minimum)
            if step and (step.name=="take" or (step.name=="walk_to" and
                    dist(wm.pos,step.expect["pos"])<=72)):
                return step
    if (station and 3000<wm.tick-p["field_departure"]<36000 and dist(wm.pos,wm.local["base"])<95
            and wm.frames["inv"]["main"]["free"]>wm.cfg["executor"]["free_slots"]+7):
        # A diversion for defence can bring a partially supplied crew
        # alongside the stores. Use only confirmed stock on this visit.
        for item,minimum,cap in (("transport-belt",40,300),("iron-gear-wheel",40,200),
                                  ("pipe",40,100),("iron-plate",75,500)):
            raw=hand_bill(target,stock,wm.done,factory=(item,)).missing[item]
            n=min(raw,cap-stock[item])
            if n<minimum or not any(wm.visible(e["pos"]) and contents(e)[item]>=minimum
                                     for e in wm.registry.sources(wm.surface,item,wm.pos)):
                continue
            step=fetch(wm,item,pid,count=n,minimum=minimum)
            if step and (step.name=="take" or (step.name=="walk_to" and
                    dist(wm.pos,step.expect["pos"])<=48)):
                return step
    # The last plates may have been smelted after the builder left the
    # chest. Complete the kit while a supplier is still in sight.
    if (bill.missing and wm.tick-p["field_departure"]<36000
            and dist(wm.pos,wm.local["base"])<105
            and wm.frames["inv"]["main"]["free"]>wm.cfg["executor"]["free_slots"]+3):
        if bill.missing["iron-plate"] and target["transport-belt"]>stock["transport-belt"]:
            need=target["transport-belt"]-stock["transport-belt"]
            if need>=40 and any(wm.visible(e["pos"]) and contents(e)["transport-belt"]>=40
                                for e in wm.registry.sources(wm.surface,"transport-belt",wm.pos)):
                step=fetch(wm,"transport-belt",pid,count=need,minimum=40)
                if step and step.name=="take":
                    return step
        for item in ("iron-plate","copper-plate"):
            need=bill.missing[item]
            if need and any(wm.visible(e["pos"]) and contents(e)[item]>=max(need,12)
                            for e in wm.registry.sources(wm.surface,item,wm.pos)):
                step=fetch(wm,item,pid,count=max(100,need),minimum=max(12,need))
                if step and step.name=="take":
                    return step
    if bill.missing and station and (step:=field_belts(wm,p,target)):
        return step
    if bill.missing and station and p.get("kind")=="belt-mine":
        # The mine is the far end of a shared trip. Build the drills while
        # walking there even if the last few hundred return belts are unpaid.
        mine=pack_poles(wm,p,Counter(r["item"] for r in missing))
        local=hand_bill(mine,stock,wm.done)
        if not local.missing and not local.locked:
            bill=local
    if bill.missing:
        # Leave the last drill to the normal order. A few missing plates
        # should not prevent crafting the other 500 pieces while walking.
        for key in ("electric-mining-drill","transport-belt"):
            target.pop(key,None)
            bill=hand_bill(target,stock,wm.done)
            if not bill.missing:
                break
        if bill.missing:
            return
    items=["medium-electric-pole","small-electric-pole","underground-belt","transport-belt","electric-mining-drill"]
    if p.get("freight"):
        items[-1:-1]=["fast-inserter","train-stop","rail-signal"]
    if station:
        items.extend(["offshore-pump","boiler","steam-engine","burner-inserter","pipe-to-ground","pipe"])
    for item in items:
        if n:=bill.crafts[item]:
            step=craft(wm,item,min(n,wm.cfg["executor"]["max_craft"]),pid,"沿途预制施工组件 "+item)
            return short_batch(wm,step)


def travel_parts(wm,p,missing):
    """Use the approach to a distant, previously verified breach as crafting time."""
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.mem.get("cargo") or wm.mem.get("expedition") or wm.queued or wm.mode!="normal"
            or wm.me.get("remote_view") or wm.frames["inv"]["main"].get("free",0)<6
            or not p.get("installed") or p.get("owner")!="self" or p.get("transport")!="belt"
            or p.get("kind") not in ("belt-mine","belt-power") or not 5<=len(missing)<=90
            or wm.tick-wm.mem.get("under_attack",-1500)<900 or not wm.fresh("self","inv","view","world")
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<48 for e in wm.view.get("enemies",()))):
        return
    if any(dist(wm.pos,position(r))<64 or p.get("confirmed",{}).get(
            slot_key(wm.surface,position(r)))!=r["item"] for r in missing):
        return
    # Do not spend plates from an incomplete kit. Both drills and their
    # conveyor/power feed must be covered by the same inventory reading.
    need=Counter(r["item"] for r in missing)
    stock=wm.stock
    if not any(stock[k] for k in need):
        return
    bill=hand_bill(need,stock,wm.done)
    if bill.missing or bill.locked:
        return
    for item in ("electric-mining-drill","small-electric-pole","burner-inserter","boiler","pipe-to-ground","pipe"):
        n=need[item]-stock[item]
        if n>0 and bill.crafts[item]:
            info=prototypes()["recipes"][item]
            from faiThink.plan.economy import yield_per
            from math import ceil
            batches=min(ceil(n/yield_per(info,item)),wm.cfg["executor"]["max_craft"])
            return short_batch(wm,craft(wm,item,batches,p["id"],"赶路时制作已核实的抢修件 "+item))


def finish_mine_grid(wm,p,eligible,choices):
    """Make the last local poles before a remote belt order calls the builder away."""
    center=p.get("regional_mine")
    if (not center or not p.get("reserve_ore") or p.get("installed") or p.get("owner")!="self"
            or wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.me.get("remote_view") or wm.mem.get("cargo") or wm.mem.get("expedition")
            or dist(wm.pos,center)>38 or not wm.complete or not wm.fresh("view","world","inv","self")
            or any(dist(wm.pos,position(r))<44 for r in choices)):
        return
    poles=[r for r in eligible if r["item"] in ("small-electric-pole","medium-electric-pole")
           and dist(center,position(r))<30 and dist(wm.pos,position(r))<36]
    if not 0<len(poles)<=6 or not any(dist(wm.pos,position(r))>=64 for r in eligible):
        return
    if not any(e["project"]==p["id"] and e.get("status")=="no_power"
               and 0<=wm.tick-e["last"]<180 and dist(e["pos"],center)<28
               for e in wm.registry.local(wm.surface,"electric-mining-drill")):
        return
    need=Counter(r["item"] for r in poles)
    if wm.queued:
        if set(wm.queued)<=set(need):
            pos=position(min(poles,key=lambda r:dist(wm.pos,position(r))))
            if dist(pos,wm.pos)>9:
                return walk(wm,pos,"准备给矿场最后一排矿机通电",project=p["id"])
        return
    bill=hand_bill(need,wm.stock,wm.done)
    if bill.missing or bill.locked or bill.seconds>10:
        return
    for item in need:
        if amount:=bill.crafts[item]:
            return short_batch(wm,craft(wm,item,amount,p["id"],"先接通本地矿机供电再回程"))


def field_batch(wm,p,eligible):
    """Pay a small, local bill before calling the builder away from the far end."""
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.queued
            or wm.me.get("remote_view") or p.get("owner")!="self" or not 1<=len(eligible)<=40
            or any(dist(wm.pos,position(r))>=52 for r in eligible)
            or not wm.complete or not wm.fresh("inv","view","world","self")):
        return
    distance=dist(wm.local["base"],wm.pos)
    if distance<44:
        return
    need=Counter(r["item"] for r in eligible)
    kit=hand_bill(need,wm.stock,wm.done)
    if kit.missing or kit.locked or distance<=100 and kit.seconds>min(12,distance/8):
        return
    for item in need:
        if n:=kit.crafts[item]:
            return short_batch(wm,craft(wm,item,min(n,wm.cfg["executor"]["max_craft"]),p["id"],
                                        "就地制作已备齐的施工材料 "+item))


def construct(wm,p,*,header=None):
    pid=p["id"]
    if not (wm.complete and wm.surface==p["surface"] and wm.fresh("view","inv","world")):
        wm.mem["waiting"]="同步工地与背包"
        return
    p["status"]="building"
    if p.get("freight"):
        from faiThink.skills import freight
        if not freight.project(p) or wm.players or wm.mem.get("shared") or wm.me.get("remote_view"):
            return
        busy,step=freight.build_rails(wm,p)
        if busy:
            return step
    stage_steel=False
    if pid=="bus-regional-steel-plate" and not p.get("installed"):
        from faiThink.planners import furnace_start
        stage_steel=furnace_start.pending(wm) is p
        if stage_steel:
            furnace_start.reduce_order(wm,p)
    if p.get("regional_mine") and not p.get("installed"):
        from faiThink.planners.ore_infill import complete_seam
        complete_seam(wm,p)
    builder_chest(wm,p)
    missing,fix=survey(wm,p)
    if fix:
        return fix
    if not missing:
        if p.get("freight"):
            return freight.commission(wm,p)
        if p.get("pending_recipes"):
            p["status"] = "awaiting-research"
        else:
            p.update(status="commissioning" if p.get("meters") else "installed",installed=wm.tick)
        p.pop("shopping",None)
        p.pop("shopping_left",None)
        return
    if stage_steel:
        missing=furnace_start.batch(wm,p,missing)
    if header:
        # Focus a repair order without dropping unfunded rows, their
        # receipts, or the requirement to check the complete project.
        missing=[r for r in missing if r.get("fluid")==header and r["item"] in ("pipe","pipe-to-ground")]
        if not missing:
            return
        if any(k not in {r["item"] for r in missing} for k in p.get("shopping",{})):
            p.pop("shopping",None)
            p.pop("shopping_left",None)
    if p.get("kind")=="flame" and p.get("front"):
        # Rows run from the tap towards the first gun, then the second.
        # Missing steel for the second gun must not block cheap pipe
        # crossings or leave the first gun dry. Keep the whole project
        # registered so commissioning still requires both oil readings.
        tubes=[r for r in missing if r["item"] in ("pipe","pipe-to-ground")]
        # A spitter often destroys just the last oil connection. A trip
        # across the entire factory for one pipe leaves the battery dry.
        if (p.get("installed") and p.get("owner")=="self" and wm.surface=="nauvis"
                and not wm.players and not wm.mem.get("shared") and not wm.queued
                and 1<=len(tubes)<=5 and all(r["item"]=="pipe" for r in tubes)
                and not wm.stock["pipe"] and wm.stock["iron-plate"]>=48
                and all(p.get("confirmed",{}).get(slot_key(wm.surface,position(r)))=="pipe" for r in tubes)):
            kit=hand_bill({"pipe":8},wm.stock,wm.done)
            if not kit.missing and not kit.locked:
                return craft(wm,"pipe",8,pid,"随身铁板制作防线补管")
        guns=[r for r in missing if r["item"]=="flamethrower-turret"]
        if guns and len(guns)+len(tubes)==len(missing):
            gun_count=int(not tubes or bool(wm.stock["flamethrower-turret"]))
            missing=tubes+guns[:gun_count]
            if p.get("shopping",{}).get("flamethrower-turret",0)>gun_count:
                p.pop("shopping",None)
                p.pop("shopping_left",None)
    if pid=="bus-laboratory" and p.get("installed") is not None:
        # The original belt also supplies the downstream chemical labs.
        # Never wait for 10 replacement labs to reconnect a few belt tiles.
        reconnect=[r for r in missing if r.get("material")=="packs"]
        if reconnect:
            missing=reconnect
            if any(k not in {r["item"] for r in missing} for k in p.get("shopping",{})):
                p.pop("shopping",None)
                p.pop("shopping_left",None)
    if p.get("installed") is not None and p.get("product")=="steel-plate" and p["kind"]=="belt-smelt":
        # A destroyed steel furnace costs steel to replace. Leave its own
        # ghost untouched until the other furnaces and both feeds work.
        restart=[r for r in missing if r["item"]!="steel-furnace"]
        if restart and len(restart)<len(missing) and not wm.stock["steel-furnace"]:
            missing=restart
            if "steel-furnace" in p.get("shopping",{}):
                p.pop("shopping",None)
                p.pop("shopping_left",None)
    if step:=substitute_poles(wm,p,missing):
        return step
    # Place entrances before exits. A second ordinary click aimed at its
    # own entrance is different from a new unpaired entrance facing away.
    absent={tuple(position(r)) for r in missing}
    eligible=[r for r in missing if r.get("type")!="output" or tuple(r.get("partner",())) not in absent]
    if p.get("kind")=="belt-mine" and p.get("reserve_ore") and not p.get("installed"):
        from faiThink.planners.fields import primary_drill
        # A nearer parked bank can fill its belts without ever reaching a furnace.
        # Keep other banks in the design and the bill, but start the trunk first.
        if any(primary_drill(r) for r in eligible):
            eligible=[r for r in eligible if r["item"]!="electric-mining-drill" or primary_drill(r)]
    if eligible and not (eligible:=clear_of_fire(wm,eligible)):
        wm.mem["waiting"]="工位仍有火焰或酸液，先处理其他任务"
        return
    stock=wm.stock
    choices=[r for r in eligible if stock[r["item"]]]
    # During damage recovery install surviving stock first. The items left
    # on a nine-drill order may need iron from those very drills.
    recovery = ((p.get("installed") is not None or p.get("reserve_ore")) and
                p["kind"] in ("belt-mine","belt-smelt","belt-power","belt-line","belt-science","district"))
    # A loaded crew near the remote platform can finish its final span
    # directly. Saving one stack at the depot does not justify two long walks.
    if (p.get("owner")=="self" and (p["kind"]=="rail-network" and p.get("laid")
            or p.get("installed") and p["kind"]=="pipe-line" and p.get("transport") in ("pipe","belt")
            or p.get("front") and p["kind"]=="flame")):
        recovery=True
    # A lab shopping list can outlive the loss of an entire science belt.
    # Reconnect the intact labs first with materials already in the backpack.
    if pid=="bus-chemical-labs" and p.get("installed") and p.get("transport")=="belt":
        recovery=True
    if recovery and (step:=finish_mine_grid(wm,p,eligible,choices)):
        return step
    if choices and recovery and (step:=travel_parts(wm,p,missing)):
        return step
    if not choices and p.get("installed") is not None and p.get("transport")=="belt":
        from faiThink.skills.rebuild import collect
        if step:=collect(wm,p):
            return step
    if recovery and not choices and (step:=field_batch(wm,p,eligible)):
        return step
    if (recovery and not choices and eligible and not wm.queued["transport-belt"]
            and (p.get("installed") is not None or p.get("field_departure"))
            and all(r["item"]=="transport-belt" for r in eligible)
            and any(contents(e)["transport-belt"]>=min(20,len(eligible))
                    and (wm.visible(e["pos"]) or wm.tick-e["last"]<5400)
                    for e in wm.registry.sources(wm.surface,"transport-belt",wm.pos))):
        # A belt-only breach can be closed in one ready-built pickup, even
        # when some other arm of the building-supplies workshop was lost.
        if step:=fetch(wm,"transport-belt",pid,count=max(100,len(eligible)),minimum=min(20,len(eligible))):
            return step
    if step:=mining_kit(wm,p,missing):
        return step
    if not recovery and choices and not p.get("shopping") and p.get("stage"):
        # Pass the bin once, even with a handful of old parts still in hand.
        # A material stop must not turn a walk to a ready placement around.
        from faiThink.skills.logistics_self import workshop_pickup
        if stock_step:=workshop_pickup(wm,p,in_reach=True):
            return stock_step
    if not recovery and (not choices or p.get("shopping")):
        from faiThink.skills.logistics_self import on_the_way
        if stock_step:=on_the_way(wm,p):
            return stock_step
    if not choices or (p.get("shopping") and not recovery):
        ready,step=procure(wm,p,missing)
        if ready and not choices and not p.get("shopping"):
            # The last drill of a short recovery order was installed. Start
            # the next order before another task takes the builder away.
            ready,step=procure(wm,p,missing)
        if not ready:
            if step:
                return step
            # Do useful construction during a handcraft or material shortage. Keep the
            # outstanding order tied to the pieces actually placed.
            choices = [r for r in choices if p["shopping"].get(r["item"])]
            if not choices:
                return approach_order(wm,p,eligible) if wm.queued else None
    if not choices:
        return
    def priority(r):
        failed=wm.mem["failures"].get(place(r,pid,"").key,{})
        retry=failed and wm.tick-failed["tick"]<wm.cfg["executor"]["avoid_ticks"]
        # Build the entire outlet and its power connection before the drill.
        drill = p["kind"]=="belt-mine" and r["item"]=="electric-mining-drill"
        distance=dist(wm.pos,position(r))
        if p.get("regional_mine"):
            # Finish power and belts in this cluster first. One unpaired
            # mouth back in town can be closed on the way home.
            return (bool(retry),distance+(18 if drill else 0))
        return (bool(retry),drill,distance)
    r=min(choices,key=priority)
    pos=position(r)
    if not all(wm.visible(t) for t in footprint(r)):
        return walk(wm,pos,"前往总线施工段",project=pid)
    if any(wm.tile(t)!="." for t in footprint(r)):
        if action:=clear(wm,footprint(r),pid):
            return action
    from faiThink.skills.placement import series, shared_reach
    if r["item"]=="transport-belt":
        if run:=straight(wm,p,eligible,r):
            # Corners and small parallel branches often fit in one stack.
            # Keep the straight run for long stretches and tiles underfoot.
            if run.args["count"]<10 and (group:=series(wm,p,choices,r)):
                if len(group.args["marks"])>run.args["count"]:
                    return group
            return run
        if step:=staging(wm,p,eligible,r):
            return step
    # If iron is exhausted, restore the closest paid drill without
    # detouring to a spot that can reach a whole group.
    if not (recovery and r["item"]=="electric-mining-drill" and p.get("installed") is not None
            and p.get("resource")=="iron-ore" and stock["iron-plate"]<100):
        if step := series(wm, p, choices, r) or shared_reach(wm,p,choices,r):
            return step
    return place(r,pid,f"铺设{p.get('label','总线')} · 余 {len(missing)} 件")


def has_output(wm,p):
    """Tie evidence to a real, currently owned machine rather than the planned recipe."""
    if p.get("freight"):
        from faiThink.skills.freight import delivered
        return delivered(wm,p)
    for d in p["parts"]:
        if p["kind"]=="belt-line" and d.get("recipe")==p.get("product"):
            e=wm.registry.owned.get(slot_key(p["surface"],position(d)))
            if (e and e["project"]==p["id"] and e["last"]>=p.get("installed",0)
                    and e.get("recipe")==p["product"] and e.get("products_finished",0)>0):
                return True
            continue
        if d["item"] not in ("stone-furnace","steel-furnace","electric-mining-drill","steam-engine","lab","pumpjack"):
            continue
        e=wm.registry.owned.get(slot_key(p["surface"],position(d)))
        if not e or e["project"]!=p["id"] or e["last"]<p.get("installed",0):
            continue
        if d["item"].endswith("furnace"):
            if e.get("products_finished",0)>0 and (e.get("recipe")==p.get("product") or
                    contents(e,"output")[p["product"]]>0):
                return True
        elif e.get("status")=="working" and e.get("electric_net"):
            return True
    return False
