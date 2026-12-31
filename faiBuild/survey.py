"""Turn a faiDo view or caller-supplied tile map into a conservative site mask."""
from collections import Counter,deque
import math

import geo
import industry as I
import terrain
import territory
import yard


def _rows(rows):
    if not isinstance(rows,list) or not rows or not isinstance(rows[0],str) or not rows[0]:
        raise ValueError("需要非空的地形行")
    w=len(rows[0])
    if any(not isinstance(r,str) or len(r)!=w for r in rows):
        raise ValueError("地形行宽不一致")
    if w*len(rows)>4000000:
        raise ValueError("区域超过 400 万格，请先选择子区域")
    return w,len(rows)


def _points(layer,origin,size):
    x0,y0=origin
    for j,row in enumerate(layer):
        for i,c in enumerate(row):
            if c not in ".? ":
                yield (x0+i,y0+j),c


def _hazards(view):
    for v in view.get('enemies') or []:
        if isinstance(v,dict):
            yield v['name'],v.get('pos',v.get('position'))
        elif isinstance(v,(list,tuple)):
            if len(v)>=4 and isinstance(v[1],str):
                yield v[0],v[2:4]
            elif len(v)>=3:
                yield v[0],v[1:3]


def _with_opened(view, rows):
    """Only join the player's inserter GUI to the same visible unit in the same tick."""
    inv = view.get("inv")
    if not isinstance(inv, dict):
        return rows
    tick = view.get("tick", view.get("t"))
    detail = inv.get("opened")
    if (type(tick) is not int or inv.get("tick", inv.get("t")) != tick or
            inv.get("surface", view.get("surface")) != view.get("surface") or
            not isinstance(detail, dict) or detail.get("type") != "inserter" or
            type(detail.get("unit")) is not int or not detail.get("pos")):
        return rows
    for i, row in enumerate(rows):
        if (row.get("unit", row.get("unit_number")) != detail["unit"] or
                row.get("name") != detail.get("name") or row.get("pos") != detail["pos"] or
                row.get("ghost") or geo.etype(row.get("name")) != "inserter"):
            continue
        info = {k: detail[k] for k in ("use_filters", "filter_mode", "filters") if k in detail}
        if not info:
            break
        if any(row[k] != v for k, v in info.items() if k in row):
            raise ValueError("同一时刻的机械臂过滤设置相互矛盾，请重新观察。")
        return rows[:i] + [dict(row, **info)] + rows[i+1:]
    return rows


def expand_view(view):
    """Unify detailed and footprint-only entries. A count alone never resolves clipping."""
    if not isinstance(view,dict):raise ValueError("需要现场视野对象。")
    if "views" in view:raise ValueError("组合视野需要先按坐标和观测时间合并。")
    full=view.get("entities")or []
    spill=view.get("entities_extra")or []
    if not isinstance(full,list) or not isinstance(spill,list) or len(full)+len(spill)>150000:
        raise ValueError("实体列表格式或长度无效。")
    count=view.get("entities_total")
    clipped=view.get("truncated")or view.get("entities_truncated")
    if count is not None and (type(count)is not int or count!=len(full)+len(spill)):clipped=True
    if not spill and not clipped and not view.get("inv"):return view
    rows=_with_opened(view,full+[dict(r,summary=True) for r in spill])
    output=dict(view,entities=rows)
    output.pop("entities_extra",None)
    if clipped:output["truncated"]=True
    return output


def cliff_tiles(x,y,box):
    """Intersect the placed, possibly rotated box with each unit tile."""
    if box is None:
        # Older clients only supplied the centre. Protect the local scene
        # until a new observation reports the true extent of the bend.
        return [(a,b)for a in range(math.floor(x-3),math.ceil(x+3))
                     for b in range(math.floor(y-3),math.ceil(y+3))]
    if (not isinstance(box,(list,tuple)) or len(box)!=5 or
            not all(isinstance(n,(int,float)) and math.isfinite(n) for n in box)):
        raise ValueError("无效的悬崖碰撞箱。")
    x1,y1,x2,y2,o=box
    u,v=(x2-x1)/2,(y2-y1)/2
    a,b=(x2+x1)/2,(y2+y1)/2
    if not (0<u<=8 and 0<v<=8 and 0<=o<=1 and abs(x-a)<=8 and abs(y-b)<=8):
        raise ValueError("悬崖范围与坐标不一致。")
    c,s=math.cos(o*math.tau),math.sin(o*math.tau)
    dx,dy=abs(c)*u+abs(s)*v,abs(c)*v+abs(s)*u
    ext=(abs(c)+abs(s))/2
    tiles=[]
    for i in range(math.floor(a-dx+1e-8),math.ceil(a+dx-1e-8)):
        for j in range(math.floor(b-dy+1e-8),math.ceil(b+dy-1e-8)):
            xx,yy=i+.5-a,j+.5-b
            if abs(c*xx+s*yy)<u+ext and abs(c*yy-s*xx)<v+ext:
                tiles.append((i,j))
    return tiles


