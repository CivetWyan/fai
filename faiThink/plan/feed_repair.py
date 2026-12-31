"""Keep the original science trunk supplied when a starter deposit runs out."""
from math import dist

from faiThink.core.registry import position, slot_key
from faiThink.planners.branches import foundation, reserve
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_blocks import BELT, Block, tile, turn
from faiThink.planners.fields import connect_receipt, save_outlets, split_rows
from faiThink.planners.site_select import Site, spiral
from faiThink.skills.base import DELTAS, direction, part, walk
from faiThink.skills.district import construct

DRILL = "electric-mining-drill"
POLE = "small-electric-pole"
ORES = ("iron-ore", "copper-ore", "coal", "stone")


def deposits(wm, ore):
    """The starter drill and its later neighbours share one outlet."""
    projects = wm.registry.projects
    groups = [("bus-mine-"+ore, "bus-expand-"+ore),
              ("bus-mine-factory-coal" if ore == "coal" else "bus-second-"+ore,)]
    for i, group in enumerate(groups):
        drills = []
        backups = [p["id"] for p in projects.values()
                   if p.get("reserve_ore") == ore and p["exhausted"] == i]
        for pid in (*group, *backups):
            p = projects.get(pid)
            if not p:
                continue
            if p["surface"] != wm.surface or p["status"] not in ("installed", "running"):
                return
            for owner,r in split_rows(wm,p):
                key = slot_key(wm.surface, position(r))
                if key in owner.get("dry_slots", {}):
                    # Count the original outlet, never register a fictitious entity.
                    drills.append(dict(pos=position(r), project=pid, status="no_minable_resources"))
                    continue
                e = wm.registry.owned.get(key)
                if not e or e["project"] != owner["id"] or e["name"] != DRILL:
                    return
                drills.append(e if owner is p else dict(e,project=pid))
        if not drills:
            return
        yield drills


def depleted(wm, ore):
    groups = list(deposits(wm, ore))
    if len(groups) != 2:
        return
    for i, drills in enumerate(groups):
        if (all(e.get("status") == "no_minable_resources" for e in drills)
                and any(e.get("status") in ("working", "waiting_for_space_in_destination")
                        for e in groups[1-i])):
            return i


def links(wm, ore, index):
    bus = wm.mem["factory_bus"]
    if index==2 and ore=="coal":
        # Keep the new drill on the dedicated fuel belt and upstream of
        # both boilers. Never pull coal out of the primary generator feed.
        return [r for pid in bus.get("stages",{}).get("station",())
                if pid=="bus-mine-station-coal" or pid.startswith("bus-station-link-")
                for r in wm.registry.projects[pid]["parts"] if r["item"]==BELT and
                (r.get("material") or r.get("section"))==ore]
    rows = []
    for pid in bus["jobs"]:
        if pid.startswith(("bus-link-mine-", "bus-second-link-second-", "bus-kiln-link-mine-")):
            # Kiln stone comes from the starter drill. Its dedicated
            # factory coal feed remains on the second coal inlet.
            secondary=pid.startswith("bus-second-link-second-") or pid.startswith("bus-kiln-link-mine-factory-coal-")
            if secondary == index:
                rows.extend(r for r in wm.registry.projects[pid]["parts"]
                            if r.get("material") == ore and r["item"] == BELT)
    mine = ("bus-mine-factory-coal" if ore == "coal" else "bus-second-"+ore) if index else "bus-mine-"+ore
    rows.extend(r for r in wm.registry.projects.get(mine, {}).get("parts", ())
                if r.get("section") == ore and r["item"] == BELT and r.get("material", ore) == ore
                and "#ore-" not in r.get("ore_outlet",""))
    # The starter kiln can be nearly encased in old production blocks.
    # A depleted replacement's connected output still reaches that same
    # inlet. Exclude rail loading belts and unassigned parallel lanes.
    if ore=="stone" and index==0:
        for pid in bus["jobs"]:
            p=wm.registry.projects[pid]
            if (p.get("reserve_ore")==ore and p.get("exhausted")==index and not p.get("rail_project")
                    and p.get("owner")=="self" and p.get("surface")==wm.surface
                    and p.get("installed") and p.get("status") in ("installed","running")):
                rows.extend(r for r in p["parts"] if r["item"]==BELT and r.get("material")==ore
                            and r.get("block")=="link" and not r.get("ore_outlet"))
    return rows


