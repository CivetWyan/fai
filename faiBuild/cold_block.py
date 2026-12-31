"""An island-scale Aquilo factory. Bots carry solids within one network, fluids use physical pipe networks."""
from collections import Counter
import math
import random

import cold_balance as C
from cold_pipes import FitError,Network,heat,ports
import geo
import industry as I
import layout
import orient
import plan
import yard

ROOTS=((-2,2),(2,2),(0,0),(0,4))
FIRE=350
ICE_BUFFER=120


def _filter(item,n,op):
    return dict(first_signal={"type":"item","name":item},comparator=op,constant=n)


def _request(goods):
    filters=[dict(index=j+1,name=k,quality="normal",comparator="=",count=v)for j,(k,v)in enumerate(sorted(goods.items()))]
    return dict(sections=[dict(index=1,filters=filters)],trash_not_requested=True)


def _core(b,imports,ice_needed):
    b.add("roboport",-2,-4)
    b.add("heating-tower",-1,1)
    for t in ROOTS:b.add("heat-pipe",*t)
    b.add("requester-chest",-3,1,want={"solid-fuel":32},starting_fuel=True)
    b.add("fast-inserter",-2,1,12,override_stack_size=1,
          circuit=dict(read=[0,2],wire="red",enable_if=["signal-T","<",FIRE]))
    if ice_needed:
        # When demand for ice exceeds normal ammonia use, make additional
        # tower fuel. This input closes again once the ice buffer is restored.
        b.add("requester-chest",3,1,want={"solid-fuel":24})
        b.add("fast-inserter",2,1,4,override_stack_size=1,logistic=_filter("ice",80,"<"))
    for x,item in zip((-3,-2,-1,0,1,2,3),sorted(imports)):
        b.add("passive-provider-chest",x,-5,supplies=item)
    if len(imports)>7:raise FitError("需增加进口接收箱。")


def _overflow(b,x,y,clear=False):
    # Remove excess locally. Hauling the ice to a remote disposal chest can
    # saturate Aquilo's charging pads before the main consumers are supplied.
    gap=2 if clear else 1
    b.add("long-handed-inserter"if clear else "bulk-inserter",x,y+gap,0,circuit=dict(read=[x,y],enable_if=["ice",">",ICE_BUFFER]))
    b.add("recycler",x,y+2*gap,4)
    b.add("recycler",x+4,y+2*gap,12)


def _platform(b,x,y,stubs,vertical,side):
    """Take a 50-ice batch straight from the separator, without flights."""
    dx,dy,d=(0,-1,8)if vertical else(1,0,12)
    gap=2 if vertical else 1
    tx,ty=x+(1+2*gap)*dx-1,y+(1+2*gap)*dy-1
    m="assembling-machine-3"
    b.add(m,tx,ty,side,recipe="ice-platform")
    b.add("long-handed-inserter" if vertical else "bulk-inserter",x+gap*dx,y+gap*dy,d)
    b.add("bulk-inserter",x+(3+2*gap)*dx,y+(3+2*gap)*dy,d)
    b.add("passive-provider-chest",x+(4+2*gap)*dx,y+(4+2*gap)*dy,provides="ice-platform")
    stubs.extend(ports("ice-platform",m,tx,ty,side))


def _machine(b,c,x,y,d,stubs,target):
    r,m=c["recipe"],c["machine"]
    w,h=geo.size(m,d)
    x,y=x-w//2,y-h//2
    b.add(m,x,y,d,recipe=r if geo.etype(m)!="furnace" else None)
    inputs={e["name"]:e["amount"] for e in plan.R[r]["ingredients"]if e["type"]=="item"}
    outputs=[e["name"]for e in plan.R[r]["results"]if e["type"]=="item"]
    if inputs:
        row=y+h//2 if m!="electromagnetic-plant" else y
        stock={n:max(8,min(3*I.ITEMS[n]["stack"],max(3*v,math.ceil(c["machine_crafts_per_min"]*v/3))))
               for n,v in inputs.items()}
        b.add("requester-chest",x-2,row,want=stock)
        arm=b.add("bulk-inserter",x-1,row,12)
    if outputs:
        assert len(outputs)==1
        item=outputs[0]
        row=y+h//2 if m!="electromagnetic-plant" else y+h-1
        b.add("bulk-inserter",x+w,row,12)
        slots=12 if item=="ice" else 3 if item=="solid-fuel"else 2
        b.add("passive-provider-chest",x+w+1,row,bar=None if item==target else slots,provides=item)
        if item=="ice":_overflow(b,x+w+1,row,target=="ice-platform")
    for name,t in ports(r,m,x,y,d):
        if r==C.SYNTH and name=="fluoroketone-hot":
            # One 25k tank keeps the return header open. At 1k stop the
            # makeup ingredients, leaving capacity for all in-flight returns.
            xp,yp=t
            assert d in (0,8)
            tx,ty=(xp,yp-2)if d==0 else(xp-2,yp)
            b.add("storage-tank",tx,ty,4)
            b.sealed.update(((tx-1,ty+2),(tx+3,ty)))
            t=(tx+2,ty-1)if d==0 else(tx,ty+3)
            b.ents[arm]['circuit']=dict(read=[tx,ty],enable_if=[name,"<",1000],wire="green")
        stubs.append((name,t))


