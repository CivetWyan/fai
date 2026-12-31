"""Find a physical attachment to a *specific* surveyed bus, without rebuilding it."""
import itertools
import math
import copy

import fb
import industry as I
import plan
import retrofit
import survey
import terrain
import yard


def observe(existing, anchors):
    """Infer only straight contiguous, unwired belts. A caller labels the material at one tile."""
    old=retrofit.normalize(existing)
    if not isinstance(anchors,dict) or not anchors:
        raise ValueError("请为每条直线总线提供物品与一格坐标 anchors。")
    occupied={p:e for e in old["place"]for p in yard.tiles(e)}
    lanes=[]
    for item,t in anchors.items():
        x,y=I.coord(t)
        e=occupied.get((x,y),{})
        if e.get("item") not in plan.BELTS:
            raise ValueError(f"{item} 的定位格没有直线传送带。")
        dr=retrofit._direction(e)
        vert=dr in (0,8)
        def free(z):
            q=occupied.get((x,z) if vert else (z,y),{})
            return (q.get("item")==e["item"] and retrofit._direction(q)==dr and
                    q.get("quality","normal")=="normal" and
                    not any(q.get(k)for k in ("wired","control_behavior","circuit","filters","replaces","protected")))
        lo=hi=y if vert else x
        if not free(lo):
            raise ValueError("定位格有控制电路或品质设置，不能替换。")
        while free(lo-1):lo-=1
        while free(hi+1):hi+=1
        l={"item":item,"flow":I.DIRNAME[dr],"from":lo,"to":hi,"belt":e["item"]}
        l["x" if vert else "y"]=x if vert else y
        lanes.append(l)
    return dict(lanes=lanes),occupied,retrofit.fingerprint(old)


def normalize(bus):
    if not isinstance(bus,dict) or not isinstance(bus.get("lanes"),list) or not 1<=len(bus['lanes'])<=64:
        raise ValueError("请提供 1 到 64 条已知总线。")
    lanes=copy.deepcopy(bus["lanes"])
    flow=lanes[0].get("flow","south")
    if flow not in I.DIR:
        raise ValueError("总线流向错误。")
    vertical=flow in ("north","south")
    axis="x" if vertical else "y"
    for q in lanes:
        q.setdefault("flow","south")
        q["item"]=plan.ref.resolve(q["item"])
        if q["flow"]!=flow:
            raise ValueError("当前只支持同方向的平行总线。")
        if "y_from" in q:
            q.update({"from":q["y_from"],"to":q["y_to"]})
        for key in (axis,"from","to"):
            q[key]=I.required(q.get(key),key,-1000000,1000000,allow_zero=True,integer=True)
        q["from"],q["to"]=sorted((q["from"],q["to"]))
        if q['to']-q['from']>16384:raise ValueError("请截取工厂附近一段总线。")
        q['fluid']=bool(q.get('fluid',plan.is_fluid(q["item"])))
        if q['fluid']!=plan.is_fluid(q["item"]):
            raise ValueError(f"{q['item']} 与总线种类不符。")
        if q["fluid"]:
            q['pipes']=[I.coord(t) for t in q.get('pipes',[])]
            if not q['pipes'] or any(t[0 if vertical else 1]!=q[axis] or not q["from"]<=t[1 if vertical else 0]<=q["to"]for t in q["pipes"]):
                raise ValueError("请列出总线范围内可分流的明管坐标 pipes。")
    if len({l[axis]for l in lanes})!=len(lanes)or len({l['item']for l in lanes})!=len(lanes):
        raise ValueError("请为每种原料选择一条独立的总线。")
    blocked=[I.coord(t) for t in bus.get("blocked",[])]
    return dict(lanes=lanes,blocked=blocked),flow,vertical,axis


