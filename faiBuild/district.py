"""Pack several independent production blocks on real islands. Keep external transfers explicit."""
import copy
from collections import Counter,defaultdict
import math

import geo
import industry as I
import orient
import site_grid
import survey
import terrain
import yard


ALLOWED={"line","power","scrap","science","rocket","landing","chemistry","reclaim"}


def _pt(z):
    return tuple(map(math.floor,z))


def _port(p):
    here=_pt(p.get('belt')or p['pipe'])
    if p.get("feed_from"):
        return _pt(p["feed_from"])
    d=I.DIR.get(p.get("flow"))
    if d is None:return here
    sign=-1 if p['kind']=='input'else 1
    return tuple(x+sign*n for x,n in zip(here,geo.VEC[d]))


def _access(p):
    t=_port(p)
    a=_pt(p.get('belt')or p["pipe"])
    if a==t:return {a}
    return {t,(2*t[0]-a[0],2*t[1]-a[1])}


def blocked_ports(d):
    """Check physical clearance for a straight two-tile material connection."""
    cells={t for e in d["place"]for t in yard.tiles(e)}
    reserved=set()
    blocked=[]
    for p in d.get("ports",[]):
        if not (p.get("belt")or p.get("pipe")):continue
        # Fluids only need a single branch pipe. Physical belts should
        # permit the first feeder tile and the source or turn behind it.
        need={_port(p)}if p.get("fluid")else _access(p)
        overlap=need&(cells|reserved)
        if overlap:blocked.append(dict(item=p["item"],kind=p["kind"],tiles=sorted(overlap)))
        reserved.update(need)
    return blocked


def _shape(d):
    cells={t for e in d["place"]for t in yard.tiles(e)}
    access=set()
    for p in d.get("ports",[]):
        access.update(_access(p))
    if d.get('heat_inlets'):
        for x,y in d["heat_inlets"]:
            access.update((x+i,y+j)for i,j in geo.VEC.values()if (x+i,y+j)not in cells)
    return cells,access-cells


def _variants(d):
    cells,access=_shape(d)
    for flow,side in terrain.frames(False):
        f=orient.Frame(flow,side)
        occupied={tuple(f.tile(t)) for t in cells}
        approach={tuple(f.tile(t))for t in access}
        ports=[(p["kind"],p["item"],tuple(f.tile(_port(p))))for p in d.get("ports",[])]
        yield (flow,side,occupied,approach,ports)


def _transform(d,flow,side,offset,key):
    f=orient.Frame(flow,side,offset)
    bp=yard.decode(d['blueprint'])
    # Individual projects use world coordinates in place and relative
    # coordinates in blueprint entities. Align them by a single translation.
    dx,dy=[min(e[k]for e in d['place'])-min(e['position'][k] for e in bp["entities"])for k in ('x','y')]
    def point(x,y):
        a,b=f.point(x+dx,y+dy)
        return dict(x=a,y=b)
    for e in bp['entities']:
        e['position']=point(**e['position'])
        direction=f.dir(e.get('direction',0))
        if direction:e['direction']=direction
        else:e.pop("direction",None)
    for t in bp.get("tiles",[]):
        x,y=f.tile([t["position"]["x"]+dx,t["position"]["y"]+dy])
        t['position']=dict(x=x,y=y)
    cells=copy.deepcopy(d["place"])
    for e in cells:
        e['x'],e['y']=f.point(e["x"],e["y"])
        e['direction']=f.name(e.get("direction","north"))
        if e.get("block"):e["source_block"]=e["block"]
        e["block"]=key
        for prop in ('copper_to',):
            if prop in e:e[prop]=[list(f.point(*t))for t in e[prop]]
        if e.get("circuit")and e["circuit"].get("read_at"):
            e["circuit"]["read_at"]=[list(f.point(*t))for t in e["circuit"]["read_at"]]
    if Counter((e['item'],e["x"],e["y"])for e in cells)!=Counter(
            (e["name"],e["position"]["x"],e["position"]["y"])for e in bp["entities"]):
        raise ValueError("子项目的蓝图与世界坐标不一致。")
    ports=copy.deepcopy(d.get('ports',[]))
    for p in ports:
        if p.get("block"):p["source_block"]=p["block"]
        p["block"]=key
        for k in ("pipe","belt","feed_from"):
            if k in p:p[k]=list(f.point(*p[k]))
        for k in ("flow","lane"):
            if k in p:p[k]=f.name(p[k])
    return cells,ports,bp


