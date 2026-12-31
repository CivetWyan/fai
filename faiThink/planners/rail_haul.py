"""Survey a pair of one-way lines and plan independently fed station aprons."""
from collections import Counter
from math import dist

from faiThink.core.registry import position
from faiThink.planners.bus_blocks import Block,tile,turn
from faiThink.planners.rail_network import equipment
from faiThink.planners.railway import face,point
from faiThink.skills.base import DELTAS,part

BELT="transport-belt"
ARM="fast-inserter"
POLE="small-electric-pole"


def aprons(fb,origin,heading,length,ore,key,*,spacing=6,cars=1,exit_length=0):
    """One independent feed and outlet per wagon and a dedicated engine fuel tap."""
    if type(cars)!=int or not 1<=cars<=8:
        raise ValueError("固体矿运需要 1 至 8 节独立车厢")
    q=fb._call("rail_network","design",origin,heading,length,[dict(id="ore",wagons=[ore]*cars)],
               name="FAI-"+key,spacing=spacing,exit_length=exit_length)
    import rail_network
    base=Block(key+"-unload")
    field=Block(key+"-load")
    refuel=Block(key+"-refuel")
    stops={r["role"]:r for r in q["stops"]}
    for row in equipment(q):
        b=field if row.get("platform")==stops["load"]["title"] or position(row)==position(stops["load"]) else base
        if position(row)==position(stops["fuel"]):
            b=refuel
        b.rows.append(row)
    f=face(*heading)
    back=turn(f,2)
    def at(u,v):
        return point(origin,heading,u,v)
    def pole(b,u,v,name=POLE):
        b.rows.append(part(name,*at(u,v)))
    outlets=[]
    inlets=[]
    for car in range(cars):
        a=7*car
        # Adjacent platform belts must not spill onto the next car's
        # feeder. Turn away from the track at each independent outlet.
        outflow=turn(back,1) if cars>1 else back
        inflow=turn(f,-1) if cars>1 else f
        for k in range(6):
            base.rows.append(part(BELT,*at(a+13.5-k,-4.5),outflow if k==5 else back,material=ore))
            field.rows.append(part(BELT,*at(length-a-13.5+k,spacing+4.5),f,material=ore))
        inlet=at(length-a-13.5,spacing+4.5)
        outlet=at(a+8.5,-4.5)
        if cars>1:
            inlet=at(length-a-13.5,spacing+5.5)
            field.rows.append(part(BELT,*inlet,inflow,material=ore))
        field.port("input",ore,*tile(inlet),inflow,450)
        base.port("output",ore,*tile(outlet),outflow,450)
        outlets.append(outlet)
        inlets.append(inlet)
    for u in (2.5,*(7.5+7*i for i in range(cars+1))):
        name=POLE if u==2.5 else "medium-electric-pole"
        pole(base,u,-2.5,name)
        pole(field,length-u,spacing+2.5,name)
    engine=stops["fuel"]["engine"]
    lead=sum((a-b)*u for a,b,u in zip(engine,origin,heading))+.5
    refuel.rows.append(part(ARM,*at(lead,27.5),turn(f,1),material="coal",refuel=True))
    fuel=at(lead,28.5)
    refuel.rows.append(part(BELT,*fuel,turn(f,-1),material="coal"))
    refuel.port("input","coal",*tile(fuel),turn(f,-1),12)
    pole(refuel,lead+1,27.5)
    reserved=set().union(*(rail_network.clearance(r) for r in q["rail"]))
    blocks=[base,field,refuel]
    spec=dict(rails=q["rail"],sections=q["sections"],stops=q["stops"],signals=q["signals"],
              service=q["services"][0],rolling=q["services"][0]["rolling"],product=ore,transport="belt",
              reserved_cells=sorted(map(list,reserved)),origin=list(origin),heading=list(heading),
              length=length,traffic="right",spacing=spacing,outlet=outlets[0],inlet=inlets[0],fuel_belt=fuel,
              rail_cost=q["materials"]["rail"],label="双线右行铁路 "+ore)
    if exit_length:
        spec["exit_length"]=exit_length
    if cars>1:
        spec.update(inlets=inlets,outlets=outlets)
    return blocks,spec,reserved