def _parts(balance):
    cells=[s for s in balance["stages"]for _ in range(s["machines"])]
    if len(cells)>19:raise FitError("工区设备数量超出单座机器人网络。")
    return cells


def _arrange(parts,attempt):
    # Keep the high-volume ammonia and heat loads close to the centre.
    edge=[(1,0),(1,-1),(1,1)]
    sep=sum(1 for p in parts if p['recipe']==C.SEPARATE)
    if sep>len(edge):raise FitError("分离设备超过本地回收占地。")
    slots=[(-1,0),(-1,-1),(0,-1),(0,1),(-1,1),*edge[sep:],
           (-2,0),(-2,-1),(-2,1),(0,-2),(-1,-2),(1,-2),(0,2),(-1,2),(1,2)]
    parts=sorted(parts,key=lambda s:s['recipe']!=C.SEPARATE)
    slots=slots[:len(parts)-sep]
    if len(slots)+sep!=len(parts):raise FitError("工区超出物流网络。")
    if attempt:
        seed=random.Random(39101+attempt)
        seed.shuffle(slots)
    slots=edge[:sep]+slots
    for i,(part,(x,y))in enumerate(zip(parts,slots)):
        direction=0
        if part["machine"]!="electromagnetic-plant":
            if attempt and seed.getrandbits(1):direction=8
        pitch=10 if len(parts)>8 or attempt<4 else 11
        yield part,x*pitch,y*pitch,direction


def build(balance,item,attempt, *, extension=None):
    b=yard.Yard()
    b.sealed=set()
    stubs=[]
    parts=_parts(balance)
    _core(b,balance["imports_per_min"],balance["ice_process_per_min"]>0)
    platform_count=sum(p["recipe"]=="ice-platform" for p in parts)
    if platform_count:
        parts=[p for p in parts if p["recipe"]!="ice-platform"]
    for part,x,y,d in _arrange(parts,attempt):
        _machine(b,part,x,y,d,stubs,item)
    if platform_count:
        bins=[(e["tx"],e["ty"])for e in b.ents if e.get("provides")=="ice"]
        for i in range(platform_count):
            vertical=i>=len(bins)
            side=(12 if attempt%3 else 4)if vertical else 0
            _platform(b,*bins[i%len(bins)],stubs,vertical,side)
    if extension:
        extension(b)
    # Keep actual charge, pickup and delivery points in the 50×50 network.
    for e in b.ents:
        if e.get("want")or e.get("provides")or e.get("supplies"):
            if max(abs(e["x"]),abs(e["y"]+2))>=25:raise FitError("物流箱超出网络。")
    nets=Network(b,stubs,weight=(18,24,16,32)[attempt%4])
    labels=nets.route(balance["native_per_min"],[item] if plan.is_fluid(item) else [])
    report=heat(b,ROOTS)
    if yard.cold_entities(b):raise FitError("存在无供热设备。")
    return b,report,labels


def finish(b,report,labels,item,researched,origin,area,flow):
    d=b.finish("aquilo "+item,"aquilo",researched,origin,area,flow=flow)
    if not d["validation"]["ok"]:return d
    frame=orient.Frame(d["frame"]["bus_flow"],d["frame"]["units_side"],d['origin'])
    bp=yard.decode(d["blueprint"])
    by_pos={(e["x"],e["y"]):e for e in d["place"]}
    assert len(bp["entities"])==len(b.ents)
    raw={(e["position"]["x"]+d['origin'][0],e["position"]["y"]+d['origin'][1]):e for e in bp["entities"]}
    inputs={}
    providers={}
    for src in b.ents:
        pos=frame.point(src["x"],src["y"])
        e,p=raw[pos],by_pos[pos]
        assert e["name"]==src["name"]==p["item"]
        if src["name"]=="heating-tower":
            e['control_behavior']=dict(read_temperature=True,read_fuel=False,
                                       temperature_signal=dict(type="virtual",name="signal-T"))
            report["tower"]=list(pos)
        if src["name"]=="roboport":
            if src.get("charging"):
                report.setdefault("charging_ports",[]).append(list(pos))
            else:
                report["roboport"]=list(pos)
        if src.get("want"):
            p["requests"]=src["want"]
            e["request_filters"]=_request(src["want"])
            if src.get("starting_fuel"):
                e['request_filters'].pop("trash_not_requested",None)
                report["seed_chest"]=list(pos)
        if src.get("logistic"):
            e["control_behavior"]=dict(connect_to_logistic_network=True,logistic_condition=src['logistic'])
            p['logistic_condition']=src["logistic"]
        if src.get("supplies"):
            p["supplies"]=src["supplies"]
            inputs[src["supplies"]]=list(pos)
        if src.get("provides"):
            p["provides"]=src["provides"]
            providers.setdefault(src["provides"],[]).append(list(pos))
        if src["name"]=="pipe":
            p["fluid"]=labels[(src["tx"],src["ty"])]
    d.update(heating=report,logistic_inputs=inputs,logistic_outputs=providers,
             blueprint=yard.encode(bp))
    return d
