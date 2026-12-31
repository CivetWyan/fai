"""Buffer one silo's construction costs at the dedicated takeoffs while its belts are built."""
from math import ceil,dist

from faiThink.config import prototypes
from faiThink.core.registry import contents,position,slot_key
from faiThink.skills.base import Step,walk

BINS={"bus-pickup-concrete":"concrete","bus-pickup-electric-engine-unit":"electric-engine-unit",
      "bus-pickup-regional-steel-plate":"steel-plate"}


def silo_order(wm):
    silo=wm.registry.projects.get("silo-1",{})
    if (wm.surface=="nauvis" and not wm.players and not wm.mem.get("shared")
            and wm.mem.get("goal")=="auto" and not wm.me.get("remote_view")
            and silo.get("kind")=="silo" and silo.get("surface")==wm.surface and silo.get("owner")=="self"
            and silo.get("status")!="abandoned" and silo.get("transport")=="belt"
            and "silo-1" in wm.mem.get("factory_bus",{}).get("stages",{}).get("rocket-silo",())
            and any(r["item"]=="rocket-silo" for r in silo["parts"])):
        return silo


def capacity(pid):
    item=BINS[pid]
    data=prototypes()
    amount=next(r["amount"] for r in data["recipes"]["rocket-silo"]["ingredients"] if r["name"]==item)
    return ceil(amount/data["items"][item]["stack_size"])


def matching_bin(wm,p,*,item=None):
    item=item or BINS.get(p.get("id"))
    slot=p.get("bins",{}).get(item)
    if (not item or not slot or p.get("kind")!="pickup" or p.get("owner")!="self"
            or p.get("surface")!=wm.surface or p.get("transport")!="belt" or len(p["bins"])!=1
            or type(slot.get("index")) is not int or not 0<=slot["index"]<len(p["parts"])):
        return
    row=p["parts"][slot["index"]]
    if (row["item"] in ("wooden-chest","iron-chest") and position(row)==slot.get("pos")
            and row.get("limit")==slot.get("limit")):
        return row,slot


def permitted(wm,p,e,slots):
    if not e or not silo_order(wm) or not (pair:=matching_bin(wm,p)):
        return False
    row,slot=pair
    return (slot["pos"]==e["pos"] and slot["limit"]==slots==capacity(p["id"])
            and row["item"]==e["name"] and e.get("type")=="container")


def release_chips(wm):
    """Reserve one stack for construction, let further processors reach the silo."""
    from faiThink.plan.progress import safe_shift,survey_in_progress
    silo=silo_order(wm)
    item="processing-unit"
    pid="bus-pickup-"+item
    p=wm.registry.projects.get(pid,{})
    if (not silo or not silo.get("installed") or not silo.get("departures") or silo.get("packing")
            or not wm.complete or not wm.fresh("view","world","inv","self")
            or wm.frames.get("inv",{}).get("opened") or wm.me.get("cursor")
            or p.get("status") not in ("running","installed")
            or not (pair:=matching_bin(wm,p,item=item))):
        return
    row,slot=pair
    pos=slot["pos"]
    observed=wm.registry.owned.get(slot_key(wm.surface,pos),{})
    if (slot["limit"] not in (1,2) or observed.get("project")!=pid
            or observed.get("name")!=row["item"] or observed.get("usable_slots")!=2
            or contents(observed)[item]<prototypes()["items"][item]["stack_size"]
            or not 0<=wm.tick-observed.get("last",-54000)<=54000):
        return
    def waiting(e):
        record=e.get("rocket_observation",{})
        return (e["project"]=="silo-1" and record.get("state")=="building_rocket"
                and e.get("status")=="item_ingredient_shortage"
                and 0<=wm.tick-record.get("tick",-54000)<=54000
                and {"rocket-fuel","low-density-structure"}<=contents(e,"input").keys()
                and not contents(e,"input")[item])
    bus=wm.mem["factory_bus"]
    if (not any(waiting(e) for e in wm.registry.local(wm.surface,"rocket-silo"))
            or survey_in_progress(bus) or not safe_shift(wm,bus)):
        return
    distance=dist(wm.pos,pos)
    elapsed=wm.tick-p.get("chip_trip",-18000)
    if distance>180 or 3300<=elapsed<14400:
        return
    if elapsed>=14400:
        p["chip_trip"]=wm.tick
    if distance>6:
        return walk(wm,pos,"限制取料箱优先截留的处理器，恢复火箭供料",tol=4,project=pid)
    e=wm.at(pos)
    if (not wm.visible(pos) or not e or not e.get("unit") or e["name"]!=row["item"]
            or e.get("type")!="container" or not wm.registry.owns(wm.surface,e)
            or e.get("usable_slots")!=2 or contents(e)[item]<prototypes()["items"][item]["stack_size"]):
        return
    # Setting the bar leaves all existing items in place, including the
    # overhang. The planned and observed bar must agree after commissioning.
    row["limit"]=slot["limit"]=1
    return Step("limit_chest",dict(entity=e["unit"],slots=1),
                dict(kind="property",pos=pos,field="usable_slots",value=1),pid,
                "保留一组施工用处理器，让后续产出直通发射井")


