"""Extend an observed oil line to outward-facing flamethrowers behind the wall."""
from math import dist, floor

from faiThink.core.registry import contents, position
from faiThink.planners.fluids import avoid_mixing, link, near, pipe_at, tile
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, footprint, part, walk
from faiThink.skills.district import construct
from faiThink.skills.military import prepare

TURRET="flamethrower-turret"
OILS=("crude-oil","light-oil","heavy-oil")


def sources(wm):
    for e in wm.registry.local(wm.surface,"pipe"):
        if e.get("summary"):
            continue
        for oil,n in contents(e,"fluid").items():
            if oil in OILS and n>0:
                yield e["pos"],oil


def battery(anchor,u,v,offset,count,oil,*,spacing=4):
    """The rear row carries oil. Reserve exactly one 2x3 body between starter guns."""
    if spacing not in (2,4) or count<1:
        raise ValueError("无效的喷火炮塔排列")
    face=next(k for k,d in DELTAS.items() if d==(u,v))
    x=floor(anchor[0])-7*u+.5*abs(u)+offset*v
    y=floor(anchor[1])-7*v+.5*abs(v)+offset*u
    towers=[part(TURRET,x+spacing*i*v,y+spacing*i*u,face) for i in range(count)]
    def port(distance):
        return tile((x-u+distance*v,y-v+distance*u))
    pipes=[pipe_at(port(i*spacing+j+.5),oil) for i in range(count-1) for j in range(1,spacing-1)]
    return towers,pipes,[port(-1.5),port((count-1)*spacing+1.5)]


