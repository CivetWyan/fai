"""Site a normal-quality harvesting block on actual mineral tiles or an identified shore."""
from collections import defaultdict, deque
from dataclasses import dataclass
import hashlib
import json
import math

import geo
import heating
import industry as I
import plan
import resource_site as S
import survey
import tech
import terrain
import yard

DIR=geo.VEC
OPPOSITE={d:(d+8)%16 for d in DIR}


def step(t,d,n=1):
    dx,dy=DIR[d]
    return t[0]+n*dx,t[1]+n*dy


def rotate(v,d):
    x,y=v
    for _ in range(d//4):x,y=-y,x
    return x,y


def connection(name,centre,d,side=None):
    """The first external pipe, accounting for the off-centre pumpjack port."""
    for p in S.MACHINES[name]["fluid_ports"]:
        out=(d+p["dir"])%16
        if side is None or side==out:
            x,y=rotate(p["offset"],d)
            return step((centre[0]+x,centre[1]+y),out)
    raise ValueError("机器在该方向上没有管口。")


def route(start,ends,land,used,forbidden=()):
    """A shortest path on free tiles only. The terminal is allowed to be in used."""
    if start in ends:return [start]
    if start not in land or start in used or start in forbidden:return
    parent={start:None}
    queue=deque([start])
    while queue:
        p=queue.popleft()
        for d in DIR:
            t=step(p,d)
            if t in parent or t in forbidden:continue
            if t in ends:
                path=[t]
                while p is not None:
                    path.append(p)
                    p=parent[p]
                return path[::-1]
            if t in land and t not in used:
                parent[t]=p
                queue.append(t)


class Outside:
    def __init__(self,land):self.land=land
    def __contains__(self,t):return t not in self.land


def pin(area,kind,item):
    pins=area.get(kind)or []
    if not pins:return
    if len(pins)!=1 or pins[0]["item"]!=item:raise ValueError("请核对采集区的进出口种类和物料。")
    return tuple(pins[0]["tile"]),I.DIR[pins[0]["dir"]]


def exterior(b,land,area,t):
    return t not in b.occ and (t in land or terrain.zone(area,t)==" ") and all(
        tuple(q.get("feed_from",()))!=t for q in b.ports)


def terminal(b,area,land,start,d,pinned,*,item,fluid,kind="output"):
    """Continue a drill belt or pipe up to the exact requested interface."""
    sign=1 if kind=="output" else -1
    used={tuple(p["feed_from"]) for p in b.ports}
    path=[start]
    if pinned:
        target,d=pinned
        approach=step(target,d,sign)
        if not exterior(b,land,area,approach)or target in used or target not in land:return False
        if target!=start:
            if target in b.occ:return False
            way=route(target,{start},land,b.occ,used|{approach})
            if not way:return False
            path=way[::-1]
    else:
        for _ in range(2):
            nxt=step(path[-1],d,sign)
            if nxt not in land or not exterior(b,land,area,nxt):break
            path.append(nxt)
        while len(path)>1 and not exterior(b,land,area,step(path[-1],d,sign)):path.pop()
        if not exterior(b,land,area,step(path[-1],d,sign)):return False
    if fluid:
        for p in path:b.pipe(*p)
    else:
        for j,p in enumerate(path):
            out=d if j==len(path)-1 else next(a for a in DIR if step(p,a)==path[j+1])
            if p in b.occ:return False
            b.add(b.belt,*p,out)
    b.port(kind,item,path[-1],flow=d,step=DIR[d if sign==1 else OPPOSITE[d]],fluid=fluid,
           note="采集区出口，接下游并保持畅通。" if sign==1 else "只向采铀机输入硫酸。")
    return True


@dataclass(frozen=True)
class Spot:
    t:tuple
    d:int
    outlet:tuple
    stock:int
    cells:frozenset


def centres(patch,r,w,h,left,top):
    # Union horizontal intervals before expanding. Large adjacent patches
    # need only one visit per possible drill site.
    spans=defaultdict(list)
    for x,y in patch:
        for j in range(max(top+r,y-r),min(top+h-r,y+r+1)):
            spans[j].append((max(x-r,left+r),min(x+r,left+w-r-1)))
    for y in sorted(spans):
        at=left
        for x,last in sorted(spans[y]):
            for i in range(max(x,at),last+1):yield i,y
            at=max(at,last+1)


def bands(area,machine,land,patch,blocked):
    """Possible belt axes with a drill feeding from either side."""
    spec=S.MACHINES[machine]
    r=spec["radius"]
    f=spec["width"]//2
    rows=area["rows"]
    w,h=len(rows[0]),len(rows)
    if w*h>100000 and len(patch)>6000:raise ValueError("请按矿脉拆分大范围区域。")
    for c in centres(patch,r,w,h,*area["origin"]):
        if not S.square(c,f)<=land:continue
        cover=S.square(c,r)
        if not blocked.isdisjoint(cover):continue
        cells=frozenset(cover.intersection(patch))
        if not cells:continue
        stock=sum(patch[p]for p in cells)
        for d in DIR:
            p=step(c,d,f+1)
            if p in land:
                yield (d%8,p[1 if d%8==0 else 0]),Spot(c,d,p,stock,cells)


def strip_options(area,land,machine,patch,blocked,count,lane,acid,out):
    # The local corpus overwhelmingly side-loads a shared belt. Split each
    # axis at a cliff, existing entity or other unbuildable cell.
    width=S.MACHINES[machine]["width"]
    rows=defaultdict(list)
    for k,spot in bands(area,machine,land,patch,blocked):rows[k].append(spot)
    plans=[]
    for (axis,fixed),spots in rows.items():
        idx=0 if axis==0 else 1
        def point(i):return (i,fixed)if idx==0 else (fixed,i)
        chunks=[]
        for pt in sorted(spots,key=lambda v:(v.outlet[idx],v.d)):
            if not chunks or any(point(j)not in land for j in range(chunks[-1][-1].outlet[idx]+1,pt.outlet[idx])):
                chunks.append([])
            chunks[-1].append(pt)
        for cells in chunks:
            # The two sides carry separate half-belt loads. For uranium a
            # single side gives all drills the same through-going acid pipe.
            target=min(count,lane if acid else 2*lane)
            seeds=sorted(cells,key=lambda p:(-p.stock,p.t,p.d))[:6]
            if out:seeds+=sorted(cells,key=lambda p:math.dist(p.outlet,out[0]))[:2]
            if target==1:
                # The seed itself is in distance bucket zero. For one
                # drill only that bucket can win. Preserve all tie breaks.
                single={}
                for p in cells:
                    for u in range(p.outlet[idx]-width+1,p.outlet[idx]+width):
                        key=(u,p.d if acid else None)
                        rank=(-p.stock,abs(p.outlet[idx]-u),p.t,p.d)
                        if key not in single or rank<single[key][0]:single[key]=(rank,p)
            picks=set()
            for seed in seeds:
                if target==1:
                    pick=single[seed.outlet[idx],seed.d if acid else None][1]
                    if (pick.t,pick.d)in picks:continue
                    picks.add((pick.t,pick.d))
                    distance=math.dist(pick.outlet,out[0])if out else 0
                    for flow in ((4,12)if idx==0 else(8,0)):
                        plans.append(((-1,1+distance,-pick.stock,flow,pick.t),(pick,),flow))
                    continue
                chosen=[]
                counts=defaultdict(int)
                order=sorted(cells,key=lambda p:(abs(p.outlet[idx]-seed.outlet[idx])//width,
                             -p.stock,abs(p.outlet[idx]-seed.outlet[idx]),p.t,p.d))
                for spot in order:
                    if acid and spot.d!=seed.d:continue
                    if counts[spot.d]>=lane:continue
                    if any(spot.d==a.d and abs(spot.t[idx]-a.t[idx])<width for a in chosen):continue
                    chosen.append(spot)
                    counts[spot.d]+=1
                    if len(chosen)>=target:break
                if not chosen:continue
                for flow in ((4,12)if idx==0 else(8,0)):
                    seq=tuple(sorted(chosen,key=lambda p:(p.outlet[idx],p.d),reverse=flow in (0,12)))
                    length=abs(seq[0].outlet[idx]-seq[-1].outlet[idx])+1
                    distance=math.dist(seq[-1].outlet,out[0])if out else 0
                    plans.append(((-len(seq),length+distance,-sum(p.stock for p in seq),flow,seq[0].t),seq,flow))
    seen=set()
    for _,seq,flow in sorted(plans,key=lambda v:v[0]):
        key=tuple((v.t,v.d)for v in seq),flow
        if key not in seen:
            seen.add(key)
            yield seq,flow


def offset_pairs(area,land,machine,patch,blocked,need,out):
    """Try separated deposits with opposite, straight drops onto a bent belt."""
    spec=S.MACHINES[machine]
    span=2*spec["radius"]+1
    width=spec["width"]
    # Each drill gets its own cells. Keep spatially diverse candidates so
    # one rich patch cannot hide a second patch across a valley.
    grouped=defaultdict(dict)
    for _,s in bands(area,machine,land,patch,blocked):
        if s.stock+1e-9<need:continue
        grouped[s.d][s.t]=s
    def shortlist(values):
        vals=sorted(values,key=lambda s:(-s.stock,s.t))
        if len(vals)<=160:return vals
        chosen={}
        for s in vals:
            b=tuple(n//max(1,spec["radius"]//2)for n in s.t)
            chosen.setdefault(b,s)
        return list({s.t:s for s in vals[:64]+list(chosen.values())[:128]}.values())
    opts={d:shortlist(m.values())for d,m in grouped.items()}
    best=[]
    for d,A in opts.items():
        B=opts.get(OPPOSITE[d],[])
        i=0 if d%8==0 else 1
        for a in A:
            for b in B:
                dx,dy=(abs(x-y)for x,y in zip(a.t,b.t))
                if max(dx,dy)<span or abs(a.t[i]-b.t[i])<width+1:continue
                flow=(4 if i==0 else 8)if a.t[i]<b.t[i]else(12 if i==0 else 0)
                start=step(a.outlet,flow)
                approach=step(b.outlet,flow,-1)
                if any(p not in land for p in (start,approach,step(b.outlet,flow))):continue
                length=sum(abs(x-y)for x,y in zip(a.outlet,b.outlet))
                cost=length+(math.dist(out[0],b.outlet)if out else 0)
                best.append(((cost,-min(a.stock,b.stock),a.t,b.t,flow,d),(a,b),flow))
    for _,pair,flow in sorted(best,key=lambda v:v[0])[:128]:yield pair,flow


def feed_pair(b,seq,flow,out,item,area,land):
    a,z=(s.outlet for s in seq)
    start,approach,tail=step(a,flow),step(z,flow,-1),step(z,flow)
    avoid={a,z,tail}
    if out:
        avoid.add(step(*out))
        if out[0]!=tail:avoid.add(out[0])
    if any(p not in land or p in b.occ for p in (a,start,approach,z,tail)):return False
    path=route(start,{approach},land,b.occ,avoid)
    if not path:return False
    path=[a,*path,z]
    if len(path)!=len(set(path))or tail in path:return False
    for p,t in zip(path,path[1:]):
        b.add(b.belt,*p,next(f for f in DIR if step(p,f)==t))
    b.add(b.belt,*z,flow)
    return terminal(b,area,land,tail,flow,out,item=item,fluid=False)


def drill_row(b,spec,machine,seq,flow,out,inlet,area,land,*,offset=False):
    w=S.MACHINES[machine]["width"]
    for q in seq:
        b.add(machine,q.t[0]-w//2,q.t[1]-w//2,q.d)
    if offset:return feed_pair(b,seq,flow,out,spec["product"],area,land)
    start=seq[0].outlet
    finish=seq[-1].outlet
    while start!=finish:
        b.add(b.belt,*start,flow)
        start=step(start,flow)
    if not terminal(b,area,land,start,flow,out,item=spec["product"],fluid=False):return False
    if not spec.get("fluid"):return True
    for q,t in zip(seq,seq[1:]):
        p=connection(machine,q.t,q.d,flow)
        last=step(connection(machine,t.t,t.d,OPPOSITE[flow]),flow)
        while p!=last:
            if p not in land or p in b.occ:return False
            b.pipe(*p)
            p=step(p,flow)
    for q,d in ((seq[0],flow),(seq[-1],OPPOSITE[flow])):
        p=connection(machine,q.t,q.d,OPPOSITE[d])
        if p not in land or p in b.occ or p==tuple(b.ports[0]["feed_from"]):continue
        if terminal(b,area,land,p,d,inlet,item=spec["fluid"],fluid=True,kind="input"):return True
    return False


def availability(seq,patch,machine,cycles):
    """No double-counting. Bound each drill by all rivals that can reach its tiles."""
    cells=set().union(*(s.cells for s in seq))
    stock=sum(patch[p]for p in cells)
    per=[]
    for s in seq:
        rivals=[v for v in seq if not s.cells.isdisjoint(v.cells)]
        exclusive=s.cells.difference(*(v.cells for v in rivals if v is not s))
        dedicated=sum(patch[t]for t in exclusive)
        # Pessimistic floor uses 100% depletion even on big drills.
        protected=max(dedicated,s.stock//max(1,len(rivals)))
        per.append(dict(tile=list(s.t),direction=I.DIRNAME[s.d],reach_tiles=len(s.cells),
            observed=s.stock,exclusive=dedicated,competing=len(rivals)-1,reserve_min=round(protected/cycles,5)))
    return dict(stock=stock,unique_tiles=len(cells),drills=per,full_speed_min=min(q["reserve_min"] for q in per),
                pooled_estimate_min=round(stock/(len(seq)*cycles*S.MACHINES[machine]["drain"]),5))

def well_rates(spec,stock,bonus,horizon):
    cycles=60*S.MACHINES["pumpjack"]["speed"]/spec["time"]
    full=cycles*spec["amount"]*(1+bonus)
    if not spec["infinite"]:
        minutes=stock/cycles
        return dict(now_per_min=full,end_per_min=full if minutes>=horizon else 0,
                    floor_per_min=0,full_speed_min=round(minutes,5))
    # Use the prototype minimum when the original virgin amount is
    # unavailable. Actual depletion cannot exceed one increment per cycle.
    low=spec["min"]
    after=max(low,stock-math.ceil(horizon*cycles)*spec["depletion"])
    return dict(now_per_min=round(full*stock/spec["normal"],6),
                end_per_min=round(full*min(stock,after)/spec["normal"],6),
                floor_per_min=round(full*min(stock,low)/spec["normal"],6),full_speed_min=None)


def fluid_options(area,mode,resource,land,patch,goal,bonus,horizon,out,flow):
    if mode=="shore":
        name="offshore-pump"
        rating=S.MACHINES[name]["pump_per_s"]*60
        opts=[]
        for p in sorted(patch):
            for d in DIR:
                pos=step(p,OPPOSITE[d])
                if pos not in land:continue
                # Keep the pump's overhang clear on the fluid side. The
                # engine can_place_entity alone can accept a dry location.
                if not all(step(p,a) in patch for a in ((d+4)%16,(d+12)%16)):continue
                if step(pos,OPPOSITE[d])not in land:continue
                if any(step(pos,a)not in land for a in ((d+4)%16,(d+12)%16)):continue
                if not out and flow is not None and flow!=OPPOSITE[d]:continue
                opts.append((math.dist(out[0],pos)if out else 0,pos,d,p))
        for _,pos,d,p in sorted(opts)[:64]:
            v=dict(tile=list(pos),direction=I.DIRNAME[d],intake=list(p),now_per_min=rating,end_per_min=rating,
                   floor_per_min=rating,full_speed_min=None)
            yield [v]
        return
    rates={p:well_rates(S.RESOURCES[resource],n,bonus,horizon)for p,n in patch.items()if S.square(p,1)<=land}
    usable=sorted(rates,key=lambda t:(-rates[t]["end_per_min"],-rates[t]["now_per_min"],t))
    if len(usable)>2000:raise ValueError("请把井区拆成较小的管网。")
    for lead in usable[:8]:
        rest=sorted(usable,key=lambda p:(math.dist(lead,p)/max(.01,rates[p]["end_per_min"]),p))
        selected=[]
        used=set()
        current=0
        for p in rest:
            box=S.square(p,1)
            if not used.isdisjoint(box) or (out and (out[0]in box or step(*out)in box)):continue
            selected.append(dict(tile=list(p),observed=patch[p],**rates[p]))
            current+=rates[p]["end_per_min"]
            used.update(box)
            if current>=goal-1e-8 or len(selected)>=48:break
        if selected:yield selected


def fluid_link(b,area,land,nodes,name,item,out,flow):
    pipes=set()
    wells=name=="pumpjack"
    for v in nodes:
        x,y=v["tile"]
        shift=1 if wells else 0
        b.add(name,x-shift,y-shift,I.DIR.get(v.get("direction"),0))
    # Do not give two pumpjacks an unconnected port. Each additional one
    # must reach the same continuous conduit before it can be counted.
    reserve={step(*out)}if out else set()
    if out:
        if out[0]in b.occ:return False
        pipes.add(out[0])
    for i,v in enumerate(nodes):
        pos=tuple(v["tile"])
        candidates=[]
        for d in (DIR if wells else [I.DIR[v["direction"]]]):
            port=connection(name,pos,d)
            if port not in land or port in b.occ or port in reserve:continue
            path=route(port,pipes,land,b.occ,reserve)if pipes else [port]
            if path:candidates.append((len(path),d,path))
        if not candidates:return False
        _,d,path=min(candidates)
        b.ents[i]["d"]=d
        v["direction"]=I.DIRNAME[d]
        v["outlet"]=list(path[0])
        pipes.update(path)
    x0,y0,x1,y1=yard.bounds(pipes)
    if max(x1-x0,y1-y0)>310:return False
    for p in sorted(pipes):b.pipe(*p)
    if out:
        return terminal(b,area,land,*out,out,item=item,fluid=True)
    for d in ([flow]if flow is not None else DIR):
        for p in sorted(pipes,key=lambda t:(-sum(a*b for a,b in zip(t,DIR[d])),t)):
            if not exterior(b,land,area,step(p,d)):continue
            if terminal(b,area,land,p,d,None,item=item,fluid=True):return True
    return False


def finish(b,area,land,planet,item,research):
    b.forbid=Outside(land)
    b.heat_forbid=b.forbid
    x,y,u,v=yard.bounds(land)
    b.box=(x,y,u-1,v-1)
    d=b.finish(item+" · extraction",planet,researched=research,auto_heat=planet=="aquilo")
    if not d["validation"]["ok"]:
        errors=d["validation"]["issues"]
        locked=next((r for r in errors if r["code"]=="research"),None)
        if locked:raise ValueError("科技未解锁 "+", ".join(locked["required"]))
        raise ValueError(errors[0]["message"])
    if any(p not in land for e in d["place"]for p in yard.tiles(e)):
        raise ValueError("电力、供热或采集设施超出了可用范围。")
    if survey.check_ports(d,area):raise ValueError("采集接口未满足给定位置和流向。")
    if planet=="fulgora":
        import storm_grid,district
        added,report=storm_grid.cover(d["place"],d["ports"],land,research)
        if report["uncovered"]:raise ValueError("可用区域放不下覆盖采集设备的避雷设施。")
        if added:
            _,_,bp=district._transform(d,"south","east",(0,0),"mine")
            d["place"].extend(added)
            d["blueprint"]=district._merge([bp],added,[])
            d["materials"]=I.count_materials(d["place"])
            d["footprint"]=yard.bounds({t for e in d["place"]for t in yard.tiles(e)})
            x0,y0,x1,y1=d["footprint"]
            d["size"]=[x1-x0,y1-y0]
            if report["off_grid_added"]:
                d["validation"]["issues"].append(I.issue("detached_rod","新增避雷设施未计入发电，请复核接电。","warning"))
        d["lightning_cover"]=report
    if planet=="aquilo":
        ents=[dict(n=e["item"],x=e["x"],y=e["y"],d=I.DIR[e["direction"]])for e in d["place"]]
        footprints=[list(geo.tiles(e))for e in ents]
        occ={p:j for j,pts in enumerate(footprints)for p in pts}
        d["heating"]=heating.assess(ents,footprints,occ,d)
        if d["heating"]["uncovered"]:raise ValueError("无法在选区内把热管接到所有井和管线。")
        d["heat_connections"]=heating.taps(d,area)
        if d["heat_connections"].get("blocked"):raise ValueError("热管入口无法从外部供热。")
    d["clear"]=terrain.to_clear(area,d)
    return d


def design(*,planet,item,per_min,area,researched=None,machine=None,belt=None,flow=None,
           horizon_min=60,productivity_pct=0,reserve_policy="conservative"):
    """Choose the first practical common-belt strip or connected group of wells."""
    goal=I.required(per_min,"目标流量",hi=1e6)
    horizon=I.required(horizon_min,"保障时长",hi=1e6)
    if reserve_policy not in ("conservative","expected"):
        raise ValueError("reserve_policy 请选 conservative 或 expected。")
    bonus=I.required(productivity_pct,"采矿产能加成",hi=100000,allow_zero=True)/100
    item=plan.ref.resolve(item)
    mode,resource,land,patch,blocked,unknown=S.split(area,planet,item)
    if not land:raise ValueError("无可用的采集及运输落点。")
    spec=S.RESOURCES.get(resource,{})
    out=pin(area,"outputs",item)
    acid=spec.get("fluid")
    inlet=pin(area,"inputs",acid)
    flow=I.DIR.get(flow)
    if out and flow is not None and out[1]!=flow:raise ValueError("指定流向与出口方向冲突。")
    if not acid and inlet:raise ValueError("这类采集不需要原料入口。")
    techs=tech.Tech(researched)
    errors=[]
    choices=[]
    if mode=="solid":
        legal=[m for m in ("electric-mining-drill","big-mining-drill") if spec["category"]in S.MACHINES[m]["categories"]]
        if machine and machine not in legal:raise ValueError(f"{resource} 只能用 "+"、".join(legal)+" 采集。")
        legal=[m for m in legal if not machine or m==machine]
        available=[m for m in legal if techs.entity(m)]
        if not available:raise ValueError("请先解锁 "+" 或 ".join(legal)+"。")
        for name in available:
            fact=S.MACHINES[name]
            cycles=60*fact["speed"]/spec["time"]
            required_minutes=horizon*(fact["drain"]if reserve_policy=="expected"else 1)
            nominal=cycles*spec["amount"]*(1+bonus)
            n=max(1,math.ceil(goal/nominal-1e-9))
            tier=belt or next((t for t in plan.BELTS if techs.entity(t) and plan.BELTS[t]*30>=nominal*(n if acid else math.ceil(n/2))-1e-8),
                              techs.first(reversed(plan.BELTS)))
            if not tier or not techs.entity(tier):continue
            one_lane=plan.BELTS[tier]*30
            lane=math.floor((one_lane+1e-8)/nominal)
            if lane<1:errors.append("单机产量超过一侧带宽，请升级传送带。");continue
            if min(n,2*lane)>180:raise ValueError("请将矿区分成多个独立的出料带。")
            candidates=[]
            viable=False
            for seq,direction in strip_options(area,land,name,patch,blocked,n,lane,acid,out):
                if flow is not None and out is None and flow!=direction:continue
                qty=len(seq)
                rate=nominal*qty
                stock=availability(seq,patch,name,cycles)
                distance=math.dist(out[0],seq[-1].outlet)if out else 0
                key=(-min(rate,goal),-min(required_minutes,stock["full_speed_min"]),distance,
                     -stock["full_speed_min"],seq[0].t,direction)
                candidates.append((key,seq,direction,stock,False))
                viable|=rate>=goal-1e-8 and stock["full_speed_min"]>=required_minutes
                if len(candidates)>=(150 if viable else max(180,min(1600,3600//n))):break
            if n==2 and not acid and not viable and sum(patch.values())>=2*cycles*required_minutes:
                for seq,direction in offset_pairs(area,land,name,patch,blocked,cycles*required_minutes,out):
                    if flow is not None and out is None and flow!=direction:continue
                    stock=availability(seq,patch,name,cycles)
                    length=sum(abs(u-v)for u,v in zip(seq[0].outlet,seq[1].outlet))
                    distance=length+(math.dist(out[0],seq[-1].outlet)if out else 0)
                    key=(-goal,-min(required_minutes,stock["full_speed_min"]),distance,
                         -stock["full_speed_min"],seq[0].t,direction)
                    candidates.append((key,seq,direction,stock,True))
            for key,seq,direction,stock,offset in sorted(candidates,key=lambda r:r[0])[:36]:
                b=yard.Yard()
                b.belt=tier
                if not drill_row(b,spec,name,seq,direction,out,inlet,area,land,offset=offset):continue
                try:d=finish(b,area,land,planet,item,researched)
                except ValueError as e:
                    errors.append(str(e))
                    continue
                qty=len(seq)
                peak=nominal*qty
                if offset:stock["offset_pair"]=True
                coverage=set().union(*(v.cells for v in seq))
                study=set().union(*(S.square(v.t,fact["radius"])for v in seq))
                loads=sorted([round(sum(v.d==a for v in seq)*nominal,6) for a in DIR],reverse=True)[:2]
                feed={acid:round(qty*cycles*spec["per_cycle"],6)} if acid else {}
                choices.append((d,dict(machine=name,nominal_per_machine=nominal,peak_per_min=peak,
                    horizon_per_min=peak if stock["full_speed_min"]>=required_minutes else 0,
                    belt=tier,lane_per_min=loads,lane_capacity=one_lane,drain=fact["drain"],**stock),study,coverage,feed))
                break
    else:
        name="pumpjack" if mode=="well"else "offshore-pump"
        if machine and machine!=name:raise ValueError("请使用 "+name+" 采集。")
        if mode=="shore" and bonus:raise ValueError("海上泵不使用采矿产能加成。")
        if belt:raise ValueError("液体采集请使用管道，不能指定传送带。")
        for nodes in fluid_options(area,mode,resource,land,patch,goal,bonus,horizon,out,flow):
            b=yard.Yard()
            if not fluid_link(b,area,land,nodes,name,item,out,flow):continue
            try:d=finish(b,area,land,planet,item,researched)
            except ValueError as e:
                errors.append(str(e))
                continue
            cover={tuple(v.get("intake",v["tile"])) for v in nodes}
            study=set(cover)
            if mode=="shore":
                for v in nodes:
                    r=I.DIR[v["direction"]]
                    study.update(step(tuple(v["intake"]),a)for a in ((r+4)%16,(r+12)%16))
            limits=[q["full_speed_min"]for q in nodes if q["full_speed_min"]is not None]
            choices.append((d,dict(machine=name,drills=nodes,stock=sum(patch[v]for v in cover)if limits else None,
                full_speed_min=min(limits,default=None),unique_tiles=len(cover),
                peak_per_min=sum(v["now_per_min"]for v in nodes),floor_per_min=sum(v["floor_per_min"]for v in nodes),
                horizon_per_min=sum(v["end_per_min"]for v in nodes)),study,cover,{}))
            if len(choices)>=8:break
    if not choices:
        reason=errors[0]if errors else ("缺少连续的同类液体岸线和泵后管口。"if mode=="shore"else
            "未找到可接出的矿区。检查混矿、受限地块、井位间距、未探明格和接口。")
        raise ValueError(reason)
    def score(entry):
        d,s=entry[:2]
        return (-min(goal,s["horizon_per_min"]),-min(goal,s["peak_per_min"]),
                -min(horizon,s["full_speed_min"]if s["full_speed_min"]is not None else horizon),
                I.power_draw(d["place"])["peak_mw"],len(d["place"]),s["machine"])
    d,s,study,cover,feed=min(choices,key=score)
    if mode=="solid":
        # A pole, rock or cliff can block construction on a tile while the
        # drill still covers its confirmed ore from next door. Reconcile
        # the chosen radii without ever unlocking these tiles for building.
        more={p:n for p,(k,n)in S.readings(area).items() if p in study and p not in cover
              and p not in blocked and k==resource and terrain.zone(area,p)in ("R","#","A","M")}
        if more:
            patch.update(more)
            cover.update(more)
            fact=S.MACHINES[s["machine"]]
            seq=[]
            for rec in s["drills"]:
                pos=tuple(rec["tile"])
                cells=frozenset(S.square(pos,fact["radius"])&cover)
                seq.append(Spot(pos,I.DIR[rec["direction"]],(),sum(patch[p]for p in cells),cells))
            s.update(availability(seq,patch,s["machine"],60*fact["speed"]/spec["time"]))
            if s["full_speed_min"]>=horizon*(s["drain"]if reserve_policy=="expected"else 1):s["horizon_per_min"]=s["peak_per_min"]
    issues=d["validation"]["issues"]
    capacity=round(s["peak_per_min"],6)
    actual=min(capacity,goal)
    s.update(type=mode,resource=resource,version=S.FACTS["version"],machine_count=len(s["drills"]),
             horizon_min=horizon,unknown_tiles=len(unknown),capacity_ok=capacity>=goal-1e-8,
             horizon_ok=s["horizon_per_min"]>=goal-1e-8,productivity_pct=round(bonus*100,6))
    tag=dict(item=item,resource=resource,type=mode,survey=[list(t)for t in sorted(study)],
        deposits=[[*t,patch[t]]for t in sorted(cover)]if mode!="shore"else [],
        intakes=[list(t)for t in sorted(study)]if mode=="shore"else [])
    d["source_site"]=tag
    if mode=="solid" and reserve_policy!="conservative":s["reserve_policy"]=reserve_policy
    s["signature"]=hashlib.sha256(json.dumps([tag,s,planet],sort_keys=True,separators=(",",":")).encode()).hexdigest()
    if mode=="solid":
        s.update(reserve_policy=reserve_policy,conservative_ok=s["capacity_ok"] and s["full_speed_min"]>=horizon,
                 expected_min=round(s["full_speed_min"]/s["drain"],5))
        s["expected_only"]=bool(s["horizon_ok"]and not s["conservative_ok"])
        if s["expected_only"]:
            issues.append(I.issue("estimated_reserve",f"按平均资源消耗率估算 {s['expected_min']:g} 分钟，保守口径仅 {s['full_speed_min']:g} 分钟。提前复测并保留接替矿带。","warning"))
    if not s["capacity_ok"]:
        issues.append(I.issue("extraction_capacity",f"当前出口最多估计 {capacity:g}/分，目标 {goal:g}/分。请拆分矿带或另选矿床。","warning"))
    if not s["horizon_ok"]:
        issues.append(I.issue("extraction_horizon",f"无法确认按目标持续 {horizon:g} 分钟。请扩展采集区或提前接替。","warning"))
    if unknown:
        issues.append(I.issue("unseen_resources",f"未计入 {len(unknown)} 格未探明或无明细的地块。","info"))
    upstream={k:I.source(planet,k,v,researched)for k,v in feed.items()}
    steps=["按最新视野核对矿床和周围禁建区，核对矿机产能加成和正常品质。"]
    if planet=="aquilo":steps.append("在陆地上铺设地板，接通每个热管入口并预热。")
    if mode!="shore":steps.append("电杆接入供电网，留出持续采集所需功率。")
    if acid:steps.append("先接入硫酸管道。采矿产能加成不额外消耗硫酸。")
    steps.append("接通出口，按真实收货及矿格余量复测。产能按连续开机估算，受下游阻塞和供电限制。")
    if mode=="solid":steps.append("重复覆盖的矿格只计一次。保障时长按全部矿机满速、并按每周期消耗一份估算。")
    if s.get("expected_only"):steps.append("指定按原型的平均消耗率规划。以保守时长安排第一次复查，不将平均值视为保底。")
    if spec.get("infinite"):steps.append("井口按当前浓度估计，并按每周期最大衰减核算期末流量。现场余量变化后重新规划。")
    return dict(kind="extract",planet=planet,item=item,requested_per_min=goal,per_min=actual,
                extraction=s,electricity=I.power_draw(d["place"]),feed_per_min=feed,upstream=upstream,
                input_per_cycle=({acid:spec["per_cycle"]}if acid else {}),steps=steps,design=d,validation=d["validation"])
