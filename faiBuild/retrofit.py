"""Non-destructive extensions and scoped upgrades for existing factories."""
from collections import Counter
import copy
import hashlib
import json
import math

import extend
import geo
import industry as I
import integrity
import router
import survey
import terrain
import yard
import upgrade_order


def _direction(e):
    return I.DIR.get(e.get("direction"),e.get("direction",0))


def _tile(pt):
    return tuple(map(math.floor,pt))


UPDATES={"patch","ring","bus","extend"}


def _protected(row):
    pending=row.get("deconstruct")or row.get("upgrade_to")
    return bool(row.get("protected") or pending or row.get("summary") or
                row.get("force")not in (None,"player") or row.get("ghost"))


def from_observation(view,kind,options=None):
    """Only the same fully observed device can be upgraded or tapped in its own footprint."""
    area,live=survey.capture(view,**(options or {}))
    if area.get("truncated")or not area.get("surface"):raise ValueError("改造前需要完整的地表和现场设备记录。")
    old=normalize(dict(entities=live.get("entities",[])))
    old["surface"]=area["surface"]
    old["surveyed"]=True
    cells=list(map(list,area["rows"]))
    x,y=area["origin"]
    count=Counter(t for r in live.get("entities",[])for t in survey.footprint(r))
    for e in old["place"]:
        ty=geo.etype(e["item"])
        if e.get("protected"):continue
        if kind=="ring"and ty not in ("transport-belt","underground-belt"):continue
        if kind in ("bus","extend")and (ty!="transport-belt" or e.get("wired")or e.get("circuit")):continue
        if kind=="patch"and ty not in ("transport-belt","underground-belt","splitter","assembling-machine","inserter","furnace"):continue
        footprint=yard.tiles(e)
        if not all(terrain.zone(area,p)=="R"and count[p]==1 for p in footprint):continue
        for i,j in footprint:cells[j-y][i-x]="M"
    measured=dict(area,rows=["".join(r)for r in cells])
    return measured,old


def world_check(old,world):
    if old.get("surface")and old["surface"]!=world:
        raise ValueError("工厂现场与目标地表不符。")


def normalize(existing):
    """Only explicit design objects, view entities or decoded blueprints, never a file path."""
    if not isinstance(existing,dict):
        raise ValueError("现有产线需要设计对象或实际视野。")
    if "place" in existing:
        result=copy.deepcopy(existing)
    else:
        raw=existing.get("blueprint",existing)
        if not isinstance(raw,dict):
            raise ValueError("载入现有蓝图请传入解码的 blueprint 对象，或保留 place。")
        if "views"in raw:
            _,raw=survey.capture(raw)
        raw=survey.expand_view(raw)
        entities=raw.get("entities")or []
        if raw.get("truncated"):
            raise ValueError("现有工厂快照不全，不能据此改造。")
        wired={w[i]for w in raw.get("wires",[])for i in (0,2)}
        placed=[]
        shift=I.coord(existing.get("offset",[0,0]))
        for r in entities:
            if r.get("type") in ("character","resource","entity-ghost","item-entity","tile-ghost")or r.get("ghost"):
                continue
            if r.get("pos"):
                x,y=r["pos"]
            else:
                x,y=r["position"]["x"],r["position"]["y"]
            e=dict(item=r["name"],x=x+shift[0],y=y+shift[1],direction=r.get("direction",r.get("dir",0)))
            for k in ("recipe","quality","control_behavior","circuit","filters","output_priority","input_priority",
                      "filter","items","recipe_quality","override_stack_size","tags","priority"):
                if k in r and not (k=="items"and "pos"in r):e[k]=copy.deepcopy(r[k])
            if _protected(r):e["protected"]=True
            if r.get("entity_number") in wired or r.get("wires") or r.get("circuit_networks")or r.get("circuit_wires"):
                e["wired"]=True
            if r.get("type") in ("input","output"):
                e["type"]=r["type"]
            elif r.get("belt_to_ground_type") or r.get("underground") or r.get("io"):
                e["type"]=r.get("belt_to_ground_type")or r.get("underground")or r.get("io")
            if geo.etype(e["item"])=="underground-belt"and ("pair"in r and
                    (not r["pair"] or isinstance(r["pair"],dict)and r["pair"].get("off_view"))):
                e["protected"]=True
            placed.append(e)
        result={k:copy.deepcopy(existing[k])for k in ("ports","taken","supply","observed_spare") if k in existing}
        result["place"]=placed
        if raw.get("surface"):result["surface"]=raw["surface"]
    if not result["place"] or len(result["place"])>100000:
        raise ValueError("需要 1 到 100000 个现有实体。")
    for e in result["place"]:
        if _protected(e):e["protected"]=True
        if _direction(e) not in geo.VEC and geo.etype(e["item"])in set(geo.BELT_TYPES)|{"inserter"}:
            raise ValueError("传送带和机械臂应给出四向朝向")
        for k in ("x","y"):
            e[k]=I.required(e[k],k,lo=-1000000,hi=1000000,allow_zero=True)
        if e.get("filters"):
            e["filters"]=[t if isinstance(t,str)else t["name"] for t in e["filters"]]
    for field in ("taken","supply","observed_spare"):
        if field in result:
            result[field]={I.plan.ref.resolve(k):I.required(v,k,allow_zero=True) for k,v in result[field].items()}
    return result


