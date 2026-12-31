"""Append belt-fed workshops to the live Nauvis plant without replacing running belts."""
from collections import Counter,defaultdict
from math import ceil,dist
from time import monotonic

from faiThink.core.registry import position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.branches import BLUE,BRICK,STEEL,BlockedLinks,connect,foundation,outlets_to_protect,reserve,tech_for
from faiThink.planners.bus_blocks import BELT,COPPER,IRON,Block,simplify,tile
from faiThink.planners.bus_layout import choose,ground,space
from faiThink.planners.bus_audit import audit
from faiThink.planners.site_select import Site
from faiThink.planners.fluids import link,near,avoid_mixing
from faiThink.skills.base import DELTAS,footprint,part

from faiThink.skills.arsenal import BLACK
from faiThink.skills.military import AP

PLASTIC="plastic-bar"
GREEN_CHIP="electronic-circuit"
RED_CHIP="advanced-circuit"
CPU="processing-unit"
CPU_GREEN="processor-circuits"
FRAME="flying-robot-frame"
LDS="low-density-structure"
ELECTRIC="electric-engine-unit"
PURPLE="production-science-pack"
YELLOW="utility-science-pack"
FUEL="rocket-fuel"
FLOOR="space-platform-foundation"
WHITE="space-science-pack"
# Each list is the set of physical plant interfaces. faiBuild expands the
# remaining solid and fluid intermediates inside the block.
LINES={
    AP:(30,[IRON,COPPER,STEEL]),
    BLACK:(12,[IRON,"coal",STEEL,COPPER,BRICK]),
    "stone-wall":(30,[BRICK]),
    "flamethrower-turret":(2,[IRON,STEEL]),
    "flamethrower-ammo":(6,[STEEL,"crude-oil"]),
    "rocket":(10,["sulfur","coal","water",IRON]),
    PLASTIC:(108,["coal","crude-oil"]),
    GREEN_CHIP:(72,[IRON,COPPER]), RED_CHIP:(18,[GREEN_CHIP,COPPER,"plastic-bar"]),
    "concrete":(60,["iron-ore",BRICK,"water"]),
    "refined-concrete":(20,["concrete","water",STEEL,IRON]),
    "battery":(10,["sulfur","water",IRON,COPPER]),
    CPU_GREEN:(150,[IRON,COPPER]),
    CPU:(4,[GREEN_CHIP,RED_CHIP,IRON,"sulfur","water"]),
    ELECTRIC:(4,[IRON,STEEL,GREEN_CHIP,"heavy-oil"]),
    FRAME:(4,[ELECTRIC,"battery",STEEL,GREEN_CHIP]),
    LDS:(9,[STEEL,COPPER,"plastic-bar"]),
    FUEL:(6,["crude-oil","water"]),
    FLOOR:(10,[STEEL,COPPER]),
    "electric-furnace":(6,[STEEL,RED_CHIP,BRICK]),
    "productivity-module":(6,[GREEN_CHIP,RED_CHIP]),
    "rail":(162,["stone",IRON,STEEL]),
    PURPLE:(16,["electric-furnace","productivity-module","rail"]),
    YELLOW:(16,[LDS,CPU,FRAME]),
}
LABELS={"stone-wall":"防线石墙专线","flamethrower-turret":"喷火炮塔与发动机专线",PLASTIC:"电路与轻质结构用塑料",AP:"穿甲弹匣供应线",BLACK:"军事科技包与实验室接驳","flamethrower-ammo":"喷火燃料罐","rocket":"单体火箭弹",GREEN_CHIP:"绿电路扩产",RED_CHIP:"红电路扩产","concrete":"混凝土","refined-concrete":"钢筋混凝土",
    "battery":"电池",CPU_GREEN:"处理器专用绿电路",CPU:"蓝电路",ELECTRIC:"电动机",FRAME:"机器人构架",LDS:"低密度结构",
    FUEL:"火箭燃料",FLOOR:"太空平台基座","electric-furnace":"电炉","productivity-module":"产能插件",
    "orbital-pad":"太空瓶接驳站与回送带","rail":"铁轨",PURPLE:"紫瓶",YELLOW:"黄瓶","rocket-silo":"自动上料发射井"}


