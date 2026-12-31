"""Fulgora stock buffers with local surplus treatment. No reliance on voided output ports."""
from collections import Counter
from functools import lru_cache
import math

import industry as I
import plan
import scrap
import tech
import yard

SPEED=plan.ENT["recycler"]["crafting_speed"]
MAX=4
SOURCE="e2bbd177"


@lru_cache(maxsize=256)
def load(name,path=()):
    """Mean craft seconds on each side of a pair, including all recycled products."""
    if name in path:raise ValueError("未支持的跨物品循环回收配方。")
    r=plan.R[name+"-recycling"]
    if r["ingredients"][0]['amount']!=1:raise ValueError("回收配方需要单件进料。")
    a,b,back=r["energy"],0,0
    for v in r["results"]:
        n=(v.get("amount",0)+v.get("extra_count_fraction",0))*v.get("probability",1)
        if v["name"]==name:
            back+=n
            continue
        x,y=load(v["name"],path+(name,))
        a+=n*y
        b+=n*x
    if back>=1:raise ValueError("回收链无法减量。")
    return (a+b*back)/(1-back**2),(b+a*back)/(1-back**2)


def capacity(name):
    return 60*SPEED/max(load(name))


def buffered(name):
    # Unlike a self-recycling item, multiple different outputs can leave
    # two opposing recycler inputs locked on mutually incompatible recipes.
    return len(plan.R[name+"-recycling"]["results"])>1


def _return_pair(b,item,x,y,sign,direction):
    gap=4 if buffered(item) else 0
    for j in (0,1):
        lo=y+(4+j*(4+gap))*sign+min(0,3*sign)
        d=(direction+(8 if not j else 0))%16
        b.add("recycler",x,lo,d,returns=item)
    if not gap:return
    # Output tile centres are offset: +x for a south-facing recycler
    # and -x for north. Hand off through two independent chests.
    # Long arms cross the opposite output row, keeping two pole slots.
    a,c=(x+1,x) if sign==1 else (x,x+1)
    b.add("steel-chest",a,y+8*sign,transfer=item)
    b.add("long-handed-inserter",c,y+9*sign,(direction+8)%16)
    b.add("long-handed-inserter",a,y+10*sign,direction)
    b.add("steel-chest",c,y+11*sign,transfer=item)


def _build(n,stock,storage):
    b=scrap.build(n,compact=True)
    b.forbid=set()
    outputs=b.ports[1:]
    b.ports=b.ports[:1]
    for q in outputs:
        item=q['item']
        x,y=q["belt_tile"]
        sign=1 if q["flow"]==8 else -1
        if q["flow"]==4:
            b.ents[b.occ[x,y]]["d"]=0
            b.add(scrap.YELLOW,x,y-1,0)
            b.add(scrap.YELLOW,x,y-2,0)
            y-=2
        direction=0 if sign==1 else 8
        b.add("fast-inserter",x,y+sign,direction)
        b.add(storage,x,y+2*sign,holds=item)
        batch=4 if item=="iron-gear-wheel"else 1
        arm="bulk-inserter" if batch>1 else "fast-inserter"
        b.add(arm,x,y+3*sign,direction,override_stack_size=batch,
              circuit=dict(read=[x,y+2*sign],enable_if=[item,">",stock[item]+batch-1]))
        _return_pair(b,item,x,y,sign,direction)
    return b