def fingerprint(existing):
    keys=("item","direction","quality","type","recipe","control_behavior","circuit","filters",
          "protected","wired","filter","output_priority","input_priority","copper_to","x","y","recipe_quality",
          "items","override_stack_size","tags","priority")
    def line(e):
        t={k:e[k] for k in keys if k in e}
        t['direction']=_direction(e)
        return json.dumps(t,sort_keys=True,separators=(",",":"))
    return hashlib.sha256("\n".join(sorted(map(line,existing["place"]))).encode("utf8")).hexdigest()


def _belt_links(place):
    """Unambiguous successors. Never upgrade half a pair or cross a splitter by guesswork."""
    belts={_tile((e["x"],e["y"])):i for i,e in enumerate(place)
           if geo.etype(e["item"]) in ("transport-belt","underground-belt")}
    links={}
    for (x,y),i in belts.items():
        e=place[i]
        d=_direction(e)
        dx,dy=geo.VEC[d]
        if geo.etype(e["item"])=="underground-belt" and e.get("type")=="input":
            reach=next((n for a,_,n in router.UG.values()if a==e["item"]),5)
            for k in range(1,reach+1):
                j=belts.get((x+dx*k,y+dy*k))
                if j is None or place[j]["item"]!=e["item"] or _direction(place[j])!=d:continue
                if place[j].get("type")=="output":links[i]=j
                break
        else:
            j=belts.get((x+dx,y+dy))
            if j is not None and place[j].get("type")!="output" and _direction(place[j])!=(d+8)%16:
                links[i]=j
    return links


def rings(existing):
    place=existing["place"]
    edges=_belt_links(place)
    done=set()
    result=[]
    for start in edges:
        if start in done:continue
        path={}
        i=start
        while i in edges and i not in path and i not in done:
            path[i]=len(path)
            i=edges[i]
        if i in path:
            loop=list(path)[path[i]:]
            coords=[_tile((place[j]["x"],place[j]["y"])) for j in loop]
            k=coords.index(min(coords))
            loop=loop[k:]+loop[:k]
            coords=coords[k:]+coords[:k]
            result.append(dict(start=list(coords[0]),length=len(loop),indices=loop,tiles=coords,
                               underground_pairs=sum(place[j].get("type")=="input"for j in loop)))
        done.update(path)
    return sorted(result,key=lambda z:(-z['length'],z['start']))


def _safe_old(d,prior,area):
    issues=survey.check_ports(d,area)
    occupied={t:e for e in prior["place"]for t in yard.tiles(e)}
    mutable={tuple(p["on_existing_belt"])for p in d["extend"]["taps"]}
    for e in d['place']:
        for t in yard.tiles(e):
            old=occupied.get(t)
            zone=terrain.zone(area,t)
            if old:
                if (old.get("protected") or not e.get("replaces") or old["item"]!=e["item"] or _direction(old)!=_direction(e)
                        or t not in mutable or zone not in terrain.BUILD+"M"):
                    issues.append(I.issue("protected","与保留设施冲突。",tile=t))
            elif zone not in terrain.BUILD+"M":
                issues.append(I.issue("site","新设施超出获准改造区域。",tile=t))
            elif zone=="M" and geo.etype(e["item"]) not in set(geo.BELT_TYPES)|{"inserter","electric-pole","pipe","pipe-to-ground"}:
                issues.append(I.issue("protected","不允许在原厂接入区放置新机器。",tile=t))
    taps={q["item"] for q in d["extend"]["taps"]}
    if taps!=set(d["extend"]["reuse"]):
        issues.append(I.issue("reuse","复用预算与实际分流点不符。"))
    if d.get("failed"):
        issues.append(I.issue("route","扩建存在尚未接好的路径。",details=d["failed"]))
    return issues