def options(fb,free,source,target,ore,key):
    """Fit the longest useful straight corridor on the measured grid, including both turns."""
    from faiThink.planners.bus_layout import offsets,space
    distance=dist(source,target)
    if distance<210:
        return
    for heading in sorted(DELTAS.values(),key=lambda d:dist(point(source,d,1),target)):
        lengthwise=int(sum((b-a)*u for a,b,u in zip(source,target,heading)))
        if lengthwise<distance*.52:
            continue
        sites=[]
        start=[0,1] if heading[0] else [1,0]
        for length in range(min(660,lengthwise+12)//2*2,max(111,int(distance*.39)),-24):
            blocks,spec,tracks=aprons(fb,start,heading,length,ore,key)
            shape=tracks|set().union(*(space(b) for b in blocks))
            for a,b in offsets(free,shape):
                if a%2 or b%2:
                    continue
                def gap(port,q):
                    x,y=spec[port]
                    return dist((x+a,y+b),q)
                local,remote=gap("outlet",source),gap("inlet",target)
                if local+remote>distance*.82 or max(local,remote)>distance*.57:
                    continue
                rank=local+remote+.25*max(local,remote)+.10*length
                sites.append((rank,[start[0]+a,start[1]+b],length))
        tried=[]
        for _,origin,length in sorted(sites):
            if any(dist(origin,other)<22 and abs(n-length)<20 for other,n in tried):
                continue
            tried.append((origin,length))
            yield aprons(fb,origin,heading,length,ore,key)
            if len(tried)>=4:
                break


def fuels(wm,land,key,near):
    from faiThink.plan.feed_repair import access,live_belts
    # Only an industrial-side branch may supply locomotives.
    taps=list(access(live_belts(wm,"coal",1),land,4))
    for x,y,f,u,v in sorted(taps,key=lambda row:dist(row[:2],near)):
        q=Block(key+"-coal")
        q.add(ARM,x+u,y+v,turn(f,2),fuel_tap=True,material="coal")
        q.add(BELT,x+2*u,y+2*v,f,material="coal")
        q.port("output","coal",x+2*u,y+2*v,f,12)
        a,b=x+u,y+v
        if not any(max(abs(p["pos"][0]-a-.5),abs(p["pos"][1]-b-.5))<2.5
                   for p in wm.registry.local(wm.surface,POLE)):
            choices=[(a+i,b+j) for i in range(-2,3) for j in range(-2,3)
                     if (a+i,b+j) in land and i*v!=j*u]
            if not choices:
                continue
            q.add(POLE,*min(choices,key=lambda pt:dist(pt,(a,b))))
        yield q


def underpasses(wm,spec,free):
    """Allow an underground belt under straight, surveyed, two-tile sections."""
    from faiThink.skills.base import direction,footprint
    from faiThink.skills.freight import receipt
    def span(row):
        if row["item"]!="straight-rail" or direction(row["direction"])%4:
            return False
        dx,dy=(0,1) if direction(row["direction"])%8==4 else (1,0)
        # Both sides must have room for a real, unobstructed entrance and
        # exit. Do not use diagonal rails or the footprint of any station.
        cells=footprint(row)
        return len(cells)==4 and all((i+u*dx,j+u*dy) in cells or (i+u*dx,j+u*dy) in free
                                     for i,j in cells for u in (-1,1))
    for r in spec["rails"]:
        if span(r):
            yield r
    if not spec.get("shared_with"):
        return
    for p in wm.registry.projects.values():
        if (p.get("owner")!="self" or p.get("surface")!=wm.surface
                or p.get("id")!=spec["shared_with"] and not (p.get("kind")=="retired-rail"
                and p.get("status")=="retired" and p.get("replacement")==spec["shared_with"])):
            continue
        for row in p.get("rails",p["parts"]):
            if not span(row):
                continue
            e=receipt(wm,p,position(row),"straight-rail")
            if e and e.get("dir")==direction(row["direction"]):
                yield row


def haul(wm,fb,tech,land,bank,ports,ore,key,*,shared_with=None):
    from faiThink.planners.branches import connect,foundation
    from faiThink.planners.rail_audit import projection
    from faiThink.planners.bus_audit import audit
    if (not {"railway","automated-rail-transportation","electric-energy-distribution-1"}<=wm.done or wm.surface!="nauvis"
            or wm.mem.get("shared") or wm.players or not ports or not bank.ports):
        return
    target=bank.ports[0]["feed_from"]
    source=min((q["feed_from"] for q in ports),key=lambda pt:dist(pt,target))
    free=land-bank.cells()
    from itertools import chain
    from faiThink.planners.rail_dispatch import candidates
    proposals=candidates(wm,free,source,target,ore,key)
    if not shared_with:
        proposals=chain(proposals,options(fb,free,source,target,ore,key))
    for ends,spec,reserved in proposals:
        if shared_with and spec["shared_with"]!=shared_with:
            continue
        base,field=ends[:2]
        blocks=[bank,*ends]
        links=[(bank.key,field.key,ore),(base.key,"existing-inlet",ore)]
        if len(ends)==3:
            used=set().union(*(b.cells() for b in ends))
            fuel=next(fuels(wm,free-used-reserved,key,spec["fuel_belt"]),None)
            if not fuel:
                continue
            blocks.append(fuel)
            links.append((fuel.key,ends[2].key,"coal"))
        elif not (spec.get("initial_coal")==20 and spec.get("shared_order",{}).get("load_siding_only")):
            continue
        paths=list(underpasses(wm,spec,free-reserved-set().union(*(e.cells() for e in ends))))
        for port in sorted(ports,key=lambda p:dist(spec["outlet"],p["feed_from"]))[:2]:
            try:
                made,edges=connect(wm,fb,tech,land-reserved,blocks,[port],links,key,validate=False,
                                   underpasses=paths)
                parts=[r for b in ends for r in b.rows]
                remaining=[b for b in made if b not in ends]
                info=dict(spec,id="dual-"+key,parts=parts)
                projected=Block("rail",list(projection(info)))
                result=audit([foundation(wm),*remaining,projected],wm.registry.projects["steam-1"]["pole"])
                if result["issues"]:
                    continue
            except ValueError:
                continue
            spec["materials"]=dict(Counter(r["item"] for r in parts))
            edges[0]["rail_project"]=info|{"materials":spec["materials"]}
            return remaining,edges


def trial(wm,source=None,ores=("iron-ore","coal","copper-ore","stone")):
    """Find a compact training corridor inside a single surveyed view, still strictly right-hand."""
    from faiThink.io.faibuild import FaiBuild
    from faiThink.planners.bus_layout import offsets,space
    from faiThink.planners.site_select import Site
    from faiThink.planners.power_poles import electrify
    from faiThink.planners.regional import bank_for
    from faiThink.planners.branches import tech_for
    from faiThink.skills.electric import nearest_pole
    if not wm.complete or wm.players or wm.mem.get("shared") or wm.surface!="nauvis":
        raise ValueError("独立铁路试车需要完整现场")
    site=Site(wm)
    fb=FaiBuild()
    src=source or nearest_pole(wm,wm.local["base"],wm.mem.get("power",{}).get("network"))
    if not src or not wm.visible(src):
        raise ValueError("试车场附近没有接电点")
    ox,oy=wm.view["origin"]
    free={(i+ox,j+oy) for j,row in enumerate(wm.view["grid"])
          for i,c in enumerate(row) if c=="." and site.free((i+ox,j+oy))}
    deposits=[(q["name"],[sum(z)/len(z) for z in list(zip(*q["tiles"]))[:2]])
              for q in wm.view["resources"] if q["name"] in ores and len(q["tiles"])>=6]
    area=fb._call("resource_site","site",wm.view)
    trials=[]
    tech=tech_for(wm)
    for heading in DELTAS.values():
        for spacing,length in ((6,82),(12,80),(16,80)):
            start=[0,1] if heading[0] else [1,0]
            ends,spec,tracks=aprons(fb,start,heading,length,"iron-ore","trial",spacing=spacing)
            shape=tracks|set().union(*(space(b) for b in ends))
            for a,b in offsets(free,shape):
                if a%2 or b%2:
                    continue
                origin=[start[0]+a,start[1]+b]
                inlet=point(origin,heading,length-13.5,spacing+6.5)
                outlet=point(origin,heading,8.5,-4.5)
                for ore,target in deposits:
                    score=dist(inlet,target)+.35*dist(outlet,src)+ores.index(ore)*16
                    trials.append((score,origin,heading,spacing,length,ore,target))
    for _,origin,heading,spacing,length,ore,target in sorted(trials)[:10]:
        ends,spec,tracks=aprons(fb,origin,heading,length,ore,"trial",spacing=spacing)
        base,field,refuel=ends
        # Only the standalone trial, without a factory fuel belt, has a startup coal box.
        fuel=spec["fuel_belt"]
        refuel.rows=[d for d in refuel.rows if position(d)!=fuel]
        refuel.rows.append(part("wooden-chest",*fuel))
        rows=[d for b in ends for d in b.rows]
        land=free-tracks-set().union(*(space(b) for b in ends))
        reduced=dict(area)
        x0,y0=area["origin"]
        reduced["rows"]=["".join(c if (i+x0,j+y0) in land else "#" for i,c in enumerate(row))
                         for j,row in enumerate(area["rows"])]
        mask=free-tracks
        islands=fb._call("district","_connected",mask)
        for bank in bank_for(fb,reduced,land,tech,ore,target,spec["inlet"],60,30,"trial-mine"):
            issues=[]
            ports=bank.ports+field.ports
            edges,_,extra=fb._call("district_links","connect",bank.rows+rows,ports,mask,islands,
                             [(bank.key,field.key,ore)],issues,tech,{})
            if issues or not edges:
                continue
            parts=rows+bank.rows+extra
            powered=[r for r in parts if r["item"]=="electric-mining-drill"]
            try:
                electrify(wm,parts,powered,src,forbidden=tracks)
            except ValueError:
                continue
            if not site.fits(parts):
                continue
            return dict(spec,rows=parts,resource=ore,trial_fuel=fuel,
                        materials=dict(Counter(r["item"] for r in parts)))
    raise ValueError("当前可见区域容不下双线试车场、回环与矿区接驳带")
