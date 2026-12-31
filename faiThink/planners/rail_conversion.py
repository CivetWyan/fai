"""Plan a parallel RHT replacement for a group of long solid-resource belts."""
from collections import defaultdict
from math import dist,floor

from faiThink.core.registry import position,slot_key
from faiThink.io.faibuild import FaiBuild
from faiThink.planners import perimeter
from faiThink.planners.bus_layout import offsets
from faiThink.planners.rail_haul import aprons
from faiThink.planners.railway import point
from faiThink.skills.base import DELTAS,footprint,direction

ORE={"iron-ore","copper-ore","stone","coal"}
BELT="transport-belt"


def lanes(wm,bus,site):
    """One planned or active mine exit per wagon. A commissioned train,
    including a shared one, excludes all of its station access belts."""
    projects=wm.registry.projects
    for pid in site.get("sources",()):
        mine=projects.get(pid,{})
        ore=mine.get("resource") or mine.get("reserve_ore")
        if (ore not in ORE or mine.get("kind")!="belt-mine" or mine.get("owner")!="self"
                or mine.get("surface")!=wm.surface or mine.get("transport")!="belt"
                or mine.get("freight") or mine.get("rail_project") or mine.get("replaced_by")
                or mine.get("converting_to") in projects):
            continue
        cap=mine.get("capacity",{})
        origin=cap.get("center")
        if not origin:
            drills=[position(r) for r in mine["parts"] if r["item"]=="electric-mining-drill"]
            if not drills:
                continue
            origin=perimeter.spread(drills)
        if dist(origin,wm.local["base"])<210:
            continue
        choices=[]
        for key in dict.fromkeys([pid,*bus.get("stages",{}).get(mine.get("stage"),())]):
            p=projects.get(key,{})
            if (p.get("status") in ("abandoned","retired") or p.get("surface")!=wm.surface
                    or p.get("owner")!="self" or p.get("rail_project") or p.get("freight")
                    or p.get("transport")!="belt"):
                continue
            squares=[position(r) for r in p.get("parts",()) if r["item"]==BELT
                     and (r.get("material")==ore or key==pid and not r.get("material"))]
            if len(squares)<120 or min(dist(origin,s) for s in squares)>65:
                continue
            span=max(dist(origin,s) for s in squares)
            if span>=155:
                choices.append((span,key))
        if choices:
            span,key=max(choices)
            yield dict(mine=pid,link=key,ore=ore,center=list(origin),span=round(span),
                       rate=cap.get("nominal_per_min",0))


def corridors(wm,bus):
    for key,site in bus.get("enclosures",{}).items():
        if key=="main" or site.get("blocked"):
            continue
        groups=defaultdict(list)
        for lane in lanes(wm,bus,site):
            groups[lane["ore"]].append(lane)
        for ore,roads in sorted(groups.items()):
            if len(roads)>8 or len({r["link"] for r in roads})!=len(roads):
                continue
            pid="dual-transfer-"+min(r["mine"] for r in roads)
            if pid in wm.registry.projects:
                continue
            center=perimeter.spread([r["center"] for r in roads])
            home=wm.local["base"]
            heading=max(DELTAS.values(),key=lambda u:sum((a-b)*i for a,b,i in zip(center,home,u)))
            yield dict(pid=pid,field=key,center=list(center),heading=list(heading),ore=ore,roads=roads,
                       nominal=sum(r["rate"] for r in roads))


def occupancy(wm):
    fixed=set()
    belts={}
    for key,p,r in perimeter.facilities(wm):
        if r["item"]==BELT and p.get("installed") and p.get("transport")=="belt":
            belts[tuple(map(floor,position(r)))]=(key,r)
        else:
            fixed.update(footprint(r))
    for p in wm.registry.projects.values():
        if p.get("surface")==wm.surface and p.get("status")!="abandoned":
            fixed.update(map(tuple,p.get("reserved_cells",())))
    return fixed,belts