def design(existing,area,item,per_min,*,planet="nauvis",researched=None,belt="transport-belt"):
    old=normalize(existing)
    a=survey.normalize(area)
    world=I.world(planet)
    world_check(old,world)
    target=I.plan.ref.resolve(item)
    rate=I.required(per_min,"per_min",hi=100000)
    snapshot=fingerprint(old)
    issues=[]
    if world=="space-platform":
        raise ValueError("平台扩建需要相对枢纽的地板与采集器检查，请使用平台任务。")
    if a.get("truncated") or (a.get("surface") in I.resources.LOCAL and a["surface"]!=world):
        raise ValueError("改造区域与现有工厂快照不匹配。")
    if old.get("observed_spare") is None:
        issues.append(I.issue("estimated","复用量来自机器和已有出货量估算，请用实测余量 observed_spare 复核。","warning"))
    d=extend.design_extension(target,rate,old,a,world,I.research(researched),belt)
    issues+=_safe_old(d,old,a)
    p=d["plan"]
    if p["stages"]:
        issues+=integrity.check(d,p)["issues"]
    else:
        # A tap-only patch has no new recipe. The old line is its sole source.
        if not any(q["kind"]=="output"and q["item"]==target for q in d["ports"]):
            issues.append(I.issue("output","分流没有可用的成品出口。"))
    for name,cap in p.get("reuse",{}).items():
        if cap>d["extend"]["spare_before"].get(name,0)+1e-6:
            issues.append(I.issue("capacity",f"{name} 的分流超出余量。"))
    material=Counter(e["item"]for e in d["place"] if not e.get("replaces"))
    clear=terrain.to_clear(a,dict(place=[e for e in d["place"] if not e.get("replaces")]))
    for p0 in d["ports"]:
        x,y=p0.pop("belt_tile")
        p0["pipe" if p0.get("fluid") else "belt"]=[x+.5,y+.5]
        if "feed_from" in p0:p0["feed_from"]=[u+.5 for u in p0["feed_from"]]
        if "flow" in p0:p0["flow"]=I.DIRNAME[p0["flow"]]
    for e in d["place"]:
        e["direction"]=I.DIRNAME[_direction(e)]
    d.update(materials=dict(material),clear=clear,validation=I.validation(issues))
    if not d["validation"]["ok"]:
        d.update(place=[],blueprint="",ports=[])
    return dict(kind="extend",item=target,planet=world,design=d,validation=d["validation"],delta=d["extend"],
                before_sha256=snapshot,existing_entities=len(old["place"]),total_materials=dict(material),
                wire_to_existing=d.get("wire_to_existing",[]),rings=[{k:v for k,v in r.items() if k not in ("indices","tiles")} for r in rings(old)],
                steps=["重新核对原厂指纹与原有取料速度，保留旧产线电路。",
                       "先建新增工序与出料端，再接电并核对供料。","最后接通已标出的过滤分流臂，若原厂减产，先停新分流。"])