def relay_path(start,target,free,limit=2400):
    """Short chains of small poles, preserving access at both ends."""
    import heapq
    # The search budget counts discovered tiles, not expanded nodes.
    # Even a straight 200-tile crossing can discover over 2,400 positions.
    span=math.dist(start,target)
    if limit==2400 and span>75:
        for count in range(math.ceil(span/7.5),math.ceil(span/6)+1):
            line=[tuple(math.floor(a+(b-a)*i/count)+.5 for a,b in zip(start,target))
                  for i in range(1,count)]
            if (all(_pt(p) in free for p in line)
                    and all(math.dist(p,q)<=7.5 for p,q in zip([start]+line,line+[target]))):
                return line
        limit=min(16000,math.ceil(32*span))
    def steps(p):
        return max(0,math.ceil(math.dist(p,target)/7.5)-1)
    prev={start:None}
    dist={start:0}
    queue=[(steps(start),math.dist(start,target),0,start)]
    while queue and len(prev)<limit:
        _,h,count,pt=heapq.heappop(queue)
        if count!=dist[pt]:continue
        if h<=7.5:
            result=[]
            while pt!=start:
                result.append(pt)
                pt=prev[pt]
            return result[::-1]
        x,y=pt
        for i in range(math.ceil(x-8),math.floor(x+7)+1):
            for j in range(math.ceil(y-8),math.floor(y+7)+1):
                if (i,j)not in free:continue
                p=i+.5,j+.5
                if (i+.5-x)**2+(j+.5-y)**2>56.25 or dist.get(p,1e8)<=count+1:continue
                dist[p]=count+1
                prev[p]=pt
                heapq.heappush(queue,(count+1+steps(p),math.dist(p,target),count+1,p))
    return None


def _power(rows,mask,ports,extra_pieces,researched):
    """Prefer direct connections, then add a short copper spine as needed."""
    import tech
    degree=Counter()
    for e in rows:
        p=e["x"],e["y"]
        for t in e.get("copper_to",[]):
            degree[p]+=1
            degree[tuple(t)]+=1
    poles=[e for e in rows if geo.etype(e["item"])=="electric-pole"]
    parent={e["block"]:e["block"]for e in poles}
    def root(k):
        while k!=parent[k]:
            k=parent[k]
        return k
    def add_wire(p,q):
        a=p["x"],p["y"]
        b=q["x"],q["y"]
        assert degree[a]<5 and degree[b]<5 and math.dist(a,b)<=7.5
        p.setdefault("copper_to",[]).append(list(b))
        extra.append((a,b))
        degree[a]+=1
        degree[b]+=1
    links=[]
    candidates=defaultdict(list)
    for i,p in enumerate(poles):
        for j in range(i):
            q=poles[j]
            if p['block']==q['block']:continue
            d=(p["x"]-q["x"])**2+(p["y"]-q["y"])**2
            if d<=7.5**2:links.append((d,i,j))
            elif degree[p['x'],p['y']]<5 and degree[q['x'],q['y']]<5:
                # Keep only nearby terminals per block pair.
                pair=tuple(sorted((p["block"],q["block"])))
                shortlist=candidates[pair]
                if len(shortlist)<5 or d<shortlist[-1][0]:
                    shortlist.append((d,i,j))
                    shortlist.sort()
                    del shortlist[5:]
    extra=[]
    for _,i,j in sorted(links):
        p,q=poles[i],poles[j]
        u,v=root(p["block"]),root(q["block"])
        if u==v or degree[p["x"],p["y"]]>=5 or degree[q["x"],q["y"]]>=5:continue
        parent[v]=u
        add_wire(p,q)
    groups=lambda:len({root(k)for k in parent})
    if groups()>1 and tech.Tech(researched).entity("small-electric-pole"):
        free=mask-{t for e in rows for t in yard.tiles(e)}
        for port in ports:free-=_access(port)
        trials=0
        for _,i,j in sorted(edge for group in candidates.values()for edge in group):
            if groups()==1 or trials>=32:break
            p,q=poles[i],poles[j]
            u,v=root(p["block"]),root(q["block"])
            a,b=(p["x"],p["y"]),(q["x"],q["y"])
            if u==v or degree[a]>=5 or degree[b]>=5:continue
            path=relay_path(a,b,free)
            trials+=1
            if path is None:continue
            prev=p
            for x,y in path:
                pole=dict(item="small-electric-pole",x=x,y=y,direction="north",block="grid")
                free.remove(_pt((x,y)))
                extra_pieces.append(pole)
                rows.append(pole)
                add_wire(prev,pole)
                prev=pole
            add_wire(prev,q)
            parent[v]=u
    return extra,groups()