def crossings(wm, ore, index):
    """Short side feeds only. Never cut a belt or feed a mixed lane."""
    targets = {tile(position(r)): r for r in links(wm, ore, index)}
    for src in links(wm, ore, 1-index):
        x, y = tile(position(src))
        for face, (u, v) in DELTAS.items():
            if face == src["direction"]:
                continue
            for n in range(2, 11):
                dst = targets.get((x+n*u, y+n*v))
                if not dst or dst["direction"] == turn(face, 2):
                    continue
                yield n, src, dst, face


def connect(wm, ore, index, candidates):
    site = Site(wm)
    bus = wm.mem["factory_bus"]
    site.busy.update(reserve(bus.get("spares", [])))
    base = foundation(wm)
    root = wm.registry.projects.get("steam-1", {}).get("pole")
    poles = [position(r) for r in base.rows if r["item"] == POLE and
             wm.registry.owned.get(slot_key(wm.surface, position(r)), {}).get("electric_net")]
    block = Block("crossfeed-"+ore)
    for n, src, dst, face in candidates:
        if not all(wm.visible(position(r)) for r in (src, dst)):
            continue
        if not all(wm.registry.owns(wm.surface, e := wm.at(position(r), BELT))
                   and e.get("dir") == direction(r["direction"]) for r in (src, dst)):
            continue
        u, v = DELTAS[face]
        x, y = position(src)
        arm = part("fast-inserter", x+u, y+v, turn(face, 2))
        rows = [part(BELT, x+k*u, y+k*v, face, material=ore) for k in range(2, n)]
        rows.append(arm)
        if not site.fits(block.rows + rows):
            continue
        power = poles + [position(r) for r in block.rows if r["item"] == POLE]
        a, b = position(arm)
        if not any(max(abs(a-i), abs(b-j)) <= 2 for i, j in power):
            pole = next((p for dx, dy in spiral(2)
                         if any(dist([a+dx, b+dy], q) <= 7.5 for q in power)
                         and site.fits(block.rows + rows + [p := part(POLE, a+dx, b+dy)])), None)
            if not pole:
                continue
            rows.insert(0, pole)
        # Include the complete existing bus. Reject new mixed belts, dangling
        # inserters, disconnected poles and interference with underground pairs.
        trial = Block(block.key, block.rows + rows)
        if audit([base, trial], root)["issues"]:
            continue
        block = trial
        if sum(r["item"] == "fast-inserter" for r in block.rows) >= 2:
            break
    return block


def live_belts(wm, ore, index):
    for row in links(wm, ore, index):
        if not wm.visible(position(row)):
            continue
        e = wm.at(position(row), BELT)
        if wm.registry.owns(wm.surface, e) and e.get("dir") == direction(row["direction"]):
            yield row


def access(rows, land, depth):
    for row in rows:
        x, y = tile(position(row))
        for face, (u, v) in DELTAS.items():
            if face != row["direction"] and all(
                    (x+k*u, y+k*v) in land for k in range(1, depth+1)):
                yield x, y, face, u, v