def technology(wm):
    return sorted(set(tech_for(wm))|({"advanced-oil-processing"} & wm.done))


# Offer higher launch throughput on an expanded grid. These are design
# targets, never credits for items produced or for a donor belt's spare flow.
RATES={
    PLASTIC:(162,135),GREEN_CHIP:(150,96),RED_CHIP:(36,24),CPU:(12,8),LDS:(15,12),
    FUEL:(12,9), ELECTRIC:(6,), FRAME:(6,), "battery":(12,), FLOOR:(18,14),
}


def rates(wm,item):
    if item not in LINES:
        return (None,)
    base=LINES[item][0]
    if (item==CPU_GREEN and "logistics-2" in wm.done
            and "regional-iron-plate" in wm.mem["factory_bus"].get("stages",{})
            and wm.mem.get("power",{}).get("capacity_kw",0)>=25000
            and not any(e.get("status")=="low_power" and 0<=wm.tick-e["last"]<900
                        for e in wm.registry.local(wm.surface))):
        return (300,240,base)
    if item not in RATES or "second" not in wm.mem["factory_bus"].get("stages",{}):
        return (base,)
    if sum(e.get("status")=="low_power" for e in wm.registry.local(wm.surface))>=3:
        return (base,)
    if wm.mem.get("power",{}).get("capacity_kw",0)>=25000:
        surge={RED_CHIP:(54,42),CPU:(20,16),LDS:(22,18),FUEL:(18,),
               ELECTRIC:(12,9),FRAME:(9,),"battery":(18,)}
        return (*surge.get(item,()),*RATES[item],base)
    return (*RATES[item],base)


FAST="fast-transport-belt"


def circuit_belts(rows,ports,rate):
    """Keep the high-speed mixed cable lane. The separated plate inlet and chip exit fit yellow belts."""
    belts={tile(position(r)):r for r in rows if r["item"]==FAST}
    if (rate>300 or len(ports)!=3 or not belts or any(
            r["item"].endswith(("splitter","underground-belt")) for r in rows)):
        return
    nets={}
    for p in ports:
        material=p["item"]
        start=tile(p["belt"])
        if start not in belts:
            return
        seen=set()
        stack=[start]
        while stack:
            x,y=point=stack.pop()
            if point in seen:
                continue
            seen.add(point)
            stack.extend((x+i,y+j) for i,j in DELTAS.values() if (x+i,y+j) in belts)
        nets[material]=seen
    if (set(nets)!={IRON,COPPER,GREEN_CHIP} or sum(map(len,nets.values()))!=len(belts)
            or set.union(*nets.values())!=set(belts)):
        return
    for point in nets[COPPER]|nets[GREEN_CHIP]:
        belts[point]["item"]=BELT