def _merge(parts,extra,copper):
    bp=dict(item="blueprint",label="faiBuild · 分区生产",version=(2<<48)+(1<<32)+(26<<16),entities=[],wires=[])
    tiles={}
    for part in parts:
        ids={}
        for e in part['entities']:
            number=len(bp['entities'])+1
            ids[e['entity_number']]=number
            bp['entities'].append(dict(e,entity_number=number))
        for a,b,c,d in part.get('wires',[]):
            bp['wires'].append([ids[a],b,ids[c],d])
        for t in part.get('tiles',[]):
            tiles[t['position']['x'],t['position']['y']]=t
    if tiles:bp['tiles']=list(tiles.values())
    for e in extra:
        extra_spec=dict(entity_number=len(bp["entities"])+1,name=e['item'],direction=I.DIR[e["direction"]],
                        position=dict(x=e["x"],y=e["y"]))
        if e.get("type"):extra_spec["type"]=e["type"]
        bp['entities'].append(extra_spec)
    numbers={(e['position']['x'],e['position']['y']):e['entity_number']for e in bp['entities']}
    for a,b in copper:bp['wires'].append([numbers[a],5,numbers[b],5])
    return yard.encode(bp)


def _connected(mask):
    color={}
    for start in sorted(mask):
        if start in color:continue
        number=len(color)+1
        color[start]=number
        todo=[start]
        while todo:
            x,y=todo.pop()
            for dx,dy in geo.VEC.values():
                p=x+dx,y+dy
                if p in mask and p not in color:
                    color[p]=number
                    todo.append(p)
    ids={v:i+1 for i,v in enumerate(sorted(set(color.values())))}
    return {k:ids[v]for k,v in color.items()}


def _bundle(world,goal,line_options,researched,layout,imports,origins):
    """Turn a concrete chain into local blocks. Remote jobs stay explicit."""
    import projects
    cfg=dict(kind="chain",planet=world,goal=goal,line_options=line_options,layout=layout,
             allow_imports=imports,origins=origins)
    if researched is not None:cfg['researched']=researched
    q=projects.plan(cfg)
    if not q["validation"]["ok"]:
        raise ValueError("终端配套方案未通过检查。"+' '.join(v["message"]for v in q["validation"]["issues"]if v["level"]=="error"))
    local=[t for t in q["tasks"]if t["planet"]==world]
    remote=[t for t in q["tasks"]if t["planet"]!=world]
    if any(t["kind"]=="cold"for t in local):
        raise ValueError("低温模块使用供货箱与独立供热，请用 chain 分配热区，或选择带供热的发射区。")
    if any(t["copies"]>1 or t["kind"]not in ALLOWED for t in local):
        if any(t["kind"]=="scrap"for t in local):
            raise ValueError("需要多组废料分拣，不能直接拼接。可分区规划或选择 island 小岛发射方案。")
        raise ValueError("每个本地工序只能有一组独立的物料口。请分区规划并联的大型配套。")
    jobs=[dict(t["request"],id=t["id"])for t in local]
    for job in jobs:
        if job["kind"]=="scrap":job["overflow"]=sorted(job["demand"])
    links=[[t["id"],"final",t["item"]]for t in local if t["kind"]=="line"and t["item"]]
    fields=("orders_by_planet","design_by_planet","resources_by_planet","provided_by_planet","transport",
            "imports_by_planet","imported_machines_by_planet","startup_fluids_by_planet","packs_per_min","freshness")
    summary={f:q[f]for f in fields if q.get(f)}
    summary.update(goal=goal,upstream_plan=cfg,remote_tasks=remote,supply_jobs=[t["request"]for t in remote])
    return jobs,links,summary,q["validation"]["issues"]