def spare_drills(wm, fb, ore, land):
    """Thread one drill between old works, counting only previously untapped ore."""
    area = fb._call("resource_site", "site", wm.view)
    tiles = {(x,y):n for r in area["resources"] if r["name"]==ore for x,y,n in r["tiles"]}
    blocked = {(x,y) for r in area["resources"] if r["name"]!=ore for x,y,n in r["tiles"]}
    blocked.update(map(tuple, area["unknown_resources"]))
    for x, y, radius in area["working_drills"]:
        for i in range(x-radius,x+radius+1):
            for j in range(y-radius,y+radius+1):
                tiles.pop((i,j),None)
    # Sharing the edge of another drill's mining radius is legal in the
    # game, but its remaining ore cannot be counted as additional supply.
    offsets = [(i,j) for i in range(-2,3) for j in range(-2,3)]
    centers = {(x+i,y+j) for x,y in tiles for i,j in offsets if (x+i,y+j) in land}
    candidates = []
    for x,y in centers:
        if not all((x+i,y+j) in land for i in (-1,0,1) for j in (-1,0,1)):
            continue
        if any((x+i,y+j) in blocked or not wm.visible((x+i,y+j)) for i,j in offsets):
            continue
        amount = sum(tiles.get((x+i,y+j),0) for i,j in offsets)
        if amount>=300:
            candidates.append((-amount,x,y))
    poles = [position(r) for r in foundation(wm).rows if r["item"]==POLE]
    for _,x,y in sorted(candidates)[:6]:
        for face,(u,v) in DELTAS.items():
            if (x+2*u,y+2*v) not in land or (x+3*u,y+3*v) not in land:
                continue
            s=Block("edge-"+ore)
            s.add(DRILL,x,y,face,section=ore)
            s.add(BELT,x+2*u,y+2*v,face,material=ore)
            s.port("output",ore,x+2*u,y+2*v,face,30)
            # The district router connects pole islands. This small extra
            # drill needs a local pole of its own before it can be routed.
            if not any(max(abs(x+.5-i),abs(y+.5-j))<=3 for i,j in poles):
                taken=s.cells()
                nearby=[(x+i,y+j) for i,j in spiral(3) if (x+i,y+j) in land and (x+i,y+j) not in taken]
                if not nearby or not poles:
                    continue
                pole=min(nearby,key=lambda q:min(dist((q[0]+.5,q[1]+.5),z) for z in poles))
                s.add(POLE,*pole)
            yield s


def reroute(wm, ore, index, fresh=False):
    """Worker only. Route underground if needed, retaining the existing mining outlets."""
    from faiThink.planners.branches import (FaiBuild, connect as route, ground, mine,
                                            outlets_to_protect, tech_for)
    fb = FaiBuild()
    tech = tech_for(wm)
    land = ground(wm)[0]
    if fresh:
        from faiThink.planners.fields import outlets, reuse
        for port,owners in outlets(wm,ore,target=wm.pos):
            if result:=reuse(wm,fb,tech,land,port,owners,ore,index):
                return result
    land -= reserve(wm.mem["factory_bus"].get("spares", []))
    land -= outlets_to_protect(foundation(wm), [])
    targets = list(access(live_belts(wm, ore, index), land, 1))
    sources = []
    if fresh:
        # Replace a usable row, not a token drill. Accept smaller patches
        # when the visible land has no room for a complete row.
        rate = 270 if ore == "iron-ore" else 180 if ore in ("coal", "copper-ore") else 120
        try:
            number=1+sum(p.get("reserve_ore")==ore or (ore=="coal" and bool(p.get("station_reserve")))
                         for p in wm.registry.projects.values())
            pit = mine(fb, wm, land, tech, ore, rate, f"reserve-{ore}-{number}", minimum=30, fill=True)
            if not pit.cells() <= land:
                raise ValueError("备用矿区与现有产线冲突")
            sources.append(pit)
        except ValueError:
            sources.extend(spare_drills(wm, fb, ore, land))
            if not sources:
                raise
    else:
        for x,y,face,u,v in access(live_belts(wm, ore, 1-index), land, 3):
            s = Block("donor")
            s.add("fast-inserter", x+u, y+v, turn(face, 2))
            s.add(BELT, x+2*u, y+2*v, face, material=ore)
            s.port("output", ore, x+2*u, y+2*v, face, 90)
            sources.append(s)
    # When both outlets are declining a small infill can reach the nearer
    # one first. A transfer, once installed, must always be fed upstream.
    choices = [(index, targets)]
    if (fresh and index in (0,1) and sources[0].key.startswith("edge-") and "bus-crossfeed-"+ore not in wm.registry.projects
            and len(list(deposits(wm,ore)))==2):
        choices.append((1-index,list(access(live_belts(wm,ore,1-index),land,1))))
    plans = []
    for s in sources:
        src = s.ports[0]
        for outlet, candidates in choices:
            for x, y, face, u, v in candidates:
                dst = Block("target")
                dst.port("input", ore, x, y, turn(face, 2), min(450,src["feed_per_min"]))
                landing = dst.ports[0]["feed_from"]
                if tile(landing) not in s.cells(False):
                    plans.append((dist(src["feed_from"], landing), s, dst.ports[0],outlet))
    for _, src, dst, outlet in sorted(plans, key=lambda q:q[0])[:16]:
        try:
            made,edges = route(wm, fb, tech, land, [src], [dst], [(src.key, "target", ore)], "crossfeed")
            if fresh:
                edges[0]["mine_outlet"]=outlet
            return made,edges
        except ValueError:
            continue
    raise ValueError("找不到可用的同矿种侧接通道 " + ore)