def drawing(fb,tech,item,rate=None,*,feeds=None):
    if item=="rocket-silo":
        b=Block(item)
        b.add(item,0,0)
        for x,k in zip((-3,0,3),(CPU,LDS,FUEL)):
            b.add("fast-inserter",x,5,"south")
            for y in range(6,10):
                b.add(BELT,x,y,"north",material=k)
            b.port("input",k,x,9,"north",20)
        for x in (-2,2):
            b.add("small-electric-pole",x,5)
        return b
    nominal,base=LINES[item]
    rate=rate or nominal
    product=GREEN_CHIP if item==CPU_GREEN else item
    fast=item==CPU_GREEN and rate>nominal and "logistics-2" in tech
    d=fb._call("fb","design",product,rate,base=",".join(feeds or base),researched=tech,
               tier=2,belt=FAST if fast else BELT,origin=(0,0))
    if not d["validation"]["ok"] or any(r["item"].endswith("-chest") for r in d["place"]):
        raise ValueError(f"{item} 无可用的全自动带式图纸")
    b=Block(item,[simplify(r,product) for r in d["place"]])
    if fast:
        circuit_belts(b.rows,d["ports"],rate)
    for p in d["ports"]:
        point=p.get("pipe") or p.get("belt")
        x,y=tile(point)
        if p.get("fluid"):
            pipe=next(r for r in b.rows if tile(position(r))==(x,y) and r["item"]=="pipe")
            pipe.update(fluid=p["item"],interface=p["kind"])
            a,c=tile(p["feed_from"])
            sign=1 if p["kind"]=="output" else -1
            face=next(k for k,v in DELTAS.items() if v==((a-x)*sign,(c-y)*sign))
            b.port(p["kind"],p["item"],x,y,face,p.get("net_per_min",0))
            b.ports[-1].update(fluid=True,spare=True)
            continue
        if p["kind"]=="input":
            a,c=tile(p["feed_from"])
            face=next(k for k,v in DELTAS.items() if v==(x-a,y-c))
            b.port("input",p["item"],x,y,face,p["net_per_min"])
        else:
            face=p["flow"]
            dx,dy=DELTAS[face]
            for n in range(6):
                if item in ("stone-wall","flamethrower-turret") and (x+2*dx,y+2*dy) in b.cells():
                    # This end product is collected locally. Complex multi-row
                    # layouts can put a trunk directly behind the output.
                    if n<1:
                        raise ValueError("防御工坊出料口缺少取料空间")
                    break
                x,y=x+dx,y+dy
                b.add(BELT,x,y,face,material=p["item"])
            b.port("output",p["item"],x,y,face,rate)
    if len({p["item"] for p in b.ports})!=len(b.ports):
        raise ValueError(f"{item} 需要拆分并行接口")
    if item==FUEL:
        # Share one refinery with the lubricant plant. Identify the heavy
        # fraction by following the actual gas outlet, including buried runs.
        refinery=next(r for r in b.rows if r.get("recipe")=="advanced-oil-processing")
        x,y=tile(position(refinery))
        dx,dy=DELTAS[refinery["direction"]]
        ports={tile(position(r)):r for r in b.rows if r["item"] in ("pipe","pipe-to-ground")}
        heavy=[]
        for offset in (-2,2):
            todo=[(x+3*dx+offset*dy,y+3*dy-offset*dx)]
            seen=set()
            while todo:
                cell=todo.pop()
                r=ports.get(cell)
                if not r or cell in seen:
                    continue
                seen.add(cell)
                if r["item"]=="pipe":
                    for other in near(cell):
                        q=ports.get(other)
                        if q and (q["item"]=="pipe" or
                                  DELTAS[q["direction"]]==(cell[0]-other[0],cell[1]-other[1])):
                            todo.append(other)
                else:
                    # A refinery port is often a buried pipe. Follow its
                    # exposed side and the first opposing underground mouth.
                    u,v=DELTAS[r["direction"]]
                    todo.append((cell[0]+u,cell[1]+v))
                    for i in range(1,11):
                        other=(cell[0]-i*u,cell[1]-i*v)
                        q=ports.get(other)
                        if q and q["item"]=="pipe-to-ground" and DELTAS[q["direction"]]==(-u,-v):
                            todo.append(other)
                            break
            if seen and not any(ports[t].get("fluid")=="petroleum-gas" for t in seen):
                heavy.append(seen)
        if len(heavy)!=1:
            raise ValueError("无法核实炼油厂重油支路")
        for cell in heavy[0]:
            ports[cell]["fluid"]="heavy-oil"
        # The external gas outlet can back up when plastic or sulfur fills.
        # Make solid fuel on the same belt even with no external demand.
        if extra:=fb._call("fuel_balance","branch",b.rows):
            b.rows.extend(extra["parts"])
    from faiThink.planners.fluid_guard import redundant,input_only,PIPES
    if fluid:=input_only(b.rows):
        for r in redundant(b.rows):
            b.rows.remove(r)
        for r in b.rows:
            if r["item"] in PIPES:
                r["fluid"]=fluid
    b.cells()
    return b


