"""Add belt-fed branches to a surveyed factory. Reuse the original trunk ends."""
from collections import Counter
from math import dist

from faiThink.core.registry import position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_blocks import BELT, COPPER, IRON, Block, extraction, simplify, tile
from faiThink.planners.bus_layout import choose, ground, outlets, space
from faiThink.skills.base import DELTAS, footprint, part

STEEL, BRICK, BLUE = "steel-plate", "stone-brick", "chemical-science-pack"


def foundation(wm):
    bus=wm.mem["factory_bus"]
    if bus["surface"]!=wm.surface:
        raise ValueError("不能从其他星球延伸这条总线")
    rows=[r for k in bus["jobs"] for r in wm.registry.projects[k]["parts"]]
    for k in bus["jobs"]:
        if pid:=wm.registry.projects[k].get("rail_project") or wm.registry.projects[k].get("replaced_by"):
            from faiThink.planners.rail_audit import projection
            rows.extend(projection(wm.registry.projects[pid]))
    for pid in bus.get("dual_transfers",()):
        from faiThink.planners.rail_audit import projection
        railway=wm.registry.projects[pid]
        if railway.get("status")!="abandoned" and all(q.get("installed") for q in railway.get("passes",())):
            rows.extend(projection(railway))
    # Oil boosters are wired through the field relays. Include that real
    # backbone in the proof, without turning it into a second build order.
    if bus.get("oil_segments"):
        for key,p in wm.registry.projects.items():
            if ((key=="well-1" or key.startswith("well-1-relay-")) and key not in bus["jobs"]
                    and p["surface"]==wm.surface and p["status"]!="abandoned"):
                rows.extend(p["parts"])
    # A physical bridge can terminate at another workshop's own pole.
    # Carry its verified endpoints into the supply proof, without adding
    # the rest of that workshop (e.g. logistics chests) to the factory.
    from faiThink.core.registry import slot_key
    ends={tuple(p[key]) for k in bus["jobs"] if (p:=wm.registry.projects[k]).get("district")=="reconnect"
          for key in ("from_grid","to_grid") if p.get(key)}
    if ends:
        ends.difference_update(tuple(position(r)) for r in rows)
        steam=wm.registry.projects.get("steam-1",{}).get("pole")
        for pt in sorted(ends):
            if steam and tuple(steam)==pt:
                continue
            e=wm.registry.owned.get(slot_key(wm.surface,pt))
            if not e or e["name"] not in ("small-electric-pole","medium-electric-pole"):
                continue
            site=wm.registry.projects.get(e["project"],{})
            if (site.get("owner")=="self" and site["surface"]==wm.surface and site["status"]!="abandoned"
                    and any(tuple(position(r))==pt and r["item"]==e["name"] for r in site["parts"])):
                rows.append(part(e["name"],*pt))
    return Block("existing",rows,lanes=bus["lanes"])


def tech_for(wm):
    # Do not upgrade belts or switch furnace/refinery recipes halfway through a build.
    return sorted(wm.done-{"logistics-2","logistics-3","advanced-material-processing",
                           "advanced-material-processing-2","advanced-oil-processing",
                           "electric-energy-distribution-1","automation-3"})


def terminal(row,key,item,rate):
    block=Block(key)
    block.port("output",item,*tile(position(row)),row["direction"],rate)
    return block.ports[0]


def plate(wm,item):
    lane=next(l for l in wm.mem["factory_bus"]["lanes"] if l["item"]==item)
    end=next(r for r in wm.registry.projects["bus-production"]["parts"]
             if position(r)==lane["end"] and r.get("material")==item)
    return terminal(end,"production",item,240)