def underpasses(belts,cells,axis):
    """Convert a perpendicular straight crossing only. Leave the original
    supply live on both sides of the new underground pair."""
    todo=cells.intersection(belts)
    spans=[]
    while todo:
        c=min(todo)
        key,row=belts[c]
        u=DELTAS.get(row.get("direction"))
        if not u or any(a*b for a,b in zip(u,axis)):
            return
        def move(k):
            return (c[0]+k*u[0],c[1]+k*u[1])
        lo=hi=0
        # The gap between a rail and a platform pole must not
        # accidentally become the mouth of two separate tunnels.
        offsets_hit={k for k in range(-5,6) if move(k) in todo}
        while any(lo-2<=n<lo or hi<n<=hi+2 for n in offsets_hit):
            lo=min(n for n in offsets_hit if n>=lo-2)
            hi=max(n for n in offsets_hit if n<=hi+2)
        if hi-lo>3:
            return
        route=[move(k) for k in range(lo-1,hi+2)]
        if route[0] in cells or route[-1] in cells:
            return
        for q in route:
            if (q not in belts or belts[q][0]!=key or belts[q][1]["direction"]!=row["direction"]
                    or any((q[0]+sign*u[1],q[1]-sign*u[0]) in belts and
                           DELTAS.get(belts[q[0]+sign*u[1],q[1]-sign*u[0]][1]["direction"])==(-sign*u[1],sign*u[0])
                           for sign in (-1,1))):
                return
        todo.difference_update(route)
        spans.append(dict(link=key,marks=[[x+.5,y+.5] for x,y in route],direction=row["direction"]))
        if len(spans)>4:
            return
    return spans


def sketch(wm,bus,job,*,variant=0):
    """Rank real yard placements against committed structures before
    sending a surveyor. A sketch gives no permission to build or remove."""
    fb=FaiBuild()
    home=wm.local["base"]
    target=job["center"]
    h=job["heading"]
    cars=len(job["roads"])
    trans=(-h[1],h[0])
    along=sum((a-b)*d for a,b,d in zip(target,home,h))
    across=sum((a-b)*d for a,b,d in zip(target,home,trans))
    start=[0,1] if h[0] else [1,0]
    fixed,belts=occupancy(wm)
    lower=floor(min(0,across))-38
    upper=floor(max(0,across))+44
    permitted=set()
    for a in range(-32,int(along)+76):
        for b in range(lower,upper):
            xy=tuple(map(floor,point(home,h,a,b)))
            if xy not in fixed:
                permitted.add(xy)
    face=next(k for k,v in DELTAS.items() if tuple(h)==tuple(v))
    idx={"north":1,"east":2,"south":3,"west":0}[face]
    bound=bus["enclosures"]["main"]["bounds"][idx]
    ax=0 if h[0] else 1
    edge=abs(bound-home[ax])
    wanted=along-max(50,edge-32)-15
    choices=[]
    for diff in (0,-12,12,24,48,-24):
        length=round((wanted+diff)/2)*2
        if length<116:
            continue
        extra=30 if cars>=2 and length>=180 else 0
        try:
            ends,spec,rails=aprons(fb,start,h,length,job["ore"],"transfer",cars=cars,exit_length=extra)
        except ValueError:
            continue
        occupied=rails.union(*(e.cells() for e in ends))
        rough=[]
        for x,y in offsets(permitted,occupied):
            if x%2 or y%2:
                continue
            origin=[start[0]+x,start[1]+y]
            base_dist=sum((a-b)*i for a,b,i in zip(origin,home,h))
            if not 24<=base_dist<=edge-15:
                continue
            end=point(origin,h,length)
            far=dist(target,end)
            dx=dist(home,origin)
            if far>min(155,along*.5) or dx>min(205,along*.62) or (base_dist+length)<along-52:
                continue
            rough.append((far*1.36+dx*.4+abs(along-length-base_dist-15)*.7,x,y,origin,end))
        for rough_cost,x,y,origin,end in sorted(rough)[:360]:
            hits={(a,b) for a,b in belts if (a-x,b-y) in occupied}
            if len(hits)>16:
                continue
            spans=underpasses(belts,hits,h)
            if spans is None:
                continue
            if any(dist(n["pos"],origin)<60 or dist(n["pos"],end)<60 for n in wm.local.get("nests",{}).values()):
                continue
            penalty=8*len(spans)+len(hits)
            choices.append((round(rough_cost+penalty),length,origin,extra,spans))
            if len(choices)>12:
                break
        if len(choices)>12:
            break
    shortlist=[]
    for _,length,origin,extra,spans in sorted(choices,key=lambda v:v[:3]):
        if any(dist(q["origin"],origin)<8 and abs(q["length"]-length)<10 for q in shortlist):
            continue
        shortlist.append(dict(origin=origin,length=length,exit_length=extra,passes=spans))
    if shortlist:
        return shortlist[variant%len(shortlist)]


def draw(job,site):
    return aprons(FaiBuild(),site["origin"],job["heading"],site["length"],job["ore"],
                  job["pid"],cars=len(job["roads"]),exit_length=site["exit_length"])