def pickup_points(wm,base,items,*,plate_lanes=None,surveyed=None):
    """Use only known, single-material lanes or an identified machine output."""
    result=defaultdict(list)
    root=wm.registry.projects.get("steam-1",{}).get("pole")
    report=audit([base],root,plate_lanes=plate_lanes)
    for row,goods in zip(base.rows,report["materials"]):
        if len(goods)!=1 or goods[0] not in items:
            continue
        if row["item"]==BELT or row.get("recipe")==goods[0]:
            for xy in sorted(footprint(row)):
                if (wm.visible(xy) if surveyed is None else xy in surveyed):
                    result[goods[0]].append(xy)
    # Avoid upstream sections of a starved furnace bank. A nearby empty
    # input-side segment may never see plates from the last few furnaces.
    from faiThink.planners.flow import downstream
    for item in (IRON,COPPER):
        if item not in items:
            continue
        for prefix in ("bus-","bus-second-"):
            flow=downstream(wm,prefix+item,item)
            if any(flow.get(p,0)>=2 for p in result[item]):
                result[item]=[p for p in result[item] if p not in flow or flow[p]>=2]
    for k in items:
        if not result[k]:
            raise ValueError(f"需要勘察 {k} 的独立供料带")
    return result


def elbow_tap(key,item,points,target,free,poles,skip):
    """A belt alongside the receiving arm can turn immediately in a narrow aisle."""
    options=[]
    for x,y in points:
        for face,(dx,dy) in DELTAS.items():
            arm=x-dx,y-dy
            drop=arm[0]-dx,arm[1]-dy
            if arm not in free or drop not in free:
                continue
            for flow,(u,v) in DELTAS.items():
                if u*dx+v*dy:
                    continue
                first=drop[0]+u,drop[1]+v
                second=first[0]+u,first[1]+v
                if first in free and second in free:
                    options.append((dist(second,target),arm,face,drop,flow,first,second))
    if not options:
        return
    ordered=sorted(options)
    for _,(x,y),face,(a,b),flow,first,second in ordered[skip%len(ordered):]+ordered[:skip%len(ordered)]:
        tap=Block(key+"-take-"+item)
        tap.add("fast-inserter",x,y,face)
        tap.add(BELT,a,b,flow,material=item)
        tap.port("output",item,a,b,flow,160)
        if not any(max(abs(i-.5-x),abs(j-.5-y))<=2 for i,j in poles):
            available=free-space(tap)-{first,second}
            supports=[(i,j) for i in range(x-2,x+3) for j in range(y-2,y+3) if (i,j) in available]
            if not supports:
                continue
            tap.add("small-electric-pole",*min(supports,key=lambda t:dist(t,(x,y))))
        return tap


def side_tap(key,item,points,target,free,poles,skip=0,*,demand=0):
    """Take from adjacent verified cells. Side feed a common outlet at higher rates."""
    count=max(1,ceil(demand/160))
    if count>3 or demand>450:
        raise ValueError(f"{item} 供料量超出单路接口容量")
    donors=set(points)
    candidates=[]
    for x,y in sorted(points,key=lambda p:dist(p,target))[:180]:
        for face,(dx,dy) in DELTAS.items():
            if not all((x-dx*i,y-dy*i) in free for i in (1,2,3,4)):
                continue
            arm=(x-dx,y-dy)
            score=dist((x-4*dx,y-4*dy),target)
            offsets=[(0,0)]
            for u,v in ((dy,-dx),(-dy,dx)):
                if ((x+u,y+v) in donors and
                        all((x+u-dx*i,y+v-dy*i) in free for i in (1,2))):
                    offsets.append((u,v))
            if len(offsets)>=count:
                candidates.append((score,x,y,face,arm,offsets[:count]))
    if not candidates:
        if count==1 and (elbow:=elbow_tap(key,item,points,target,free,poles,skip)):
            return elbow
        raise ValueError(f"{item} 没有可取料的带边空位")
    for _,x,y,face,(a,c),offsets in sorted(candidates)[min(skip,len(candidates)-1):]:
        dx,dy=DELTAS[face]
        out=next(k for k,v in DELTAS.items() if v==(-dx,-dy))
        tap=Block(key+"-take-"+item)
        for u,v in offsets:
            tap.add("fast-inserter",a+u,c+v,face)
            flow=next(k for k,t in DELTAS.items() if t==(-u,-v)) if (u or v) else out
            tap.add(BELT,a+u-dx,c+v-dy,flow,material=item)
        tap.port("output",item,a-dx,c-dy,out,min(450,count*160))
        def powered(i,j,cell):
            u,v=cell
            return max(abs(a+u-i),abs(c+v-j))<=2
        if not all(any(powered(i-.5,j-.5,cell) for i,j in poles) for cell in offsets):
            usable=free-space(tap)
            support=sorted((i,j) for i in range(a-2,a+3) for j in range(c-2,c+3)
                           if (i,j) in usable and all(powered(i,j,cell) for cell in offsets))
            if not support:
                continue
            i,j=min(support,key=lambda t:dist(t,(a,c)))
            tap.add("small-electric-pole",i,j)
        return tap
    raise ValueError(f"{item} 取料点无法供电")