def design(fb,tech,item,rate,base,*,tier=1,extension=0):
    d=fb._call("fb","design",item,rate,base=",".join(base),researched=tech,
               tier=tier,belt=BELT,origin=(0,0))
    if not d["validation"]["ok"] or any(r["item"].endswith("-chest") for r in d["place"]):
        raise ValueError(f"{item} 设计未通过带式生产校验")
    block=Block(item)
    block.rows=[simplify(r,item) for r in d["place"]]
    # A furnace selects its recipe from its input in game. Preserve each
    # intermediate stage for the static belt proof, without setting a recipe.
    furnaces=[r for r in block.rows if r["item"].endswith("-furnace")]
    if furnaces:
        stages={s["recipe"]:s for s in d["plan"]["stages"]}
        sequence=[name for group in d["groups"] for name in group["stages"]
                  if stages[name]["machine"].endswith("-furnace")
                  for _ in range(stages[name]["machines"])]
        if len(sequence)!=len(furnaces):
            raise ValueError("冶炼炉组数量与物料计划不符")
        for row,recipe in zip(furnaces,sequence):
            row["section"]=recipe
    for p in d["ports"]:
        spot=p.get("belt") or p.get("pipe")
        if not spot:
            raise ValueError(f"{item} 缺连接点")
        x,y=tile(spot)
        if p["kind"]=="input":
            a,b=tile(p["feed_from"])
            flow=next(k for k,v in DELTAS.items() if v==(x-a,y-b))
            block.port("input",p["item"],x,y,flow,p.get("net_per_min") or p["demand_per_min"])
        else:
            flow=p["flow"]
            dx,dy=DELTAS[flow]
            for _ in range(extension):
                x,y=x+dx,y+dy
                block.add(BELT,x,y,flow,material=p["item"])
            block.port("output",p["item"],x,y,flow,rate)
        if p.get("fluid"):
            block.ports[-1]["fluid"]=True
    block.cells()
    return block


def fork(key,item,rate,second=True):
    """Two independent output interfaces on a real splitter, optionally split again."""
    b=Block(key)
    b.add(BELT,0,0,"south",material=item)
    b.port("input",item,0,0,"south",rate)
    b.add("splitter",.5,1,"south",material=item)
    for x in (0,-1):
        b.add(BELT,x,2,"west",material=item)
    b.port("output",item,-1,2,"west",rate)
    b.ports[-1]["block"]=key+"-a"
    b.add(BELT,1,2,"south",material=item)
    if second:
        b.add("splitter",1.5,3,"south",material=item)
        b.add(BELT,1,4,"south",material=item)
        b.port("output",item,1,4,"south",rate)
        b.ports[-1]["block"]=key+"-b"
        b.add(BELT,2,4,"east",material=item)
        b.port("output",item,2,4,"east",rate)
        b.ports[-1]["block"]=key+"-c"
    else:
        b.add(BELT,1,3,"east",material=item)
        b.port("output",item,1,3,"east",rate)
        b.ports[-1]["block"]=key+"-b"
    b.cells()
    return b


def reserved_mine(wm,land,ore,minimum,key,flow=None,*,outlet=None):
    """Extend an installed spare by one real belt, retaining the supplying project."""
    from faiThink.planners.fields import outlets
    for q,owners in sorted(outlets(wm,ore,minimum),key=lambda t:(-t[0]["feed_per_min"],t[0]["block"])):
        if (outlet is not None and q!=outlet) or (flow and q["flow"]!=flow):
            continue
        x,y=tile(q["feed_from"])
        u,v=DELTAS[q["flow"]]
        if (x,y) not in land or (x+u,y+v) not in land:
            continue
        b=Block(key)
        b.add(BELT,x,y,q["flow"],material=ore,section=ore,ore_source=q["block"],source_projects=owners)
        b.port("output",ore,x,y,q["flow"],min(450,q["feed_per_min"]))
        return b


def mine(fb,wm,land,tech,ore,rate,key,*,minimum=None,flow=None,fill=False):
    if not key.startswith("reserve-"):
        if bank:=reserved_mine(wm,land,ore,minimum if minimum is not None else rate,key,flow):
            return bank
    area=fb._call("resource_site","site",wm.view)
    ox,oy=area["origin"]
    area["rows"]=["".join("#" if c=="." and (ox+i,oy+j) not in land else c
                  for i,c in enumerate(row)) for j,row in enumerate(area["rows"])]
    if fill:
        from faiThink.planners.fields import in_patch,strips,combine
        try:
            initial=extraction(fb,area,tech,ore,rate,minimum=minimum,flow=flow)
            seed=next(position(r) for r in initial.rows if r["item"]=="electric-mining-drill")
            patch=in_patch(area,ore,seed)
            if patch and (banks:=strips(fb,patch,land,tech,ore,flow or initial.ports[0]["flow"],key,
                                       minimum if minimum is not None else rate)):
                return combine(banks)
        except ValueError:
            pass
    b=extraction(fb,area,tech,ore,rate,minimum=minimum,flow=flow)
    b.key=key
    for p in b.ports:
        p["block"]=key
    return b


