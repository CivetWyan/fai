"""Append a mineral belt to a verified, declining mine without editing the old line."""
import copy
import math

import district
import extraction as E
import geo
import industry as I
import mine_watch
import outpost
import resource_site as S
import storm_grid
import survey
import tech
import terrain
import yard


def relocate(link,offset):
    dx,dy=offset
    def move(v):
        x,y,*rest=v
        return [x+dx,y+dy,*rest]
    data=copy.deepcopy(link)
    for k in ("survey","deposits","intakes"):
        if k in data["site"]:data["site"][k]=[move(p) for p in data["site"][k]]
    for row in data["field"]["drills"]:row["tile"]=move(row["tile"])
    for key in ("route_end","factory_inlet"):
        if key in data:data[key]=move(data[key])
    return data


def index(view):
    by={}
    for e in view["entities"]:
        if not e.get("pos")or e.get("type")in ("item-entity","resource","character","tile-ghost"):continue
        pos=tuple(e["pos"])
        by[pos]=None if pos in by else e
    return by


def fingerprint(cells,by):
    # Only stationary, fully observed entities. Keep working inventories,
    # network numbers and statuses out of the fingerprint.
    import projects
    records=[]
    for p in cells:
        pos=p["x"],p["y"]
        e=by.get(pos)
        if not e or not e.get("unit")or e.get("summary") or e["name"]!=p["item"]:
            raise ValueError("没有看到完整的原有工区，请复查落点和设备编号。")
        if e.get("force")not in (None,"player")or any(e.get(k)for k in ("upgrade_to","ghost","deconstruct")):
            raise ValueError("原工区已有升级、拆除或所属方冲突。")
        recipe=e.get("recipe")
        # A furnace selects a recipe from its input and clears it when
        # starved. Preserve the original hash across that idle transition.
        if "smelting"in p and e.get("type")=="furnace" and (not recipe or not p["smelting"]):
            recipe=p["smelting"]
        records.append([pos,e["unit"],e["name"],e.get("dir"),e.get("io"),recipe,e.get("quality","normal")])
    return projects.signature(records)


def reserve(area,view,ports):
    # Keep clear of arms, belt exits, drill drops and the external side
    # of all other ports. This prevents a new strip accepting a second ore.
    reserved=set()
    for p in ports:
        if p.get("pipe")or p.get("belt"):reserved.update(district._access(p))
    for e in view["entities"]:
        if not e.get("pos"):continue
        name=e.get("ghost")or e["name"]
        t=e.get("type")or geo.etype(name)
        d=e.get("dir",0)
        x,y=e["pos"]
        if t=="inserter":
            reserved.update(geo.inserter_ends(dict(n=name,d=d,x=x,y=y)))
        if d not in geo.VEC:continue
        if t in ("transport-belt","splitter","underground-belt","loader-1x1","loader","linked-belt","mining-drill"):
            for pt in survey.footprint(e):
                reserved.add(E.step(pt,d))
    return outpost.exclude(area,reserved,None)