def validate(wm, block, *, remote=False, edges=()):
    base = foundation(wm)
    site = Site(wm)
    used={e["source"] for e in edges if e.get("source_projects")}
    site.busy.update(reserve([q for q in wm.mem["factory_bus"].get("spares", []) if q["block"] not in used]))
    visible=[r for r in block.rows if wm.visible(position(r))] if remote else block.rows
    if not visible or not site.fits(visible):
        raise ValueError("勘察后备用矿线地形或占用已改变")
    root = wm.registry.projects.get("steam-1", {}).get("pole")
    audit_blocks=[base,block]
    if edges and (network:=edges[0].get("rail_project")):
        from faiThink.planners.rail_audit import projection
        from faiThink.planners.bus_blocks import Block
        existing=set()
        if parent:=network.get("shared_with"):
            from faiThink.planners.rail_dispatch import branch
            original=wm.registry.projects.get(parent,{})
            seed,q,removed=branch(wm,original,network["shared_order"])
            if (seed!=network["shared_seed"] or q["rail"]!=network["rails"]
                    or removed!=network["remove_signals"]):
                raise ValueError("正线或编组已变化，共线接入需要重审")
            from faiThink.skills.freight import matched
            for track in q.get("platform_tracks",()):
                pos=position(track)
                if wm.visible(pos) and not matched(wm,original,wm.at(pos,"straight-rail")):
                    raise ValueError("既有卸货轨道不在原位")
                existing.add(tuple(pos))
        platform=Block("rail",list(projection(network)))
        if (not remote or network["id"] in wm.registry.projects or network["id"]!="dual-"+block.key
                or network["traffic"]!="right" or network["product"]!=edges[0]["item"]
                or not site.fits([r for r in platform.rows if wm.visible(position(r))
                                  and not (r.get("platform_rail") and tuple(position(r)) in existing)])
                or any(wm.visible(q) and not site.free(tuple(q)) for q in network["reserved_cells"])):
            raise ValueError("地形或通行条件改变，需要复勘双线")
        audit_blocks.append(platform)
    report = audit(audit_blocks, root)
    if report["issues"]:
        raise ValueError(report["issues"][0])
    start = len(base.rows)
    for a, b in report["underground"]:
        if max(a, b) < start:
            continue
        if min(a, b) < start:
            raise ValueError("备用矿线不能改变旧地下带配对")
        left, right = block.rows[a-start], block.rows[b-start]
        left["partner"] = position(right)
        right["partner"] = position(left)


def kiln_shortfall(wm):
    """One remaining starter drill cannot feed two brick furnaces, walls and concrete."""
    bus=wm.mem.get("factory_bus",{})
    projects=wm.registry.projects
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or not bus.get("oil_connected") or not {"blue","kiln","concrete","military-science-pack"}<=set(bus.get("stages",()))
            or any(p.get("reserve_ore")=="stone" for p in projects.values())):
        return False
    for key in ("bus-stone-brick","bus-mine-stone","bus-concrete","bus-military-science-pack"):
        p=projects.get(key,{})
        if (not p.get("produced_tick") or p.get("surface")!=wm.surface
                or p.get("transport")!="belt" or p.get("owner")!="self"):
            return False
    rows=[r for r in wm.registry.local(wm.surface) if r["project"]=="bus-stone-brick"
          and r["name"].endswith("-furnace") and 0<=wm.tick-r.get("last",-14400)<14400]
    return (len(rows)>=2 and any(r.get("status")=="no_ingredients" for r in rows)
            and all(r.get("status") in ("no_ingredients","working") for r in rows))