def fluid_source(wm,base,fluid,kind):
    cells=set()
    for r in base.rows:
        if r["item"]!="pipe":
            continue
        if r.get("fluid")==fluid or (fluid=="water" and r.get("section")=="water"):
            cells.add(tile(position(r)))
    # A branch can join any verified segment of the same trunk, including
    # pipes outside the original refinery block.
    for p in wm.registry.projects.values():
        if p.get("surface")!=wm.surface or p.get("status") not in ("installed","running"):
            continue
        for r in p["parts"]:
            if r["item"]=="pipe" and r.get("fluid")==fluid:
                cells.add(tile(position(r)))
    return cells


def plumb(wm,base,made):
    from faiThink.planners.fluids import intake
    rows=[r for b in made for r in b.rows]
    from faiThink.planners.fluid_guard import check_contacts
    check_contacts(wm,rows)
    pipes=[]
    for port in sorted((r for r in rows if r.get("interface")),key=lambda r:(r["fluid"]=="water",r["interface"]=="input")):
        fluid=port["fluid"]
        at=tile(position(port))
        sources=fluid_source(wm,base,fluid,port["interface"])
        sources.update(tile(position(r)) for r in pipes if r["item"]=="pipe" and r.get("fluid")==fluid)
        candidates=sorted((a for a in sources if wm.visible(a)),key=lambda a:dist(a,at))
        site=Site(wm)
        same={tile(position(r)) for r in rows+base.rows+pipes
              if r["item"] in ("pipe","pipe-to-ground") and r.get("fluid")==fluid}
        blocked,tunnels=avoid_mixing(site,base.rows+rows+pipes,allow={at,*sources,*same})
        tunnels.update(tile(position(r)) for r in base.rows+rows+pipes if r["item"]=="pipe-to-ground")
        best=[]
        for src in candidates[:12]:
            if at in near(src):
                best=[None]
                break
            if route:=link(site,src,at,fluid,blocked,tunnels,attached=True):
                best=route[1:-1] or [None]
                break
        if best:
            pipes.extend(r for r in best if r)
            continue
        if fluid=="water":
            route=intake(wm,at,[r for r in rows+pipes if r is not port])
            if route:
                pipes.extend(r for r in route if tile(position(r))!=at)
                continue
        raise ValueError("需要接通液体管网 "+fluid)
    if pipes:
        made.append(Block("fluid-"+next(b.key for b in made if b.key in LINES),pipes))


def science_return(wm,fb,tech,land,base):
    """One pad per surface. Feed the waiting fourth belt directly from that pad."""
    from faiThink.planners.branches import spare
    from faiThink.planners.bus_layout import offsets
    target=spare(wm,"chemical-labs",WHITE,"input")
    free=land-reserve(wm.mem["factory_bus"]["spares"])-outlets_to_protect(base,[])
    b=Block("orbital-pad",[part("cargo-landing-pad",0,0,request=WHITE)])
    b.add("inserter",0,-5,"south")
    b.add("small-electric-pole",1,-5)
    for y in (-6,-7,-8):
        b.add(BELT,0,y,"north",material=WHITE)
    b.port("output",WHITE,0,-8,"north",20)
    candidates=[]
    for turns in range(4):
        q=b.move(turns,0,0)
        px,py=position(q.rows[0])
        fx,fy=q.ports[0]["feed_from"]
        for dx,dy in offsets(free,space(q)):
            if (px+dx)%2==0 and (py+dy)%2==0:
                candidates.append((dist((fx+dx,fy+dy),target["feed_from"]),turns,dx,dy))
    for _,turns,dx,dy in sorted(candidates)[:24]:
        try:
            return connect(wm,fb,tech,land,[b.move(turns,dx,dy)],[target],
                           [(b.key,target["block"],WHITE)],b.key)
        except ValueError:
            continue
    raise ValueError("需要在蓝瓶实验室附近为太空瓶接驳站留出通道")


