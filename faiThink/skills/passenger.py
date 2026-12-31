"""Board an identified platform from an owned silo. Validate physical location, not the map camera."""
import math
from collections import Counter

from faiThink.core.registry import contents, position
from faiThink.planners.site_select import Site
from faiThink.skills.base import Step, equipped_count, part, transfer, walk
from faiThink.skills.build import build_list
from faiThink.skills.launch import opened, operate
from faiThink.skills.orbit import vessel
from faiThink.skills.storage import capacity


def onboard(wm,p):
    return (wm.me.get("in_hub")==[p["name"],p["hub"]] and wm.me.get("physical_kind")=="platform"
            and wm.me.get("physical_platform_index")==p["index"]
            and wm.me.get("physical_surface")==p["deck"] and not wm.me.get("cargo_pod"))


def grounded(wm,planet):
    return (wm.surface==planet and wm.me.get("physical_surface")==planet
            and wm.me.get("controller")=="character" and not wm.me.get("cargo_pod")
            and not wm.me.get("in_hub") and not wm.me.get("remote_view"))


def observed(wm,step):
    p = wm.registry.projects.get(step.project)
    if not p or p["kind"]!="traveller":
        return False
    if step.name=="ride_rocket_to_platform":
        return onboard(wm,p)
    return (step.name=="land_on_planet" and bool(p.get("boarded")) and
            grounded(wm,step.expect["surface"]))


def permission(wm,step):
    p = wm.registry.projects.get(step.project)
    if (not p or p["kind"]!="traveller" or step.channel!="act" or wm.players or wm.mem.get("shared")
            or not wm.fresh("world","self","inv","view") or wm.me.get("cargo_pod")):
        return "passenger controls require a private, observed trip"
    q = wm.registry.projects.get(p.get("vessel"))
    ship = vessel(wm,q) if q and q.get("kind")=="orbital" else None
    if (not ship or not ship.get("paused") or ship.get("speed") or ship.get("connection") or
            ship["name"]!=p["name"] or ship["index"]!=p["index"] or ship["hub"]["unit"]!=p["hub"]):
        return "unexpected platform or platform in transit"
    planet = ship.get("location")
    if step.name=="land_on_planet":
        if (onboard(wm,p) and p.get("boarded") and not p.get("landed") and
                planet==p["destination"]==step.expect.get("surface") and step.args==dict(planet=planet)):
            return None
        return "wrong passenger destination"
    if (step.name!="ride_rocket_to_platform" or not grounded(wm,p["surface"]) or p.get("boarded")
            or planet!=p["surface"] or step.expect.get("surface")!=ship["surface"]
            or step.args!=dict(platform_index=ship["index"],platform_surface_index0=ship["surface_index"]-1)):
        return "wrong boarding location"
    silo = wm.registry.projects.get(p.get("site",q["silo_id"]),{})
    if silo.get("surface")!=wm.surface or silo.get("kind")!="silo":
        return "departure site changed"
    row = wm.at(silo["silo"],"rocket-silo")
    gui = opened(wm)
    state = gui.get("silo",{})
    if (not wm.registry.owns(wm.surface,row) or gui.get("unit")!=row["unit"] or
            not state.get("rocket_ready") or state.get("auto") or state.get("rocket_cargo") or
            wm.me.get("cursor") or wm.queued or wm.frames["inv"].get("main",{}).get("slots")!=[] or
            wm.frames["inv"].get("ammo",{}).get("slots") or not stored(wm,p)):
        return "silo, main inventory or checked luggage changed"
    return None


def receipt(wm,p,row):
    stock = contents(row)
    if "..." not in stock:
        return stock
    proof = p.get("inspected",{}).get(str(row.get("unit")))
    if (proof and proof["summary"]==row.get("items") and 0<=wm.tick-proof["tick"]<=7200):
        return Counter(proof["contents"])


def inspect(wm,p):
    """The short view omits all but six item types. Check each private box's GUI."""
    for d in p["parts"]:
        pos = position(d)
        if not wm.visible(pos):
            return walk(wm,pos,"核对寄存箱",project=p["id"])
        row = wm.at(pos)
        if not wm.registry.owns(wm.surface,row):
            raise ValueError("行李箱身份发生变化")
        if receipt(wm,p,row) is not None:
            continue
        gui = opened(wm)
        unit = row["unit"]
        if gui.get("unit")!=unit:
            return Step("open_gui",dict(entity=unit),dict(kind="gui",unit=unit),p["id"],"逐箱核对寄存清单")
        inv = next((r for r in gui.get("inventories",[]) if r["index"]==1),None)
        if not inv or "slots" not in inv:
            raise ValueError("缺少寄存箱的完整物品栏")
        count = Counter()
        for _,name,n,*quality in inv["slots"]:
            if name=="..." or (quality and quality[0] not in ("normal",None)):
                raise ValueError("寄存箱里有不明品种或品质的物品")
            count[name]+=n
        known = contents(row)
        if len(count)!=len(known)-1+known.pop("...") or any(count[k]!=n for k,n in known.items()):
            raise ValueError("寄存箱和物品栏清单不一致")
        p.setdefault("inspected",{})[str(unit)] = dict(summary=row["items"],tick=wm.tick,contents=dict(count))
        return Step("close_gui",{},dict(kind="gui_closed"),p["id"],"关闭行李箱")