def design(per_min=300,*,planet="fulgora",buffer_min=5,stock=None,productivity_pct=0,
           logistics=True,researched=None,area=None,origin=(0,0),flow="south"):
    if I.world(planet)!="fulgora":raise ValueError("本地废料库存只在雷神星规划。")
    if not isinstance(logistics,bool):raise ValueError("logistics 应为布尔值。")
    t=I.research(researched)
    rate=I.required(per_min,"per_min",hi=1e6)
    minutes=I.required(buffer_min,"buffer_min",hi=120,allow_zero=True)
    factor=1+I.required(productivity_pct,"productivity_pct",hi=300,allow_zero=True)/100
    names=scrap.R.SCRAP
    overrides={plan.ref.resolve(k):I.required(v,k,integer=True,hi=1e7,allow_zero=True)for k,v in (stock or {}).items()}
    if set(overrides)-names.keys():raise ValueError("库存目标只接受一次废料拆解的十二种物品。")
    # Design for the entire row running continuously and downstream demand zero.
    # Rounding up to a whole recycler must not exceed the busiest return pair.
    limit=min(capacity(k)/p for k,p in names.items())
    max_count=min(MAX,math.floor(limit*.9/factor/scrap.PER_MACHINE+1e-6))
    if max_count<1:raise ValueError("当前增产率需要更大的余料回收能力。")
    copies=math.ceil(rate/(max_count*scrap.PER_MACHINE)-1e-10)
    n=math.ceil(rate/(copies*scrap.PER_MACHINE)-1e-10)
    issues=[]
    if not tech.Tech(t).recipe("scrap-recycling"):
        issues.append(I.issue("research","尚未解锁废料回收。"))
    storage="passive-provider-chest" if logistics else "steel-chest"
    streams=[]
    per_box={}
    for k,p in names.items():
        incoming=rate*p*factor/copies
        h=math.ceil(overrides[k]/copies) if k in overrides else math.ceil(incoming*minutes-1e-9)
        size=I.ITEMS[k]["stack"]
        # Keep a stack of headroom for overflow and simultaneous robot collection.
        if h>47*size:
            issues.append(I.issue("buffer","库存目标超过单箱预留容量。请减少缓冲时间或拆分工区。",item=k,requested=h,maximum=47*size))
        per_box[k]=h
        maximum=capacity(k)
        streams.append(dict(item=k,chance=p,mean_per_min=round(incoming*copies,6),
                            use_per_min=0,surplus_per_min=round(incoming*copies,6),
                            buffer_slots=math.ceil(h/size),buffer_items=h,disposal_per_min=round(maximum,4),
                            buffered=buffered(k),pair_usage=round(n*scrap.PER_MACHINE*p*factor/maximum,5)))
    b=_build(n,per_box,storage)
    d=b.finish("废料库存与余料回收","fulgora",t,origin,area,flow=flow)
    issues+=d['validation']['issues']
    if copies>1 and area is not None:issues.append(I.issue("site","当前选区只放置首组，需为余下各组指定独立位置。","warning"))
    positions={}
    pairs={k:[] for k in names}
    intermediate={k:[]for k in names}
    if d.get('place'):
        import orient
        f=orient.Frame(d["frame"]["bus_flow"],d["frame"]["units_side"],d["origin"])
        for e in b.ents:
            point=list(f.point(e["x"],e["y"]))
            if e.get("holds"):positions[e["holds"]]=point
            if e.get("returns"):pairs[e["returns"]].append(point)
            if e.get("transfer"):intermediate[e["transfer"]].append(point)
        for v in streams:
            v['chest']=positions[v["item"]]
            v['recyclers']=pairs[v["item"]]
            v['intermediate']=intermediate[v["item"]]
        d["logistic_outputs"]={k:[v]for k,v in positions.items()}if logistics else {}
    checked=I.validation(issues)
    d["validation"]=checked
    return dict(kind="salvage",planet="fulgora",copies=copies,recyclers=n*copies,disposal_recyclers=24*copies,
                storage=storage,buffer_min=minutes,productivity_pct=round((factor-1)*100,6),stock_per_block=per_box,
                rated_per_min=round(n*copies*scrap.PER_MACHINE,5),feed_per_min=rate,feed_per_block=rate/copies,
                native_per_min={"scrap":rate},peak_mw=round(I.power_draw(d.get("place",[]))["peak_mw"]*copies,6),
                total_materials={k:v*copies for k,v in d.get("materials",{}).items()},
                validation=checked,design=d,streams=streams,buffer_positions=positions,
                steps=["先接电，再从进料口送入普通品质废料。每组独立均分进料。",
                       "下游从被动供货箱取用，检查物流覆盖与机器人数量。" if logistics else "普通钢箱需另安排本地取用，避免占用检修空间。",
                       "验证十二个箱的库存上限和余料回收机。检查钢材箱最久未清空的积压。",
                       "复查实际拆解增产等级。增产后重新核算，必要时减小单组进料。"],
                notes=["超过阈值的物料会进入各自的成对回收机，可能损失全部价值。优先保留稀缺品，按需提高 stock。",
                       "一次拆出多类物品的支路使用两个独立中转箱，避免两台回收机相互等待。中转箱只作内部周转。",
                       "每个回收对按本组满负荷且无人取货估算，平均负荷不保证短时无积压。库存阈值、箱位与坐标均按单组列出。",
                       "工区没有自动补充机器人和外部电力。只有清单中的设备会随蓝图建造。"],
                references=["https://wiki.factorio.com/Recycler","https://wiki.factorio.com/Scrap"],reference_key=SOURCE)