def candidates(parent,link,by,world,area):
    name=link["field"]["belt"]
    cap=I.plan.BELTS[name]*30
    if link["demand_per_min"]>cap+1e-8:
        raise ValueError("单侧带宽不足，请先分成两个供矿口或单独加宽原接收带。")
    cells={district._pt((e["x"],e["y"])):e for e in parent if
           e["item"]==name and (not link.get("source")or e.get("source_block")==link["source"])}
    # Enter only a straight run with known neighbours on the same source
    # belt. Trace forward to the old receiving port, rejecting any split.
    last=tuple(link["route_end"])
    _,_,land,ore,_,_=S.split(area,world,link["item"])
    points=[]
    for pos,p in sorted(cells.items()):
        direction=I.DIR[p["direction"]]
        prev=E.step(pos,direction,-1)
        if prev not in cells or cells[prev]["direction"]!=p["direction"]:continue
        target=by[p["x"],p["y"]]
        incoming=target.get("belt_in",[])
        prior=by[cells[prev]["x"],cells[prev]["y"]]
        if (target.get("shape")!="straight"or len(incoming)!=1 or incoming[0].get("unit")!=prior["unit"]
            or target.get("dir")!=direction):continue
        seen=set()
        now=pos
        while now in cells and now not in seen:
            seen.add(now)
            e=cells[now]
            a=by[e["x"],e["y"]]
            if a.get("dir")!=I.DIR[e["direction"]]:break
            nxt=E.step(now,a["dir"])
            if now==last and not link.get("factory_inlet"):break
            z=by.get((nxt[0]+.5,nxt[1]+.5))
            outputs=a.get("belt_out",[])
            if not z or len(outputs)!=1 or outputs[0].get("unit")!=z.get("unit"):break
            if now==last:
                if list(nxt)!=link["factory_inlet"]:break
                break
            now=nxt
        else:continue
        if now!=last or now not in seen:continue
        if link.get("factory_inlet"):
            tail=by[cells[last]["x"],cells[last]["y"]]
            end=by.get(tuple(n+.5 for n in link["factory_inlet"]))
            out=tail.get("belt_out",[])
            if not end or len(out)!=1 or out[0].get("unit")!=end["unit"]:continue
        for side in ((direction+4)%16,(direction-4)%16):
            entry=E.step(pos,side,-1)
            if entry not in land:continue
            hint=min((math.dist(entry,t)for t in ore),default=1e9)
            points.append(((hint,-len(seen),entry,side),entry,side,target,cap))
    if not points:raise ValueError("没有已核对上下游、可从侧面补料的直带。请补扫旧矿带或单独设置入口。")
    return sorted(points,key=lambda t:t[0])[:10]

def conduit(q,parent,by,free,researched):
    # No reference to existing entity numbers can go inside a separate
    # blueprint. Verify copper in the next view before counting production.
    d=q["design"]
    ends=[(p["x"],p["y"]) for p in d["place"] if geo.etype(p["item"])=="electric-pole"]
    old=[by[p["x"],p["y"]] for p in parent if geo.etype(p["item"])=="electric-pole"]
    live=[tuple(e["pos"])for e in old if e.get("electric_net") and e.get("wires_checked")and
          e.get("wire_reach",0)>=7.5 and len(e.get("wires",[]))<5]
    if not live:raise ValueError("未看到可接电的旧矿区电杆，请复核供电网和铜线余量。")
    if not ends:raise ValueError("接替区没有可并网的电杆。")
    pairs=sorted((math.dist(p,v),p,v)for p in ends for v in live)
    available=free-outpost.footprint(d["place"])
    for _,p,v in pairs[:12]:
        path=district.relay_path(p,v,available)
        if path is None or path and not tech.Tech(researched).entity("small-electric-pole"):continue
        extra=[dict(item="small-electric-pole",x=x,y=y,direction="north",block="relay")for x,y in path]
        if q["planet"]=="fulgora"and extra and storm_grid.inspect(parent+d["place"]+extra)["uncovered"]:continue
        if extra:
            _,_,bp=district._transform(d,"south","east",(0,0),"mine")
            d["blueprint"]=district._merge([bp],extra,list(zip([p]+path,path)))
            d["place"].extend(extra)
            d["materials"]=I.count_materials(d["place"])
            d["footprint"]=yard.bounds(outpost.footprint(d["place"]))
            a,b,x,y=d["footprint"]
            d["size"]=[x-a,y-b]
            if q["planet"]=="fulgora":d["lightning_cover"]=storm_grid.inspect(parent+d["place"])
        return dict(new=list(p),old=list(v),old_unit=by[v]["unit"],relays=[list(p)for p in path],
                    verify="electric_net",extra_peak_mw=q["electricity"]["peak_mw"])
    raise ValueError("接替矿区与原电网之间没有可用的电杆通道。")