def stored(wm,p):
    seen = Counter()
    for d in p["parts"]:
        row = wm.at(position(d))
        if not wm.registry.owns(wm.surface,row) or row.get("summary"):
            return False
        stock = receipt(wm,p,row)
        if stock is None:
            return False
        seen.update(stock)
    return dict(seen)==p.get("inventory")


def resite_luggage(wm,p):
    """An arriving rocket or pod can occupy an empty site chosen during launch."""
    from faiThink.skills.base import footprint,place
    from faiThink.social.ownership import may_build
    if (p.get("inventory") is not None or wm.players or wm.mem.get("shared")
            or not wm.complete or not wm.fresh("view") or p["surface"]!=wm.surface):
        return
    for i,row in enumerate(p["parts"]):
        pos=position(row)
        if not wm.visible(pos) or wm.registry.owns(wm.surface,wm.at(pos)):
            continue
        key=place(row,p["id"],"").key
        failed=wm.mem.get("failures",{}).get(key,{})
        if (not wm.at(pos,ghosts=True) and may_build(wm,footprint(row)) and
                failed.get("failure") not in ("blocked","refused")):
            continue
        site=Site(wm)
        for old in p.get("relocations",[]):
            site.busy.add(tuple(map(math.floor,old["old"])))
        pad=wm.registry.projects[p["site"]]["silo"]
        choices=site.locate([part("steel-chest",.5,.5)],[pad[0],pad[1]+14],radius=22,margin=1)
        if not choices or not may_build(wm,footprint(choices[0])):
            raise ValueError("等待行李寄存区有安全空位")
        p["parts"][i]=choices[0]
        p["bbox"]=[[fn(d[k] for d in p["parts"]) for k in ("x","y")] for fn in (min,max)]
        p.setdefault("relocations",[]).append(dict(tick=wm.tick,old=pos,new=position(choices[0])))
        wm.mem["plan_version"]+=1


def luggage(wm,p):
    if p.get("inventory") is None:
        resite_luggage(wm,p)
        ready,step = build_list(wm,p)
        if not ready:
            return step
        if any(contents(wm.at(position(d)) or {}) for d in p["parts"]):
            raise ValueError("行李箱里已有其他货物")
        p.update(inventory=dict(wm.stock),status="running",started=wm.tick)
    if wm.queued or wm.me.get("cursor"):
        return
    slots = wm.frames["inv"].get("ammo",{}).get("slots",[])
    if "extra" not in p:
        p["extra"] = [r[:] for r in slots]
        for _,item,n,*_ in slots:
            p["inventory"][item] = p["inventory"].get(item,0)+n
    if slots and wm.frames["inv"]["main"]["free"]:
        i,item,n,*quality = slots[0]
        if slots[0] not in p["extra"] or (quality and quality[0]!="normal"):
            raise ValueError("附加物品栏发生变化")
        used = {r[0] for r in wm.frames["inv"]["main"]["slots"]}
        free = next(k for k in range(1,len(used)+2) if k not in used)
        return Step("move_items",dict(src=f"ammo:{i}",dst=f"main:{free}"),
                    dict(kind="stock",item=item,before=wm.stock[item],delta=n),p["id"],"清空附加物品栏")
    for item,n in wm.stock.items():
        if n>p["inventory"].get(item,0):
            raise ValueError("寄存清单以外的物品")
        for d in p["parts"]:
            row = wm.at(position(d))
            if wm.registry.owns(wm.surface,row) and capacity(row,48)>0:
                return transfer(wm,"insert",row,item,n,p["id"],"登船前寄存随身物品")
        raise ValueError("没有可复核的行李箱")


def board(wm,q,p):
    silo = wm.registry.projects[p.get("site",q["silo_id"])]
    ship = vessel(wm,q)
    if not ship or not ship.get("paused") or ship.get("location")!=wm.surface:
        raise ValueError("等待已核实的飞船停稳")
    if p.get("boarded"):
        return
    row,step = operate(wm,silo)
    if not row:
        return step
    if wm.stock or "inventory" not in p or wm.frames["inv"].get("ammo",{}).get("slots"):
        return luggage(wm,p)
    if step:=inspect(wm,p):
        return step
    if not stored(wm,p):
        raise ValueError("行李尚未清点完毕")
    if opened(wm).get("unit")!=row["unit"]:
        return Step("open_gui",dict(entity=row["unit"]),dict(kind="gui",unit=row["unit"]),
                    p["id"],"确认载人发射舱")
    state = opened(wm).get("silo",{})
    if state.get("auto"):
        return Step("set_silo_auto_send",dict(entity=row["unit"],on=False),
                    dict(kind="silo_auto",unit=row["unit"],on=False),silo["id"],"准备载人发射")
    if state.get("rocket_cargo"):
        raise ValueError("载人发射需要空舱")
    if not state.get("rocket_ready"):
        return
    return Step("ride_rocket_to_platform",dict(platform_index=ship["index"],
                platform_surface_index0=ship["surface_index"]-1),
                dict(kind="passenger",surface=ship["surface"],unit=row["unit"]),p["id"],"登上已核实的飞船","act")