def footprint(e):
    if not e.get("pos") or e.get("type") in ("character","item-entity","resource"):return []
    x,y=e["pos"]
    if e.get("type")=="cliff":return cliff_tiles(x,y,e.get("cliff_box"))
    return yard.tiles(dict(item=e.get("ghost")or e["name"],x=x,y=y,direction=e.get("dir",0)))


def _combined(view,options,collect=None):
    import fieldmap
    if set(view)&{"grid","rows","entities","entities_extra","tiles","cleared","origin","truncated"}:
        raise ValueError("组合视野不能再指定其他地形或实体。")
    opts={k:view[k]for k in ("bounds","max_age","at_tick","keep_resources","clearance","hazards")if k in view}
    if "hazards" in options and opts.get("hazards"):
        options=dict(options,hazards=list(opts["hazards"])+list(options["hazards"]))
    opts.update(options)
    area=fieldmap.merge(view["views"],**opts,_capture=collect)
    if view.get("surface")and view["surface"]!=area["surface"]:
        raise ValueError("组合视野与指定地表不匹配。")
    return area


def capture(view,**options):
    """Return a terrain mask and matching on-site evidence for inspections."""
    if not isinstance(view,dict):raise ValueError("需要现场观测。")
    if "views" in view:
        merged={}
        area=_combined(view,dict(options,keep_resources=True),merged)
        return area,merged
    live=expand_view(view)
    return from_view(live,**options),live