def _candidates(lanes,vertical,axis,area,origin,side,near,distances):
    if origin is not None:
        yield I.coord(origin)
        return
    a=max(l["from"]for l in lanes)
    b=min(l["to"]for l in lanes)
    if area:
        u,v=area["origin"]
        lo=v if vertical else u
        a=max(a,lo)
        b=min(b,lo+(len(area["rows"]) if vertical else len(area["rows"][0]))-1)
    if a>b:
        raise ValueError("总线各通道与目标区域没有重合的区段。")
    centre=(a+b)//2 if near is None else I.coord(near)[1 if vertical else 0]
    along=sorted(range(a,b+1),key=lambda i:abs(i-centre))
    sides=("east","west") if vertical else ("south","north")
    if side and side not in sides:raise ValueError("请指定总线的哪一侧。")
    # For each width, use the nearest along-bus position, then the entire
    # overlap at regular intervals. Geometric shifts below try every tile.
    for gap in distances:
        for s in ([side] if side else sides):
            cross=max(l[axis]for l in lanes)+gap if s==sides[0] else min(l[axis]for l in lanes)-gap
            for z in [along[0],*sorted(range(a,b+1,12),key=lambda i:abs(i-centre))[:3]]:
                yield (cross,z) if vertical else (z,cross)


def _fit(d,area,lanes,axis,occupied,blocked,offset=0):
    """Only the single belt underneath a splitter may be replaced."""
    by_line={q[axis]:q for q in lanes}
    changes=[]
    vertical=axis=="x"
    def moved(t):
        return (t[0],t[1]+offset) if vertical else (t[0]+offset,t[1])
    for e in d.get("place",[]):
        replaced=0
        for point in yard.tiles(e):
            p=moved(point)
            x,z=p if vertical else p[::-1]
            if p in blocked:return None
            lane=by_line.get(x)
            zone=terrain.zone(area,p) if area else "."
            if lane and lane["from"]<=z<=lane["to"]:
                if (not e.get("replaces") or e["direction"]!=lane["flow"] or lane["fluid"] or
                        zone not in terrain.BUILD+"M" or e["replaces"]!=lane.get("belt",e["replaces"])):
                    return None
                replaced+=1
                changes.append(dict(item=lane["item"],tile=list(p),old=e["replaces"],new=e["item"],flow=e["direction"]))
            elif zone not in terrain.BUILD or p in occupied:
                return None
        if bool(e.get("replaces"))!=bool(replaced) or replaced>1:return None
    used=[l for l in d.get("bus",{}).get("lanes",[]) if l.get("source")=="existing bus"]
    if not used or not d["validation"]["ok"]:return None
    for u in used:
        lane=by_line[u[axis]]
        if u["fluid"]:
            if offset:return None
            pipes=set(lane['pipes'])
            if not any((x+i,y+j)in pipes for e in d["place"]if e["item"]in("pipe","pipe-to-ground")
                       for x,y in yard.tiles(e)for i,j in ((0,1),(1,0),(-1,0),(0,-1))):return None
        elif not any(c['item']==lane["item"]for c in changes):return None
    for p in d["ports"]:
        t=p.get("feed_from")
        if not t and p.get("flow"):
            dr=I.DIR[p["flow"]]
            sign=1 if p["kind"]=="output" else -1
            t=[a+sign*b for a,b in zip(p.get('belt') or p.get('pipe'),retrofit.geo.VEC[dr])]
        if t:
            pos=moved(retrofit._tile(t))
            if pos in occupied or pos in blocked or (area and terrain.zone(area,pos) not in terrain.BUILD):return None
    if area and not offset and survey.check_ports(d,area):return None
    return changes