def reserve(wm,bus,plan):
    """Let a surveyed route and the wall share station footprints and gate locations.
    A draft only reserves geometry. No equipment is ordered before a field survey.
    """
    from copy import copy
    from faiThink.core.registry import Registry
    projects=wm.registry.projects
    trial=copy(wm)
    trial.registry=Registry(dict(projects=projects.copy(),owned=wm.registry.owned))
    pending=bus.setdefault("rail_previews",{})
    jobs=sorted(corridors(wm,dict(bus,enclosures=plan)),key=lambda j:(-len(j["roads"]),-j["nominal"],j["pid"]))
    for job in jobs:
        pid=job["pid"]
        prior=pending.get(pid,{})
        if prior.get("job")!=job:
            prior={}
        if prior.get("retry",0)>wm.tick:
            continue
        # Only reuse a draft if it still admits a complete, disjoint wall.
        variant=prior.get("variant",0)
        site=prior.get("site") or sketch(trial,dict(bus,enclosures=plan),job,variant=variant)
        if not site:
            pending[pid]=dict(job=job,variant=variant,retry=wm.tick+10800)
            continue
        ends,spec,_=draw(job,site)
        rows=[r for h in ends for r in h.rows]
        trial.registry.register(pid,wm.surface,wm.tick,"rail-network",rows,mine=job["roads"][0]["mine"],**spec)
        updated=perimeter.draft_all(trial)
        if (updated.get("main",{}).get("blocked") or updated.get(job["field"],{}).get("blocked")
                or any(z.get("blocked") and not plan.get(k,{}).get("blocked") for k,z in updated.items())):
            trial.registry.projects.pop(pid)
            pending[pid]=dict(job=job,variant=variant+1,retry=wm.tick+3600)
            continue
        pending[pid]=dict(job=job,site=site,variant=variant)
        plan=updated
    for key in list(pending):
        if not any(j["pid"]==key for j in jobs):
            pending.pop(key)
    return plan


def splice(wm,lane,port,land,bounds,role,*,variant=0):
    """Feed a test wagon from the side. Keep the main belt intact until
    the train has actually run. Unloading can enter the same belt sideways.
    """
    from faibuild.perimeter import contains
    from faiThink.planners.bus_blocks import Block,tile,turn
    p=wm.registry.projects[lane["link"]]
    rows=p["parts"]
    ore=lane["ore"]
    loading=role=="load"
    grid={tile(position(r)):r for r in rows if r["item"]==BELT and
          (r.get("material")==ore or lane["mine"]==lane["link"] and not r.get("material"))}
    choices=[]
    for n,r in enumerate(rows):
        x,y=xy=tile(position(r))
        if (xy not in grid or not contains(bounds,position(r),15)
                or any(dist(position(r),q)<1.6 for q in lane.get("excluded",()))):
            continue
        d=r.get("direction")
        if d not in DELTAS:
            continue
        dx,dy=DELTAS[d]
        if any(grid.get((x+k*dx,y+k*dy),{}).get("direction")!=d for k in (-1,1)):
            continue
        e=wm.registry.owned.get(slot_key(wm.surface,position(r)),{})
        if p.get("confirmed") and (e.get("project")!=p["id"] or e.get("name")!=BELT):
            continue
        for f in (turn(d,1),turn(d,-1)):
            u,v=DELTAS[f]
            gap=4 if loading else 2
            if any((x+i*u,y+i*v) not in land for i in range(1,gap+1)):
                continue
            # Prefer the short orthogonal run and leave access to the next wagon.
            across=abs((port["belt"][0]-r["x"])*dx+(port["belt"][1]-r["y"])*dy)
            score=across*.24+dist((x+gap*u,y+gap*v),port["belt"])
            choices.append((score,n,x,y,f))
    if not choices:
        raise ValueError(f"{lane['link']} 缺少{role}站的侧向接驳空间")
    shortlist=[]
    for c in sorted(choices):
        if all(dist(c[2:4],a[2:4])>=5 for a in shortlist):
            shortlist.append(c)
            if len(shortlist)>variant:
                break
    _,n,x,y,f=shortlist[variant%len(shortlist)]
    u,v=DELTAS[f]
    block=Block(port["block"]+"-tap")
    if loading:
        block.add("fast-inserter",x+u,y+v,turn(f,2),material=ore,commissioning_tap=lane["link"])
        block.add(BELT,x+2*u,y+2*v,f,material=ore)
        block.port("output",ore,x+2*u,y+2*v,f,450)
    else:
        block.port("input",ore,x,y,turn(f,2),450)
    return block,dict(pos=position(rows[n]),direction=f,along=rows[n]["direction"])


