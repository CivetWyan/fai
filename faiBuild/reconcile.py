"""Resume a known ground blueprint inside a measured window, without restamping existing work."""
from collections import Counter,defaultdict
import copy
import geo
import grid_observation
import batch_work
import industry as I
import survey
import terrain
import yard

SUPPORTED={"extract","outpost","line","district","reclaim","powered","expand","steady","rocket","scrap","salvage","island","chemistry","science","compare","power","cold","cold_launch"}
DIRECTION={"mining-drill","offshore-pump","transport-belt","underground-belt","splitter","inserter","pipe-to-ground","pump",
           "boiler","generator","assembling-machine","furnace","heat-interface","storage-tank"}


def _window(area,bounds):
    x,y=area["origin"]
    a,b=x+len(area["rows"][0]),y+len(area["rows"])
    if bounds is None:return [x,y,a,b]
    lo,hi=I.coord(bounds[:2]),I.coord(bounds[2:])
    if not (x<=lo[0]<hi[0]<=a and y<=lo[1]<hi[1]<=b):
        raise ValueError("局部边界需要在本次视野范围内，右下角不包含在内。")
    return [*lo,*hi]


def _mapped(d):
    bp=yard.decode(d["blueprint"])
    index={(z["item"],z["x"],z["y"]):z for z in d["place"]}
    if len(index)!=len(bp['entities']):raise ValueError("布局清单与蓝图数量不一致。")
    dx,dy=[min(e[k]for e in d['place'])-min(e['position'][k] for e in bp["entities"])for k in ('x','y')]
    by_num={}
    for q in bp["entities"]:
        pos=q["position"]
        key=(q["name"],pos["x"]+dx,pos["y"]+dy)
        if key not in index:raise ValueError("原蓝图和落点坐标不匹配。")
        by_num[q["entity_number"]]=(q,index.pop(key))
    return bp,by_num


def _differences(v,spec,raw):
    if v.get("deconstruct")or v.get("upgrade_to"):return "pending_change"
    if v.get("force")not in (None,"player"):return "foreign"
    if v.get("quality","normal")!=raw.get("quality","normal"):return "quality"
    direction=I.DIR.get(spec.get("direction"),spec.get("direction",0))
    if geo.etype(spec["item"])in DIRECTION and grid_observation.direction_mismatch(spec["item"],direction,v.get("dir")):
        return "direction"
    if not v.get("ghost") and spec.get("recipe")and v.get("recipe")!=spec["recipe"]:return "recipe"
    if geo.etype(spec["item"])=="inserter":
        check=grid_observation.filter_check(spec,v)
        if check and not check["match"]:return "wrong_filter"
    mode=v.get("io")or v.get("belt_to_ground_type")or v.get("underground")
    if mode and mode!=raw.get("type"):return "underground"
    return None


def _subset(bp,index,add):
    # Only new entities in the exported blueprint. Connector IDs belong to
    # their own endpoint. Links to the existing network are a separate list.
    patch={k:copy.deepcopy(bp[k]) for k in ("item","icons","version")if k in bp}
    patch.update(label="faiBuild · 局部续建",entities=[],wires=[])
    remap={}
    for j,num in enumerate(sorted(add),1):
        raw=copy.deepcopy(index[num][0])
        if any(k in raw for k in ('neighbours','connections','entity_id')):
            raise ValueError("蓝图包含无法安全拆分的直接实体引用。")
        remap[num]=j
        raw['entity_number']=j
        patch["entities"].append(raw)
    cross=[]
    def endpoint(n,con):
        z=index[n][1]
        return dict(item=z["item"],position=[z["x"],z["y"]],connector=con)
    for a,ac,b,bc in bp.get("wires",[]):
        if a in add and b in add:
            patch['wires'].append([remap[a],ac,remap[b],bc])
        elif (a in add)!=(b in add):
            if b in add:a,ac,b,bc=b,bc,a,ac
            cross.append(dict(new=endpoint(a,ac),existing=endpoint(b,bc)))
    return patch,cross