def military_inputs(base,free):
    """Add a long-handed arm on the spare side of a powered lab, including old layouts."""
    cells={xy:r for r in base.rows for xy in footprint(r)}
    for lab in base.rows:
        if lab["item"]!="lab" or BLUE not in lab.get("packs",[]):
            continue
        x,y=tile(position(lab))
        for face,(dx,dy) in DELTAS.items():
            nearby=cells.get((x+2*dx,y+2*dy),{})
            if nearby.get("item")!="inserter" or nearby["direction"]!=face:
                continue
            for sign in (1,-1):
                a,b=x+2*dx+sign*dy,y+2*dy+sign*dx
                c,d=a+2*dx,b+2*dy
                for flow,(u,v) in DELTAS.items():
                    if (u,v)==(dx,dy):
                        continue
                    block=Block("military-lab-feed")
                    block.add("long-handed-inserter",a,b,face,feeds=BLACK)
                    block.add(BELT,c,d,flow,material=BLACK)
                    block.port("input",BLACK,c,d,flow,12)
                    if space(block)<=free:
                        yield block


def lab_bridges(port,free,poles):
    """Lift a science pack over an adjacent live belt into a boxed-in lab inlet."""
    item=port["item"]
    x,y=tile(port["belt"])
    u,v=DELTAS[port["flow"]]
    # Keep one new belt between the drop and the existing port. Both ends
    # still go through the usual faiBuild link router and graph audit.
    for n in range(2,9):
        a,b=x-n*u,y-n*v
        if (a,b) not in free:
            break
        for face,(dx,dy) in DELTAS.items():
            if u*dx+v*dy:
                continue
            for reach,name in ((2,"long-handed-inserter"),(1,"inserter")):
                arm=(a+reach*dx,b+reach*dy)
                pick=(a+2*reach*dx,b+2*reach*dy)
                if arm not in free or pick not in free:
                    continue
                for flow,(i,j) in DELTAS.items():
                    if i*dx+j*dy>0:
                        continue
                    forward=pick[0]+i,pick[1]+j
                    if forward!=arm and forward not in free:
                        continue
                    q=Block("lab-bridge-"+item)
                    q.add(BELT,a,b,port["flow"],material=item)
                    q.add(name,*arm,face)
                    q.add(BELT,*pick,flow,material=item)
                    q.port("input",item,*pick,flow,port["feed_per_min"])
                    q.port("output",item,a,b,port["flow"],port["feed_per_min"])
                    reserved=space(q)
                    if not reserved-{(x,y)}<=free:
                        continue
                    if not any(max(abs(ex-arm[0]-.5),abs(ey-arm[1]-.5))<=2 for ex,ey in poles):
                        spots=[(ax,ay) for ax in range(arm[0]-2,arm[0]+3)
                               for ay in range(arm[1]-2,arm[1]+3)
                               if (ax,ay) in free and (ax,ay) not in reserved
                               and (ax,ay) not in {(x-k*u,y-k*v) for k in range(n)}]
                        if not spots:
                            continue
                        wire=min(spots,key=lambda a:min((dist((a[0]+.5,a[1]+.5),p)
                                                        for p in poles),default=0))
                        q.add("small-electric-pole",*wire)
                    yield q