def design(item,per_min,*,bus=None,existing=None,anchors=None,area=None,planet="nauvis",origin=None,near=None,
           side=None,belt=None,researched=None,base=None,supply=None,reserve_pct=0,tier=None,metered=True):
    world=I.world(planet)
    if world in ("space-platform","gleba"):
        raise ValueError("平台与句芒星优先使用环带或局部扩建。")
    snapshot=None
    occupied={}
    if existing is not None:
        if bus is not None:raise ValueError("请在实测 anchors 和已知 bus 中选一种。")
        retrofit.world_check(existing,world)
        bus,occupied,snapshot=observe(existing,anchors)
    bus,flow,vertical,axis=normalize(bus)
    lanes=bus["lanes"]
    blocked=set(bus["blocked"])
    target=plan.ref.resolve(item)
    if any(l['item']==target for l in lanes):raise ValueError("请单独指定供料通道，成品从新出口送出。")
    if area is not None:
        area=survey.normalize(area)
        if (area.get("truncated") or area.get("surface")in I.resources.LOCAL and area["surface"]!=world):
            raise ValueError("区域与现场不符或视野不全。")
    if isinstance(base,str) or base is None:
        limits=",".join([base or "",*(l["item"]for l in lanes)]).strip(",")
    else:limits=list({*base,*(l["item"]for l in lanes)})
    belts={l["belt"]for l in lanes if l.get("belt")}
    if belt:belts.add(belt)
    if len(belts)>1 or belts-plan.BELTS.keys():raise ValueError("请提供同速的总线，避免改变主线速度。")
    rate=I.required(per_min,"per_min",hi=100000)
    avail=dict(supply or {})
    for name,n in (existing or {}).get("observed_spare",{}).items():
        avail[plan.ref.resolve(name)]=I.required(n,name,allow_zero=True)
    if not isinstance(metered,bool):raise ValueError("metered 应为布尔值。")
    if metered:
        bus["metered_items"]=[l["item"]for l in lanes if not l["fluid"] and l["item"] in avail]
    kw=dict(planet=world,bus=bus,base=limits,belt=next(iter(belts),"transport-belt"),
            researched=I.research(researched),tier=tier,reserve_pct=reserve_pct,supply=avail or None)
    def create(o):
        return fb.design(target,rate,origin=o,**kw)
    def resolve():
        errors=[]
        seen=set()
        for pos in _candidates(lanes,vertical,axis,area,origin,side,near,[12,16,20,24,28,36,48,64]):
            if pos in seen:continue
            seen.add(pos)
            try:d=create(pos)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if not d.get("bus") or not d["validation"]["ok"]:continue
            offsets=[0]
            if origin is None and not any(l["fluid"] for l in lanes):
                a=max(l["from"]for l in lanes)-pos[1 if vertical else 0]
                b=min(l["to"]for l in lanes)-pos[1 if vertical else 0]
                offsets=sorted(range(max(a,-1024),min(b,1024)+1),key=abs)
            for shift in offsets:
                delta=_fit(d,area,lanes,axis,occupied,blocked,shift)
                if delta is None:continue
                pt=pos
                result=d
                if shift:
                    pt=(pos[0],pos[1]+shift)if vertical else (pos[0]+shift,pos[1])
                    if pt in seen:continue
                    seen.add(pt)
                    try:result=create(pt)
                    except ValueError:continue
                    delta=_fit(result,area,lanes,axis,occupied,blocked)
                    if delta is None:continue
                return result,pt,delta,len(seen)
        raise ValueError("未找到符合区域、余量和接入条件的总线位置。"+(errors[-1] if errors and origin is not None else "请核对可改造的 M 格、接口、物流科技和岸上空间。"))
    d,o,changes,attempts=resolve()
    if area:
        d["clear"]=terrain.to_clear(area,d)
    p=d["plan"]
    taps={l['item']:p["input_budget"].get(l["item"],{}).get('recommended',0)for l in d['bus']['lanes'] if l['source']=="existing bus"}
    issues=list(d["validation"]["issues"])
    for k in taps:
        if k not in avail:
            issues.append(I.issue("spare",f"请实测 {k} 总线每分钟可分流余量。","warning",required=taps[k]))
        if not plan.is_fluid(k) and k not in d.get("branch_meters",{}):
            issues.append(I.issue("shared_split",f"{k} 使用普通分流。两路均畅通时各得一半，需核对主干总流量和下游实收。","warning",
                                  required_total_per_min=round(2*taps[k],5)))
    if p["per_min"]+1e-5<rate:
        issues.append(I.issue("rate","已按余量下调产量。","warning",planned=p["per_min"],requested=rate))
    return dict(kind="bus",planet=world,item=target,origin=list(o),attempts=attempts,design=d,changes=changes,
                before_sha256=snapshot,validation=I.validation(issues),total_materials=d["materials"],tap_per_min=taps,
                per_min=p["per_min"],branch_meters=d.get("branch_meters",{}),steps=["核对标出的主线物品、流向与可分流余量。","先铺支线与出料口，接好限流电路和电源，最后只在变更清单指定格放分流器。",
                                              "同时检查原总线下游和新产线的实际吞吐。"])