def design(wm,anchor,u,v,source,oil,count=3):
    start=tile(source)
    site=Site(wm)
    bus=wm.mem.get("factory_bus",{})
    if bus.get("surface")==wm.surface:
        from faiThink.planners.branches import foundation, outlets_to_protect, reserve
        site.busy.update(reserve(bus.get("spares",())))
        site.busy.update(outlets_to_protect(foundation(wm),[]))
    forbidden,tunnels=avoid_mixing(site,[],allow={start})
    for e in wm.view.get("entities",[]):
        for c in e.get("ports",[]):
            if c.get("to"):
                forbidden.add(tile(c["to"]))
    for p in wm.registry.projects.values():
        if p["surface"]!=wm.surface or p["status"]=="abandoned":
            continue
        for d in p["parts"]:
            cell=tile(position(d))
            if d["item"]=="pipe-to-ground":
                tunnels.add(cell)
            if d["item"] in ("pipe","pipe-to-ground") and cell!=start:
                forbidden.update(near(cell))
    # A surviving gun or a belt often occupies the original rear row.
    # Search parallel rows on the same approach, still in reach of the
    # breach. Keep the two outlets, body and through line together.
    shifts=(0,-2,2,-4,4,-6,6,-8,8,-10,10)
    offsets=[(d,s) for d in (0,2,4,-2,6,-4) for s in shifts]
    offsets.sort(key=lambda ds:abs(ds[0])+abs(ds[1]))
    attempts=0
    for size in range(count,0,-1):
        for depth,shift in offsets:
            point=[anchor[0]+u*depth,anchor[1]+v*depth]
            spacing=2 if wm.stock[TURRET]+wm.queued[TURRET]>=size else 4
            offset=shift-spacing*(size-1)//2
            towers,pipes,ends=battery(point,u,v,offset,size,oil,spacing=spacing)
            # An open pipe row isn't sufficient: leave the full depth of each
            # future turret clear, including both tiles in front of the pipe.
            full=battery(point,u,v,offset,1+spacing*(size-1)//2,oil,spacing=2)[0]
            if not site.fits(full) or any(tile(position(p)) in forbidden for p in pipes):
                continue
            if any(not site.free(e) or e in forbidden for e in ends):
                continue
            busy=set().union(*(footprint(p) for p in full))
            site.busy.update(busy)
            try:
                for end in sorted(ends,key=lambda e:dist(e,start)):
                    other=next(e for e in ends if e!=end)
                    blocked=forbidden|{other}
                    for first in sorted(near(start),key=lambda c:dist(c,end)):
                        if not site.free(first) or first in blocked:
                            continue
                        attempts+=1
                        if attempts>14:
                            return []
                        path=link(site,first,end,oil,blocked,tunnels,limit=5500)
                        if path:
                            if end==ends[1]:
                                towers.reverse()
                                pipes.reverse()
                            return path+list(interleave(towers,pipes))
            finally:
                site.busy.difference_update(busy)
    return []


def interleave(towers,pipes):
    run=len(pipes)//max(1,len(towers)-1)
    for i,gun in enumerate(towers):
        yield gun
        yield from pipes[run*i:run*(i+1)]


def prepare_crossings(wm,p):
    """Make paid underground pairs while the builder installs the visible joints."""
    from faiThink.core.registry import slot_key
    from faiThink.skills.base import craft
    if (not p.get("front") or p.get("installed") is not None or wm.queued or p.get("shopping")
            or p.get("owner")!="self" or wm.players or wm.mem.get("shared") or not wm.complete
            or not wm.fresh("view","inv","world") or wm.me.get("remote_view")
            or "fluid-handling" not in wm.done):
        return
    from collections import Counter
    need=Counter(r["item"] for r in p["parts"] if slot_key(wm.surface,position(r)) not in wm.registry.owned)
    stock=wm.stock
    if not need["pipe"] or not need["pipe-to-ground"]:
        return
    spares=stock["pipe"]-need["pipe"]-10*max(0,need[TURRET]-stock[TURRET])
    count=min((need["pipe-to-ground"]-stock["pipe-to-ground"]+1)//2,
              spares//10,(stock["iron-plate"]-20)//5,wm.cfg["executor"]["max_craft"])
    if count>0:
        return craft(wm,"pipe-to-ground",count,p["id"],"预制防线地下管，保留炮塔和接头用管")


def service(wm,p):
    if p["status"]!="installed":
        if step:=prepare_crossings(wm,p):
            return step
        if step:=construct(wm,p):
            return step
        if p["status"]!="installed":
            return
    for d in p["parts"]:
        if d["item"]!=TURRET:
            continue
        pos=position(d)
        if not wm.visible(pos):
            return walk(wm,pos,"确认喷火炮塔已进油",tol=5,project=p["id"])
        row=wm.at(pos,TURRET)
        if not row or not wm.registry.owns(wm.surface,row) or not contents(row,"fluid")[p["oil"]]:
            p["check_after"]=wm.tick+1800
            wm.mem["waiting"]="喷火炮塔等待供油，保留机枪防线"
            return
    p.update(status="running",started=wm.tick)


def trunk(wm):
    """Include every prior branch on the delivery side of the final booster."""
    from faiThink.planners import oil_route
    if not wm.mem.get("factory_bus",{}).get("oil_segments") or "well-1" not in wm.registry.projects:
        return []
    rows=oil_route.previous(wm)
    for p in wm.registry.projects.values():
        if p["surface"]!=wm.surface or p["status"]=="abandoned":
            continue
        if p["id"]=="bus-petrochem":
            rows.extend(r for r in p["parts"] if r.get("fluid")==oil_route.OIL and r["item"] in oil_route.PIPES)
        elif p["kind"]=="flame" and p.get("on_trunk"):
            from faiThink.planners.pump_station import upstream
            rows.extend(upstream(p["parts"]))
    return rows


def connected(rows,span=()):
    from faiThink.planners.oil_route import audit
    combined=[*span,*rows]
    return bool(rows and audit(combined,position(combined[0]),position(rows[-1])))


def survey_center(source,target):
    """A 160-tile view is chunk aligned. The geometric midpoint can miss a pipe by one tile."""
    from faiThink.plan.extensions import chemical_center
    midpoint=chemical_center([source,target],source,0)
    if all(max(abs(a-b) for a,b in zip(p,midpoint))<78 for p in (source,target)):
        return midpoint


def requisition(wm):
    """Bundle the engine-bin visit with pipe stock for the branch. Don't chase each new plate."""
    from faiThink.plan.economy import hand_bill
    from faiThink.skills.logistics_self import fetch
    if wm.queued or wm.stock[TURRET]:
        return
    bill=hand_bill({TURRET:1},wm.stock,wm.done)
    if bill.locked:
        return
    # A single visit to the engine depot can provision the underground
    # crossings for two fronts. Never make a separate trip for spare pipe.
    if (wm.stock["engine-unit"]>=5 and wm.stock["pipe"]<150
            and wm.frames["inv"]["main"]["free"]>wm.cfg["executor"]["free_slots"]+3
            and any(e["project"]=="defense-engines" and dist(e["pos"],wm.pos)<=24
                    and wm.visible(e["pos"]) and contents(e)["pipe"]>=80
                    for e in wm.registry.sources(wm.surface,"pipe",wm.pos))):
        step=fetch(wm,"pipe","flame",count=200,minimum=80)
        if step and step.name=="take":
            return step
    if not bill.missing:
        return prepare(wm,TURRET,1,"flame","制作喷火炮塔")
    # The engine chest can fill while steel smelts. Fetch a useful batch
    # before making the return trip, then pick up the steel near the front.
    for item in ("engine-unit","steel-plate",*sorted(set(bill.missing)-{"engine-unit","steel-plate"})):
        if not (n:=bill.missing[item]):
            continue
        minimum=min(n,10 if item=="steel-plate" else 20)
        if step:=fetch(wm,item,"flame",count=max(n,20 if item=="engine-unit" else 100),minimum=minimum):
            return step


def accessible_taps(wm,ordered):
    """Skip encased taps before spending the route budget on nearby outlets."""
    from collections import Counter
    from faiThink.planners.branches import foundation,outlets_to_protect,reserve
    site=Site(wm)
    bus=wm.mem.get("factory_bus",{})
    if bus.get("surface")==wm.surface:
        site.busy.update(reserve(bus.get("spares",())))
        site.busy.update(outlets_to_protect(foundation(wm),[]))
    pipes={tile(e["pos"]) for e in wm.view.get("entities",()) if e.get("type") in (
           "pipe","pipe-to-ground","storage-tank","pump","boiler","offshore-pump")}
    pipes.update(tile(position(r)) for p in wm.registry.projects.values()
                 if p["surface"]==wm.surface and p["status"]!="abandoned"
                 for r in p["parts"] if r["item"] in ("pipe","pipe-to-ground"))
    adjacent=Counter(cell for pt in pipes for cell in near(pt))
    ends={tile(c["to"]) for e in wm.view.get("entities",()) for c in e.get("ports",()) if c.get("to")}
    for source,oil in ordered:
        if not wm.visible(source) or any(adjacent[q]<=1 and q not in ends and site.free(q)
                                         for q in near(tile(source))):
            yield source,oil


def fortify(wm,sectors,*,critical=False):
    if "flamethrower" not in wm.done or wm.surface!="nauvis":
        return
    for p in wm.registry.projects.values():
        if (p["kind"]!="flame" or p["surface"]!=wm.surface or p["status"] in ("running","abandoned")
                or p.get("oil_span") or (critical and not p.get("front"))):
            continue
        if wm.tick>=p.get("check_after",0):
            return service(wm,p)
    supply=list(sources(wm))
    if not supply or not sectors or wm.tick<wm.local.get("flame_retry",0):
        return
    skipped=wm.local.setdefault("flame_deferred",{})
    sectors=[s for s in sectors if "flame-"+s[1] not in wm.registry.projects and wm.tick>=skipped.get(s[1],0)]
    if not sectors:
        return
    span=trunk(wm)
    if span:
        taps={tile(position(r)) for r in span if r["item"]=="pipe"}
        supply=[(pos,oil) for pos,oil in supply if oil=="crude-oil" and tile(pos) in taps]
    def feasible(src,pos):
        gap=max(abs(a-b) for a,b in zip(src,pos))
        return gap<=120 or (critical and gap<156 and survey_center(src,pos))
    sectors=[s for s in sectors if any(feasible(src,s[0]) for src,_ in supply)]
    if not sectors:
        return
    if not wm.stock[TURRET] and not (critical and wm.queued[TURRET]):
        if (critical and wm.mem.get("factory_bus",{}).get("siege_sites") and not wm.players
                and not wm.mem.get("shared") and wm.fresh("inv","view","world")):
            return requisition(wm)
        if wm.stock["engine-unit"]<5 and not wm.registry.sources(wm.surface,"engine-unit",wm.pos):
            return
        return prepare(wm,TURRET,1,"flame","制作喷火炮塔")
    for pos,tag,_,u,v in sectors:
        pid="flame-"+tag
        if pid in wm.registry.projects:
            continue
        nearby=[s for s in supply if feasible(s[0],pos)]
        # The four nearest outlets can all be encased inside a dense
        # chemical block. Include a tap on the nearest existing battery.
        ordered=sorted(nearby,key=lambda s:dist(s[0],pos))
        if critical and span and wm.visible(pos):
            ordered=list(accessible_taps(wm,ordered))
            ordered.sort(key=lambda s:not wm.visible(s[0]))
        width=8 if critical and span else 4
        choices=ordered[:width]
        if critical and span:
            taps={tile(position(r)) for p in wm.registry.projects.values()
                  if p["kind"]=="flame" and p["surface"]==wm.surface and p.get("on_trunk")
                  and p["status"]=="running" for r in p["parts"] if r["item"]=="pipe"}
            choices.extend([s for s in ordered[width:] if tile(s[0]) in taps][:2])
        for source,oil in choices:
            if not (wm.visible(source) and wm.visible(pos)):
                mid=survey_center(source,pos)
                if mid and dist(wm.pos,mid)>6:
                    return walk(wm,mid,"勘察防线与供油支路",project=pid)
                continue
            if not contents(wm.at(source,"pipe") or {},"fluid")[oil]:
                continue
            rows=design(wm,pos,u,v,source,oil,count=2 if critical else 3)
            if connected(rows,span):
                p=wm.registry.register(pid,wm.surface,wm.tick,"flame",rows,oil=oil,source=source,label="喷火防线",
                                       front=critical,on_trunk=bool(span),transport="pipe")
                return service(wm,p)
        skipped[tag]=wm.tick+10800
        break
    wm.local["flame_retry"]=wm.tick+1800