def replacement(wm, ore):
    """Renew a declining deposit while its last drills can still pay for a new one."""
    groups = list(deposits(wm, ore))
    if not groups:
        return
    if len(groups) == 1:
        second = "bus-mine-factory-coal" if ore == "coal" else "bus-second-"+ore
        if second in wm.registry.projects:
            return
    projects = wm.registry.projects
    prior = projects.get("bus-crossfeed-"+ore)
    upstream = 1-prior.get("exhausted", 0) if prior and len(groups)>1 else 0
    drills = [e for group in groups for e in group]
    left = [e for e in drills if e.get("status") != "no_minable_resources"]
    if not left:
        return upstream
    if (ore=="stone" and len(groups)==1 and len(drills)>=2 and len(left)==1
            and left[0].get("status")=="working" and kiln_shortfall(wm)):
        return 0
    # Use the original installed capacity as the baseline. Old, empty reserve
    # mines must never increase the threshold. A blackout or a jam is not
    # depletion. Let a crossfeed between two existing outlets go first.
    initial = sum(not projects[e["project"]].get("reserve_ore") for e in drills)
    if (initial < 8 or len(left)*5 > initial*2
            or not any(e.get("status") == "working" for e in left)
            or (len(groups) == 2 and not prior and depleted(wm, ore) is not None)):
        return
    # Do not spawn another survey immediately after fitting a small patch.
    backups = [p for p in projects.values() if p.get("reserve_ore") == ore]
    if backups and any(e["project"] == backups[-1]["id"] for e in left):
        recent = [e for e in drills if e["project"] == backups[-1]["id"]]
        if sum(e.get("status") == "no_minable_resources" for e in recent)*2 < len(recent):
            return
    if prior or len(groups) == 1:
        return upstream
    return min(range(2), key=lambda i: sum(e.get("status") != "no_minable_resources" for e in groups[i]))


def station_deficit(wm):
    """Count real depleted machines. A stopped drill may just have a full belt."""
    projects=wm.registry.projects
    mine=projects.get("bus-mine-station-coal")
    plant=projects.get("bus-station")
    if (not mine or not plant or mine["status"]!="running" or not plant.get("produced_tick")):
        return 0
    required=sum(r["item"]=="boiler" for r in plant["parts"])
    for p in [mine,*(p for p in projects.values() if p.get("station_reserve"))]:
        if p["status"] not in ("installed","running"):
            return 0
        for owner,r in split_rows(wm,p):
            key=slot_key(wm.surface,position(r))
            if key in owner.get("dry_slots",{}):
                continue
            e=wm.registry.owned.get(key)
            if not e or e["project"]!=owner["id"] or e["name"]!=DRILL:
                return 0
            if e.get("status")!="no_minable_resources":
                required-=1
    return max(0,required)


async def station_backup(wm,store):
    bus=wm.mem["factory_bus"]
    projects=wm.registry.projects
    if (not bus.get("stages",{}).get("station") or wm.tick<bus.get("station_retry",0)
            or not wm.fresh("view","world")):
        return
    backups=[p for p in projects.values() if p.get("station_reserve")]
    if backups and backups[-1]["status"] in ("building","planned","degraded"):
        bus["current"]=backups[-1]["id"]
        return construct(wm,backups[-1])
    if not station_deficit(wm):
        return
    # Don't recall a surveyor or leave an emergency repair to look for extra coal.
    mine=projects["bus-mine-station-coal"]
    q=position(next(r for r in mine["parts"] if r["item"]==DRILL))
    if not wm.visible(q) or dist(q,wm.pos)>70:
        return
    from faiThink.planners.survey_worker import propose
    pid=f"bus-station-reserve-{len(backups)+1}"
    try:
        made,edges=await propose(wm,wm,store.folder,stage=dict(ore="coal",index=2,fresh=True),timeout=16)
        if (wm.mem.get("paused") or not wm.alive or wm.surface!="nauvis" or not station_deficit(wm)
                or not edges or edges[0].get("mine_outlet")!=2):
            return
        block=Block(pid[4:],[r for b in made for r in b.rows])
        validate(wm,block,edges=edges)
    except ValueError as exc:
        bus["station_retry"]=wm.tick+10800
        store.commit(wm.tick,"station_blocked",dict(reason=str(exc)))
        return
    p=wm.registry.register(pid,wm.surface,wm.tick,"belt-mine",block.rows,resource="coal",
                           district=block.key,transport="belt",station_reserve=True,stage="station",
                           label="补充第二电站煤矿")
    bus["jobs"].append(pid)
    save_outlets(bus,made,edges)
    connect_receipt(p,edges)
    bus["stages"]["station"].append(pid)
    bus["count"]+=len(block.rows)
    bus["current"]=pid
    bus.pop("installed",None)
    store.commit(wm.tick,"station_reserve",dict(parts=len(block.rows),project=pid),wm.mem)
    return construct(wm,p)


