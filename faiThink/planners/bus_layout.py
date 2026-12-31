"""Site a complete material graph using surveyed tiles and faiBuild's district router."""
import math
from collections import Counter

from faiThink.io.faibuild import FaiBuild
from faiThink.planners.bus_blocks import (COPPER, GREEN, IRON, RED, Block, extraction, laboratory,
                                        rotate, science, smelters, steam_row, tile)
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, footprint, part

LINKS=(("mine-iron-ore","smelting","iron-ore"),("mine-copper-ore","smelting","copper-ore"),
       ("mine-coal","smelting","coal"),("smelting","power","coal"),
       ("smelting","production",IRON),("smelting","production",COPPER),
       ("production","laboratory",RED),("production","laboratory",GREEN))
EXTEND=26


def ground(wm):
    site=Site(wm)
    x0,y0=wm.view["origin"]
    land={(x+x0,y+y0) for y,row in enumerate(wm.view["grid"])
          for x,c in enumerate(row) if c=="." and site.free((x+x0,y+y0))}
    water={(x+x0,y+y0) for y,row in enumerate(wm.view.get("fluid_grid",[])) for x,c in enumerate(row)
           if wm.view.get("fluid_legend",{}).get(c)=="water"}
    grid=wm.view.get("resource_grid")
    if grid:
        resources={(x+x0,y+y0) for y,row in enumerate(grid) for x,c in enumerate(row) if c!="."}
    else:
        # The mirror only emits a resource grid if a tile list was truncated.
        rows=wm.view.get("resources")
        if rows is None or any(r.get("count",0)>len(r.get("tiles",[])) for r in rows):
            raise ValueError("当前视野缺少矿物分布，换区复查")
        resources={(x,y) for r in rows for x,y,*_ in r.get("tiles",[])}
    return land,water,resources


def offsets(allowed, shape):
    """Each bit in a row represents a possible x coordinate of the translated shape."""
    if not allowed or not shape:
        return
    left=min(x for x,_ in allowed)
    top=min(y for _,y in allowed)
    bottom=max(y for _,y in allowed)
    rows=[0]*(1+bottom-top)
    for x,y in allowed:
        rows[y-top] |= 1 << (x-left)
    a=min(x for x,y in shape)
    b=min(y for x,y in shape)
    # Starting with the extremal positions tends to reject crowded sites early.
    points=[(x-a,y-b) for x,y in sorted(shape)]
    h=max(y for x,y in points)
    points=points[::2]+points[1::2][::-1]
    for j in range(len(rows)-h):
        mask=rows[j+points[0][1]]
        for x,y in points:
            mask &= rows[j+y] >> x
            if not mask:
                break
        while mask:
            bit=mask&-mask
            yield left+bit.bit_length()-1-a,top+j-b
            mask-=bit


def space(b,extension=0):
    cells=b.cells()
    for p in b.ports:
        x,y=tile(p["belt"])
        i,j=tile(p["feed_from"])
        cells.add((2*i-x,2*j-y))
    for lane in b.lanes:
        x,y=tile(lane["end"])
        a,c=tile(lane["start"])
        ux,uy=(x>a)-(x<a),(y>c)-(y<c)
        if lane["item"] not in (IRON,COPPER):
            # Dead ends of the ore bus must never side-load another link.
            if extension and not any(p["kind"]=="output" and tile(p["belt"])==(x,y) for p in b.ports):
                cells.add((x+ux,y+uy))
            continue
        for i in range(1,extension+1):
            cells.update((x+ux*i+uy*k,y+uy*i-ux*k) for k in (-1,0,1))
    return cells


def choose(block, allowed, goals, water=None, spread=8, limit=6, extension=0, *, sinks=None):
    """Score the physical entrances, so a district facing the wrong way costs more."""
    candidates=[]
    for turn in range(4):
        b=block.move(turn,0,0)
        ports=[(*tile(p["feed_from"]),*goals[p["item"]]) for p in b.ports
               if p["kind"]=="input" and p["item"] in goals]
        if sinks:
            ports.extend((*tile(p["feed_from"]),*sinks[p["item"]]) for p in b.ports
                         if p["kind"]=="output" and p["item"] in sinks)
        need=space(b,extension)
        pad=next((r for r in b.rows if r.get("reserve_pad") and r["item"]=="cargo-landing-pad"),None)
        for x,y in offsets(allowed,need):
            if pad and ((pad["x"]+x)%2 or (pad["y"]+y)%2):
                continue
            if water is not None:
                dx,dy=rotate((-1,0),turn)
                if not all((x+dx+dy*i,y+dy-dx*i) in water for i in (-1,0,1)):
                    continue
            cost=sum(abs(x+i-u)+abs(y+j-v) for i,j,u,v in ports)
            candidates.append((cost,turn,x,y))
    taken=[]
    for cost,turn,x,y in sorted(candidates):
        if any(turn==a and abs(x-u)+abs(y-v)<spread for a,u,v in taken):
            continue
        taken.append((turn,x,y))
        yield cost,block.move(turn,x,y)
        if len(taken)==limit:
            return


def outlets(blocks):
    return {p["item"]:tile(p["feed_from"]) for b in blocks for p in b.ports if p["kind"]=="output"
            and (not p.get("ore_bank") or p["ore_bank"]==p["block"])}