def design(target,observed,*,planet=None,expected_blueprint=None,expect_sha256=None,bounds=None,researched=None,
           hazards=(),clearance=16,batch_limit=None,focus=None,verify_links=None,exact_links=False):
    import projects
    if batch_limit is not None:batch_limit=int(I.required(batch_limit,'batch_limit',integer=True,hi=12000))
    if focus is not None:
        if batch_limit is None:raise ValueError('指定施工起点需要同时指定 batch_limit。')
        focus=I.coord(focus)
    if not isinstance(exact_links,bool)or (exact_links and verify_links is False):raise ValueError('逐线核对需要启用连接检查。')
    if verify_links is None:verify_links=batch_limit is not None or exact_links
    if not isinstance(verify_links,bool):raise ValueError('verify_links 应为布尔值。')
    if not isinstance(target,dict) or target.get("kind") not in SUPPORTED:
        raise ValueError("请提供原来的地面工区请求。")
    if "state"in target or "view"in target:
        raise ValueError("请用最初规划时固定的 area、origin 和科技清单，避免按新现场重排。")
    captured=observed
    area,observed=survey.capture(captured,clearance=clearance,hazards=hazards)
    mineral=target.get("kind")in ("extract","outpost")
    if mineral:
        import resource_site
        area=resource_site.site(captured,clearance=clearance,hazards=hazards)
    if not observed.get('surface'):raise ValueError("需要包含地表和实体的现场视野。")
    world=I.world(observed['surface'])
    if world=="space-platform" or planet is not None and I.world(planet)!=world:
        raise ValueError("补建只能在原规划的行星地表进行。")
    if area.get("truncated"):raise ValueError("视野中存在未列出的实体或矿区。请缩小补建范围。")
    box=_window(area,bounds)
    left,top,right,bottom=box
    src=projects.plan(dict(target,output="full"))
    if not src["validation"]["ok"]or not src.get("design",{}).get("blueprint"):raise ValueError("原规划没有通过验证。")
    if src.get("copies",1)>1 and not src.get("placements"):
        raise ValueError("请按单组的实际落点逐组核对。")
    if src['planet']!=world:raise ValueError("原规划与实际地表不匹配。")
    h=src["blueprint_sha256"]
    if expected_blueprint is not None and h!=expected_blueprint:
        raise ValueError("原始蓝图指纹已变化，需重新核对坐标和配方。")
    d=src["design"]
    bp,index=_mapped(d)
    if any(e["item"] in ("rail-ramp","cargo-landing-pad","space-platform-hub","straight-rail") for _,e in index.values()):
        raise ValueError("涉及独立网格或唯一站点的项目请单独复核。")
    centers=defaultdict(list)
    for row in observed.get("entities",[]):
        if row.get('pos') and row.get("type")not in ("resource","item-entity","character","tile-ghost"):
            centers[tuple(row["pos"])].append(row)
    count=Counter()
    missing=set()
    faults=[]
    unknown=set()
    seen=[]
    existing={}
    snapshot=[]
    for n,(raw,spec)in index.items():
        pts=list(yard.tiles(spec))
        inside=sum(left<=x<right and top<=y<bottom for x,y in pts)
        if inside<len(pts):
            count["partial" if inside else "outside"]+=1
            continue
        point=spec["x"],spec["y"]
        name=spec["item"]
        at=centers[point]
        v=next((r for r in at if (r.get("ghost")or r.get("name"))==name),None)
        zones=[terrain.zone(area,p)for p in pts]
        snapshot.append([n,zones,[[r.get(k)for k in ("unit","name","ghost","quality","recipe","dir","io","upgrade_to","deconstruct","force")]for r in at]])
        if v and geo.etype(name)=="inserter":
            check=grid_observation.filter_check(spec,v)
            if check:snapshot[-1].append(check)
        reason=None
        if "!"in zones or "?"in zones:
            reason="hazard_or_unknown"
            unknown.update(p for p,z in zip(pts,zones)if z=="?")
        elif v:
            reason=_differences(v,spec,raw)
            if not reason:
                count["ghosts"if v.get("ghost") else "retained"]+=1
                existing[n]=v
                seen.append(dict(item=name,x=point[0],y=point[1],recipe=spec.get("recipe"),
                                 direction=spec.get("direction",0),ghost=bool(v.get("ghost"))))
        elif at or any(z not in terrain.BUILD for z in zones):reason="occupied"
        else:missing.add(n)
        if reason:
            faults.append(dict(item=name,at=list(point),reason=reason))
    if not snapshot:raise ValueError("所选区域没有完整覆盖任何目标设备，请核对原规划落点。")
    edges=list(batch_work.links(bp,index))if verify_links or batch_limit is not None else []
    wires=batch_work.audit(index,edges,existing)if verify_links else None
    check=[world,box,h,snapshot]
    if mineral:
        import mine_watch
        readings,blocked=mine_watch.patch_checks(src,captured,area,index,missing,unknown)
        faults.extend(blocked)
        # Ongoing extraction normally changes the stock between frames.
        # Invalidate a pending patch on a change in suitability, not every cycle.
        check.append(blocked)
    if verify_links or batch_limit is not None:check+=[wires,batch_limit,focus,exact_links]
    fingerprint=projects.signature(check)
    if expect_sha256 is not None and expect_sha256!=fingerprint:raise ValueError("施工现场已变化，请重新读取视野。")
    report=dict(checked=len(snapshot),retained=count["retained"],ghosts=count["ghosts"],missing=len(missing),
                conflicts=len(faults),outside=count["outside"],boundary=count["partial"])
    problems=[]
    if faults:problems.append(I.issue("conflict","选区内有危险、不可见地块、占位或设备设置冲突。暂停补建并保留现场。",count=len(faults)))
    if count["partial"]:problems.append(I.issue("boundary","跨越局部边界的多格设备保持原状。","warning",count=count["partial"]))
    if count["ghosts"]:problems.append(I.issue("ghosts","已有的施工虚影保持原状，待机器人施工后复核。","warning"))
    result=dict(kind="reconcile",planet=world,original_sha256=h,before_sha256=fingerprint,
                bounds=box,report=report,conflicts=faults[:128],retained=dict(place=seen),area=area,
                observations=area.get("observations"),rescan=survey.rescan(unknown),
                steps=["复核原蓝图指纹、地表、落点和选区边界。","只补建清单中完全缺失且格子空闲的设备。",
                       "原有设备与虚影均保留。逐条核对跨界接线、过滤和配方，并检查独立出口的交付。"],
                notes=["范围只含所选窗口内的完整实体。检查依据是可观测的坐标、朝向、品质和配方，不能证明隐藏设置与线网完全一致。"])
    if mineral:
        result["mineral_readings"]=readings
        if any(v["status"]!="ok"for v in readings):
            problems.append(I.issue("resource_review","复查当前矿量、采集范围和剩余保障时长，提前安排接替。","warning"))
    ok_links=True
    if wires is not None:
        result["connections"]=wires
        if wires["unknown"]or wires["disputed"]:
            problems.append(I.issue("wire_view","线缆或地下端点缺少同时可见的连接信息。请补拍两端。","warning"))
            result["rescan"]+=wires["rescan"]
            ok_links=False
        if wires["routed"]:
            problems.append(I.issue("power_path","部分铜线由已确认的同网路径替代。不要在连接数已满的电杆上强接。","warning" if exact_links else "info",count=wires["routed"]))
            if exact_links:ok_links=False
        if wires["missing"]:
            problems.append(I.issue("connection","现有设施缺少原蓝图要求的连接。按坐标与端子复核后再接通生产。","warning",count=wires["missing"]))
            ok_links=False
    if not missing or faults:
        return dict(result,validation=I.validation(problems),total_materials={},
                    satisfied=not missing and not faults and not count["ghosts"] and not count["partial"]and ok_links)
    selected=missing
    if batch_limit is not None:
        selected,batch=batch_work.select(index,edges,missing,existing,batch_limit,focus)
        result["batch"]=batch
        result["rescan"]+=batch["rescan"]
        result["steps"].insert(1,"本批范围内仅放置缺少的设备。等待施工完成，重新观测后再规划下一批。")
        if not selected:
            if batch["minimum_next_group"]:
                problems.append(I.issue("batch_size","本批上限小于最小可施工组。请提高单批上限，保留地下对和控制线。",minimum=batch["minimum_next_group"]))
            else:
                problems.append(I.issue("dependency","当前选区截断了地下对或控制线。需要扩大选区并复查两端。"))
            return dict(result,validation=I.validation(problems),total_materials={})
        if batch["remaining"]:
            problems.append(I.issue("next_batch","还有缺失设备留给后续批次。下次按新观测计算。","warning",count=batch["remaining"]))
    patch,links=_subset(bp,index,selected)
    if batch_limit is not None:
        installed={(v["x"],v["y"])for v in seen}
        deferred=[link for link in links if tuple(link["existing"]["position"])not in installed]
        for link in deferred:link["later"]=link.pop("existing")
        result["deferred_links"]=deferred
        links=[link for link in links if "existing"in link]
    placed=[copy.deepcopy(index[i][1])for i in sorted(selected)]
    if links:problems.append(I.issue("wiring","补建区连接到原网络的线缆需单独复核。","warning",count=len(links)))
    if world=="aquilo":
        problems.append(I.issue("ground","冰面与混凝土需先到位，补建蓝图只包含实体。复查热源和解冻情况。","warning"))
    materials=I.count_materials(placed)
    if researched is not None:
        locked=I.validate_technology(materials,[v["recipe"]for v in placed if v.get("recipe")],researched)
        if locked:problems.append(I.issue("technology","缺少补建所需科技。",locked=locked))
    x,y,u,v=yard.bounds([t for e in placed for t in yard.tiles(e)])
    checks=I.validation(problems)
    patch_d=dict(blueprint=yard.encode(patch),place=placed,ports=[],validation=checks,materials=dict(materials),
                 size=[u-x,v-y],footprint=[x,y,u,v])
    return dict(result,design=patch_d,validation=checks,link_back=links,total_materials=dict(materials))