def coal_relief(wm,bus):
    """Give a paid reserve mine a turn when depleted startup coal is starving industry."""
    from faiThink.plan.progress import safe_shift,workshop_shift,survey_in_progress,expansion_shift
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or not bus.get("oil_connected")
            or not bus.get("stages") or survey_in_progress(bus) or not safe_shift(wm,bus)
            or workshop_shift(wm,bus) or expansion_shift(wm,bus)):
        return
    mines=[p for key in bus.get("jobs",()) if (p:=wm.registry.projects.get(key)) and
           p.get("reserve_ore")=="coal" and p.get("surface")==wm.surface and p.get("owner")=="self"
           and p.get("kind")=="belt-mine" and p.get("transport")=="belt" and not p.get("installed")
           and p.get("status") in ("building","planned","degraded") and p.get("parts")
           and p.get("confirmed") and p.get("coal_retry",0)<=wm.tick]
    if not mines:
        return
    dry=[e for e in wm.registry.local(wm.surface,"boiler") if e["project"]=="bus-power"
         and e.get("status")=="no_fuel" and 0<=wm.tick-e.get("last",-36000)<36000]
    if len(dry)<2:
        return
    for site in sorted(mines,key=lambda p:p["created_tick"]):
        source="bus-mine-factory-coal" if site.get("exhausted")==1 else "bus-mine-coal"
        old=[e for e in wm.registry.local(wm.surface,DRILL) if e["project"]==source]
        if (not old or not all(e.get("status")=="no_minable_resources" for e in old)
                or wm.registry.projects.get(source,{}).get("owner")!="self"):
            continue
        # Other ore lines still get a turn if the coal delivery stalls.
        if (wm.tick-site["created_tick"])%18000<9000:
            return site


