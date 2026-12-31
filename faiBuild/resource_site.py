"""Only plan on visible deposits. Stock is per tile, never an extrapolated sample."""
from collections import defaultdict
import json
import math
from pathlib import Path

import geo
import industry as I
import survey
import terrain

DATA=Path(__file__).with_name("data")
WORLD=json.loads((DATA/"resource_prototypes.json").read_text(encoding="utf8"))["planets"]
FACTS=json.loads((DATA/"extraction.json").read_text(encoding="utf8"))
MACHINES=FACTS["machines"]
RESOURCES=FACTS["resources"]


def square(centre,r):
    x,y=centre
    return {(i,j)for i in range(x-r,x+r+1)for j in range(y-r,y+r+1)}


def source(world,item):
    p=WORLD.get(world,{})
    if item in p.get("tiles",{}).values():return "shore",None
    for name,spec in p.get("resources",{}).items():
        if item in spec["products"]:
            return ("well" if spec["category"]=="basic-fluid" else "solid"),name
    raise ValueError(f"{I.resources.NAMES.get(world,world)}不能直接采集 {item}。请按星球资源表规划加工或运输。")


def readings(v):
    ores={}
    for row in v.get("resources") or []:
        name=row["name"]
        if not isinstance(name,str)or not name:raise ValueError("每片矿床必须有资源名。")
        pts=row.get("tiles",[])
        count=I.required(row.get("count",len(pts)),"矿格数",hi=4e6,integer=True,allow_zero=True)
        if count<len(pts):raise ValueError("矿格明细数量超过了汇总。")
        if count>len(pts)and not v.get("resource_grid"):
            raise ValueError("矿格明细有抽样，缺少矿格占用层。请缩小视野并补扫矿区。")
        for t in pts:
            if len(t)!=3:raise ValueError("每个矿格都需要 x、y 和剩余量。")
            pt=I.coord(t[:2],"矿格坐标")
            qty=I.required(t[2],"矿格剩余量",hi=4294967295,integer=True)
            if pt in ores:raise ValueError("同一格矿床被重复计入。")
            ores[pt]=(name,qty)
    return ores


def layers(v):
    """One visible layer at a time. An R with no name is a blocker."""
    ores=readings(v)
    origin=I.coord(v["origin"])
    size=survey._rows(v["grid"])
    rg=v.get("resource_grid")
    if rg is not None and (survey._rows(rg)!=size or set("".join(rg))-set(".?R")):
        raise ValueError("矿格占用层需与视野同尺寸，内容为 .、R 或 ?。")
    fi=v.get("fluid_grid")
    if fi and survey._rows(fi)!=size:raise ValueError("液体层与视野尺寸不一致。")
    ground=v.get("ground")
    names=WORLD.get(v.get("surface"),{}).get("tiles",{})
    if ground and survey._rows(ground)!=size:raise ValueError("地板层与视野尺寸不一致。")
    for j,row in enumerate(v["grid"]):
        for i,c in enumerate(row):
            if c=="?":continue
            pt=origin[0]+i,origin[1]+j
            ore=ores.get(pt)
            fluid=(v.get("fluid_legend")or{}).get(fi[j][i]) if fi else None
            by_tile=names.get((v.get("ground_legend")or{}).get(ground[j][i]))if ground else None
            if rg and rg[j][i]=="R" and not ore and not (fluid or by_tile):
                yield pt,("R",0)
            elif (rg and (rg[j][i]=="?" or (rg[j][i]=="R")!=bool(ore))
                or (fluid and by_tile and fluid!=by_tile) or (ore and (by_tile or fluid))):
                yield pt,("?",0)
            elif ore:yield pt,ore
            elif fluid or by_tile:yield pt,(fluid or by_tile,None)
            else:yield pt,None