def outlets_to_protect(base,sources):
    # A new link beside a previously idle belt end can silently receive a
    # second material. Only explicitly connected outlets may discharge.
    open_ports={tile(q["belt"]) for q in sources if q["kind"]=="output"}
    occupied=base.cells(False)
    avoid=set()
    for r in base.rows:
        if r["item"] not in (BELT,"underground-belt","fast-underground-belt","splitter") or r.get("type")=="input":
            continue
        dx,dy=DELTAS[r["direction"]]
        for x,y in footprint(r)-open_ports:
            end=(x+dx,y+dy)
            if end not in occupied:
                avoid.add(end)
    return avoid


class BlockedLinks(ValueError):
    def __init__(self, issues):
        self.items={i.get("item") for i in issues}
        super().__init__("扩建通道受阻 "+str([(i.get("item"),i.get("target")) for i in issues]))


def connect(wm,fb,tech,land,blocks,sources,links,stage,*,validate=True,underpasses=()):
    """Route through the known grid including *existing* underground pairs."""
    base=foundation(wm)
    old=base.cells(False)
    borrowed={r["ore_source"] for block in blocks for r in block.rows if r.get("ore_source")}
    spare_ports=wm.mem["factory_bus"].get("spares",[])
    open_rows=[q for q in spare_ports if q.get("ore_bank") and q["block"] in borrowed]
    waiting=[q for q in spare_ports if q not in sources and q not in open_rows]
    mask=(land|old)-reserve(waiting)-outlets_to_protect(base,[*sources,*open_rows])
    rows=base.rows+[r for b in blocks for r in b.rows]
    ports=[p.copy() for p in sources+[p for b in blocks for p in b.ports]]
    for p in ports:
        if p.get("fluid"):
            p["pipe"]=p["belt"]
    issues=[]
    # Surveyed rail beds allow buried spans only. Keep their occupancy
    # in the router so it cannot put a belt mouth or a pole on a track.
    crossings=set()
    if underpasses:
        occupied=old.union(*(b.cells(False) for b in blocks))
        for r in underpasses:
            tiles=footprint(r)
            if tiles & (occupied|crossings):
                continue
            crossings.update(tiles)
            rows.append(r)
    paths=mask|crossings
    islands=fb._call("district","_connected",paths)
    # Late workshops may sit behind a solid wall of earlier districts.
    # First try an ordinary pair. Only bridge a blocked link with a longer pair.
    longer=("logistics-2" in wm.done and (stage in (
        "production-science-pack","utility-science-pack","electric-furnace","rail","refined-concrete","circuit-copper-feed","green-copper-feed","regional-hull-steel","processor-iron-feed",
        "space-platform-foundation")
        or stage.startswith("reserve-") and any(dst=="existing-inlet" for _,dst,_ in links)))
    routing=sorted(set(tech)|{"logistics-2"}) if longer else tech
    edges,left,extra=fb._call("district_links","connect",rows,ports,paths,islands,
                               list(links),issues,routing,{},longer=longer)
    if issues or len(edges)!=len(links) or any(p["kind"]=="input" and not p.get("spare") for p in left):
        raise BlockedLinks(issues)
    if crossings and any(footprint(row)&crossings for row in extra):
        raise ValueError("铁路下穿段不能在轨道上布置进出口")
    made=list(blocks)
    n=0
    for edge in edges:
        pieces=extra[n:n+edge["tiles"]]
        n+=edge["tiles"]
        for row in pieces:
            row["material"]=edge["item"]
        made.append(Block(f'{stage}-link-{edge["source"]}-{edge["item"]}',pieces))
    for p in left:
        mask-=fb._call("district","_access",p)
    wires=[]
    layout=[dict(r,block=b.key) for b in [base,*made] for r in b.rows]
    root=wm.registry.projects.get("steam-1",{}).get("pole")
    if root:
        layout.append(part("small-electric-pole",*root,block=base.key))
    _,groups=fb._call("district","_power",layout,mask,[],wires,tech)
    if groups!=1:
        raise ValueError("扩建无法接通原电网")
    if wires:
        made.insert(0,Block(stage+"-grid",wires))
    if validate:
        problems=audit([base,*made],root)["issues"]
        if problems:
            raise ValueError(problems[0])
    return made,edges