async def restore(wm, store):
    bus = wm.mem.get("factory_bus", {})
    if not bus or not wm.complete or wm.surface != "nauvis" or wm.me.get("remote_view"):
        return
    projects = wm.registry.projects
    from faiThink.plan.regional import need_remote, remote_mine
    if crew:=bus.get("mine_crew"):
        from faiThink.plan.regional import backed_up,horizon
        ore,index=crew["ore"],crew["index"]
        groups=list(deposits(wm,ore))
        # Re-evaluate a discretionary survey recalled to town. A low
        # measured reserve still has precedence over a temporary surplus.
        if (dist(wm.pos,wm.local["base"])<115 and 0<=index<len(groups)
                and backed_up(wm,ore,groups[index],index)
                and ((minutes:=horizon(wm,ore,groups)) is None or minutes>=35)):
            bus.pop("mine_crew",None)
            wm.field_scans={k:v for k,v in getattr(wm,"field_scans",{}).items()
                            if k[1]!=crew.get("pid")}
        else:
            busy,step=await remote_mine(wm,store,ore,index)
            if busy:
                return step
    from faiThink.plan.progress import kiln_duty
    kiln=kiln_duty(wm,bus)
    if not kiln and (site:=coal_relief(wm,bus)):
        clock=site.get("coal_progress",{})
        marks=len(site.get("confirmed",{}))
        if clock.get("marks")!=marks or not 0<=wm.tick-clock.get("tick",0)<18000:
            clock=site["coal_progress"]=dict(marks=marks,tick=wm.tick)
        if wm.tick-clock["tick"]<7200:
            bus["current"]=site["id"]
            wm.mem["waiting"]="煤炉缺料，继续铺设备用煤矿总线"
            return construct(wm,site)
        site.pop("coal_progress",None)
        site["coal_retry"]=wm.tick+5400
    if not kiln and not bus.get("mine_crew"):
        from faiThink.plan.rail_reserve import duty
        if new:=duty(wm,bus):
            if new.get("pid"):
                site=projects[new["pid"]]
                clock=site.get("feed_progress",{})
                marks=len(site.get("confirmed",{}))
                if marks!=clock.get("parts") or clock.get("tick",0)>wm.tick:
                    clock=site["feed_progress"]=dict(parts=marks,tick=wm.tick)
                if wm.tick-clock["tick"]<5400:
                    bus["current"]=site["id"]
                    wm.mem["waiting"]=site["label"]
                    return construct(wm,site)
                site.pop("feed_progress",None)
                bus["share_retry"]=wm.tick+3600
            else:
                busy,step=await remote_mine(wm,store,new["ore"],new["index"],shared=new)
                if busy:
                    return step
    for ore in (("stone",) if kiln else ORES):
        pid = "bus-crossfeed-"+ore
        reserves = [p for p in projects.values() if p.get("reserve_ore")==ore]
        for p in [projects.get(pid), *reserves]:
            if p and p["status"] not in ("installed","running","abandoned") and p.get("owner")=="self" and p.get("surface")==wm.surface:
                if kiln and p.get("reserve_ore")=="stone" and wm.tick-p.get("created_tick",wm.tick)>=7200:
                    clock=p.get("kiln_clock",{})
                    marks=len(p.get("confirmed",{}))
                    if marks!=clock.get("marks") or clock.get("tick",0)>wm.tick:
                        clock=p["kiln_clock"]=dict(tick=wm.tick,marks=marks)
                    elif wm.tick-clock["tick"]>=5400:
                        p.pop("kiln_clock",None)
                        p["kiln_retry"]=wm.tick+3600
                        continue
                bus["current"] = p["id"]
                wm.mem["waiting"] = p["label"]
                return construct(wm, p)
        if wm.tick < bus.get("recheck", {}).get(ore, 0):
            continue
        index = depleted(wm, ore) if pid not in projects else None
        if index is None and "blue" in bus.get("stages",{}):
            urgent=need_remote(wm,ore,list(deposits(wm,ore)))
            if urgent is not None:
                busy,step=await remote_mine(wm,store,ore,urgent)
                if busy:
                    return step
        fresh = index is None
        if fresh:
            index = replacement(wm, ore)
            if index is None:
                continue
            pid = f"bus-reserve-{ore}-{len(reserves)+1}"
        targets = links(wm, ore, index)
        if not targets:
            continue
        candidates = [] if fresh else sorted(crossings(wm, ore, index), key=lambda c:c[0])
        target = position(candidates[0][1] if candidates else targets[0])
        if fresh:
            # Centre the survey on the mine end of the existing belt.
            drills = list(deposits(wm, ore))[index]
            target = min(drills, key=lambda e: dist(e["pos"], target))["pos"]
        if not wm.visible(target) or (fresh and dist(wm.pos,target)>32) or (not fresh and not any(live_belts(wm, ore, 1-index))):
            if dist(wm.pos,target)>8:
                return walk(wm, target, "原矿不足，勘察同矿种支线 "+ore, project=pid)
        blocks,edges=[],[]
        try:
            block = connect(wm, ore, index, candidates)
            if not block.rows:
                from faiThink.planners.survey_worker import propose
                wm.mem["waiting"] = "矿区余量不足，检查可用矿带、地下带和电网"
                stage = dict(ore=ore, index=index, fresh=fresh)
                blocks, edges = await propose(wm, wm, store.folder, stage=stage, timeout=16)
                if (wm.mem.get("paused") or not wm.alive or wm.surface != "nauvis"
                        or (replacement(wm,ore) if fresh else depleted(wm,ore)) != index):
                    return
                if fresh and edges:
                    index = edges[0].get("mine_outlet",index)
                block.rows = [r for q in blocks for r in q.rows]
            validate(wm, block,edges=edges)
        except ValueError as exc:
            if fresh and "blue" in bus.get("stages",{}):
                busy,step=await remote_mine(wm,store,ore,index)
                if busy:
                    return step
            bus.setdefault("recheck", {})[ore] = wm.tick+5400
            store.commit(wm.tick, "supply_blocked", dict(ore=ore, reason=str(exc)))
            continue
        opts = dict(reserve_ore=ore, resource=ore) if fresh else {}
        p = wm.registry.register(pid, wm.surface, wm.tick, "belt-mine" if fresh else "district", block.rows,
                district=pid[4:], transport="belt", label="原矿不足，接通备用矿带 "+ore,
                exhausted=index, **opts)
        save_outlets(bus,blocks,edges)
        connect_receipt(p,edges)
        bus["jobs"].append(pid)
        bus["count"] += len(block.rows)
        bus["current"] = pid
        bus.pop("installed", None)
        store.commit(wm.tick, "crossfeed", dict(ore=ore, exhausted=index, parts=block.rows, fresh=fresh), wm.mem)
        return construct(wm, p)
    if not kiln:
        return await station_backup(wm,store)