def _launch_inputs(ports, details, world):
    """Reconcile the physical end points with the chain's local and imported inputs."""
    import port_budget
    need=Counter()
    for field in ("resources_by_planet","imports_by_planet","provided_by_planet"):
        need.update(details.get(field,{}).get(world,{}))
    by=defaultdict(list)
    for p in ports:
        if p.get("kind")=="input" and not p.get("initial"):
            by[p["item"]].append(p)
    # Launch payloads or manual pilot feeds without rates remain unmetered.
    # In particular a second unstated inlet cannot be given the full budget.
    if not need or need.keys()!=by.keys():return {}
    for name,inputs in by.items():
        if any(p.get("feed_per_min") is None for p in inputs):
            if len(inputs)!=1 or name!="scrap" or inputs[0].get("block")!="sort":return {}
            inputs[0].update(consumer="scrap-recycling",feed_per_min=need[name],
                             net_per_min=need[name],allocation="per_block")
        if any(p["feed_per_min"]<=0 or "consumer" not in p or "net_per_min" not in p for p in inputs):
            return {}
        if abs(sum(p["feed_per_min"] for p in inputs)-need[name])>.00002:return {}
    for name,inputs in by.items():
        shares=port_budget.apportion(1,[p["feed_per_min"] for p in inputs],9)
        for p,share in zip(inputs,shares):
            p["feed_share"]=share
    locations=port_budget.locations(ports)
    for row in locations:row["block"]=ports[row["index"]]["block"]
    return dict(feed_per_min=dict(need),port_feeds=locations)


def design(area,*,planet="fulgora",jobs=None,item=None,per_min=None,links=None,researched=None,spacing=1,layout="rows",
           goal=None,line_options=None,allow_imports=True,origins=None,launch_fit=None):
    if launch_fit is not None:
        import launch_fit as selection
        if any(v is not None for v in (jobs,item,per_min,links,line_options,origins)):
            raise ValueError("launch_fit 与手动分区、连线及产线选项不能同时指定。")
        return selection.choose(_pack,dict(area=area,planet=planet,researched=researched,
                                spacing=spacing,layout=layout,allow_imports=allow_imports),goal,launch_fit)
    return _pack(area,planet=planet,jobs=jobs,item=item,per_min=per_min,links=links,researched=researched,
                 spacing=spacing,layout=layout,goal=goal,line_options=line_options,
                 allow_imports=allow_imports,origins=origins)