def coal_taps(wm,land,pid,near):
    """Only use a loaded industry branch. Never take from the boiler feed."""
    from faiThink.planners.bus_blocks import Block,turn
    from faiThink.plan.feed_repair import access
    def rows():
        for k,p,r in perimeter.facilities(wm):
            if (r["item"]!=BELT or r.get("material")!="coal" or not p.get("installed")
                    or p.get("transport")!="belt" or p.get("freight") or "station" in k or "power" in k
                    or p.get("kind") in ("belt-mine","rail-network","belt-power")
                    or "take-coal" not in k and not k.startswith("bus-kiln-link-mine-factory-coal")):
                continue
            e=wm.registry.owned.get(slot_key(wm.surface,position(r)),{})
            if e.get("project")==k and e.get("name")==BELT:
                yield r
    taps=access(rows(),land,4)
    for x,y,f,u,v in sorted(taps,key=lambda c:dist(c[:2],near)):
        block=Block(pid+"-fuel-source")
        block.add("fast-inserter",x+u,y+v,turn(f,2),material="coal",fuel_tap=True)
        block.add(BELT,x+2*u,y+2*v,f,material="coal")
        block.port("output","coal",x+2*u,y+2*v,f,12)
        yield block


def terminals(wm,bus,job,site,free,*,variant=0):
    from faiThink.planners.rail_haul import underpasses as rail_hold
    ends,spec,rail=draw(job,site)
    pid=job["pid"]
    used=rail.union(*(b.cells() for b in ends))
    replace={tuple(map(floor,q)) for span in site["passes"] for q in span["marks"]}
    hits=used-free-replace
    if hits:
        raise ValueError(f"线路尚有{len(hits)}格未核实或被占用 {min(hits)}")
    spare=free-used-replace
    def power(block):
        x,y=map(floor,position(block.rows[0]))
        busy=block.cells()
        choices=[(i,j) for i in range(x-2,x+3) for j in range(y-2,y+3)
                 if (i,j) in spare and (i,j) not in busy and i!=x and j!=y]
        if not choices:
            raise ValueError("接驳臂缺少供电位置")
        block.add("small-electric-pole",*min(choices,key=lambda pt:dist(pt,(x,y))))
    blocks=ends.copy()
    signals=[]
    links=[]
    zones=bus["enclosures"]
    for i,road in enumerate(job["roads"]):
        route=dict(link=road["link"],mine=road["mine"],car=i+1)
        for end,role,key in ((ends[1],"load",job["field"]),(ends[0],"drop","main")):
            port=end.ports[i]
            port["block"]+="-"+str(i+1)
            approach=dict(road,excluded=[q for span in site["passes"] for q in span["marks"]])
            tap,mark=splice(wm,approach,port,spare,zones[key]["bounds"],role,variant=variant)
            if role=="load":
                power(tap)
            route[role]=mark
            blocks.append(tap)
            spare-=tap.cells()
            pair=(tap.key,port["block"]) if role=="load" else (port["block"],tap.key)
            links.append((*pair,job["ore"]))
        signals.append(route)
    fuel=next(coal_taps(wm,spare,pid,spec["fuel_belt"]),None)
    if not fuel:
        raise ValueError("补煤站需要独立工业支线")
    power(fuel)
    blocks.append(fuel)
    links.append((fuel.key,ends[2].key,"coal"))
    paths=list(rail_hold(wm,spec,spare-fuel.cells()))
    spec.update(splices=signals,passes=site["passes"],mine=job["roads"][0]["mine"])
    return blocks,spec,rail,links,paths


def replace_span(rows,span):
    """Pure plan edit: keep both ends, material and direction; leave no buried belt ghosts."""
    marks=span["marks"]
    keys=set(map(tuple,marks))
    tunnel=span.get("underground","underground-belt")
    reach={"underground-belt":6,"fast-underground-belt":8}.get(tunnel,0)
    if not 3<=len(keys)==len(marks)<=reach or span["direction"] not in DELTAS:
        raise ValueError("地下段跨度错误")
    u,v=DELTAS[span["direction"]]
    if any([marks[0][0]+i*u,marks[0][1]+i*v]!=q for i,q in enumerate(marks)):
        raise ValueError("地下段必须沿原皮带方向")
    result=[]
    seen=set()
    for r in rows:
        xy=tuple(position(r))
        if xy not in keys:
            result.append(r)
            continue
        if xy in seen or r["item"]!=BELT or r.get("direction")!=span["direction"]:
            raise ValueError("需要先复核过轨皮带走向")
        seen.add(xy)
        if position(r)==marks[0]:
            result.append(dict(r,item=tunnel,type="input",partner=marks[-1]))
        elif position(r)==marks[-1]:
            result.append(dict(r,item=tunnel,type="output",partner=marks[0]))
    if seen!=keys:
        raise ValueError("过轨段缺少原皮带")
    return result