def propose(entry,side,target,cap,area,world,link,parent,by,researched,bonus,horizon):
    item=link["item"]
    tap=district._pt(target["pos"])
    if terrain.zone(area,tap)!="R":raise ValueError("旧带接点不在已确认的保护区。")
    # Expose one checked belt exclusively as an approach tile. All entities
    # are tested against the original mask after routing.
    x,y=area["origin"]
    rows=list(area["rows"])
    line=list(rows[tap[1]-y])
    line[tap[0]-x]="."
    rows[tap[1]-y]="".join(line)
    a=dict(area,rows=rows,outputs=[dict(tile=list(entry),dir=I.DIRNAME[side],item=item)])
    new=E.design(planet=world,item=item,area=a,machine=link["machine"],belt=link["field"]["belt"],
                 per_min=link["demand_per_min"],horizon_min=horizon,productivity_pct=bonus,researched=researched)
    d=new["design"]
    if not new["extraction"]["horizon_ok"]:raise ValueError("新矿区的实测储量不足以保障指定时长。")
    if new["feed_per_min"]:raise ValueError("存在额外的采矿耗材管线，请先独立规划供料。")
    free=S.split(area,world,item)[2]
    if not outpost.footprint(d["place"])<=free or d.get("clear"):raise ValueError("新矿区会占用原有工区或需要拆除。")
    port=d["ports"][0]
    if district._port(port)!=tap or outpost.tile(port)!=entry:raise ValueError("支线未对准原矿带。")
    port["merge"]=dict(unit=target["unit"],name=target["name"],direction=target["dir"],
                       previous_unit=target["belt_in"][0]["unit"])
    network=conduit(new,parent,by,free,researched)
    check=dict(at=target["pos"],unit=target["unit"],dir=I.DIRNAME[target["dir"]],
        side=port["flow"],side_capacity=cap,branch=list(entry),power=network)
    return new,check

def verify(q,observation):
    """Recheck old equipment also when resuming from a cursor checkpoint."""
    _,view=survey.capture(observation)
    by=index(view)
    stamp=q["retained"]
    if view.get("surface")!=q["planet"]or fingerprint(stamp["cells"],by)!=stamp["fingerprint"]:
        raise ValueError("原工区的实体、设备编号、方向或配方已变，请重新勘察。")
    checked=[]
    for row in q["branches"]:
        if not row.get("merge"):continue
        p=row["merge"]["power"]
        old=by.get(tuple(p["old"]))
        new=by.get(tuple(p["new"]))
        if not old or not old.get("electric_net"):raise ValueError("旧电网不可见。")
        checked.append(bool(new and not new.get("ghost")and new.get("electric_net")==old["electric_net"]))
    return all(checked)if checked else None


def select(q,item,outlet_index):
    if item is None:
        if outlet_index is not None:raise ValueError("指定 outlet_index 时需要同时指定 item。")
        selected=[u for u in mine_watch.links(q)if u["field"]["type"]=="solid"
                  and not S.RESOURCES[u["field"]["resource"]].get("fluid")]
        if not selected:raise ValueError("未找到可接替的固体矿带。")
    else:
        name=I.plan.ref.resolve(item)
        selected=[u for u in mine_watch.links(q)if u["item"]==name and
                  (outlet_index is None or u.get("outlet_index")==outlet_index)]
        if len(selected)!=1:raise ValueError("未找到唯一的原矿入口，请核对物料和 outlet_index。")
    return selected


def frame_tick(view):
    return I.required(view.get("tick",view.get("t")),"工区观测刻",allow_zero=True,integer=True,hi=1e16)