def upgrade(existing,*,tile=None,belt="express-transport-belt",area=None,researched=None,planet="nauvis",expect_sha256=None):
    """Only in-place upgrades. Existing wires, settings, lanes and thresholds must survive."""
    old=normalize(existing)
    loops=rings(old)
    if belt not in router.UG:
        raise ValueError("未知传送带规格")
    selected=[r for r in loops if tile is None or I.coord(tile)in r["tiles"]]
    if len(selected)!=1:
        raise ValueError("请用环带上的一格 tile 指定唯一闭环，带分支的分流器不自动改造。")
    ring=selected[0]
    area=survey.normalize(area) if area is not None else None
    world=I.world(planet)
    issues=[]
    world_check(old,world)
    snapshot=fingerprint(old)
    if expect_sha256 is not None and expect_sha256!=snapshot:
        issues.append(I.issue("changed","旧环带快照发生变化，需重新观测。"))
    oldp=old['place']
    proposed=copy.deepcopy(oldp)
    change=[]
    throughput={k:v for k,v in I.plan.BELTS.items()}
    throughput.update({v[0]:I.plan.BELTS[k] for k,v in router.UG.items()})
    if area and (area.get("truncated") or (area.get("surface") in I.resources.LOCAL and area["surface"]!=world)):
        issues.append(I.issue("site","观测区与环带现场不符。"))
    for i,t in zip(ring["indices"],ring["tiles"]):
        e=oldp[i]
        name=belt if geo.etype(e["item"])=="transport-belt" else router.UG[belt][0]
        if e.get("protected")or area and terrain.zone(area,t)not in "M.I":
            issues.append(I.issue("protected","升级涉及保留区或未勘察区域。",tile=t))
            break
        if e["item"]==name:continue
        if throughput.get(e["item"],math.inf)>throughput[name]:
            issues.append(I.issue("downgrade","目标级别低于现有环带。",tile=t))
            break
        if e.get("quality","normal")!="normal":
            issues.append(I.issue("quality","当前不自动替换非普通品质的环带。",tile=t))
            break
        proposed[i]["item"]=name
        change.append(dict(tile=list(t),old=e["item"],new=name,direction=I.DIRNAME[_direction(e)],operation="upgrade"))
    if _belt_links(proposed)!=_belt_links(oldp):
        issues.append(I.issue("underground","升级会改变现有地下带的连接对象。"))
    counts=Counter(v["new"]for v in change)
    lock=I.validate_technology(counts,[],I.research(researched))
    if lock:
        issues.append(I.issue("research","所需的物流科技未解锁。",required=lock))
    checks=I.validation(issues)
    return dict(kind="ring",planet=world,validation=checks,before_sha256=snapshot,length=ring["length"],
                expected_sha256=fingerprint(dict(place=proposed))if checks["ok"]else None,
                upgrade_orders=upgrade_order.orders(oldp,proposed)if checks["ok"]else {},
                changes=change if checks["ok"]else [],total_materials=dict(counts)if checks["ok"]else {},unchanged=len(oldp)-len(change)if checks["ok"]else len(oldp),
                ideal_belt_per_second=I.plan.BELTS[belt],underground_pairs=ring["underground_pairs"],
                steps=["暂停上料并记录环带存量、读带阈值和控制线。","原位逐对升级地下带，再升级普通带。保持朝向、读带设置和接线。",
                       "重新确认闭环，按实测消耗调整阈值后逐项恢复供料。"],
                notes=["环带升级只返回变更清单。提高带速不会直接提高机器产能。"])