def projected(wm,site):
    from copy import copy
    from faiThink.core.registry import Registry
    test=copy(wm)
    test.registry=Registry(dict(projects=wm.registry.projects.copy(),owned=wm.registry.owned))
    for span in site["passes"]:
        old=test.registry.projects[span["link"]]
        test.registry.projects[old["id"]]=dict(old,parts=replace_span(old["parts"],span))
    return test


def alignment(job,site):
    """Overlap five-chunk views of the mine fan, both loops and the unloading yard."""
    from faiThink.plan.regional import centre
    from math import ceil
    a=site["origin"]
    h=job["heading"]
    n=site["length"]
    lo=point(a,h,n+8,6)
    hi=point(a,h,0,8)
    q=job["center"]
    pts=[]
    if max(map(abs,(lo[0]-q[0],lo[1]-q[1])))>80:
        pts.append(centre(q))
    count=max(1,ceil((n+8)/106))
    for i in range(count+1):
        t=i/count
        # Shift the outer view modestly toward the ore while covering
        # the full rail turnaround on its other side.
        origin=[x*(1-t)+y*t for x,y in zip(lo,hi)]
        u,v=-h[1],h[0]
        delta=sum((x-y)*a for x,y,a in zip(q,lo,(u,v)))
        adjust=max(-38,min(38,delta*.42))
        pts.append(centre([x+g*adjust for x,g in zip(origin,(u,v))]))
    pts.append(centre(hi))
    pts.append(centre(point(a,h,-35,0)))
    return list(dict.fromkeys(pts))


def route(wm,bus,job,site,free,*,variant=0):
    from collections import Counter
    from faiThink.planners.branches import connect,tech_for,foundation
    from faiThink.planners.bus_blocks import Block
    from faiThink.planners.bus_audit import audit
    from faiThink.planners.rail_audit import projection
    blocks,spec,rail,links,paths=terminals(wm,bus,job,site,free,variant=variant)
    pid=job["pid"]
    apron=set().union(*(b.cells(False) for b in blocks[:3]))
    test=projected(wm,site)
    made,edges=connect(test,FaiBuild(),tech_for(test),free-rail-apron,blocks,[],links,pid,
                       validate=False,underpasses=paths)
    parts=[r for b in made for r in b.rows]
    # The track solver checks vehicles and curves. The item and power
    # auditor also checks every routed underground pair and feeder.
    block=Block(pid,list(projection(dict(spec,id=pid,parts=parts))))
    problems=audit([foundation(test),block],wm.registry.projects["steam-1"]["pole"])["issues"]
    if problems:
        raise ValueError(problems[0])
    if len(edges)!=2*len(job["roads"])+1:
        raise ValueError("站台物流接口未全部接通")
    spec.update(materials=dict(Counter(r["item"] for r in parts)),conversion=job,variant=variant)
    return parts,spec


def surveyed(wm,bus,job,site,scans):
    from faiThink.planners.regional import corridor_area
    from faiThink.planners.branches import BlockedLinks
    _,free=corridor_area(wm,FaiBuild(),scans)
    for span in site["passes"]:
        src=wm.registry.projects[span["link"]]
        for q in span["marks"]:
            row=wm.registry.owned.get(slot_key(wm.surface,q),{})
            if (row.get("name")!=BELT or row.get("project")!=src["id"]
                    or row.get("dir")!=direction(span["direction"])
                    or not 0<=wm.tick-row.get("last",-10800)<10800):
                raise ValueError("未核实过轨皮带 "+str(q))
    # A snapshot may have an empty footprint where a previously approved
    # machine has been destroyed. It will still be rebuilt.
    fixed,belts=occupancy(wm)
    free-=fixed|set(belts)
    errors=[]
    for variant in (2,1,0,3):
        try:
            return route(wm,bus,job,site,free,variant=variant)
        except (ValueError,BlockedLinks) as err:
            if "未核实" in str(err):
                raise
            errors.append(str(err))
    raise ValueError(errors[-1][:220])