def route(fb,blocks,land,tech,links=LINKS):
    rows=[r for b in blocks for r in b.rows]
    ports=[p.copy() for b in blocks for p in b.ports]
    mask=land.copy()
    for b in blocks:
        mask -= space(b,EXTEND) - space(b)
    issues=[]
    islands=fb._call("district","_connected",mask)
    edges,unlinked,extra=fb._call("district_links","connect",rows,ports,mask,islands,
                                 list(links),issues,tech,{})
    if issues or any(not p.get("ore_bank") or p["kind"]!="output" for p in unlinked) or len(edges)!=len(links):
        missing=[f"{i.get('item','?')}→{i.get('target','?')}" for i in issues]
        raise ValueError("跨区传送带不通 "+str(missing))
    i=0
    for edge in edges:
        n=edge["tiles"]
        edge["key"]="link-"+edge["source"]+"-"+edge["item"]
        pieces=extra[i:i+n]
        i+=n
        for row in pieces:
            row["material"]=edge["item"]
        blocks.append(Block(edge["key"],pieces))
    return edges


def wire(fb,blocks,land,tech,source=None):
    """Connect the actual pole components, including the starter grid if provided."""
    rows=[]
    mask=land.copy()
    for b in blocks:
        mask -= space(b,EXTEND)-space(b)
        for q in b.ports:
            if q.get("ore_bank") and q["ore_bank"]!=q["block"]:
                mask-=fb._call("district","_access",q)
        for r in b.rows:
            rows.append(dict(r,block=b.key+"-"+r.get("section","")))
    if source:
        rows.append(part("small-electric-pole",*source,block="starter"))
    extra=[]
    _,groups=fb._call("district","_power",rows,mask,[],extra,tech)
    if groups!=1:
        raise ValueError("供电干线有断点")
    if extra:
        blocks.append(Block("grid",extra))


def plan(wm, *, variants=6):
    # Size the opening from the deposit. Very tight sites still have to
    # admit the first boiler, labs and the second smelter feeds.
    try:
        return layout(wm,variants,fill=True)
    except ValueError:
        return layout(wm,variants,fill=False)


def layout(wm,variants,*,fill):
    if wm.surface!="nauvis" or not wm.complete or not wm.fresh("view"):
        raise ValueError("规划总线需要完整、当前的新地星视野")
    tech=sorted(wm.done)
    fb=FaiBuild()
    land,water,resources=ground(wm)
    area=fb._call("resource_site","site",wm.view)
    x0,y0=area["origin"]
    # Include reserved, possibly damaged footprints missing from the live grid.
    area["rows"]=["".join("#" if c=="." and (x0+i,y0+j) not in land else c
                            for i,c in enumerate(row)) for j,row in enumerate(area["rows"])]
    mines=[]
    available=land-resources
    for ore,rate in (("iron-ore",300),("copper-ore",120),("coal",180)):
        b=extraction(fb,area,tech,ore,rate)
        if fill:
            from faiThink.planners.fields import field_options,DRILL
            seed=next((r["x"],r["y"]) for r in b.rows if r["item"]==DRILL)
            need={"iron-ore":270,"copper-ore":180,"coal":120}[ore]
            for option in field_options(fb,area,land,tech,ore,seed,wm.pos,rate,b.key):
                if (any(port["feed_per_min"]>=need for port in option.ports[1:])
                        and not any(space(option)&space(prior) for prior in mines)):
                    b=option
                    break
        if not b.cells()<=land or any(b.cells() & old.cells() for old in mines):
            raise ValueError(f"{ore} 矿区与现有建筑冲突")
        mines.append(b)
        available-=space(b)
    errors=Counter()
    furnace=smelters(fb,tech)
    power=steam_row()
    lab=laboratory()
    for mode in ("opposite","same"):
        packs=science(fb,tech,mode)
        feed=outlets(mines)
        layouts=[]
        for first,smelt in choose(furnace,available,feed,limit=variants):
            free=available-space(smelt)
            for second,lines in choose(packs,free,outlets([smelt]),limit=2,extension=EXTEND):
                layouts.append((first+second,smelt,lines))
        for _,smelt,lines in sorted(layouts,key=lambda t:t[0]):
            free=available-space(smelt)-space(lines,EXTEND)
            stations=list(choose(power,free,outlets([smelt]),water=water,limit=2))
            for _,station in stations:
                for _,labs in choose(lab,free-space(station),outlets([lines]),limit=2):
                    blocks=[*mines,smelt,lines,station,labs]
                    try:
                        edges=route(fb,blocks,land,tech)
                        source=wm.registry.projects.get("steam-1",{}).get("pole")
                        wire(fb,blocks,land,tech,source)
                        from faiThink.planners.bus_audit import audit
                        report=audit(blocks,source)
                        if report["issues"]:
                            raise ValueError(report["issues"][0])
                    except ValueError as exc:
                        errors[str(exc)]+=1
                        continue
                    return blocks,edges
            if not stations:
                errors["没有足够的岸线"]+=1
        if not layouts:
            errors["红绿瓶区与冶炼区无法并排落地"]+=1
    raise ValueError(f"需要补扫总线厂址 {errors.most_common(3)}")