def arrange(wm,q,destination,pid,site=None):
    if pid in wm.registry.projects:
        p = wm.registry.projects[pid]
        if (p.get("vessel")!=q["id"] or p.get("destination")!=destination
                or p.get("site",q["silo_id"])!=(site or q["silo_id"])):
            raise ValueError("原行程的飞船或发射地点发生了变化")
        return p,None
    silo = wm.registry.projects[site or q["silo_id"]]
    ship = vessel(wm,q)
    if (not ship or ship.get("location")!=wm.surface or not ship.get("paused") or
            not grounded(wm,silo["surface"]) or wm.queued or wm.me.get("cursor")):
        raise ValueError("等待地面角色和停靠的飞船")
    if not wm.visible(silo["silo"]) or math.dist(wm.pos,silo["silo"])>16:
        return None,walk(wm,silo["silo"],"返回发射区",project=pid)
    n = max(1,math.ceil((len(wm.frames["inv"]["main"]["slots"])+len(wm.frames["inv"].get("ammo",{}).get("slots",[])))/42))
    near = [silo["silo"][0],silo["silo"][1]+8]
    rows = Site(wm).locate([part("steel-chest",i+0.5,0.5) for i in range(n)],near,radius=12,margin=1)
    if not rows:
        raise ValueError("行李箱工地不足")
    p = wm.registry.register(pid,wm.surface,wm.tick,"traveller",rows,
                    vessel=q["id"],hub=q["hub"],index=q["index"],deck=q["surface"],
                    name=ship["name"],destination=destination,site=site or q["silo_id"])
    return p,None


def disembark(wm,p):
    if not onboard(wm,p) or not p.get("boarded"):
        return
    ship = vessel(wm,wm.registry.projects[p["vessel"]])
    if not ship or not ship.get("paused") or ship.get("location")!=p["destination"]:
        return
    return Step("land_on_planet",dict(planet=p["destination"]),
                dict(kind="passenger",surface=p["destination"]),p["id"],"乘货舱降落","act")


def reclaim(wm,p):
    if not grounded(wm,p["surface"]):
        return
    for d in p["parts"]:
        pos = position(d)
        if not wm.visible(pos):
            return walk(wm,pos,"取回寄存物品",project=p["id"])
        row = wm.at(pos)
        if not wm.registry.owns(wm.surface,row) or row.get("summary"):
            raise ValueError("原行李箱的身份无法核实")
        for item,count in contents(row).items():
            if item=="...":
                continue
            if item not in p["inventory"] or count+wm.stock[item]>p["inventory"][item]:
                raise ValueError("行李数量或种类发生变化")
            return transfer(wm,"take",row,item,count,p["id"],"取回寄存的 "+item)
    totals = wm.stock.copy()
    for item in {r[1] for r in p.get("extra",[])}:
        totals[item] += equipped_count(wm,item)
    if totals==p["inventory"]:
        for i,item,n,*_ in p.get("extra",[]):
            present = next((r for r in wm.frames["inv"]["ammo"]["slots"] if r[0]==i),None)
            if present:
                continue
            main = next((r for r in wm.frames["inv"]["main"]["slots"] if r[1]==item and r[2]>=n),None)
            if main:
                return Step("move_items",dict(src=f"main:{main[0]}",dst=f"ammo:{i}",count=n),
                            dict(kind="stock",item=item,before=wm.stock[item],delta=-n),p["id"],"恢复寄存前的物品栏")
        p["reclaimed"] = wm.tick
    else:
        raise ValueError("行李清单尚未对齐")


def trial(wm):
    if wm.players or wm.mem.get("shared") or not wm.fresh("world") or wm.me.get("cargo_pod"):
        return
    ship = next((p for p in wm.registry.projects.values() if p["kind"]=="orbital"
                 and p.get("started") and p["plan"]["stage"]=="inner"),None)
    if not ship:
        raise ValueError("需要本局已建好的内行星飞船")
    p,step = arrange(wm,ship,"nauvis","passenger-trial")
    if not p:
        return step
    if p.get("landed"):
        step = reclaim(wm,p)
        if p.get("reclaimed"):
            wm.mem["goal_complete"] = True
        return step
    if p.get("boarded"):
        return disembark(wm,p)
    return board(wm,ship,p)