def receipt(q,request,observation):
    """Compact request history. Rebuild each addition from its own before-view."""
    import foreman
    if q.get("satisfied")or not q["validation"]["ok"]or not verify(q,observation):
        raise ValueError("请先核对新增设备、旧工区和并网。")
    report=foreman.inspect_site(q["design"],observation)
    if (report["built"]!=len(q["design"]["place"])or report["conflicts"]or report["mismatches"]or
        report["rescan"]or report.get("interface_counts")!={"connected":len(q["design"]["ports"])}):
        raise ValueError("矿带未接通或有设备缺失，不能登记本轮接替。")
    _,view=survey.capture(observation)
    before=request.get("observed")or request.get("view")
    if not before or frame_tick(survey.capture(before)[1])>=frame_tick(view):
        raise ValueError("登记接替需要施工前后不同时间的视野。")
    stamp=fingerprint(q["design"]["place"],index(view))
    rec=dict(observed=before,blueprint_sha256=q["blueprint_sha256"],installed_fp=stamp,
             completed_tick=frame_tick(view),horizon_min=q["horizon_min"])
    rec.update({k:request[k]for k in ("researched","item","outlet_index","productivity_pct")if k in request})
    return rec


def replay(q,offset,installed,observed):
    import hashlib
    if installed is None:return []
    if not isinstance(installed,list)or len(installed)>8:
        raise ValueError("installed 需为按时间排列的接替施工记录，最多 8 轮。")
    checked=[]
    last=-1
    for rec in installed:
        if not isinstance(rec,dict)or not all(rec.get(k)for k in
            ("observed","blueprint_sha256","installed_fp","completed_tick","horizon_min")):
            raise ValueError("缺少接替记录或施工指纹，请使用原登记记录。")
        before=rec["observed"]
        area=S.site(before)
        _,v=survey.capture(before)
        end=I.required(rec["completed_tick"],"施工完成刻",integer=True,hi=1e16)
        if v.get("surface")!=q["planet"]or not last<=frame_tick(v)<end:
            raise ValueError("接替施工记录中的地表或时间顺序不符。")
        h=I.required(rec["horizon_min"],"历史时长",hi=1e6)
        links=select(q,rec.get("item"),rec.get("outlet_index"))
        prev=plan_branches(q,links,area,before,v,h,offset,rec.get("researched"),
                           rec.get("productivity_pct"),checked)
        bp=prev.get("design",{}).get("blueprint")
        if not bp or hashlib.sha256(bp.encode("ascii")).hexdigest()!=rec["blueprint_sha256"]:
            raise ValueError("历史接替蓝图与施工记录不一致，请检查原勘察与落点。")
        checked.append((prev,rec))
        last=end
    if checked and frame_tick(survey.capture(observed)[1])<last:
        raise ValueError("现场观测早于最后一次接替施工。")
    return checked


def installed_links(parent,history,view,observed,by,horizon,area):
    """Verify original units and every added branch, then recount its surviving ore."""
    archives=[]
    old_mw=0
    for prev,rec in history:
        stamp=receipt(dict(prev,blueprint_sha256=rec["blueprint_sha256"]),rec,observed)
        if stamp["installed_fp"]!=rec["installed_fp"]:
            raise ValueError("已接入支线的设备编号或配置发生变化，需要重新登记。")
        live=[]
        sites=prev["design"].get("source_sites") or [prev["design"]["source_site"]]
        for b in prev["branches"]:
            if not b.get("extraction"):continue
            live.append(dict(item=b["item"],outlet_index=b.get("outlet_index"),
                        field=dict(b["extraction"],horizon_min=horizon),demand_per_min=b["previous"]["demand_per_min"],
                        site=sites[b["site_index"]]))
        states,blind=mine_watch.inspect(dict(kind="outpost",connections=live),observed,area)
        if blind or any(s["status"]not in ("depleted","reserve","ok")for s in states):
            raise ValueError("原接替矿床观测不完整或出现重叠，请复核。")
        for link,state in zip(live,states):
            state["outlet_index"]=link.get("outlet_index")
        rows=prev["design"]["place"]
        parent.extend(dict(e,source_block="archived")for e in rows)
        mw=prev["electricity"]["peak_mw"]
        old_mw+=mw
        archives.append(dict(completed_tick=rec["completed_tick"],count=len(rows),blueprint=rec["blueprint_sha256"],
                             peak_mw=mw,readings=states))
    return archives,old_mw