def expand(wm,item):
    fb=FaiBuild()
    tech=technology(wm)
    if item==CPU_GREEN and "logistics-2" in wm.done:
        tech=sorted(set(tech)|{"logistics-2"})
    base=foundation(wm)
    land,_,_=ground(wm)
    if item=="orbital-pad":
        return science_return(wm,fb,tech,land,base)
    errors=[]
    if item==BLACK and AP in wm.mem["factory_bus"].get("stages",{}):
        try:
            return workshop(wm,item,fb,tech,base,land,LINES[item][0],feeds=[IRON,"coal",AP,BRICK])
        except ValueError as exc:
            errors.append(str(exc))
    for rate in rates(wm,item):
        try:
            return workshop(wm,item,fb,tech,base,land,rate)
        except ValueError as exc:
            errors.append(str(exc))
    raise ValueError(errors[-1])


def metal_sources(item,points,plate_lanes,demand,trial):
    """Prefer smelter outputs over stealing from the last arm of a different factory."""
    if item not in (IRON,COPPER,STEEL) or demand<30 or trial%5==4:
        return points
    return [p for p in points if p in plate_lanes] or points


def route_cost(blocks,tech):
    """Compare routes for the same recipe and rate by actual material bill, then hand time."""
    from faiThink.plan.economy import hand_bill
    rows=Counter(r["item"] for b in blocks for r in b.rows)
    bill=hand_bill(rows,{},tech)
    return bill.missing.total()+rows.total(),bill.seconds,rows.total()


def foundation_sources(wm,points,plate_lanes):
    # A foundation consumes twenty steel plates. An audited input belt
    # inside a circuit or LDS workshop has no spare capacity by design.
    attempts=wm.mem["factory_bus"].get("survey",{}).get(FLOOR,0)
    if attempts<5:
        for k in (STEEL,COPPER):
            points[k]=[t for t in points[k] if t in plate_lanes]
            if not points[k]:
                raise ValueError("太空平台基座需要独立冶炼输出带 "+k)
        if attempts<3 and "regional-copper-plate" in wm.mem["factory_bus"]["stages"]:
            busy={tile(position(r)) for pid in wm.mem["factory_bus"]["jobs"]
                  if pid.startswith("bus-second-") for r in wm.registry.projects[pid]["parts"]}
            points[COPPER]=[t for t in points[COPPER] if t not in busy] or points[COPPER]


