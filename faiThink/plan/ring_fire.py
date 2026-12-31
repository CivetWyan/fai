"""Use one tapped fuel line per district, with a continuous row of outward guns."""
from math import dist
from collections import Counter

from faibuild import perimeter as fb
from faiThink.core.registry import slot_key,position,contents
from faiThink.plan.director import observed_shift
from faiThink.planners import ring_oil as oil,flame_infill,perimeter
from faiThink.skills.base import walk,footprint,place
from faiThink.skills.district import construct
from faiThink.skills.logistics_self import fetch,supply
from faiThink.skills.placement import available,series


def line_id(key):
    return "fence-bank-"+key


def feed_id(key):
    return "fence-feed-"+key


def candidates(wm,bus):
    """Continue the current zone unless a built supply line has been cut."""
    if ("flamethrower" not in wm.done or "fluid-handling" not in wm.done
            or not bus.get("oil_connected") or not bus.get("enclosures")):
        return
    zones=bus["enclosures"]
    choices=[]
    for key,z in zones.items():
        if (getattr(wm,"oil_target",None) not in (None,key) or z.get("blocked")
                or z.get("complete") or wm.tick<z.get("fire_retry",0)):
            continue
        installed=wm.registry.projects.get(feed_id(key),{})
        if not (installed or z.get("tap") or wm.tick>=z.get("oil_scan",0)):
            continue
        need=installed.get("status")=="degraded"
        attacks=sum(fb.contains(z["bounds"],r["pos"]) for r in wm.local.get("attacks",())
                    if r.get("pos") and 0<=wm.tick-r["tick"]<10800)
        choices.append((not need,bus.get("fire_zone")!=key,key!="main",-attacks,key))
    for choice in sorted(choices):
        yield choice[-1]


def select(wm,bus):
    return next(candidates(wm,bus),None)