def tracked(q,observed,installed,shift):
    """Restore a fixed factory and every recorded branch for read-only diagnosis."""
    if q["kind"]not in ("extract","outpost"):
        raise ValueError("只有固定的采集区和一体工区能回读接替记录。")
    offset=I.coord(shift)
    past=replay(q,offset,installed,observed)
    if not past:raise ValueError("请提供已接通的支线记录。")
    original,ports,_=district._transform(q["design"],"south","east",offset,"original")
    links=[relocate(link,offset)for link in mine_watch.links(q)]
    layout=list(original)
    for prev,_ in past:
        layout.extend(dict(p,source_block="archived")for p in prev["design"]["place"])
    return dict(q,design=dict(q["design"],place=layout,ports=ports),
                _mine_track=dict(links=links,past=past,original=original,shift=list(offset)))


def registered(q,source,readings):
    """Check branch identity and merge points in this frame before crediting any ore."""
    track=q["_mine_track"]
    past=track["past"]
    _,view=survey.capture(source)
    area=S.site(source)
    oldest=frame_tick(view)-((area.get("observations")or{}).get("oldest_age")or 0)
    if oldest<past[-1][1]["completed_tick"]:
        raise ValueError("请仅提供末次施工完成后重新观测的视野。")
    parent=list(track["original"])
    by=index(view)
    horizon=readings[0]["horizon_min"]
    archives,_=installed_links(parent,past,view,source,by,horizon,area)
    guard_incoming(parent,by,q)
    for archive in archives:
        for branch in archive["readings"]:
            match=[r for r,link in zip(readings,track["links"]) if link["item"]==branch["item"]
                   and link.get("outlet_index")==branch["outlet_index"]]
            if len(match)!=1 or match[0]["type"]!="solid" or match[0]["demand_per_min"]!=branch["demand_per_min"]:
                raise ValueError("不能唯一核对支线对应的原料口。")
            row=match[0]
            row.setdefault("branches",[]).append(dict(branch,completed_tick=archive["completed_tick"]))
    for row in readings:
        if "branches"not in row or row["status"]not in ("ok","reserve","depleted"):continue
        # A straight shared belt carries only one allocation. Never add
        # the capacities or the nominal lifetimes of the parallel mines.
        row["original_status"]=row["status"]
        row["original_demand_min"]=row["demand_min"]
        for field in ("demand_min","now_per_min","end_per_min"):
            row[field]=max(r[field]for r in [row,*row["branches"]])
        row["horizon_ok"]=row["horizon_ok"]or any(b["horizon_ok"]for b in row["branches"])
        row["status"]="ok" if row["horizon_ok"]else "reserve" if row["demand_min"]>0 else "depleted"


def guard_incoming(parent,by,q):
    # Do not silently add another belt to a source with a previous,
    # unverified branch. Keep the player's own factory input area separate.
    sources={u.get("source") for u in mine_watch.links(q)if u["field"]["type"]=="solid"}
    allowed={by[p["x"],p["y"]]["unit"] for p in parent}
    for p in parent:
        if q["kind"]=="outpost"and p.get("source_block")not in sources|{"archived"}:continue
        e=by[p["x"],p["y"]]
        if e["type"]=="transport-belt" and any(r.get("unit")not in allowed for r in e.get("belt_in")or []):
            raise ValueError("已有未登记的外接矿带。请提供 installed 施工记录，先核对供料再规划接替。")


def design(target,observed,item=None,*,shift=(0,0),planet=None,expected_blueprint=None,researched=None,
           horizon_min=120,productivity_pct=None,outlet_index=None,installed=None):
    import projects
    if not isinstance(target,dict)or target.get("kind")not in ("extract","outpost")or not target.get("area")or "view"in target:
        raise ValueError("接替需要使用固定 area 的原采集区或一体工区请求。")
    horizon=I.required(horizon_min,"保障时长",hi=1e6)
    offset=I.coord(shift)
    _,view=survey.capture(observed)
    world=I.world(view["surface"])
    if (planet and I.world(planet)!=world)or world!=I.world(target.get("planet",world)):
        raise ValueError("新旧现场必须是同一星球。")
    if world in ("space-platform","aquilo"):raise ValueError("当前仅支持可由固体矿带接入的行星工区。")
    area=S.site(observed)
    q=projects.plan(dict(target,output="full"))
    if not q["validation"]["ok"]or q.get("planet")!=world or not q.get("blueprint_sha256"):
        raise ValueError("原工程未通过检查或地表不匹配。")
    if expected_blueprint and q["blueprint_sha256"]!=expected_blueprint:
        raise ValueError("原工程蓝图指纹发生变化，请重新确认。")
    selected=select(q,item,outlet_index)
    history=replay(q,offset,installed,observed)
    return plan_branches(q,selected,area,observed,view,horizon,offset,researched,productivity_pct,history)