def rescan(tiles):
    """Return small, deterministic targets for an AI's next ordinary observations."""
    by_chunk={}
    for x,y in tiles:
        by_chunk.setdefault((x//32,y//32),set()).add((x,y))
    result=[]
    for pts in sorted(by_chunk.values(),key=lambda v:(-len(v),min(v)))[:32]:
        a,b,c,d=yard.bounds(pts)
        result.append(dict(bounds=[a,b,c,d],focus=[(a+c)//2,(b+d)//2],tiles=len(pts)))
    return result


def site(view,**opts):
    if isinstance(view,dict)and "views" in view:
        return _combined(view,opts)
    return from_view(view,**opts)


def from_view(view, *, bounds=None, keep_resources=True, hazards=(), clearance=16):
    """Use only visible cells. A walking mask by itself cannot detect belts or shallow oil."""
    if not isinstance(keep_resources,bool):raise ValueError("keep_resources 应为布尔值。")
    view=expand_view(view)
    origin=I.coord(view["origin"])
    grid=view["grid"]
    size=_rows(grid)
    x0,y0=origin
    left,top=x0,y0
    right,bottom=x0+size[0],y0+size[1]
    if bounds is not None:
        if len(bounds)!=4:
            raise ValueError("bounds 需要左、上、右、下四个整数，右下边界不含在内")
        a,b=I.coord(bounds[:2])
        c,d=I.coord(bounds[2:])
        left,top,right,bottom=max(left,a),max(top,b),min(right,c),min(bottom,d)
        if left>=right or top>=bottom:
            raise ValueError("选区在视野之外")
    cells=[list("".join("." if t=="." else "?" if t=="?" else "~" if t=="w" else "#"
                        for t in row[left-x0:right-x0])) for row in grid[top-y0:bottom-y0]]
    def visible(x,y):
        return left<=x<right and top<=y<bottom and cells[y-top][x-left]!="?"
    def mark(x,y,kind):
        if visible(x,y):
            cells[y-top][x-left]=kind
    fluids=Counter()
    if view.get("fluid_grid"):
        if _rows(view["fluid_grid"])!=size:
            raise ValueError("液体层与可见地形尺寸不一致")
        for (x,y),kind in _points(view["fluid_grid"],origin,size):
            if visible(x,y):
                if cells[y-top][x-left] in ".~":
                    mark(x,y,"~")
                fluids[view.get("fluid_legend",{}).get(kind,"unknown")]+=1
    if view.get("ground"):
        if _rows(view["ground"])!=size:
            raise ValueError("地板层与可见地形尺寸不一致")
        kinds=view.get("ground_legend",{})
        for y,row in enumerate(view["ground"],y0):
            for x,c in enumerate(row,x0):
                if not visible(x,y) or cells[y-top][x-left] not in ".~":
                    continue
                name=kinds.get(c,"")
                if name.startswith("oil-ocean-shallow"):
                    mark(x,y,"o")
                elif name.startswith("oil-ocean-deep"):
                    mark(x,y,"D")
                elif name.startswith(("water","deepwater","ammoniacal-ocean","lava")):
                    mark(x,y,"~")
                elif name in ("empty-space","out-of-map"):
                    mark(x,y,"#")
    resource_grid=view.get("resource_grid")
    if keep_resources and resource_grid is not None:
        if _rows(resource_grid)!=size or set("".join(resource_grid))-set(".R?"):
            raise ValueError("矿区层应与视野同尺寸，仅允许 .、R 和 ?")
        for y,row in enumerate(resource_grid,y0):
            for x,tag in enumerate(row,x0):
                if not visible(x,y):continue
                if tag=="?":mark(x,y,"?")
                elif tag=="R" and cells[y-top][x-left]==".":mark(x,y,"R")
    if keep_resources:
        for row in view.get('resources') or []:
            for x,y,*_ in row.get('tiles',[]):
                if visible(x,y) and cells[y-top][x-left]==".":
                    mark(x,y,"R")
    pad_seen=False
    for e in view.get("entities") or []:
        if (e.get("ghost")or e.get("name"))=="cargo-landing-pad":pad_seen=True
        for a,b in footprint(e):
            mark(a,b,"^" if e.get("type")=="cliff" else "R")
    clearance=I.required(clearance,'clearance',hi=2048,integer=True,allow_zero=True)
    danger=[]
    for name,pt in _hazards(view):
        if not pt:
            continue
        x,y=map(math.floor,pt)
        if not (left-clearance<=x<right+clearance and top-clearance<=y<bottom+clearance):
            continue
        danger.append(dict(name=name,tile=[x,y]))
    if danger:
        import fieldmap
        points={tuple(e["tile"])for e in danger}
        if len(points)*min(bottom-top,2*clearance+1)>2_000_000:raise ValueError("区域过大，请分片勘察。")
        fieldmap._hazards(cells,left,top,points,clearance)
    excluded=territory.overlay(cells,left,top,view)
    area=dict(origin=[left,top],rows=["".join(row) for row in cells],
              surface=view.get("surface"),seen_fluids=dict(fluids),observed=danger,
              snapshot_tick=view.get("tick",view.get("t")),hazards=list(hazards))
    if view.get("surface")=="vulcanus":
        area["territory_checked"]=territory.verified(view)
        area["territory"]=excluded
        if not area["territory_checked"]:area["truncated"]=True
    if pad_seen:area["pad_seen"]=True
    if view.get("truncated"):
        area["truncated"]=True
    if keep_resources and any(v.get("count",0)>len(v.get("tiles",[])) for v in view.get("resources") or []):
        if resource_grid is None:
            area["truncated"]=True
        else:
            area["resource_coverage"]="grid"
        area["resource_sample"]=True
    return normalize(area)


def normalize(area):
    """Keep original coordinates and forbid uncharted cells even under a user hint."""
    if not isinstance(area,dict):
        raise ValueError("区域须为地形对象")
    if "cleared" in area:
        if set(area)-{"cleared","surface","access","hazards","inputs","outputs","auto_ports"}:
            raise ValueError("明确的已整备矩形不得覆盖其他观测或地形。")
        bounds=area["cleared"]
        if not isinstance(bounds,(list,tuple)) or len(bounds)!=4:raise ValueError("cleared 应为 [左,上,右,下]。")
        x,y=I.coord(bounds[:2])
        u,v=I.coord(bounds[2:])
        if not 0<u-x<=16384 or not 0<v-y<=16384 or (u-x)*(v-y)>4000000:raise ValueError("整备地块范围无效或过大。")
        area=dict(area)
        del area["cleared"]
        area.update(origin=[x,y],rows=['.'*(u-x)]*(v-y),declared_clear=True)
    if "views" in area:
        merged=_combined(area,{})
        return normalize(dict(merged,**{k:area[k]for k in ("inputs","outputs","auto_ports","access")if k in area}))
    if 'grid' in area and 'rows' not in area:
        area0=from_view(area,hazards=area.get("hazards",()))
        return normalize(dict(area0,**{k:area[k]for k in ("inputs","outputs","auto_ports","access")if k in area}))
    result=dict(area)
    if 'tiles' in area:
        pts={I.coord(q) for q in area['tiles']}
        if not pts:
            raise ValueError("空区域没有可建造地块")
        a,b,c,d=yard.bounds(pts)
        if (c-a)*(d-b)>4000000:
            raise ValueError("离散格跨度过大，请按区域分别规划")
        result.pop("tiles")
        result.update(origin=[a,b],rows=["".join("." if (x,y) in pts else "#" for x in range(a,c)) for y in range(b,d)])
    rows=result["rows"]
    w,h=_rows(rows)
    x0,y0=I.coord(result.get("origin",[0,0]))
    result["origin"]=[x0,y0]
    if result.get("hazards"):
        cells=list(map(list,rows))
        for zone in result["hazards"]:
            if not isinstance(zone,dict):
                raise ValueError("危险区需要 bounds 或 tiles")
            if zone.get('bounds'):
                a,b=I.coord(zone["bounds"][:2])
                c,d=I.coord(zone["bounds"][2:])
                if a>=c or b>=d:
                    raise ValueError("危险区边界无效")
                for j in range(max(y0,b),min(d,y0+h)):
                    for i in range(max(x0,a),min(c,x0+w)):
                        cells[j-y0][i-x0]="!"
            for pt in zone.get("tiles",[]):
                x,y=I.coord(pt)
                if x0<=x<x0+w and y0<=y<y0+h:
                    cells[y-y0][x-x0]="!"
        result["rows"]=["".join(row) for row in cells]
    by_pos=set()
    for kind in ("inputs","outputs"):
        ports=[]
        for q in result.get(kind) or []:
            t=I.coord(q.get("tile"),"接口位置")
            if terrain.zone(result,t) not in terrain.BUILD:
                raise ValueError(f"接口 {t} 不在可建造区域")
            if t in by_pos:
                raise ValueError(f"多个接口占用了同一格 {t}")
            by_pos.add(t)
            d=q.get("dir")
            if isinstance(d,int):
                d=I.DIRNAME.get(d)
            if d is None:
                # Infer the closest exterior direction. Ties are deterministic.
                x,y=t
                d=min(((x-x0,"west"),(x0+w-x-1,"east"),(y-y0,"north"),(y0+h-y-1,"south")))[1]
                if kind=="inputs":
                    d=I.DIRNAME[(I.DIR[d]+8)%16]
            if d not in I.DIR:
                raise ValueError("接口方向须为 north、south、east 或 west")
            name=I.plan.ref.resolve(q["item"])
            if name not in I.ITEMS and not I.plan.is_fluid(name):
                raise ValueError(f"无法识别接口原料 {name}")
            ports.append(dict(q,tile=list(t),dir=d,item=name))
        if ports or kind in result:
            result[kind]=ports
    if result.get("access"):
        import fieldmap
        result=fieldmap.reserve(result,result["access"])
    return result


def analyze(area):
    area=normalize(area)
    cells=terrain.parse(area)
    free=set(cells)
    islands=[]
    while free:
        start=free.pop()
        todo=deque([start])
        group={start}
        while todo:
            x,y=todo.popleft()
            for dx,dy in geo.VEC.values():
                t=(x+dx,y+dy)
                if t in free:
                    free.remove(t)
                    group.add(t)
                    todo.append(t)
        box=yard.bounds(group)
        islands.append(dict(tiles=len(group),bounds=box))
    counts=Counter("".join(area["rows"]))
    islands.sort(key=lambda v:(-v["tiles"],v["bounds"]))
    return dict(free_tiles=len(cells),island_count=len(islands),largest=islands[:12],counts=dict(counts),
                origin=area["origin"],size=[len(area["rows"][0]),len(area["rows"])],
                fluids=area.get("seen_fluids",{}),truncated=bool(area.get("truncated")),
                dangerous=counts["!"],unknown=counts["?"],access_tiles=counts["A"],
                territory=area.get("territory",[]),territory_checked=area.get("territory_checked"),
                service_routes=area.get("service_routes",[]),observations=area.get("observations"))


def check_ports(d,area):
    """Check exact external endpoints after routing or rotation."""
    errors=[]
    for key,kind in (("inputs","input"),("outputs","output")):
        for pin in area.get(key,[]):
            def compatible(p):
                if p["item"]!=pin["item"] or p["kind"]!=kind:
                    return False
                tile=p.get("belt_tile")
                if tile is None:
                    tile=[math.floor(v) for v in (p.get("pipe") or p.get("belt"))]
                if list(tile)!=pin["tile"]:
                    return False
                vec=geo.VEC[I.DIR[pin["dir"]]]
                if "feed_from" in p:
                    f=[math.floor(v) for v in p["feed_from"]]
                    return f==[a+b*(1 if kind=="output" else -1) for a,b in zip(tile,vec)]
                return I.DIR.get(p.get("flow"),p.get("flow"))==I.DIR[pin["dir"]]
            if not any(compatible(p) for p in d.get("ports",[])):
                errors.append(I.issue("port",f"没有按指定位置和流向接入 {pin['item']}。",port=pin))
    return errors


def check_design(d,area):
    """Validate a design that already has absolute world coordinates."""
    issues=check_ports(d,area)
    mask=terrain.parse(area)
    if area.get("truncated"):
        issues.append(I.issue("incomplete","地形快照中实体未列全。"))
    bad={t for e in d.get("place",[]) for t in yard.tiles(e) if t not in mask}
    if bad:
        issues.append(I.issue("site",f"{len(bad)} 格超出可建范围或碰到保留区。",tiles=sorted(bad)[:10]))
    if not d.get("place"):
        issues.append(I.issue("empty","没有可布局的工序。"))
    return issues


def ports_for(area,p,mask,attempt=0):
    """Assign buildable edge tiles, accounting for flow, access and fixed pins."""
    config=area.get("auto_ports")
    if config is True:
        config={}
    if not isinstance(config,dict):
        raise ValueError("auto_ports 需要布尔值或方向配置")
    if not mask:
        raise ValueError("没有供选址的地块")
    spacing=I.required(config.get("spacing",3),"spacing",integer=True,hi=50)
    sides=["west","east","north","south"]
    if attempt:
        sides=["north","south","west","east"] if attempt==1 else ["east","west","south","north"]
    x0,y0=area["origin"]
    w,h=len(area["rows"][0]),len(area["rows"])
    mark=any("I" in row for row in area["rows"])
    entries=terrain.entries(dict(area,inputs=[]),mask)
    exits=terrain.entries(None,mask)
    pins={k:list(area.get(k,[])) for k in ("inputs","outputs")}
    taken=[tuple(q["tile"]) for group in pins.values() for q in group]
    hints={I.plan.ref.resolve(n):I.coord(t)for n,t in config.get("near",{}).items()}
    for key,items,default in (("inputs",sorted(p["base_inputs"],key=lambda n:(-p["base_inputs"][n],n)),sides[0]),
                              ("outputs",[p["target"]],sides[1])):
        free=[n for n in items if not any(v["item"]==n for v in pins[key])]
        prefer=config.get(key,default)
        if prefer not in I.DIR:
            raise ValueError("自动接口方位应为 north、south、east 或 west")
        slots=[]
        for (x,y),inward in (entries if key=="inputs" else exits):
            vx,vy=geo.VEC[inward]
            if not all((x+vx*k,y+vy*k) in mask for k in (1,2)):
                continue
            if (x-vx,y-vy) in mask: continue
            if not mark or key=="outputs":
                # Only boundary approach tiles. An internal lake is not an entrance.
                if x0<=x-vx<x0+w and y0<=y-vy<y0+h: continue
            side=I.DIRNAME[(inward+8)%16]
            if key in config and side!=prefer: continue
            slots.append((x,y,inward,side))
        for i,name in enumerate(free):
            options=[]
            frac=(i+1)/(len(free)+1)
            for x,y,d,side in slots:
                gap=min((abs(x-a)+abs(y-b) for a,b in taken),default=1000)
                if gap<spacing: continue
                hint=hints.get(name)
                if hint is not None:
                    distance=abs(x-hint[0])+abs(y-hint[1])
                else:
                    distance=abs(y-y0-h*frac) if side in ("east","west") else abs(x-x0-w*frac)
                    if side!=prefer: distance+=w+h
                options.append((distance,x,y,d))
            if not options:
                raise ValueError(f"找不到 {name} 的可用边缘接口。")
            _,x,y,d=min(options)
            taken.append((x,y))
            pins[key].append(dict(item=name,tile=[x,y],dir=I.DIRNAME[d if key=="inputs" else (d+8)%16],auto=True))
    return dict(area,**pins)