def metallurgy(wm):
    """Feed steel from the plate bus and brick from a dedicated stone belt."""
    fb=FaiBuild()
    tech=tech_for(wm)
    land,_,ores=ground(wm)
    source=plate(wm,IRON)
    free=land-ores-space(Block("entry",ports=[source]))-outlets_to_protect(foundation(wm),[source])
    steel=design(fb,tech,STEEL,24,[IRON,"coal"],extension=6)
    bricks=design(fb,tech,BRICK,30,["stone","coal"],extension=6)
    # 120 is expansion headroom, not the kilns' fuel requirement. In addition
    # to the two measured recipe loads, reserve 30/min for the second smelters
    # (415 plates/min) and 27/min for the petrochemical coal inlet.
    kiln_load=sum(p["feed_per_min"] for b in (steel,bricks) for p in b.ports
                  if p["kind"]=="input" and p["item"]=="coal")
    pits=[]
    for ore,rate,key in (("stone",60,"mine-stone"),("coal",120,"mine-factory-coal")):
        minimum = kiln_load+30+27 if ore=="coal" else rate
        b=mine(fb,wm,land,tech,ore,rate,key,minimum=minimum,fill=True)
        if not b.cells()<=land:
            raise ValueError(ore+" 矿机与工地冲突")
        pits.append(b)
        free-=space(b)
    fuels=fork("kiln-coal","coal",min(450,pits[1].ports[0]["feed_per_min"]))
    merger=junction("iron-junction",IRON)
    links=[("mine-stone",BRICK,"stone"),("mine-factory-coal","kiln-coal","coal"),
           ("production","iron-junction",IRON),("iron-junction",STEEL,IRON),("kiln-coal-a",BRICK,"coal"),("kiln-coal-b",STEEL,"coal")]
    errors=Counter()
    for _,fuel in choose(fuels,free,outlets(pits),spread=5,limit=3):
        area=free-space(fuel)
        for _,merge in choose(merger,area,{IRON:tile(source["feed_from"])},limit=3):
            targets={IRON:tile(merge.ports[2]["feed_from"]),"coal":tile(fuel.ports[2]["feed_from"])}
            for _,s in choose(steel,area-space(merge),targets,limit=3):
                aims={**outlets(pits),"coal":tile(fuel.ports[1]["feed_from"])}
                for _,b in choose(bricks,area-space(merge)-space(s),aims,limit=2):
                    try:
                        return connect(wm,fb,tech,land,[*pits,fuel,merge,s,b],[source],links,"kiln")
                    except ValueError as exc:
                        errors[str(exc)]+=1
    raise ValueError(f"炼钢与石砖需要重新选址 {errors.most_common(2)}")


def junction(key,item):
    """One mixed-source, single-material trunk. Reserve both lanes for expansion."""
    b=Block(key)
    for x in (0,1):
        b.add(BELT,x,0,"south",material=item)
        b.port("input",item,x,0,"south",260)
        if x:
            b.ports[-1].update(block=key+"-add",spare=True)
    b.add("splitter",.5,1,"south",material=item)
    for x,sign,face in ((0,-1,"west"),(1,1,"east")):
        b.add(BELT,x,2,face,material=item)
        b.add(BELT,x+sign,2,face,material=item)
        b.port("output",item,x+sign,2,face,250)
        if x:
            b.ports[-1].update(block=key+"-next")
    b.cells()
    return b


def spare(wm,key,item,kind="output"):
    for p in wm.mem["factory_bus"].get("spares",[]):
        if (p["block"],p["item"],p["kind"])==(key,item,kind):
            return p
    raise ValueError(f"{key} 缺少 {item} {kind} 接口")


def reserve(ports):
    return set().union(*(space(Block("exit",ports=[q])) for q in ports))