def choose(link,world,parent,by,area,present,observed,researched,horizon):
    bonus=link["field"]["productivity_pct"]
    choices=[]
    edge=[]
    errors=[]
    for _,entry,side,receiver,cap in candidates(parent,link,by,world,area):
        try:
            new,join=propose(entry,side,receiver,cap,area,world,link,parent,by,researched,bonus,horizon)
        except ValueError as e:
            errors.append(str(e))
            continue
        d=new["design"]
        recheck=S.recheck(d,observed,present)
        if recheck:
            errors.append(recheck.get("changed","接替位置存在未知矿格。"))
            continue
        # Favor an unobstructed field. A validated overhang can still
        # rescue a crowded line whose only spare ore borders a rock.
        constrained=any(terrain.zone(area,(x,y)) in ("#","A","M")
                        for x,y,n in d["source_site"]["deposits"])
        bucket=edge if constrained else choices
        bucket.append(((len(d["place"]),-new["extraction"]["full_speed_min"],entry),new,join))
        if len(choices)>=3:break
    if not choices:choices=edge
    if not choices:raise ValueError("找不到可保留原厂的接替路线。"+errors[0])
    _,new,join=min(choices,key=lambda v:v[0])
    return new,join


def plan_branches(q,requests,area,observed,view,horizon,offset,researched,productivity_pct,history=()):
    import foreman
    parent,ports,_=district._transform(q["design"],"south","east",offset,"original")
    check=foreman.inspect_site(dict(place=parent,ports=[]),observed)
    if check["built"]!=len(parent)or check["mismatches"]or check["rescan"]:
        raise ValueError("原工区尚未建齐或设置有变化，先检查和补建原有设备。")
    by=index(view)
    prior,prior_mw=installed_links(parent,history,view,observed,by,horizon,area)
    fp=fingerprint(parent,by)
    guard_incoming(parent,by,q)
    retained=dict(count=len(parent),fingerprint=fp,blueprint=q["blueprint_sha256"],shift=list(offset),
                  cells=[dict(item=p["item"],x=p["x"],y=p["y"])for p in parent])
    for cell in retained["cells"]:
        actual=by[cell["x"],cell["y"]]
        if actual.get("type")=="furnace":cell["smelting"]=actual.get("recipe")
    jobs=[]
    branches=[]
    for source in requests:
        item=source["item"]
        if source["field"]["type"]!="solid" or S.RESOURCES[source["field"]["resource"]].get("fluid"):
            raise ValueError("当前仅支持不消耗液体的固体矿带接替。")
        if "route_end"not in source:
            source=dict(source,machine=source["field"]["machine"],route_end=list(outpost.tile(next(
                p for p in q["design"]["ports"]if p["kind"]=="output"))))
        link=relocate(source,offset)
        link["field"]["horizon_min"]=horizon
        status,blind=mine_watch.inspect(dict(kind="outpost",connections=[link]),observed,area)
        state=status[0]
        if blind or state["status"]not in ("depleted","reserve","ok"):
            raise ValueError("原矿床观测不完整、变化或与其他矿机重叠，请补扫后再试。")
        bonus=link["field"]["productivity_pct"]
        if productivity_pct is not None and abs(I.required(productivity_pct,"采矿加成",hi=100000,allow_zero=True)-bonus)>1e-6:
            raise ValueError("采矿加成已变动，请按新带宽和原工区配比重新核算。")
        row=dict(item=item,previous=state,outlet_index=source.get("outlet_index"))
        if prior:
            old=[z for archive in prior for z in archive["readings"] if
                 z["item"]==item and z["outlet_index"]==source.get("outlet_index")]
            row["installed"]=old
            row["covered_min"]=max(s["demand_min"] for s in old+[state])
        if state["status"]!="ok" and not any(r["status"]=="ok"for r in row.get("installed",[])):
            jobs.append((link,row))
        branches.append(row)
    common=dict(kind="reinforce",planet=q["planet"],item=requests[0]["item"]if len(requests)==1 else q["item"],
                retained=retained,branches=branches,productivity_pct=bonus,horizon_min=horizon,
                downstream=dict(item=q["item"],goal=q["requested_per_min"],outlet_index=requests[0].get("outlet_index")if len(requests)==1 else None))
    if prior:common.update(installed=prior,previous_load_mw=round(prior_mw,6))
    if len(branches)==1:common["previous"]=branches[0]["previous"]
    if not jobs:return dict(common,satisfied=True,validation=I.validation([]),steps=["原矿区余量已覆盖请求时长，保留现状。"])
    # Prioritize short supply. Keep both the footprint and the full mining
    # radii of earlier branches reserved when routing the remaining ones.
    jobs.sort(key=lambda z:(z[1]["previous"]["demand_min"],z[0]["item"]))
    space=reserve(area,view,ports)
    work=[]
    for link,row in jobs:
        new,join=choose(link,q["planet"],parent,by,space,area,observed,researched,horizon)
        field=new["extraction"]
        row.update(extraction=field,merge=join,site_index=len(work))
        work.append(new)
        space=outpost.exclude(space,outpost.footprint(new["design"]["place"]),None)
        space["working_drills"]=list(space["working_drills"])+[
            [*d["tile"],S.MACHINES[field["machine"]]["radius"]] for d in field["drills"]]
        # Do not book the last free copper terminal twice.
        pt=tuple(join["power"]["old"])
        by[pt]=dict(by[pt],wires=[*(by[pt].get("wires")or []),{}])
    if len(branches)==1:
        result=work[0]
        result.update(common,merge=branches[0]["merge"])
    else:
        extra=[]
        outputs=[]
        parts=[]
        sites=[]
        issues=[]
        for i,task in enumerate(work):
            d=task["design"]
            rows,ends,bp=district._transform(d,"south","east",(0,0),f"reserve_{i}")
            extra.extend(rows)
            outputs.extend(ends)
            parts.append(bp)
            sites.append(d["source_site"])
            issues.extend(d["validation"]["issues"])
        box=yard.bounds(outpost.footprint(extra))
        checks=I.validation(issues)
        d=dict(place=extra,ports=outputs,materials=I.count_materials(extra),blueprint=district._merge(parts,[],[]),
               source_sites=sites,validation=checks,notes=[],clear=[],footprint=box,size=[box[2]-box[0],box[3]-box[1]])
        result=dict(common,design=d,validation=checks,electricity=I.power_draw(extra),feed_per_min={})
    energy=q.get("electricity",{})
    if energy.get("net_mw")is not None:
        load=round(energy["load_mw"]+prior_mw+result["electricity"]["peak_mw"],6)
        required=round(load*(1+energy.get("reserve_pct",0)/100),6)
        if required>energy["net_mw"]+1e-6:raise ValueError("原电站不足以带动接替矿区，先补充发电或分批接入。")
        result["combined_load"]=dict(net_mw=energy["net_mw"],load_mw=load,required_mw=required,
                                     surplus_mw=round(energy["net_mw"]-load,6))
    result["steps"]=["复查旧工区指纹、矿带走向和新矿格，全程保留原设备。",
                     "只放置接替支线，检查新增电杆与旧矿区同网并核对富余功率。",
                     "检查旧带已接收新支线，复测采矿量和原工区的最终收货。"]
    return result