def feed_kit(wm,p):
    """Price long underground runs using real workshop pipes before raw plate."""
    from faiThink.plan.fortification import supply as stock
    from faiThink.plan.economy import hand_bill
    from faiThink.skills.logistics_self import pending_materials
    if (wm.queued or p.get("owner")!="self" or p.get("surface")!=wm.surface
            or p.get("kind")!="enclosure-feed" or p.get("installed")):
        return
    order=Counter(r["item"] for r in p["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned)
    bill=hand_bill(pending_materials(wm,order),wm.stock,wm.done,factory={"pipe","engine-unit"})
    for item in ("pipe","engine-unit"):
        n=bill.missing[item]
        if n and stock(wm,item)>=min(10,n):
            if step:=fetch(wm,item,p["id"],count=min(100,n),minimum=min(10,n)):
                return step


def feed(wm,key,z):
    """A pipe receipt and live crude, including at the far end, precede any bank order."""
    pid=feed_id(key)
    p=wm.registry.projects.get(pid)
    if not p:
        from faiThink.plan.extensions import survey_target
        tap=z.get("tap") or oil.best(wm,z)
        if not tap:
            z["oil_scan"]=wm.tick+7200
            return
        z["tap"]=tap
        if not all(wm.visible(q) for q in (tap["source"],tap["corner"])):
            return survey_target(wm,oil.center(tap),"防区油管接头与转角",field=True)
        path=oil.design(wm,z,tap)
        if not path:
            failed=z.setdefault("failed_taps",{})
            failed[tap["key"]]=wm.tick+18000
            z.pop("tap",None)
            if len(failed)%4==0:
                z["fire_retry"]=wm.tick+1800
            return
        p=wm.registry.register(pid,wm.surface,wm.tick,"enclosure-feed",path,transport="pipe",
                               source=tap["source"],corner=tap["corner"],perimeter=key,
                               outline=z["bounds"],label="闭合防线独立供油管")
    if p.get("outline")!=z["bounds"]:
        z["blocked"]="需将供油口移到新防线"
        return
    if p.get("status") not in ("running","installed"):
        if step:=feed_kit(wm,p):
            return step
        if step:=construct(wm,p):
            return step
        if p.get("status")!="installed":
            return
    q=p["corner"]
    row=wm.registry.owned.get(slot_key(wm.surface,q),{})
    if row.get("project")==pid and contents(row,"fluid")[oil.OIL] and wm.tick-row["last"]<18000:
        p.update(status="running",primed=wm.tick)
        return True
    if wm.visible(q) and wm.tick-p.get("installed",wm.tick)>=600:
        z["fire_retry"]=wm.tick+1800
        return
    if not wm.visible(q):
        return walk(wm,q,"核实防线远端原油已到达",tol=5,project=pid)


def paid_batch(wm,limit):
    """Count an affordable batch using only actual intermediates or hand recipes."""
    from faiThink.config import prototypes
    from faiThink.plan.economy import hand_bill
    from faiThink.plan.fortification import supply as stock
    parts={r["name"]:r["amount"] for r in prototypes()["recipes"][fb.TOWER]["ingredients"]}
    held=Counter(wm.stock)
    for item in (*parts,"iron-plate"):
        held[item]+=stock(wm,item)
    for n in range(min(limit,5),0,-1):
        bill=hand_bill({fb.TOWER:n},held,wm.done)
        if not bill.locked and not bill.missing:
            return n,parts
    return 0,parts


def armory(wm,p,count):
    """Prefer finished stock. Pull final intermediates on the same expedition."""
    from faiThink.plan.fortification import supply as stock
    pid=p["id"]
    if stock(wm,fb.TOWER):
        if step:=fetch(wm,fb.TOWER,pid,count=20):
            return step
    if wm.queued:
        return
    n,parts=paid_batch(wm,count)
    if not n:
        return
    # Limit how much scarce iron a single request can commit, even if a
    # full kit exists elsewhere. Once assembled, take this shipment out.
    for item in ("iron-gear-wheel","pipe","engine-unit"):
        need=n*parts[item]-wm.stock[item]
        if need<=0:
            continue
        available=stock(wm,item)
        if available>=min(need,5):
            if step:=fetch(wm,item,pid,count=min(need,available),minimum=min(5,need)):
                return step
    return supply(wm,{fb.TOWER:n},pid)[1]


def requisition(wm,p,item,count):
    """Use the workshop first and hand-craft only from stocked intermediates."""
    if wm.queued[item]:
        return
    if item==fb.TOWER:
        return armory(wm,p,count)
    return supply(wm,{item:count},p["id"])[1]


def fill(wm,p,z):
    """Fill the two temporary pipe positions only after the complete starter loop."""
    full=perimeter.layout(z,4)
    guns=[r for r in full["spare"] if not oil.connected(wm,r,p["id"])]
    if not guns:
        return
    if not wm.stock[fb.TOWER]:
        return requisition(wm,p,fb.TOWER,10)
    for gun in sorted(guns,key=lambda r:dist(wm.pos,position(r)))[:12]:
        q=position(gun)
        if not wm.visible(q) or dist(wm.pos,q)>7:
            return walk(wm,q,"到达预留的相邻喷火炮位",tol=4,project=p["id"])
        pipes=[r for r in p["parts"] if r.get("reserved") and footprint(r)&footprint(gun)]
        if len(pipes)!=2 or not flame_infill.clear(wm,p,gun,pipes):
            continue
        order=dict(line=p["id"],gun=dict(gun,fluid=oil.OIL),tick=wm.tick,
                   pipes=[[position(r),wm.at(position(r))["unit"]] for r in pipes])
        return flame_infill.resume(wm,order)


def extend(wm,p,z):
    """Extend only the next two fronts from the oil tap, counting verified equipment."""
    from faiThink.plan.fortification import can_work
    left=[r for r in p["parts"] if not oil.connected(wm,r,p["id"])]
    if not left:
        return fill(wm,p,z)
    remain=Counter(r["item"] for r in left)
    for r in left[:2]:
        q=position(r)
        if not can_work(wm,q):
            continue
        item=r["item"]
        if not wm.stock[item]:
            batch=min(remain[item],{fb.TOWER:10,fb.PIPE:100,fb.TUNNEL:10}[item])
            if step:=requisition(wm,p,item,batch):
                return step
            continue
        if wm.visible(q) and available(wm,r,p):
            step=series(wm,p,left[:5],r) or place(r,p["id"],"沿防区向外排布喷火炮塔与供油管")
            if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-1800)>900:
                return step
        u,v=fb.NORMAL[r["face"]]
        near=[q[0]-u*4,q[1]-v*4]
        if can_work(wm,near) and dist(near,wm.pos)>1.5:
            return walk(wm,near,"沿防线内侧延伸连续炮列",tol=1,project=p["id"])
    if not wm.queued:
        z["fire_retry"]=wm.tick+1200


def build(wm,bus,key):
    from faiThink.plan.fortification import resident
    if (not resident(wm) or not observed_shift(wm) or not wm.complete
            or not wm.fresh("self","inv","world","view") or wm.mem.get("flame_infill")):
        return
    z=bus["enclosures"][key]
    bus["fire_zone"]=key
    pid=line_id(key)
    p=wm.registry.projects.get(pid)
    feeder=wm.registry.projects.get(feed_id(key),{})
    if not p or feeder.get("status")!="running":
        step=feed(wm,key,z)
        if step is not True:
            return step
    if not p:
        feeder=wm.registry.projects[feed_id(key)]
        bank=oil.outline(z,feeder["corner"])[1:]
        p=wm.registry.register(pid,wm.surface,wm.tick,"enclosure",bank,perimeter=key,oil=oil.OIL,
                               transport="pipe",outline=z["bounds"],source=feeder["corner"])
    if p.get("outline")!=z["bounds"]:
        z["blocked"]="防御边界外扩需要调整炮位"
        return
    return extend(wm,p,z)