def _pack(area,*,planet="fulgora",jobs=None,item=None,per_min=None,links=None,researched=None,spacing=1,layout="rows",
          goal=None,line_options=None,allow_imports=True,origins=None,prepared=None,station_links=False):
    """Reuse verified plans inside one locked request. Never accept a client cache."""
    import projects
    a=survey.normalize(area)
    world=I.world(planet)
    if world=="space-platform":raise ValueError("请使用平台地板与枢纽布局。")
    if a.get("truncated") or (a.get("surface") in I.resources.LOCAL and a["surface"]!=world):
        raise ValueError("现场观测不完整或星球不符。")
    if a.get("inputs")or a.get("outputs")or a.get("auto_ports"):
        raise ValueError("园区选址请用每个分区的 near 坐标。固定端口请在单条产线中设置。")
    if len(a["rows"])*len(a["rows"][0])>200000:raise ValueError("请先把视野切分到 20 万格以内。")
    space=I.required(spacing,'spacing',integer=True,lo=1,hi=12)
    techs=I.research(researched)
    details={}
    chain_issues=[]
    if goal is not None:
        if any(u is not None for u in (jobs,links,item,per_min)):
            raise ValueError("请在 goal 和手动指定分区、连接、物品中选择一种方式。")
        jobs,links,details,chain_issues=_bundle(world,goal,line_options,techs,layout,allow_imports,origins)
    elif line_options is not None or origins is not None or not allow_imports:
        raise ValueError("line_options、origins 和 allow_imports 需要配合 goal 使用。")
    if item:
        if jobs is not None or links is not None or world!="fulgora":raise ValueError("按目标自动配置拆解区只用于雷神星。")
        target=I.plan.ref.resolve(item)
        main=dict(kind="line",planet=world,item=target,per_min=per_min,layout=layout,researched=techs)
        primary=projects.plan(main)
        if not primary["validation"]["ok"]or primary["source_only"]:raise ValueError("目标没有可建造的加工工序。")
        demand=primary["sorted_per_min"]
        if not demand:raise ValueError("本产线不需要废料拆解区，可直接使用 line。")
        jobs=[dict(kind="scrap",id="sort",demand=demand,compact=True),dict(main,id="make")]
        links=[["sort","make",k]for k in demand]
    if not isinstance(jobs,list) or not 1<=len(jobs)<=12:raise ValueError("请指定 1 至 12 个子项目。")
    mask=terrain.parse(a)
    if not mask:raise ValueError("没有可用陆地。")
    islands=_connected(mask)
    wanted=[]
    seen=set()
    plans=[]
    issues=list(chain_issues)
    independent=dict(prepared or {})
    for j,job in enumerate(jobs):
        raw=dict(job)
        name=raw.pop("id",str(j+1))
        if not isinstance(name,str)or not name or name in seen or len(name)>64 or "#"in name:raise ValueError("分区 id 必须唯一。")
        seen.add(name)
        near=raw.pop("near",None)
        hint=I.coord(near) if near is not None else None
        if raw.get('kind')not in ALLOWED or set(raw)&{"area","view","inventory","state","origin","output","flow","survey_options"}:
            raise ValueError("子项目只接受生产、发电、科研、接收站或发射井的独立参数。")
        if "planet" in raw and I.world(raw["planet"])!=world:raise ValueError("园区内的子项目必须在同一星球。")
        if goal is not None and not raw.get("flow"):raw.pop("flow",None)
        raw.update(planet=world,researched=techs)
        lookup=projects.signature(raw)
        if lookup not in independent:independent[lookup]=projects.plan(raw)
        proj=independent[lookup]
        d=proj.get('design')or {}
        if not proj["validation"]["ok"] or not d.get("blueprint"):
            raise ValueError(f"{name} 无法独立施工。请先检查所需的科技、原料和配方。")
        conflicts=blocked_ports(d)
        if conflicts and raw['kind']=='line' and raw.get('layout')!='bus':
            alternative=dict(raw,layout='bus')
            trial=projects.plan(alternative)
            candidate=trial.get("design")or {}
            if trial["validation"]["ok"] and candidate.get("blueprint") and not blocked_ports(candidate):
                raw,proj,d=alternative,trial,candidate
                conflicts=[]
                issues.append(I.issue("access_reroute","局部进出口受阻，已切换为带独立总线的布局。","info",block=name))
        if conflicts:
            issues.append(I.issue("access","没有留出连续的物料接驳位。",block=name,ports=conflicts))
        if raw['kind']=='landing' and any(u['kind']=='landing'for u in plans):
            raise ValueError("每颗星球只能有一个货物着陆舱。")
        # Composite site plans already contain every independent group.
        copies=1 if proj.get('placements') else proj.get('copies',1)
        if len(wanted)+copies>24 or len(d['place'])>10000:raise ValueError("请分批处理超大项目。")
        issues.extend(dict(e,block=name)for e in proj["validation"]["issues"])
        if proj.get('startup_shortfall'):
            issues.append(I.issue("primer","子项目需要先准备启动液。","warning",block=name,amount=proj["startup_shortfall"]))
        fluids=dict(proj.get('surplus_per_min',{}))
        if proj.get('item') and I.plan.is_fluid(proj['item']) and proj.get('per_min'):
            fluids[proj['item']]=proj['per_min']/copies
        for out in d.get("outlet_tanks",[]):
            if out.get('per_min'):fluids.setdefault(out["item"],out["per_min"])
        plans.append(dict(id=name,fluid_outputs=fluids,kind=proj['kind'],request=raw,copies=copies,per_min=proj.get('per_min'),blueprint_sha256=proj.get("blueprint_sha256"),
                          inputs=proj.get("feed_per_min")or proj.get("packs_per_min")or proj.get("input_per_min")or {},
                          sorted_per_min=proj.get("sorted_per_min",{}),outputs=proj.get("streams",[]),notes=proj.get("notes",[]),
                          materials=proj.get("total_materials",{})))
        variants=list(_variants(d))
        for i in range(copies):
            key=name if copies==1 else name+"#"+str(i+1)
            wanted.append((key,hint,variants,d))
    if goal is not None and any(p["id"]=="sort"for p in plans):
        for sub in plans:
            need=sub["sorted_per_min"]
            if sub["id"]=="final":
                need={k:v for k,v in sub["inputs"].items()if k in I.resources.SCRAP and
                      not any(t[1]=="final"and t[2]==k for t in links)}
            links.extend(["sort",sub["id"],k]for k in need)
    if len(links or [])>128:raise ValueError("接入数量过大。")
    keys={v[0]for v in wanted}
    requests=[]
    for src,dst,key in links or []:
        if src not in keys or dst not in keys or src==dst:
            raise ValueError("请为每条连接指定唯一的两个分区。多组并联请分别标明分区 id#1、id#2 等。")
        material=I.plan.ref.resolve(key)
        if world=="aquilo" and I.plan.is_fluid(material) and not station_links:
            raise ValueError("玄冥星的跨区管道需要全程保温，请先拆分工区并核实热源。")
        requests.append((src,dst,material))
    facts=survey.analyze(a)
    network=Counter(k for a,b,_ in requests for k in (a,b))
    related={(src,dst,k)for src,dst,k in requests}
    centre=((min(x for x,y in mask)+max(x for x,y in mask))//2,
            (min(y for x,y in mask)+max(y for x,y in mask))//2)
    def arrange(order,central=False):
        reserved=set()
        placements=[]
        parts=[]
        placed=[]
        ports=[]
        used=set()
        for key,hint,variants,d in order:
            grid=site_grid.Grid(mask,avoid=reserved,occupied=used,margin=space)
            best=None
            for f,s,cells,access,connectors in variants:
                links=[]
                for kind,k,t in connectors:
                    endpoints=[_port(p)for p in ports if p["item"]==k and
                               ((kind,p["kind"])==("input","output")and (p['block'],key,k)in related or
                                (kind,p["kind"])==("output","input")and (key,p['block'],k)in related)]
                    if endpoints:links.append((t,endpoints))
                if hint:links.append((min(cells),[hint]))
                if central and not links:
                    active=[t for _,n,t in connectors if
                              any(n==item and key in (src,dst)for src,dst,item in requests)]
                    if active:
                        # At least one partner remains to be placed. Keep its
                        # interface near the centre, away from narrow rims.
                        links.extend((t,[centre])for t in active for _ in range(3))
                step=2 if any(e["item"]=="cargo-landing-pad" for e in d["place"]) else 1
                test=grid.best(cells,cells|access,links or None,step=step)
                if test is None:continue
                score,pt=test
                if best is None or score<best[0]:best=(score,f,s,pt)
            if not best:return None
            _,f,s,pt=best
            rows,new,bp=_transform(d,f,s,pt,key)
            cells,access=_shape(dict(place=rows,ports=new))
            if not cells<=mask or cells&reserved or access&reserved:return None
            used.update(cells)
            reserved.update(cells|access)
            placements.append(dict(id=key,origin=pt,flow=f,bounds=yard.bounds(cells),tiles=len(cells),
                                   islands=sorted({islands[t] for t in cells})))
            parts.append(bp)
            placed+=rows
            ports+=new
        problems=[]
        import district_links
        edges,ports,extra=district_links.connect(placed,ports,mask,islands,requests,problems,techs,
                                                  {p["id"]:{k:v/p["copies"]for k,v in p["inputs"].items()}
                                                   for p in plans if isinstance(p["inputs"],dict)},
                                                  {p["id"]:p["fluid_outputs"]for p in plans})
        return dict(issues=problems,placement=placements,parts=parts,place=placed+extra,extra=extra,ports=ports,edges=edges)
    ordered=sorted(wanted,key=lambda m:-len(m[2][0][2]))
    answer=None
    tried=set()
    choices=[(sequence,False)for sequence in (ordered,wanted,list(reversed(ordered)),list(reversed(wanted)))]
    if len(requests)>1:
        hub_first=sorted(ordered,key=lambda block:-network[block[0]])
        choices[:0]=[(hub_first,True),(ordered,True)]
    for order,central in choices:
        signature=(central,tuple(x[0]for x in order))
        if signature in tried:continue
        tried.add(signature)
        candidate=arrange(order,central)
        if candidate:
            length=sum(e["tiles"]+3*e["underground_pairs"]for e in candidate['edges'])
            candidate["score"]=(len(candidate["issues"]),length)
            if not answer or candidate["score"]<answer["score"]:answer=candidate
        if answer and not answer['issues'] and (len(requests)<2 or
                answer["score"][1]<=14*len(requests) or len(tried)>=2):break
    reply=dict(kind="district",planet=world,survey=facts,projects=plans,attempts=len(tried),**details)
    if not answer:
        issues.append(I.issue("fit","场地放不下全部设施及进出料接口，请拆分分区、换一块陆地或调整间距。",
                              blocks=[dict(id=k,minimum=d['size'])for k,_,_,d in wanted]))
        return dict(reply,validation=I.validation(issues))
    issues+=answer['issues']
    place=answer['place']
    copper,grids=_power(place,mask,answer["ports"],answer["extra"],techs)
    if world=="fulgora":
        import storm_grid
        extra,protection=storm_grid.cover(place,answer["ports"],mask,techs)
        if protection["off_grid_added"]:
            extension,new_wires=storm_grid.energize(place,answer["ports"],mask,extra,techs)
            copper+=new_wires
            live=storm_grid._network(place+extension)
            protection["off_grid_added"]=sum(not set(yard.tiles(e))&live for e in extra)
            protection["relays"]=len(extension)
            protection["centres"]+=len(extension)
            extra+=extension
        reply["lightning_cover"]=protection
        if protection["uncovered"]:
            issues.append(I.issue("strike_risk","部分建筑或物料口未能确认雷电覆盖，先加装避雷设施或调整工区。",**protection))
        if protection["off_grid_added"]:
            issues.append(I.issue("detached_rod","部分新增避雷设施没有接入电网，请另行检查供电。","warning",count=protection["off_grid_added"]))
        place+=extra
        answer["extra"]+=extra
    if grids>1:
        issues.append(I.issue("grids",f"存在 {grids} 个独立电网，需分别接电。","warning"))
    if any(p['kind']=='input' for p in answer["ports"]):
        issues.append(I.issue("interfaces","请将外部供给接入剩余物料口。只有连接清单中的物流路径已铺设。","warning"))
    blocked=blocked_ports(dict(place=place,ports=answer["ports"]))
    if blocked:issues.append(I.issue("access","排布后外侧接口被遮挡或争用同一接驳位。",ports=blocked))
    for link in answer["edges"]:
        if not link.get("fluid"):continue
        src=next(p for p in plans if p["id"]==link["source"].split("#")[0])
        offer=src["fluid_outputs"].get(link["item"])
        link["supply_per_min"]=offer
        if offer is None or not link["demand_per_min"]:
            issues.append(I.issue("flow_unknown","跨区管路已经接通，还需核对两侧的实际流量。","warning",
                                  source=link["source"],target=link["target"],item=link["item"]))
        elif offer>link["demand_per_min"]+.0001:
            issues.append(I.issue("flow_over","请确认余液去向或允许上游间歇生产，满管会影响共用产线。","warning",
                                  source=link["source"],item=link["item"],excess_per_min=round(offer-link["demand_per_min"],5)))
    checks=I.validation(issues)
    bounds=yard.bounds([t for e in place for t in yard.tiles(e)])
    materials=Counter()
    for p in plans:materials.update(p["materials"])
    materials.update(e["item"]for e in answer["extra"])
    d=dict(blueprint=_merge(answer["parts"],answer["extra"],copper)if checks['ok']else "",place=place if checks['ok']else [],
           ports=answer["ports"]if checks["ok"]else [],size=[bounds[2]-bounds[0],bounds[3]-bounds[1]],
           footprint=bounds,validation=checks,clear=terrain.to_clear(a,dict(place=place)),materials=dict(materials))
    if checks["ok"] and station_links:
        import thermal_links
        if world!="aquilo" or not requests:raise ValueError("站内供热管网只用于玄冥星的联合工区。")
        reply["heat_distribution"]=thermal_links.install(d,a,protect_connections=True)
    if checks["ok"] and (goal or {}).get("kind")=="rocket":
        reply.update(_launch_inputs(d["ports"],details,world))
    return dict(reply,design=d,validation=checks,placements=answer["placement"],connections=answer["edges"],grids=grids,copper=copper,
                total_materials=dict(materials),peak_mw=I.power_draw(place)["peak_mw"],
                steps=["复核每个分区的岛屿、占地和物流接口。","分别接电并预留所有副产物的持续出口，核对跨区连接。","先启动上游，再逐区启用下游并检查库存。"],
                notes=["分区间保留建筑间隔。跨区连接只经过已勘察的连续陆地。按清单复查传送带、管道与地下接口，跨海接驳与未接余料需另行落实。"])