def supplement(wm):
    """Parallel ore feeds and a second smelting row for the oil and science demand."""
    fb=FaiBuild()
    tech=tech_for(wm)
    land,_,ores=ground(wm)
    sources=[spare(wm,"kiln-coal-c","coal"),spare(wm,"iron-junction-add",IRON,"input"),plate(wm,COPPER)]
    free=land-ores-reserve([*wm.mem["factory_bus"]["spares"],sources[2]])-outlets_to_protect(foundation(wm),sources)
    pits=[]
    for ore,rate in (("iron-ore",270),("copper-ore",180)):
        b=mine(fb,wm,land,tech,ore,rate,"second-"+ore,fill=True)
        if not b.cells()<=land:
            raise ValueError(ore+" 补充矿机与工地冲突")
        pits.append(b)
        free-=space(b)
    fuels=fork("smelter-coal","coal",90)
    copper=junction("copper-junction",COPPER)
    furnace=design(fb,tech,IRON,255,["iron-ore","coal"])
    other=design(fb,tech,COPPER,160,["copper-ore","coal"])
    furnace.key,other.key="second-"+IRON,"second-"+COPPER
    for b in (furnace,other):
        for p in b.ports:
            p["block"]=b.key
    links=[("second-iron-ore",furnace.key,"iron-ore"),("second-copper-ore",other.key,"copper-ore"),
           ("kiln-coal-c","smelter-coal","coal"),("smelter-coal-a",furnace.key,"coal"),
           ("smelter-coal-b",other.key,"coal"),(furnace.key,"iron-junction-add",IRON),
           (other.key,"copper-junction-add",COPPER),("production","copper-junction",COPPER)]
    errors=Counter()
    for _,fuel in choose(fuels,free,{"coal":tile(sources[0]["feed_from"])},limit=3):
        for _,c in choose(copper,free-space(fuel),{COPPER:tile(sources[2]["feed_from"])},limit=3):
            area=free-space(fuel)-space(c)
            aims=outlets(pits)
            aims["coal"]=tile(fuel.ports[1]["feed_from"])
            for _,iron in choose(furnace,area,aims,limit=3):
                for _,cu in choose(other,area-space(iron),aims,limit=2):
                    try:
                        return connect(wm,fb,tech,land,[*pits,fuel,iron,cu,c],sources,links,"second")
                    except ValueError as exc:
                        errors[str(exc)]+=1
    raise ValueError(f"第二冶炼区需要补充勘察 {errors.most_common(2)}")




def station(wm):
    """Second power supply, with its own dedicated fuel belt and water intake."""
    fb=FaiBuild()
    tech=tech_for(wm)
    land,water,resources=ground(wm)
    avoid=reserve(wm.mem["factory_bus"].get("spares",[]))|outlets_to_protect(foundation(wm),[])
    failed=Counter()
    seen=set()
    for direction in (None,*DELTAS):
        try:
            bank=reserved_mine(wm,land,"coal",60,"mine-station-coal",direction)
            allowed=land if bank else land-avoid
            if not bank:
                bank=mine(fb,wm,allowed,tech,"coal",180,"mine-station-coal",minimum=60,flow=direction,fill=True)
            outlet=tuple(bank.ports[0]["feed_from"])
            if outlet in seen or not bank.cells() <= allowed:
                continue
            seen.add(outlet)
            return station_layout(wm,fb,tech,bank,land,water,land-resources-avoid-space(bank))
        except ValueError as exc:
            failed[str(exc)]+=1
    raise ValueError(f"电站需要另一个煤带出口或岸线 {failed.most_common(2)}")


