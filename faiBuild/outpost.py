"""A mine or shoreline connected to production on the same measured surface."""
from collections import Counter
import hashlib
import itertools
import math

import district
import extraction
import geo
import industry as I
import orient
import pipe_segments
import resource_site
import storm_grid
import survey
import terrain
import yard


def tile(port):
    return district._pt(port.get("pipe")or port["belt"])


def footprint(rows):
    return {p for e in rows for p in yard.tiles(e)}


def native(world):
    obj=resource_site.WORLD.get(world,{})
    return {v["products"][0]for v in obj.get("resources",{}).values()}|set(obj.get("tiles",{}).values())


def positions(d,area,mask,anchor,flow,targets):
    """Rank translations on observed land. Do not move a caller's fixed corner."""
    left,top=area["origin"]
    right,bottom=left+len(area["rows"][0]),top+len(area["rows"])
    results=[]
    if not mask:return
    for f,s,covered,access,_ in district._variants(d):
        if flow and f!=flow:continue
        if anchor and not flow and f!="south":continue
        frame=orient.Frame(f,s)
        all_tiles=covered|access
        x0,y0,x1,y1=yard.bounds(all_tiles)
        bx,by,_,_=yard.bounds(covered)
        pins=[]
        for p in d["ports"]:
            if p["kind"]!="input"or p["item"]not in targets:continue
            u,v=frame.tile(district._port(p))
            points=targets[p["item"]]
            pins.append((u,v,*points))
        must=None
        for group,kind in (("inputs","input"),("outputs","output")):
            for pin in area.get(group,[]):
                wants=[]
                for p in d["ports"]:
                    if p["kind"]!=kind or p["item"]!=pin["item"]:continue
                    i,j=frame.tile(tile(p))
                    wants.append((pin["tile"][0]-i,pin["tile"][1]-j))
                if wants:must=set(wants) if must is None else must.intersection(wants)
        if anchor:
            candidates=[(anchor[0]-bx,anchor[1]-by)]
        elif must is not None:
            candidates=sorted(must)
        else:
            cols=right-left-(x1-x0)+1
            height=bottom-top-(y1-y0)+1
            stride=max(1,math.ceil(math.sqrt(max(0,cols*height)/3600)))
            xs=range(left-x0,right-x1+1,stride)
            ys=range(top-y0,bottom-y1+1,stride)
            candidates=itertools.product(xs,ys)
        border=sorted(all_tiles,key=lambda p:(p[1],p[0]))
        if not border:continue
        test=border[::max(1,len(border)//18)]
        for x,y in candidates:
            if must is not None and (x,y)not in must:continue
            if any((i+x,j+y)not in mask for i,j in test):continue
            cost=sum(math.hypot(x+u-tx,y+v-ty)for u,v,tx,ty in pins)
            centre=abs(2*x+x0+x1-left-right)+abs(2*y+y0+y1-top-bottom)
            results.append((cost,centre,f,s,x,y))
    found=0
    cache={}
    for _,__,f,s,x,y in sorted(results):
        if f not in cache:
            cells,gaps=district._shape(d)
            frame=orient.Frame(f,s)
            cache[f]=sorted(tuple(frame.tile(p))for p in cells|gaps)
        if not all((u+x,v+y)in mask for u,v in cache[f]):continue
        cells,ports,bp=district._transform(d,f,s,(x,y),"factory")
        if survey.check_ports({"ports":ports},area):continue
        yield cells,ports,bp,dict(flow=f,side=s,shift=[x,y],anchor=yard.bounds(footprint(cells))[:2])
        found+=1
        if found>=10:return


def pipe_clearance(rows):
    """Potential openings on the *outside* of every existing fluidbox."""
    avoid=set()
    for e in rows:
        name=e["item"]
        d=I.DIR[e["direction"]]
        w,h=geo.size(name,d)
        x,y=round(e["x"]-w/2),round(e["y"]-h/2)
        if name in pipe_segments.PASSIVE:
            for t,v in pipe_segments.openings(dict(name=name,d=d,tx=x,ty=y)):
                avoid.add(extraction.step(t,v))
        else:
            for q in geo.fluid_conns(name,d):
                avoid.add(extraction.step((x+q["col"],y+q["row"]),q["side"]))
    return avoid


def exclude(area,reserved,target):
    rows=list(map(list,area["rows"]))
    x0,y0=area["origin"]
    for x,y in reserved:
        if (x,y)==target:continue
        i,j=x-x0,y-y0
        if 0<=i<len(rows[0])and 0<=j<len(rows)and rows[j][i]in terrain.BUILD:
            rows[j][i]="R"
    result={k:v for k,v in area.items()if k not in ("inputs","outputs","access")}
    return dict(result,rows=["".join(line)for line in rows])


def buried_ok(rows):
    """Reject an underground pipe that intercepts any existing pair."""
    from types import SimpleNamespace
    ends=[]
    for e in rows:
        if e["item"]!="pipe-to-ground":continue
        x,y=yard.tiles(e)[0]
        ends.append(dict(name=e["item"],tx=x,ty=y,d=I.DIR[e["direction"]]))
    b=SimpleNamespace(ents=ends,occ={(v["tx"],v["ty"]):i for i,v in enumerate(ends)})
    for i in range(len(ends)):
        j=pipe_segments.buried_partner(b,i)
        if j is None or pipe_segments.buried_partner(b,j)!=i:return False
    return True


def buried_options(area,rows,reserved,dest,direction,block):
    """Extend an enclosed fluid inlet under other headers, with a free outside end."""
    back=extraction.OPPOSITE[direction]
    free=terrain.parse(area)-reserved
    free.difference_update(resource_site.readings(area))
    free.difference_update(tuple(p)for p in area.get("unknown_resources",[]))
    if dest not in free:return
    def mouth(p,d):
        return dict(item="pipe-to-ground",x=p[0]+.5,y=p[1]+.5,direction=I.DIRNAME[d],block=block,duty="source_link")
    for n in range(2,pipe_segments.PTG_MAX+1):
        far=extraction.step(dest,back,n)
        target=extraction.step(far,back)
        if far not in free or target not in free:continue
        pair=[mouth(dest,direction),mouth(far,back)]
        if buried_ok(rows+pair):
            yield pair,far,target


def _feed(a,options,rows,reserved,dest,direction,block,fluid):
    try:return extraction.design(area=a,**options),[],None
    except ValueError as error:
        if not fluid:raise
        failure=str(error)
    for pair,far,target in buried_options(a,rows,reserved,dest,direction,block):
        trial=exclude(a,{dest},far)
        trial["outputs"]=[dict(a["outputs"][0],tile=list(target))]
        try:answer=extraction.design(area=trial,**options)
        except ValueError:continue
        if not buried_ok(rows+pair+answer["design"]["place"]):continue
        if not answer["extraction"]["horizon_ok"]:continue
        return answer,pair,(target,far)
    raise ValueError(failure)


def attach(p,index,rows,ports,world,area,selected,previous,*,research,bonus,horizon,machines,reserve_policy="conservative"):
    name=p["item"]
    at=tile(p)
    dest=district._port(p)
    direction=next((d for d in geo.VEC if extraction.step(dest,d)==at),None)
    if direction is None:raise ValueError(f"{name} 入口没有紧邻的接驳位置。")
    qty=p.get("feed_per_min")
    if not qty or qty<=0:raise ValueError(f"{name} 缺少分口流量预算。")
    reserved=footprint(rows)
    for j,q in enumerate(ports):
        if j!=index and j not in selected:
            service=district._access(q)
            reserved.update(service)
            if p.get("fluid") and q.get("fluid"):
                # A free service tile is insufficient for pipes. A consumer
                # attaching to it must not side-connect to another fluid.
                for t in service:
                    reserved.update(extraction.step(t,d)for d in geo.VEC)
    if p.get("fluid"):
        reserved.update(pipe_clearance(rows)-{dest})
    for e in rows:
        if geo.etype(e["item"])=="inserter":
            reserved.update(geo.inserter_ends(dict(n=e["item"],d=I.DIR[e["direction"]],x=e["x"],y=e["y"])))
    if dest in reserved:raise ValueError(f"{name} 接驳位已被占用。")
    a=exclude(area,reserved,at)
    a["working_drills"]=list(area.get("working_drills",[]))+previous
    a["outputs"]=[dict(item=name,dir=I.DIRNAME[direction],tile=list(dest))]
    mode,_=resource_site.source(world,name)
    block="source_"+str(index)
    options=dict(planet=world,item=name,per_min=qty,horizon_min=horizon,reserve_policy=reserve_policy,
        productivity_pct=0 if mode=="shore"else bonus,researched=research,machine=machines.get(name))
    q,pair,extended=_feed(a,options,rows,reserved,dest,direction,block,p.get("fluid"))
    s=q["extraction"]
    if not s["capacity_ok"]:raise ValueError(f"{name} 采集能力只有 {s['peak_per_min']:g}/分，入口需求 {qty:g}/分。")
    if not s["horizon_ok"]:
        msg=f"{name} 矿格储量或井口期末流量不足以保障 {horizon:g} 分钟。"
        if s.get("expected_min",0)>=horizon and not s.get("conservative_ok"):
            msg+=f"平均消耗估计 {s['expected_min']:g} 分钟，保守 {s['full_speed_min']:g} 分钟。如允许按平均值估算，可指定 reserve_policy=expected 并安排复查。"
        raise ValueError(msg)
    d=q["design"]
    cells,exits,bp=district._transform(d,"south","east",(0,0),block)
    if footprint(cells)&footprint(rows):raise ValueError("采集设施与已布置的工区重叠。")
    out=next(u for u in exits if u["kind"]=="output")
    end,join=extended if pair else (dest,at)
    if tile(out)!=end or district._port(out)!=join:raise ValueError(f"{name} 未能按指定方向接入生产区。")
    for e in pair:
        cells.append(e)
        bp["entities"].append(dict(name=e["item"],entity_number=len(bp["entities"])+1,direction=I.DIR[e["direction"]],
                                  position=dict(x=e["x"],y=e["y"])))
    if p.get("fluid"):
        if max(d["size"])>300:raise ValueError("管网过长，需增加中继泵或就近采集。")
    else:
        receiving=next(e for e in rows if at in yard.tiles(e))
        speed=next((n for k,n in I.plan.BELTS.items() if k.replace("transport-belt","")==
                    receiving["item"].replace("transport-belt","").replace("underground-belt","")),None)
        if speed is None:raise ValueError(f"{name} 必须接传送带或地下带入口。")
        full=I.DIR[receiving["direction"]]==direction
        if qty>speed*(60 if full else 30)+1e-6:raise ValueError(f"{name} 入厂首格带宽不足。")
    link=dict(source=block,item=name,consumer=p.get("source_block")or "factory",fluid=bool(p.get("fluid")),
        route_end=list(dest),factory_inlet=list(at),flow=I.DIRNAME[direction],
        demand_per_min=qty,peak_per_min=s["peak_per_min"],horizon_per_min=s["horizon_per_min"],
        machine=s["machine"],count=s["machine_count"],outlet_index=index,field=s,site=d["source_site"],
        source_sha256=hashlib.sha256(d["blueprint"].encode("ascii")).hexdigest())
    if pair:
        link["underground"]=dict(ends=[list(dest),list(join)],field_pipe=list(end))
    for v in s["drills"]:
        if mode!="shore":previous.append([*v["tile"],resource_site.MACHINES[s["machine"]]["radius"]])
    return cells,[u for u in exits if u["kind"]=="input"],bp,link,q["feed_per_min"]


def build(parent,area,world,mask,location,indices,opts):
    rows,ports,base,pose=location
    factory_count=len(rows)
    parts=[base]
    selected=set()
    extra=[]
    upstream=Counter()
    connections=[]
    previous=[]
    more=[]
    for i in indices:
        cells,ins,bp,edge,feed=attach(ports[i],i,rows,ports+more,world,area,selected,previous,**opts)
        selected.add(i)
        rows.extend(cells)
        parts.append(bp)
        connections.append(edge)
        upstream.update(feed)
        more.extend(ins)
    ports=[p for j,p in enumerate(ports)if j not in selected]+more
    for p in ports:
        if p["kind"]=="input"and not p.get("initial") and p.get("block")=="factory":
            upstream[p["item"]]+=p.get("feed_per_min",0)
    for p in more:
        p["feed_per_min"]=next(c["count"]*60*resource_site.MACHINES[c["machine"]]["speed"]/2
                                 for c in connections if c["source"]==p["block"])
    if district.blocked_ports(dict(place=rows,ports=ports)):raise ValueError("独立出料或外接原料口受阻。")
    # Recheck the final openings including any pipe-to-ground endpoint.
    mining_pipes=pipe_clearance(rows[factory_count:])
    for p in ports:
        if p.get("fluid") and not mining_pipes.isdisjoint(district._access(p)):
            raise ValueError("采集管网可能接入其他液体的图外接口，请留出独立接驳空间。")
    wires,grids=district._power(rows,mask,ports,extra,opts["research"])
    if grids>1:raise ValueError("采集区和生产区之间没有可用的接电通道。")
    lightning=None
    if world=="fulgora":
        added,lightning=storm_grid.cover(rows,ports,mask,opts["research"])
        if lightning["uncovered"]:raise ValueError("请为雷电覆盖留下更多面积。")
        rows.extend(added)
        extra.extend(added)
    issues=[]
    area_check=survey.check_ports(dict(ports=ports),area)
    if area_check:raise ValueError(area_check[0]["message"])
    costs=I.count_materials(rows)
    locks=I.validate_technology(costs,[],opts["research"])
    if locks:raise ValueError("尚未解锁 "+"、".join(locks))
    box=yard.bounds(footprint(rows))
    x,y,r,b=box
    if max(r-x,b-y)>315 and any(v["fluid"]for v in connections):
        raise ValueError("请把井口或岸泵布置得更近，当前工区可能超过管网跨度。")
    design=dict(blueprint=district._merge(parts,extra,wires),place=rows,ports=ports,materials=costs,
                footprint=box,size=[r-x,b-y],clear=terrain.to_clear(area,dict(place=rows)),
                source_sites=[c["site"] for c in connections],notes=[])
    powered=parent["kind"]=="powered"
    heat=None
    if world=="aquilo":
        import polar_field
        if powered and parent.get("mode")not in ("tower","fission"):
            raise ValueError("玄冥星一体化矿区请使用供热塔或裂变电站。")
        heat=polar_field.prepare(design,area,mask,powered)
        if not powered:issues.append(I.issue("heat_external","需要外部热源，接通每个热管入口，图外收货和补料设备也要保温。","warning"))
    power=I.power_draw(rows)
    power["field_mw"]=I.power_draw(rows[factory_count:])["peak_mw"]
    bootstrap=None
    if powered:
        stock=parent["bootstrap"]
        generation=parent["electricity"]
        if generation["net_mw"]is None:raise ValueError("请先按雷暴间歇验证采集区的储能预算。")
        need=round(generation["production_mw"]+generation["extra_mw"]+power["field_mw"],6)
        rated=round(need*(1+generation["reserve_pct"]/100),6)
        net=generation["net_mw"]
        initial=dict(stock["initial_items"])
        if parent["mode"]=="boiler":
            fuel=next(iter(stock["plant_stock"]))
            # Enough stock for the first minute while belts fill. The
            # steam engine must bootstrap the miner feeding its own boiler.
            first=sum(c["demand_per_min"]for c in connections if c["consumer"].startswith("plant")and c["item"]==fuel)
            if first:initial[fuel]=max(initial.get(fuel,0),math.ceil(first))
        bootstrap=dict(stock,initial_items=initial,plant_stock={k:initial[k]for k in stock["plant_stock"]})
        if heat:
            net=polar_field.power_budget(parent,heat,bootstrap,I.power_draw(rows[factory_count:]))
        if rated>net+1e-6:raise ValueError("机组余量不足以同时带动采集设备和生产，请提高电站规模。")
        power.update(load_mw=need,net_mw=net,required_mw=rated,
                     surplus_mw=round(net-need,6),reserve_pct=generation["reserve_pct"])
    for z in parent["validation"]["issues"]:
        if z["code"]not in ("interfaces","trial_rate","cold_start_delivery","grids"):
            issues.append(z)
    if any(v["level"]=="error"for v in issues):raise ValueError("生产区本身未通过检查。")
    for link in connections:
        f=link["field"]
        if f.get("expected_only"):
            issues.append(I.issue("estimated_reserve",f"{link['item']} 按平均消耗估算 {f['expected_min']:g} 分钟，保守口径仅 {f['full_speed_min']:g} 分钟，请留出接替时间。","warning"))
    if upstream:issues.append(I.issue("external_ports","剩余物料单独接入，不能计作现场自产。","warning"))
    if lightning and lightning["off_grid_added"]:issues.append(I.issue("detached_rod","新增避雷设施需复核接电。","warning"))
    checks=I.validation(issues)
    design["validation"]=checks
    return dict(design=design,connections=connections,grids=grids,lightning_cover=lightning,pose=pose,heat_distribution=heat,
                bootstrap=bootstrap,feed_per_min=dict(upstream),electricity=power,validation=checks)

def design(*,area,planet,plant,anchor=None,flow=None,sources=None,machines=None,researched=None,
           horizon_min=60,productivity_pct=0,reserve_policy="conservative"):
    """Plan and export one complete physical outpost. No virtual transfers."""
    import projects
    if planet not in resource_site.WORLD:raise ValueError("请选择有已知矿床或岸线的行星。")
    if not isinstance(plant,dict)or plant.get("kind")not in ("line","reclaim","powered","chemistry"):
        raise ValueError("plant 请选择 line、reclaim、powered 或 chemistry。")
    if set(plant)&{"area","view","inventory","researched","output","state","origin"}:
        raise ValueError("请在主请求中设置区域、科技、库存和落点。")
    if I.world(plant.get("planet",planet))!=planet:raise ValueError("生产区和矿床需要位于同一星球。")
    if anchor is not None:anchor=I.coord(anchor,"生产区左上角")
    h=I.required(horizon_min,"保障时长",hi=1000000)
    bonus=I.required(productivity_pct,"采矿产能加成",hi=100000,allow_zero=True)
    request=dict(plant,planet=planet)
    if researched is not None:request["researched"]=researched
    parent=projects.plan(request)
    d=parent.get("design")
    if (not parent["validation"]["ok"] or not d or not d.get("blueprint")or
        parent["kind"]!=plant["kind"] or parent.get("copies",1)!=1 or parent.get("first_fill")):
        raise ValueError("请先选定一组能独立建造、未配置图外首次备料的生产区。")
    if parent.get("startup_fluids_by_planet")or (parent.get("startup")or{}).get("design"):
        raise ValueError("需要单独布置预充工序，请先核对启动管路。")
    ports=d["ports"]
    inputs={j:p for j,p in enumerate(ports) if p["kind"]=="input" and not p.get("initial")}
    if any(not p.get("feed_per_min") for p in inputs.values()):
        raise ValueError("生产区存在未经分口核算的入口。")
    legal=native(planet)&{p["item"]for p in inputs.values()}
    if sources is None:sources=legal
    elif isinstance(sources,list) and all(isinstance(v,str) for v in sources):
        sources={I.plan.ref.resolve(v)for v in sources}
    else:raise ValueError("sources 应为采集物料名列表。")
    if not sources or sources-legal:raise ValueError("所选本地采集物料与该生产区的直接入口不匹配。")
    machines={} if machines is None else machines
    if not isinstance(machines,dict)or machines.keys()-sources:raise ValueError("machines 只能为已选的采集物料指定设备。")
    selected=[j for j,p in inputs.items()if p["item"]in sources]
    if len(selected)>12:raise ValueError("请按独立采集区拆分超过 12 个入口的生产任务。")
    mask=terrain.parse(area)
    targets={}
    for name in sorted(sources):
        _,_,land,patch,_,_=resource_site.split(area,planet,name)
        targets[name]=tuple(sum(pt[i]for pt in patch)/len(patch)for i in (0,1))
        mask.intersection_update(land)
    mask.difference_update(resource_site.readings(area))
    if not mask:raise ValueError("没有可独立容纳工厂的陆地。")
    opts=dict(research=researched,bonus=bonus,horizon=h,machines=machines,reserve_policy=reserve_policy)
    failures=[]
    first=sorted(selected,key=lambda j:(not bool(inputs[j].get("fluid")),-inputs[j]["feed_per_min"],j))
    orders=[first]
    for shift in range(1,min(3,len(first))):orders.append(first[shift:]+first[:shift])
    for loc in positions(d,area,mask,anchor,flow,targets):
        for order in orders:
            import copy
            try:answer=build(parent,area,planet,mask,copy.deepcopy(loc),order,opts)
            except ValueError as error:
                failures.append(str(error))
                continue
            links=answer["connections"]
            steps=["先核对生产区落点和每片矿床的余量，复查岸线和全部出口。"]
            if any(e["field"].get("expected_only")for e in links):
                steps.append("按大型矿机平均消耗估算时长，保守时长前复核各台矿机余量并准备接替。")
            if answer["heat_distribution"]:
                steps.append("先铺地板。在井区与工厂之间接好热管，保护氨海取液口。逐段复查温度、供电以及外部接货端的防冻。")
                if answer["bootstrap"]:
                    if parent.get("local_water"):
                        answer["local_water"]=parent["local_water"]
                        steps.append("启动外电先供取液口和制水区，持续排空氨。确认融冰水到达换热器、蒸汽发电稳定后才切断启动电源。")
                    else:steps.append("核对独立的发电用水、启动储备和供热燃料。预热期保持供水和补充燃料，最远端解冻后再逐步加负载。")
                else:steps.append("外接电网，在全部标记入口接入热源，按整座工区负荷核算持续供热。")
            elif answer["bootstrap"]:
                steps.append("电站先手动加入首批燃料，等供电稳定后再启用生产。确认第一批自产燃料能及时补入。")
            else:steps.append("把全部采集和生产设备接入电网，按总负载预留供电。")
            if answer["feed_per_min"]:steps.append("按剩余的外供入口接料。")
            steps+=["按连接清单逐个检查矿机出带和泵口，核对成品及余料去向。","只统计成品出口，结合采矿消耗、设备运行状态及库存复查达产。"]
            identity=dict(planet=planet,plant_sha256=parent["blueprint_sha256"],goal=parent["per_min"],
                links=[(e["field"]["signature"],e["demand_per_min"],e["factory_inlet"])for e in links],
                feed=answer["feed_per_min"],power=answer["electricity"],bootstrap=answer["bootstrap"])
            imports={k:v for k,v in answer["feed_per_min"].items() if I.source(planet,k,v,researched)["kind"]=="import"}
            return dict(answer,imports_per_min=imports,kind="outpost",planet=planet,item=parent["item"],per_min=parent["per_min"],
                requested_per_min=parent.get("requested_per_min")or parent["per_min"],plant=plant,mode=parent.get("mode"),
                plant_sha256=parent["blueprint_sha256"],field_signature=projects.signature(identity),horizon_min=h,reserve_policy=reserve_policy,
                productivity_pct=bonus,steps=steps,imported_machines=parent.get("imported_machines",{}),
                connected_per_min=dict(Counter({k:sum(p["demand_per_min"]for p in links if p["item"]==k) for k in sorted(sources)})),
                upstream={k:I.source(planet,k,v,researched)for k,v in answer["feed_per_min"].items()})
    reasons=list(dict.fromkeys(failures))
    detail=" ".join(reasons[:3])if reasons else "生产设备和进出料通道放不进可见空地。"
    raise ValueError("无法把采集区接到生产区。"+detail)
