"""Private one-train shuttle, including dry terminals on both sides of a rail span."""
from collections import Counter
import math
import hashlib

import geo
import industry as I
import rail
import survey
import terrain
import yard


def _dir(v):
    return next(k for k,p in geo.VEC.items()if v==p)


def _rev(d):
    return (d+8)%16


def _terminal(toward,anchor,load,station,planet,item,wagons,belt,arm,fuel,mirror=False,refuel=None):
    # The two stations are related by a half turn. +x is toward the bridge,
    # +y points away from the platform and into the loader apron.
    dx,dy=toward
    span=24+8*(wagons-1)
    forward=_dir(toward)
    sign=-1 if mirror else 1
    south=_dir((-dy*sign,dx*sign))
    north=_rev(south)
    facing=_rev(forward)
    def point(u,v):
        v*=sign
        return [anchor[0]+(u-span)*dx-v*dy,anchor[1]+(u-span)*dy+v*dx]
    entities=[]
    ports=[]
    def add(name,x,y,d=0,**kw):
        a,b=point(x,y)
        entities.append(dict(item=name,x=a,y=b,direction=I.DIRNAME[d],**kw))
    for u in range(0,span,2):
        add('straight-rail',u,0,forward%8)
    add("train-stop",0,-2*sign,facing,station=station,manual_trains_limit=1)
    for j in range(wagons+1):
        add("medium-electric-pole",6.5+7*j,2.5)
    for j in range(wagons):
        x=7.5+7*j
        for i in range(6):
            side=south if load else north
            add(arm,x+i,1.5,side)
            add("steel-chest",x+i,2.5)
            add(arm,x+i,3.5,side)
            add(belt,x+i,4.5,forward if load or i<5 else south)
        line=x if load else x+5
        add(belt,line,5.5,north if load else south)
        ports.append(dict(kind="input"if load else "output",item=item,flow=I.DIRNAME[north if load else south],
                          belt=point(line,5.5),feed_from=point(line,6.5),wagon=j+1))
    if load if refuel is None else refuel:
        for x in (3.5,16.5+7*(wagons-1)):
            add("fast-inserter",x,1.5,south)
            for j in range(3):add(belt,x,2.5+j,north)
            ports.append(dict(kind="input",item=fuel,flow=I.DIRNAME[north],
                              belt=point(x,4.5),feed_from=point(x,5.5),purpose="locomotive"))
    if planet=="fulgora":
        for i in range(5,span,14):
            add("lightning-rod",i+.5,-3.5)
    rolling=[dict(item="locomotive",position=point(3,0),direction=I.DIRNAME[facing]),
             *[dict(item="cargo-wagon",position=point(10+j*7,0),direction=I.DIRNAME[facing]) for j in range(wagons)],
             dict(item="locomotive",position=point(17+7*(wagons-1),0),direction=I.DIRNAME[forward])]
    return entities,ports,rolling


def _access(port):
    # Every solid interface needs room for the receiving tile and one
    # more tile for a straight feed or turn.
    x,y=map(math.floor,port["feed_from"])
    a,b=map(math.floor,port["belt"])
    return ((x,y),(2*x-a,2*y-b))


def _tiles(e):
    if e["item"]=='train-stop':
        return [(e["x"]-i,e["y"]-j)for i in range(2)for j in range(2)]
    return yard.tiles(e)


def _publish(cells,origin,rolling,schedule,label):
    es=[]
    for i,e in enumerate(cells,1):
        row=dict(entity_number=i,name=e["item"],direction=I.DIR[e["direction"]],
                 position=dict(x=e['x']-origin[0],y=e['y']-origin[1]))
        for k in ("station","manual_trains_limit"):
            if k in e:row[k]=e[k]
        es.append(row)
    version=(2<<48)+(1<<32)+(26<<16)
    # Blueprint import preserves the explicitly exported copper links.
    # It does not automatically wire newly revived electric poles.
    poles=[(i,c)for i,c in enumerate(cells,1)if c["item"]=="medium-electric-pole"]
    wires=[]
    for (i,u),(j,v)in zip(poles,poles[1:]):
        if math.hypot(u['x']-v['x'],u['y']-v['y'])<=9:
            wires.append([i,5,j,5])
            u.setdefault('copper_to',[]).append([v['x'],v['y']])
    bp=dict(item="blueprint",label=label,entities=es,version=version,wires=wires)
    ground=yard.encode(bp)
    engines=[]
    for car in rolling:
        x,y=car["position"]
        row=dict(entity_number=len(es)+1,name=car["item"],position=dict(x=x-origin[0],y=y-origin[1]),
                 orientation=I.DIR[car["direction"]]/16)
        es.append(row)
        if car["item"]=="locomotive":
            engines.append(row["entity_number"])
    bp.update(label=label+" · 含列车",schedules=[dict(locomotives=engines,schedule=dict(records=schedule))])
    return ground,yard.encode(bp)