def patch(existing,bounds,upgrades,*,area=None,planet="nauvis",researched=None,expect_sha256=None,recipes=None):
    """Monotone in-place changes only. Keep old entities and every setting outside the selection."""
    old=normalize(existing)
    if not isinstance(upgrades,dict) or not upgrades:
        raise ValueError("upgrades 需要给出旧设备与新设备的对应关系。")
    lo,top=I.coord(bounds[:2])
    hi,bottom=I.coord(bounds[2:])
    if lo>=hi or top>=bottom:raise ValueError("局部升级需要左上到右下矩形，右下边界不含在内。")
    world=I.world(planet)
    world_check(old,world)
    before=fingerprint(old)
    new=copy.deepcopy(old)
    issues=[]
    if expect_sha256 and expect_sha256!=before:
        issues.append(I.issue("changed","旧快照发生变化，需重新观测。"))
    area=survey.normalize(area) if area is not None else None
    if area and (area.get("truncated") or (area.get("surface") in I.resources.LOCAL and area["surface"]!=world)):
        issues.append(I.issue("site","现场快照与目标区域不符。"))
    if old.get("surveyed") and area:
        x,y=area["origin"]
        if (lo<x or top<y or hi>x+len(area["rows"][0]) or bottom>y+len(area["rows"])or
                any("?"in row[lo-x:hi-x]for row in area["rows"][top-y:bottom-y])):
            raise ValueError("局部升级范围包含未确认地块，请重新巡检。")
    families=[["assembling-machine-1","assembling-machine-2","assembling-machine-3"],
              ["stone-furnace","steel-furnace"],["inserter","fast-inserter","bulk-inserter"],
              list(router.UG),*[list(x) for x in zip(*(v[:2]for v in router.UG.values()))]]
    for source,target in upgrades.items():
        if not any(source in f and target in f and f.index(target)>f.index(source) for f in families):
            raise ValueError(f"{source} 到 {target} 不是已确认的同尺寸升级。")
    wanted=set(recipes) if recipes is not None else None
    if recipes is not None and (not isinstance(recipes,list) or not wanted or wanted-geo.GD["recipes"].keys()):
        raise ValueError("recipes 只能指定已有配方的列表。")
    oldp=old["place"]
    changes=[]
    for i,e in enumerate(oldp):
        name=e["item"]
        if name not in upgrades or wanted is not None and e.get("recipe")not in wanted:continue
        dest=upgrades[name]
        cells=yard.tiles(e)
        if not all(lo<=x<hi and top<=y<bottom for x,y in cells):continue
        if e.get("protected") or area and any(terrain.zone(area,t)not in "M.I"for t in cells):
            issues.append(I.issue("protected","选中的升级会改动保留区。",tile=cells[0]))
            break
        if e.get("quality","normal")!="normal":
            issues.append(I.issue("quality","不自动替换非普通品质设备。",tile=cells[0]))
            break
        n=new["place"][i]
        n["item"]=dest
        recipe=e.get("recipe")
        spec=geo.GD["entities"][dest]
        if recipe:
            info=geo.GD["recipes"].get(recipe)
            if not info or info.get('category','crafting')not in spec.get("crafting_categories",[]):
                issues.append(I.issue("recipe","升级后设备无法保留原配方。",recipe=recipe))
                break
        if set(yard.tiles(n))!=set(cells):
            issues.append(I.issue("size","升级后覆盖的地块发生变化。"))
            break
        changes.append(dict(operation="upgrade",position=[e["x"],e["y"]],old=name,new=dest,
                            direction=I.DIRNAME[_direction(e)],recipe=recipe,preserve_settings=True))
    links=_belt_links(oldp)
    if _belt_links(new["place"])!=links:
        issues.append(I.issue("underground","选区切断地下带或会改变现有地下配对。"))
    pairs={i for a,b in links.items() if oldp[a].get("type")=="input" for i in (a,b)}
    if any(a["item"]!=b["item"] and geo.etype(a["item"])=="underground-belt" and j not in pairs
           for j,(a,b) in enumerate(zip(oldp,new["place"]))):
        issues.append(I.issue("pair","缺少地下带另一端的现场数据。"))
    counts=Counter(v["new"]for v in changes)
    lock=I.validate_technology(counts,[],I.research(researched))
    if lock:issues.append(I.issue("research","目标设备的科技尚未解锁。",required=lock))
    if not changes and not issues:
        issues.append(I.issue("noop","选区内没有完整且符合条件的设备。","warning"))
    checks=I.validation(issues)
    if not checks["ok"]:changes=[]
    return dict(kind="patch",planet=world,validation=checks,bounds=list(bounds),before_sha256=before,
                expected_sha256=fingerprint(new)if checks["ok"]else None,changes=changes,
                upgrade_orders=upgrade_order.orders(oldp,new["place"])if checks["ok"]else {},
                total_materials=dict(counts)if checks["ok"]else {},recovered=dict(Counter(q["old"]for q in changes)),
                unchanged=len(oldp)-len(changes),existing_entities=len(oldp),
                power_delta_mw=round(I.power_draw(new["place"])["peak_mw"]-I.power_draw(oldp)["peak_mw"],6)if checks["ok"]else 0,
                steps=["按同一范围重新观测并核对 before_sha256，变化后重新规划。","分批使用原位升级，保留模块、方向、配方和控制线。",
                       "重新观测核对 expected_sha256，记录耗电、总线余量、出口产量，异常时暂停下一批。"],
                notes=["只升级完全落入选区的设备，未列出的设施保持原样。机器加速仍受进出料能力限制。"])