def station_layout(wm,fb,tech,bank,land,water,free):
    from faiThink.planners.bus_blocks import steam_row
    # Request a full row but size the bank from the validated sustained
    # feed. A narrow remnant can still power two boilers and four engines.
    units=min(5,int(bank.ports[0]["feed_per_min"]//30))
    errors=Counter()
    for n in range(units,1,-1):
        template=steam_row(n)
        template.key="station"
        template.ports[0]["block"]="station"
        for _,power in choose(template,free,outlets([bank]),water=water,limit=4):
            try:
                return connect(wm,fb,tech,land,[bank,power],[],[("mine-station-coal","station","coal")],"station")
            except ValueError as exc:
                errors[str(exc)]+=1
    # An independent intake can supply an inland boiler row over pipes.
    from faiThink.planners.fluids import intake
    for n in range(units,1,-1):
        template=steam_row(n)
        template.key=template.ports[0]["block"]="station"
        template.rows[0]=part("pipe",.5,.5)
        for _,power in choose(template,free,outlets([bank]),limit=4):
            try:
                made,edges=connect(wm,fb,tech,land,[bank,power],[],[("mine-station-coal","station","coal")],"station")
                spot=power.rows[0]
                others=[r for block in made for r in block.rows if r is not spot]
                water_run=intake(wm,tile(position(spot)),others,allow={tile(position(power.rows[1]))})
                if not water_run:
                    continue
                power.rows=power.rows[1:]+water_run
                return made,edges
            except ValueError as exc:
                errors[str(exc)]+=1
    raise ValueError(f"电站需要另一段可用岸线 {errors.most_common(1)}")


def oil_block(rate=18):
    """Two basic refineries share gas and crude headers. No feed or output chest."""
    from faiThink.skills.oil import basic_block
    q=Block("petrochem")
    rows,_,_=basic_block(.5,.5)
    q.rows=[r for r in rows if r["item"]!="wooden-chest"]
    q.add("oil-refinery",-6,0,recipe="basic-oil-processing")
    for x,y in [(-4,-3),*((x,-4) for x in range(-4,0))]:
        q.add("pipe",x,y,fluid="petroleum-gas")
    for x in range(-5,2):
        q.add("pipe",x,3,fluid="crude-oil",**({"tap":"crude-oil"} if x==1 else {}))
    q.add("pipe",6,-4,fluid="water",tap="water")
    for x,y in [(-3,-5),(-2,-8),(4,-8),(-3,-2),(-7,-3),(5,-3)]:
        q.add("small-electric-pole",x,y)
    for k,item,x,y,face,n in [("input","coal",-4,-6,"east",rate*1.5),("output","plastic-bar",-1,-9,"north",rate*3),
                              ("output","sulfur",5,-9,"north",rate*.5)]:
        q.add(BELT,x,y,face,material=item)
        q.port(k,item,x,y,face,n)
    q.cells()
    return q


def research_row(count=10, *, expand=False):
    q=Block("chemical-labs")
    for sign,item,face in [(-1,"packs","west"),(1,BLUE,"east")]:
        for y in range(count*3):
            q.add(BELT,3*sign,y,"south",material=item)
        q.port("input",item,3*sign,0,"south",36)
        for i in range(count):
            q.add("small-electric-pole",2*sign,3*i)
            q.add("inserter",2*sign,3*i+1,face)
    for i in range(count):
        q.add("lab",0,3*i+1,packs=[BLUE])
        q.add("long-handed-inserter",2,3*i+2,"east")
    if expand:
        # The existing red/green lane is full. Merge blue with yellow and
        # military with purple from opposite sides of two distinct T joints.
        black,purple,yellow="military-science-pack","production-science-pack","utility-science-pack"
        for r in q.rows:
            if r.get("material")==BLUE:
                r["material"]="packs"
            if r["item"]=="lab":
                r["future_packs"]=[black,purple,yellow]
        q.ports=[p for p in q.ports if p["item"]!=BLUE]
        for y in range(count*3):
            q.add(BELT,-4,y,"north",material="packs")
        for i in range(count):
            q.add("long-handed-inserter",-2,3*i+2,"west")
        for x,y,flow,arms in ((3,-2,"south",(BLUE,yellow)),(-4,count*3+1,"north",(black,purple))):
            q.add(BELT,x,y,flow,material="packs")
            q.add(BELT,x,y+DELTAS[flow][1],flow,material="packs")
            for dx,pack,direction in ((-1,arms[0],"east"),(1,arms[1],"west")):
                q.add(BELT,x+dx,y,direction,material=pack)
                q.port("input",pack,x+dx,y,direction,36)
                if pack!=BLUE:
                    q.ports[-1]["spare"]=True
    # Reserve the fourth pack input now, before the district fills in.
    for y in range(count*3):
        q.add(BELT,4,y,"north",material="space-science-pack")
    # Reserve the pad together with the lab row. Later expansion may otherwise
    # seal off the white-pack input while the pad is still locked.
    q.add("inserter",4,count*3,"south",reserve_pad=True)
    q.add("small-electric-pole",5,count*3,reserve_pad=True)
    q.rows.append(part("cargo-landing-pad",4,count*3+5,request="space-science-pack",reserve_pad=True))
    q.cells()
    return q


def chemical(wm):
    fb=FaiBuild()
    tech=tech_for(wm)
    land,_,_=ground(wm)
    lab=wm.registry.projects["bus-laboratory"]
    end=next(r for r in reversed(lab["parts"]) if r.get("material")=="packs")
    sources=[terminal(end,"laboratory","packs",36),spare(wm,"iron-junction-next",IRON),
             spare(wm,"copper-junction",COPPER),spare(wm,STEEL,STEEL),spare(wm,"smelter-coal-c","coal")]
    # Size the chemical line against the planned physical feeds. Keep the
    # smaller drawing for sites where the full footprint has not fitted.
    attempts=wm.mem["factory_bus"].get("survey",{}).get("blue",0)
    capacity={p["item"]:p["feed_per_min"] for p in sources}
    limit=min(capacity[IRON]/7,capacity[COPPER]/7.5,capacity[STEEL],capacity["coal"]/1.5)
    rate=24 if limit>=24 and attempts%6<2 else 18
    raw=oil_block(rate)
    # Plan the footprint of future recipes while red/green labs work.
    # Only the design call sees these prerequisites. Placement, crafting
    # and recipe changes must use observed technology, never this forecast.
    from faiThink.plan.research_planner import order_for
    planned = tech + order_for([BLUE], set(tech))
    blue=design(fb,planned,BLUE,rate,[IRON,COPPER,STEEL,"plastic-bar","sulfur"],tier=2)
    labs=research_row(12 if rate>=24 else 10,expand=True)
    free=land-reserve([*wm.mem["factory_bus"]["spares"],sources[0]])-outlets_to_protect(foundation(wm),sources)
    aims={p["item"]:tile(p["feed_from"]) for p in sources}
    links=[(p["block"],"chemical-labs" if p["item"]=="packs" else "petrochem"
            if p["item"]=="coal" else BLUE,p["item"]) for p in sources]
    links.extend([("petrochem",BLUE,"plastic-bar"),("petrochem",BLUE,"sulfur"),(BLUE,"chemical-labs",BLUE)])
    errors=Counter()
    for _,line in choose(blue,free,aims,limit=4):
        area=free-space(line)
        # The coal branch is only one belt. The refinery has *two* long
        # outbound runs to connect and a separate feed from the oil field.
        sinks={p["item"]:tile(p["feed_from"]) for p in line.ports if p["kind"]=="input"}
        for _,chem in choose(raw,area,aims,limit=3,sinks=sinks):
            for _,research in choose(labs,area-space(chem),{**aims,**outlets([line])},limit=2):
                try:
                    pad=Block("orbital-pad",[r for r in research.rows if r.get("reserve_pad")])
                    research.rows=[r for r in research.rows if not r.get("reserve_pad")]
                    for row in research.rows:
                        if row["item"]=="lab":
                            row["packs"]=[BLUE,"space-science-pack"]
                    made,edges=connect(wm,fb,tech,land,[chem,line,research,pad],sources,links,"blue")
                    edges.append(dict(source=pad.key,target=research.key,item="space-science-pack",tiles=0))
                    from faiThink.planners.fluids import intake,near
                    all_rows=[r for b in made for r in b.rows]
                    water=next(r for r in chem.rows if r.get("tap")=="water")
                    crude=next(r for r in chem.rows if r.get("tap")=="crude-oil")
                    remaining=land-set().union(*(footprint(r) for r in all_rows))
                    if not near(tile(position(crude))) & remaining:
                        raise ValueError("原油接入口被挡")
                    # intake builds the final ordinary pipe at this very tile.
                    path=intake(wm,tile(position(water)),[r for r in all_rows if r is not water])
                    if not path:
                        raise ValueError("化工区缺少取水线路")
                    chem.rows.remove(water)
                    made.append(Block("water-chemical",path))
                    return made,edges
                except ValueError as exc:
                    errors[str(exc)]+=1
    raise ValueError(f"化工区需要补充勘察 {errors.most_common(2)}")