def design(start,end,*,item="scrap",per_min=300,planet="fulgora",wagons=1,area=None,belt="transport-belt",
           arm="bulk-inserter",fuel="solid-fuel",cycle_seconds=180,buffer_min=1,researched=None,search=0,name=None,batch=None,dock_layout="standard",fuel_station="load"):
    """Start and end denote the dry track centres immediately next to the ramps."""
    world=I.world(planet)
    if world in ("space-platform","aquilo"):
        raise ValueError("这套装卸站需要常温地面。玄冥星需单独规划防冻装卸。")
    item=I.plan.ref.resolve(item)
    n=I.required(wagons,"wagons",integer=True,hi=6)
    if arm not in ("bulk-inserter","fast-inserter"):raise ValueError("请选用集装机械臂或高速机械臂。")
    if belt not in I.plan.BELTS:raise ValueError("传送带规格错误。")
    if fuel not in ("solid-fuel","coal","rocket-fuel","nuclear-fuel"):raise ValueError("请选择受支持的机车燃料。")
    if fuel_station not in ("load","drop"):raise ValueError("机车加料站请选择 load 或 drop。")
    if area is not None:area=survey.normalize(area)
    rs=I.research(researched)
    search=I.required(search,"search",integer=True,hi=80,allow_zero=True)
    found=None
    if area and search:
        import rail_sites
        sites=rail_sites.candidates(start,end,area,world,wagons=n,search=search,researched=rs,
                                    variants=(dock_layout,),protected=map(tuple,area.get("unknown_resources",[])),fuel_station=fuel_station)
        match=next(sites,None)
        if not match:
            issues=I.validation([I.issue("terminal","搜索范围内没有能放下车站、装卸接口和桥墩的直线桥位。")])
            return dict(kind="shuttle",planet=world,validation=issues,design=None)
        start,end,_,found=match
        search=0
    bridge=rail.design(start,end,area=area,planet=world,researched=rs,item=item,per_min=per_min,
                       wagons=n,cycle_seconds=cycle_seconds,buffer_min=buffer_min,search=search)
    if not bridge['validation']['ok']:return dict(bridge,kind="shuttle")
    issues=list(bridge['validation']['issues'])
    s=bridge['start']
    e=bridge['end']
    if name is None:
        name="FB-"+hashlib.sha256(str((world,item,s,e)).encode("utf8")).hexdigest()[:7]
    if not isinstance(name,str) or not 1<=len(name)<=60 or any(c in name for c in "[]\r\n\0"):
        raise ValueError("车站名请使用 1 到 60 个字符，避免富文本、换行与控制符。")
    stations=[name+" / LOAD",name+" / DROP"]
    delta=tuple((b>a)-(b<a)for a,b in zip(s,e))
    if dock_layout not in ("standard","load","drop","both"):
        raise ValueError("装卸区翻面选择 standard、load、drop 或 both。")
    es1,inlets,train=_terminal(delta,s,True,stations[0],world,item,n,belt,arm,fuel,dock_layout in ("load","both"),fuel_station=="load")
    es2,outlets,_=_terminal(tuple(-v for v in delta),e,False,stations[1],world,item,n,belt,arm,fuel,dock_layout in ("drop","both"),fuel_station=="drop")
    deck=bridge["design"]
    cells=deck["place"]+es1+es2
    ports=inlets+outlets
    pads=set()
    bad=set()
    for obj in es1+es2:
        for t in _tiles(obj):
            if t in pads:raise ValueError("车站设施重叠。")
            pads.add(t)
            if terrain.zone(area,t)not in terrain.BUILD:bad.add(t)
    for port in ports:
        for t in _access(port):
            if terrain.zone(area,t)not in terrain.BUILD or t in pads:bad.add(t)
    if bad:
        issues.append(I.issue("terminal","车站或装卸接口越界或碰到保留地形，须在两端延长陆地或移动桥位。",tiles=sorted(bad)[:12]))
    delivery=bridge["delivery"]
    line_cap=I.plan.BELTS[belt]*30*n
    quota=delivery["per_train"]
    if batch is not None:
        quota=I.required(batch,"发车下限",integer=True,hi=delivery["per_train"])
        if n!=1:raise ValueError("按数量提前发车需要单车厢，避免多车厢货物分配不均。")
        # Item-count is a departure threshold. The inserters may place
        # additional items before the wagon actually leaves the platform.
        slots=I.ITEMS[item]["stack"]
        minimum=math.ceil(delivery["requested_per_min"]*(delivery["cycle_seconds"]/60+float(buffer_min)))
        delivery.update(depart_at=quota,minimum_buffer=minimum,buffer_slots=math.ceil(minimum/slots),
            max_departure_interval_s=round(quota*60/delivery["requested_per_min"],4),
            trains=math.ceil(delivery["requested_per_min"]*delivery["cycle_seconds"]/(60*quota)-1e-9))
        delivery["capacity_per_min"]=round(quota*delivery["trains"]*60/delivery["cycle_seconds"],5)
    capacity=min(line_cap,quota*60/delivery["cycle_seconds"])
    demand=delivery["requested_per_min"]
    delivery.update(belt_limit_per_min=line_cap,one_train_per_min=round(capacity,4),input_per_wagon=round(demand/n,5))
    if capacity+1e-6<demand:
        issues.append(I.issue("cycle","单列车往返或卸货单侧带宽不足，请增加车厢、提高带速或缩短实测周期。",limit=capacity))
    storage=6*48*I.ITEMS[item]["stack"]*n
    if storage<delivery['minimum_buffer']:
        issues.append(I.issue("buffer","站内缓存不足，需在下游另设仓库。","warning",capacity=storage))
    mat=Counter(deck["materials"])
    mat.update("rail"if c["item"]=="straight-rail"else c["item"]for c in es1+es2)
    total=mat.copy()
    total.update(c['item']for c in train)
    locked=I.validate_technology(total,[],rs)
    if locked:issues.append(I.issue("research","缺少装卸站、机车或车厢科技。",required=locked))
    x,y,a,b=deck["footprint"]
    box=yard.bounds(pads|{(x,y),(a-1,b-1)})
    x,y,a,b=box
    origin=[x-x%2,y-y%2]
    schedule=[dict(station=station,wait_conditions=[dict(type=mode,compare_type='and')])
              for station,mode in zip(stations,('full','empty'))]
    if batch is not None:
        schedule[0]["wait_conditions"]=[dict(type="item_count",compare_type="and",
            condition=dict(first_signal=dict(name=item),comparator="≥",constant=quota))]
    ground,full=_publish(cells,origin,train,schedule,"faiBuild · 跨岛单列往返")
    checks=I.validation(issues)
    clear=set(map(tuple,deck["clear"]))|{t for t in pads if terrain.zone(area,t)=="C"}
    d=dict(place=cells if checks['ok']else [],blueprint=ground if checks["ok"]else "",origin=origin,
           clear=sorted(clear),size=[a-x,b-y],footprint=box,materials=dict(mat),ports=ports if checks["ok"]else [],
           validation=checks)
    depart="满载" if batch is None else f"至少 {quota} 件{item}即发车"
    return dict(kind="shuttle",planet=world,item=item,per_min=demand,design=d,validation=checks,start=s,end=e,site_search=found,
                train=train,stations=stations,schedule=schedule,delivery=delivery,dock_layout=dock_layout,fuel_station=fuel_station,spans=bridge['spans'],buffer_items=storage,
                total_materials=dict(total),with_train_blueprint=full if checks["ok"]else "",
                peak_mw=I.power_draw(es1+es2)['peak_mw'],source_ids=["ea4fb771","90c327bd"],
                steps=["按两岸的站台范围预留陆地，先建高架支柱、坡道与地面轨道。",("给两站分别接电，逐车厢接入装卸带，装货端另接两路机车燃料。"if fuel_station=="load"else"卸货端另接两路机车燃料，出发前给两台机车分别备好首轮燃料。"),
                       f"专线只放一列双头列车，核对两站名称唯一以及装车端{depart}、卸车端清空的往返条件。",
                       "启用自动行车，至少记录三次实际卸货。按实测往返时间修正 cycle_seconds。"],
                notes=["主蓝图用于地面设施，另附含列车和时刻表的整图，二者选一个。站名冲突时请指定 name。",
                       "只支持不与其他列车共用的独立直线，单侧卸料按半条带估算，运量还受装卸机械臂、供电和原料影响。"])