def buffer(wm):
    silo=silo_order(wm)
    if (not silo or silo.get("installed") or wm.stock["rocket-silo"] or wm.queued["rocket-silo"]
            or wm.mode!="normal" or not wm.complete or not wm.fresh("view","world","inv","self")
            or wm.mem.get("cargo") or wm.mem.get("expedition") or wm.me.get("cursor")
            or wm.local.get("sortie") or wm.local.get("staging_raid")):
        return
    from faiThink.plan.progress import safe_shift,survey_in_progress
    b=wm.mem["factory_bus"]
    if survey_in_progress(b) or not safe_shift(wm,b):
        return
    choices=[]
    for pid,item in BINS.items():
        p=wm.registry.projects.get(pid,{})
        if p.get("status") not in ("running","installed") or not (pair:=matching_bin(wm,p)):
            continue
        row,slot=pair
        pos=slot["pos"]
        observed=wm.registry.owned.get(slot_key(wm.surface,pos),{})
        count=capacity(pid)
        if (slot["limit"]>count or observed.get("project")!=pid or observed.get("name")!=row["item"]
                or slot["limit"]==count and observed.get("usable_slots")==count
                or 1050<=wm.tick-p.get("bar_trip",-6000)<3000 and dist(wm.pos,pos)>8):
            continue
        if dist(wm.pos,pos)>62 or not wm.visible(pos):
            continue
        e=wm.at(pos)
        if (not e or not e.get("unit") or e.get("type")!="container" or e.get("name")!=row["item"]
                or not wm.registry.owns(wm.surface,e) or e.get("usable_slots") not in (slot["limit"],count)):
            continue
        if e["usable_slots"]==count:
            row["limit"]=slot["limit"]=count
            continue
        choices.append((dist(wm.pos,pos),pid,e,row,slot,count))
    if not choices:
        return
    distance,pid,e,row,slot,count=min(choices)
    if distance>6:
        if wm.tick-wm.registry.projects[pid].get("bar_trip",-6000)>=3000:
            wm.registry.projects[pid]["bar_trip"]=wm.tick
        return walk(wm,slot["pos"],"提前缓存发射井建设材料 "+BINS[pid],tol=4,project=pid)
    row["limit"]=slot["limit"]=count
    return Step("limit_chest",dict(entity=e["unit"],slots=count),
                dict(kind="property",pos=e["pos"],field="usable_slots",value=count),
                pid,"按一座发射井的配方设置取料箱上限 "+BINS[pid])


def carrying(wm):
    """Do not volunteer a builder carrying an expensive rocket order for a raid."""
    if wm.stock["rocket-silo"] or wm.queued["rocket-silo"] or wm.stock["space-platform-starter-pack"]:
        return True
    silo=silo_order(wm)
    if not silo or silo.get("installed") is not None or not silo.get("shopping",{}).get("rocket-silo"):
        return False
    return any(wm.stock[k]>=limit for k,limit in (("steel-plate",300),("concrete",200),
               ("processing-unit",50),("electric-engine-unit",40)))