def site(view,**opts):
    """Merge the same views as fieldmap, retiring resources when a newer frame is empty."""
    opts.pop("keep_resources",None)
    area=survey.site(view,keep_resources=False,**opts)
    if area.get("truncated"):raise ValueError("采集区观测不完整，请缩小范围或补扫。")
    frames=view.get("views",[view])
    if len(area["rows"])*len(area["rows"][0])>260000:raise ValueError("请把采集区缩小到 26 万格以内。")
    observations=area.get("observations",{})
    earliest=area.get("snapshot_tick",0)or 0
    earliest-=observations.get("max_age",earliest)
    stamps={}
    prior={}
    old_drills=set()
    for frame in frames:
        v=survey.expand_view(frame)
        tick=v.get("tick",v.get("t",0))
        if "views" in view and tick<earliest:continue
        for p,val in layers(v):
            if terrain.zone(area,p)in ("?"," "):continue
            if stamps.get(p,-1)>tick:continue
            if stamps.get(p)==tick and val!=prior.get(p):
                # At the same tick a sampled-out R confirms occupancy.
                # It does not contradict another frame's detailed reading.
                old=prior.get(p)
                if val==("R",0)and old and old[1]:val=old
                elif old==("R",0)and val and val[1]:pass
                else:val=("?",0)
            stamps[p]=tick
            if val:prior[p]=val
            else:prior.pop(p,None)
        for e in v.get("entities")or []:
            name=e.get("ghost")or e.get("name")
            if (geo.etype(name)=="mining-drill" or e.get("type")=="mining-drill")and e.get("pos"):
                xy=tuple(math.floor(x)for x in e["pos"])
                old_drills.add((xy,MACHINES.get(name,{}).get("radius",2)))
    resources=defaultdict(list)
    liquids=defaultdict(list)
    unknown=[]
    for pt,(name,qty) in sorted(prior.items()):
        if name in ("?","R"):unknown.append(list(pt))
        elif qty is not None:resources[name].append([*pt,qty])
        else:liquids[name].append(list(pt))
    area.update(resources=[dict(name=k,tiles=v)for k,v in sorted(resources.items())],liquids=dict(liquids),
                unknown_resources=unknown,working_drills=[[*pt,r]for pt,r in sorted(old_drills)])
    for field in ("inputs","outputs","access"):
        if field in view:area[field]=view[field]
    return survey.normalize(area)


def split(area,world,item):
    mode,resource=source(world,item)
    x0,y0=area["origin"]
    rows=area["rows"]
    w,h=len(rows[0]),len(rows)
    if w*h>260000:raise ValueError("请把采集区缩小到 26 万格以内。")
    land=terrain.parse(area)
    unknown={I.coord(p)for p in area.get("unknown_resources",[])}
    unknown.update((x0+i,y0+j)for j,row in enumerate(rows)for i,c in enumerate(row)if c=="?")
    ores=readings(area)
    if area.get("resource_grid") is not None:
        raise ValueError("请通过 view 传入原始矿格占用层，或在 area 中提供已核对的矿格明细。")
    blocked=set(unknown)
    for p in area.get("working_drills",[]):
        blocked.update(square(I.coord(p[:2]),I.required(p[2],"采矿范围",integer=True,hi=32,allow_zero=True)))
    wet={}
    for name,tiles in (area.get("liquids")or {}).items():
        for t in tiles:
            pt=I.coord(t)
            if pt in wet or pt in ores:raise ValueError("液体格与其他资源重叠。")
            wet[pt]=name
    for pt,(name,amount) in ores.items():
        if name!=resource:blocked.add(pt)
    land-=blocked
    land.difference_update(wet)
    deposits={p:n for p,(k,n) in ores.items()if p in land and k==resource}
    if mode=="shore":
        deposits={p:None for p,n in wet.items()if n==item and p not in blocked and terrain.zone(area,p)in "~oD"}
    if not deposits:
        if unknown:raise ValueError("可见范围内没有可用的目标矿格或岸线，请补扫并提供矿格余量或液体种类。")
        raise ValueError(f"缺少可用的 {resource or item}。采矿需提供可见矿格和余量，海岸需有实测液体类型。")
    if len(deposits)>24000:raise ValueError("目标矿格过多，请按采集工区拆分选区。")
    return mode,resource,land,deposits,blocked,unknown


def recheck(design,view,current=None):
    """Permit coverage of the intended deposit, never another mineral or hidden tile."""
    sites=design.get("source_sites")or [design["source_site"]]
    current=current or site(view)
    needed={tuple(t)for s in sites for t in s["survey"]}
    footprint={t for e in design["place"] for t in survey.yard.tiles(e)}
    links={tuple(map(math.floor,v["feed_from"])) for v in design["ports"] if v.get("feed_from")}
    zone=footprint|links|needed
    ores=readings(current)
    unknown=set(map(tuple,current["unknown_resources"]))
    blind={t for t in zone if terrain.zone(current,t)in (" ","?")or t in unknown}
    if blind:return dict(blind=sorted(blind))
    allowed={s["resource"]for s in sites if s.get("resource")}
    if any(p in ores and ores[p][0]not in allowed for p in zone):
        return dict(changed="设备或接口下方出现其他资源，需重新排布。")
    for x,y,r in current["working_drills"]:
        if not square((x,y),r).isdisjoint(zone):
            return dict(changed="已有采矿机与预计采集区重叠。")
    for s in sites:
        if s["type"]=="shore":
            wet=set(map(tuple,current["liquids"].get(s["item"],[])))
            if not set(map(tuple,s["intakes"]))<=wet:return dict(changed="岸线或液体类型已改变。")
        else:
            checked={(x,y):n for x,y,n in s["deposits"]}
            initial=all(ores.get(p)==(s["resource"],q) for p,q in checked.items())
            if not initial:return dict(changed="矿床余量或矿格位置已变化，请重新核算。")
            if any(tuple(t)in ores and tuple(t)not in checked for t in s["survey"]):
                return dict(changed="采集范围内出现新矿格，请重新排布。")
    return {}