def workshop(wm,item,fb,tech,base,land,rate,*,feeds=None,surveyed=None):
    block=drawing(fb,tech,item,rate,feeds=feeds)
    inputs={p["item"] for p in block.ports if p["kind"]=="input" and not p.get("fluid")}
    plate_lanes=set()
    points=pickup_points(wm,base,inputs,plate_lanes=plate_lanes,surveyed=surveyed)
    if item==FLOOR:
        foundation_sources(wm,points,plate_lanes)
    if item==PLASTIC:
        from faiThink.planners.nauvis_metals import FUEL as coal_lines
        industrial={tile(position(r)) for pid in wm.mem["factory_bus"]["jobs"] if pid.startswith(coal_lines)
                    for r in wm.registry.projects[pid]["parts"] if r["item"]==BELT and r.get("material")=="coal"}
        points["coal"]=[t for t in points["coal"] if t in industrial]
        if not points["coal"]:
            raise ValueError("扩产塑料需要独立工业煤带")
    goals={k:tuple(sum(c)/len(c) for c in zip(*v)) for k,v in points.items()}
    free=land-reserve(wm.mem["factory_bus"].get("spares",[]))-outlets_to_protect(base,[])
    poles=[position(r) for r in base.rows if r["item"] in ("small-electric-pole","medium-electric-pole")]
    failures=Counter()
    for p in block.ports:
        if p.get("fluid"):
            usable=fluid_source(wm,base,p["item"],p["kind"])
            if usable:
                goals[p["item"]]=tuple(sum(c)/len(c) for c in zip(*usable))
    spares={p["item"]:p for p in wm.mem["factory_bus"].get("spares",[])
            if p["kind"]=="output" and not p.get("fluid")}
    lab_port=next((p for p in wm.mem["factory_bus"].get("spares",())
                   if p["kind"]=="input" and p["item"]==item and p["block"]=="chemical-labs"),None)
    targets={item:tile(lab_port["feed_from"])} if lab_port else None
    bridges=[]
    if lab_port:
        waiting=[p for p in wm.mem["factory_bus"].get("spares",[]) if p!=lab_port]
        bridges=list(lab_bridges(lab_port,land-reserve(waiting)-outlets_to_protect(base,[]),poles))
    # Prefer the dedicated circuit factories. Chemical science has
    # internal intermediates of the same name but no spare production.
    dedicated={RED_CHIP:{GREEN_CHIP},CPU:{GREEN_CHIP,RED_CHIP},
               "refined-concrete":{"concrete"}}.get(item,set())
    for k in inputs & spares.keys():
        if item=="rocket-silo" or k in dedicated:
            goals[k]=tile(spares[k]["feed_from"])
    blocked=set()
    best=None
    for index,(_,work) in enumerate(choose(block,free,goals,limit=15,spread=5,sinks=targets)):
        if best and (index>last or monotonic()>=until):
            break
        try:
            remaining=free-space(work)
            taps=[]
            links=[]
            sources=[]
            if lab_port:
                sources.append(lab_port)
                options=[q for q in bridges if not space(q)&space(work)]
                if item in blocked and options and index%4!=0:
                    bridge=options[(index-1)%len(options)]
                    taps.append(bridge)
                    remaining-=space(bridge)
                    links.extend([(item,bridge.key,item),(bridge.key,lab_port["block"],item)])
                else:
                    links.append((item,lab_port["block"],item))
            elif item==BLACK:
                arms=list(military_inputs(base,remaining))
                if not arms:
                    raise ValueError("蓝瓶实验室没有空闲军事科技包带接口")
                out=next(p for p in work.ports if p["kind"]=="output")
                arms.sort(key=lambda a:dist(a.ports[0]["feed_from"],out["feed_from"]))
                lab=arms[index%len(arms)]
                taps.append(lab)
                remaining-=space(lab)
                links.append((BLACK,lab.key,BLACK))
            for p in work.ports:
                if p["kind"]!="input" or p.get("fluid"):
                    continue
                k=p["item"]
                # A free outlet can be physically boxed in. Retry it after
                # rotating the building, interleaved with an audited side tap.
                bypass=k in blocked and index%4!=0
                if k in spares and ((item==BLACK and k==AP) or (not bypass and (
                        k in ("electric-furnace","rail","productivity-module",FRAME,FUEL,PLASTIC) or
                        item=="rocket-silo" or k in dedicated or index%4==3))):
                    sources.append(spares[k])
                    links.append((spares[k]["block"],item,k))
                    continue
                donors=metal_sources(k,points[k],plate_lanes,p["feed_per_min"],index)
                try:
                    tap=side_tap(item,k,donors,tile(p["feed_from"]),remaining,poles,
                                 (index%6)*2,demand=p["feed_per_min"])
                except ValueError:
                    if donors is points[k]:
                        raise
                    tap=side_tap(item,k,points[k],tile(p["feed_from"]),remaining,poles,
                                 (index%6)*2,demand=p["feed_per_min"])
                taps.append(tap)
                remaining-=space(tap)
                links.append((tap.key,item,k))
            blocks,edges=connect(wm,fb,tech,land,[*taps,work],sources,links,item)
            plumb(wm,base,blocks)
            work.ports=[p for p in work.ports if not p.get("fluid")]
            # Compare a few complete, powered layouts if a long detour or
            # expensive underground pairs dominate the construction order.
            if not best:
                if (item not in (CPU,LDS,FUEL,FRAME,ELECTRIC,FLOOR,"rail","electric-furnace",YELLOW,PURPLE)
                        or (sum(e["tiles"] for e in edges)<180 and not any(
                            r["item"]=="fast-underground-belt" for b in blocks for r in b.rows))):
                    return blocks,edges
                last,until=index+3,monotonic()+4
            cost=route_cost(blocks,wm.done)
            if not best or cost<best[0]:
                best=cost,blocks,edges
        except ValueError as exc:
            failures[str(exc)]+=1
            if isinstance(exc,BlockedLinks):
                blocked.update(exc.items)
    if best:
        return best[1:]
    raise ValueError(f"{LABELS[item]} 重新选址 {failures.most_common(2)}")
