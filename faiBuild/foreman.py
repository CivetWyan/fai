"""Read a faiDo observation and propose at most one next step. No network or game I/O."""
from collections import Counter,defaultdict
import copy
import math

import geo
import grid_observation
import industry as I
import survey
import port_check
import terrain
import yard

STATE={"cmd":"state","args":{"kinds":["self","inv","research","view"]}}
INCOMPLETE={"no_power","low_power","no_fuel","frozen","no_recipe","not_connected_to_electric_network",
            "disabled_by_control_behavior","disabled_by_script","no_ingredients","item_ingredient_shortage",
            "fluid_ingredient_shortage","full_output","fluid_output_full","output_full","no_input_fluid"}
GROUND={"reinforce","extract","outpost","power","science","chemistry","line","rocket","landing","scrap","salvage","island","district","reclaim","powered","compare","cold","cold_launch","expand","steady"}
BIND=(GROUND-{"reinforce"})|{"extend","ring","patch","bus","rail","shuttle","railworks","survey"}


def inventory(state):
    main=(state.get("inv") or {}).get("main")
    if not isinstance(main,dict) or 'slots'not in main:return None
    q=Counter()
    used=set()
    for row in main.get("slots")or []:
        i=I.required(row[0],"slot",integer=True,hi=main.get("size",1e6))
        if i in used:raise ValueError("背包槽位重复。")
        used.add(i)
        grade=row[3]if len(row)>3 else "normal"
        if grade not in I.QUALITY:raise ValueError("未知的物品品质。")
        q[row[1],grade]+=I.required(row[2],row[1],integer=True,allow_zero=True)
    return [dict(item=k,quality=g,count=n)for (k,g),n in sorted(q.items())]


def research(state):
    info=state.get("research")or {}
    if "researched"not in info and info.get("researched_count")!=0:return None
    names=info.get("researched")or []
    if len(names)!=info.get("researched_count",len(names)):
        raise ValueError("科技快照不完整。")
    return I.research(names)


def _view(state):
    current=state.get("view")
    if state.get("views") is not None:
        if current:raise ValueError("请将各帧都放在 views 中。")
        current={k:state[k]for k in ("views","max_age","at_tick","bounds")if k in state}
    if not current:raise ValueError("需要重新获取现场视野。")
    if "views" in current:
        frames=current["views"]
        if not isinstance(frames,list) or not frames:raise ValueError("缺少有效视野。")
        current=dict(current)
        current.setdefault("surface",frames[0].get("surface"))
        now=state.get("tick",state.get("t"))
        if now is not None:current.setdefault("at_tick",now)
    if not current.get("surface"):
        current=dict(current,surface=(state.get("self")or {}).get("surface"))
    # faiDo returns the opened GUI under inv, separately from view.
    # Attach just the filter evidence, never the carried inventory. The
    # final identity and same-tick checks are in survey.expand_view.
    inv=state.get("inv")
    opened=inv.get("opened") if isinstance(inv,dict) else None
    if isinstance(opened,dict) and opened.get("type")=="inserter":
        info={k:inv[k] for k in ("t","tick","surface") if k in inv}
        info["opened"]={k:opened[k]for k in ("name","type","unit","pos","use_filters","filters","filter_mode")if k in opened}
        def attach(v):
            t=info.get("tick",info.get("t"))
            if type(t)is not int or t!=v.get("tick",v.get("t")):return v
            return dict(v,inv=info)
        if "views"in current:current=dict(current,views=[attach(v)for v in current["views"]])
        else:current=attach(current)
    import territory
    return territory.include_chart(current,state.get("charted"))


def bind(request,state):
    if not isinstance(state,dict):raise ValueError("需要 faiDo 的 state 对象。")
    a=copy.deepcopy(request)
    k=a["kind"]
    if k in ("reconcile","reinforce","preheat","railcheck","diagnose","upgrade_check") and "observed"not in a and "view"not in a:
        a["observed"]=_view(state)
    if k not in ("cargo","survey","measure","diagnose","preheat","railcheck","upgrade_check") and "researched" not in a:
        rs=research(state)
        if rs is None:raise ValueError("需要完整的 research.researched 科技列表。")
        a["researched"]=rs
    if "inventory" not in a and k not in ("survey","cargo","measure","diagnose","preheat","railcheck","upgrade_check"):
        inv=inventory(state)
        if inv is not None:a["inventory"]=inv
    if k in BIND and not (a.get("area")or a.get("view")):
        a["view"]=_view(state)
    if k in ("outpost","reinforce","railworks") and "productivity_pct"not in a:
        bonus=(state.get("research")or{}).get("mining_productivity_pct")
        if bonus is not None:a["productivity_pct"]=bonus
    if k=="extract" and "productivity_pct"not in a:
        import resource_site
        world=I.world(a.get("planet")or (a.get("area")or a.get("view")or {}).get("surface")or state.get("self",{}).get("surface"))
        if resource_site.source(world,I.plan.ref.resolve(a["item"]))[0]!="shore":
            bonus=(state.get("research")or{}).get("mining_productivity_pct")
            if bonus is not None:a["productivity_pct"]=bonus
    return a


def placement(design):
    """For regular blueprints the click is the floor of the tile rectangle's midpoint."""
    if not design or not design.get('place'):return None
    cells=design["place"]
    if any(e["item"]in ("straight-rail","rail-ramp","elevated-straight-rail","space-platform-hub") for e in cells):
        return None
    box=yard.bounds([t for e in cells for t in yard.tiles(e)])
    x,y,u,v=box
    return dict(bounds=box,click=[(x+u)//2,(y+v)//2],mode="normal",direction="north",entities=len(cells))


def inspect_site(design,view):
    placed=design["place"]
    raw=view
    area,view=survey.capture(view)
    source=design.get("source_site") or next(iter(design.get("source_sites",[])),None)
    if source:
        import resource_site
        area=resource_site.site(raw)
    unknown=set()
    actual=defaultdict(list)
    for e in view.get("entities")or []:
        if e.get('type') not in ('item-entity','resource','character'):
            actual[tuple(e["pos"])].append(e)
    issues=[]
    statuses=Counter()
    occupied=set()
    built=ghost=missing=0
    for spec in placed:
        name=spec["item"]
        pt=spec["x"],spec["y"]
        tiles=yard.tiles(spec)
        blind=[t for t in tiles if terrain.zone(area,t)in ("?"," ")or area.get("truncated")]
        if blind:
            unknown.update(blind)
            continue
        seen=actual.get(pt,[])
        here=next((v for v in seen if v.get('name')==name),None)
        planned=next((v for v in seen if v.get('ghost')==name),None)
        entry=here or planned
        if entry:
            built+=int(bool(here))
            ghost+=int(not here)
            if ('dir'in entry and I.DIR.get(spec.get('direction'),spec.get('direction',0))!=entry["dir"] and
                    geo.etype(name) in {"transport-belt","underground-belt","splitter","inserter","pipe-to-ground","pump","mining-drill","offshore-pump"}):
                issues.append(dict(item=name,at=list(pt),reason="direction"))
            if entry.get("quality","normal")!=spec.get("quality","normal"):
                issues.append(dict(item=name,at=list(pt),reason="quality"))
            if entry.get("force")not in (None,"player")or entry.get("upgrade_to")or entry.get("deconstruct"):
                issues.append(dict(item=name,at=list(pt),reason="pending_change_or_foreign"))
            if entry.get("io")and spec.get("type") and entry["io"]!=spec["type"]:
                issues.append(dict(item=name,at=list(pt),reason="underground"))
            if here:
                if geo.etype(name)=="inserter":
                    check=grid_observation.filter_check(spec,here)
                    if check and not check["match"]:
                        issues.append(dict(item=name,at=list(pt),reason="wrong_filter",**check))
                if spec.get('recipe')and entry.get('recipe')!=spec["recipe"]:
                    issues.append(dict(item=name,at=list(pt),reason="recipe",expected=spec["recipe"]))
                if here.get('status')in INCOMPLETE and not grid_observation.standby(spec,here.get('status')):
                    statuses[here['status']]+=1
        else:
            missing+=1
            for t in yard.tiles(spec):
                if terrain.zone(area,t)not in terrain.BUILD:
                    occupied.add(t)
        if any(terrain.zone(area,t)=="!"for t in tiles):
            issues.append(dict(item=name,at=list(pt),reason="unseen_or_hazard"))
    if source and not built and not ghost:
        check=resource_site.recheck(design,raw,area)
        if check.get("changed"):issues.append(dict(item=source["item"],reason=check["changed"]))
        unknown.update(map(tuple,check.get("blind",[])))
    links=port_check.inspect(design,area,view)
    for r in links:
        if not r["outside"]:continue
        # Only the declared approach tile is required before construction.
        # Outputs inferred from a belt direction matter once the line exists.
        if not r["explicit"]and not built:continue
        t=tuple(map(math.floor,r["outside"]))
        if r["status"] in port_check.UNKNOWN:
            unknown.add(t)
            if r["at"]:unknown.add(tuple(map(math.floor,r["at"])))
        elif r["status"]in port_check.BAD:
            if r["explicit"]or r["status"]not in ("obstructed","occupied"):occupied.add(t)
    return dict(total=len(placed),built=built,ghosts=ghost,missing=missing,
                interfaces=links,interface_counts=port_check.summary(links),
                conflicts=len(occupied),blocked_tiles=[list(t)for t in sorted(occupied)[:12]],truncated=bool(area.get("truncated")),
                unknown=len(placed)-built-ghost-missing,observations=area.get("observations"),
                rescan=survey.rescan(unknown),pad_seen=bool(area.get("pad_seen")),
                mismatches=issues[:16],status_counts=dict(statuses))


def _do(action,**args):
    return dict(cmd="do",args=dict(name=action,args=args))


def _cursor_matches(held,bp):
    """Use faiDo's exact relative coordinates for previews of up to 60 entities."""
    cells=bp["entities"]
    if (held.get("entity_count")!=len(cells) or held.get("label")!=bp.get("label") or
            held.get("entities")!=dict(Counter(e["name"]for e in cells)) or
            held.get("tiles",0)!=len(bp.get("tiles",[])) or held.get("snap_to_grid") or
            held.get("record") or held.get("parameters")):
        return False
    if "tile_counts" in held and held["tile_counts"]!=dict(Counter(t['name'] for t in bp.get("tiles",[]))):
        return False
    if "size" not in held and "list" not in held:return True
    def mid(k):
        v=[e['position'][k]for e in cells]
        return (min(v)+max(v))/2
    x,y=mid("x"),mid("y")
    expected=Counter()
    omitted={}
    corners=[]
    for e in cells:
        a,b=e["position"]["x"],e["position"]["y"]
        d=e.get("direction",0)
        w,h=geo.size(e["name"],d)
        corners.append((a-w/2,b-h/2,a+w/2,b+h/2))
        expected[e["name"],a-x,b-y,d,bool(e.get("mirror"))]+=1
        # Factorio 2.1.26 discards direction on imported power poles and
        # assemblers without a fluid connection. Accept an omitted field
        # at those exact positions only. Preserve explicit and fluid directions.
        recipe=geo.GD["recipes"].get(e.get("recipe"))
        if (geo.etype(e["name"])=="electric-pole" or
            (e["name"] in ("assembling-machine-1","assembling-machine-2","assembling-machine-3")
             and recipe and all(i["type"]=="item" for i in recipe["ingredients"]+recipe["results"]))):
            omitted[e["name"],a-x,b-y]=d
    if "size" in held:
        bounds=[max(p[i+2] for p in corners)-min(p[i]for p in corners)for i in (0,1)]
        if held["size"]!=bounds:return False
    if "list" in held:
        actual=Counter((e[0],e[1],e[2],(e[3] or 0) if len(e)>3 else omitted.get((e[0],e[1],e[2]),0),
                        len(e)>4 and e[4]=="mirror")for e in held["list"])
        if expected!=actual:return False
    return True


def _diagnosis(analysis,actor,view,reply,**extra):
    """Suggest a single visible inspection, never clearing items or changing filters."""
    extra=dict(extra,diagnosis=analysis)
    if analysis.get("rescan"):
        return reply("observe","现场视野不完整，先补拍标记区域。",STATE,**extra)
    if analysis["stage"] in ("site","construction","damage","power","heat","resources"):
        return reply("diagnose",analysis["action"],**extra)
    for b in analysis.get("culture_bins",[]):
        if not b["unexpected"]:continue
        detail=dict(bin=b["at"],arm=b["arm"],allow=[b["culture"]],keep=[b["culture"],b["ore"]],
                    unexpected=b["unexpected"],filter_status=b["filter_status"])
        if b["filter_status"]=="unobserved":
            command=None
            if ("views"not in view and b.get("arm_unit") and actor.get("controller")=="character"
                    and not actor.get("remote_view") and actor.get("physical_surface",actor.get("surface"))==view.get("surface")
                    and not any(actor.get(k) for k in ("cursor","cursor_ghost","cursor_record","vehicle"))
                    and actor.get("opened_gui_type")in (None,"none")):
                command=_do("open_gui",entity=b["arm_unit"])
            return reply("inspect","矿箱中有异物。先打开对应入箱臂，采集同一游戏刻的 inv 和 view，复核白名单。",
                         command,inspection=detail,**extra)
        if b["filter_status"]=="mismatch":
            return reply("conflict",f"入箱臂应只允许 {b['culture']}。先核对设置，保留原电路和朝向，再复查矿箱。",
                         inspection=detail,**extra)
        return reply("diagnose","入箱白名单已相符。只移出已确认的变质物，保留细菌和矿石，复查其他异物及出口收货。",
                     inspection=detail,**extra)
    if analysis["stage"]=="accept":return reply("satisfied",analysis["action"],**extra)
    return reply("diagnose",analysis["action"],**extra)


def advance(request,state=None,checkpoint=None,*,observe_only=False):
    """Replan from a frozen request. Existing ghosts or partial output never trigger another paste."""
    import projects
    def reply(stage,reason,command=None,**kw):
        if observe_only and command and command["cmd"]!="state":command=None
        return dict(kind="next",stage=stage,reason=reason,command=command,writes_to_game=False,**kw)
    if not isinstance(state,dict) or not (state.get("view")or state.get("views"))or not state.get("self") or "inv" not in state:
        return reply("observe","需要目标地表当前的完整观测。",STATE)
    view=_view(state)
    actor=state["self"]
    actual=view.get("surface")or actor.get("surface")
    if actual=="vulcanus":
        import territory
        if not territory.verified(view):
            return reply("observe","祝融星当前视野缺少领地信息。请同步更新视野与地图，核对施工区。",
                         dict(cmd="state",args={"kinds":[*STATE["args"]["kinds"],"charted"]}))
    if checkpoint is not None and projects.signature(request)!=checkpoint.get("goal_sha256"):
        return reply("replan","目标或约束已更改，请保留现场后重新规划。")
    if request.get("kind")in ("diagnose","preheat","railcheck"):
        target=request.get("target")
        if not isinstance(target,dict):return reply("blocked","现场诊断需要原工区请求。")
        fallback="fulgora"if request["kind"]=="railcheck"else"nauvis"
        world=I.world(target.get("planet") or request.get("planet") or (target.get("area")or {}).get("surface") or fallback)
        if world!=actual or actor.get("surface")!=world:
            return reply("observe","先获取原工区所在星球的现场视野。",_do("remote_view",planet=world))
        params={k:v for k,v in request.items() if k not in ("view","observed","state","output")}
        result=projects.plan(dict(params,observed=view))
        if result["kind"]=="railcheck":
            stage="observe"if result["stage"]in ("observe","load","unload","transit")else"review"
            return reply(stage,result["action"],railcheck=result)
        if result["kind"]=="preheat":
            return reply("review"if result["stage"]=="trial"else"observe",result["action"],preheat=result)
        return _diagnosis(result,actor,view,reply)
    if request.get("kind")=="reconcile":
        return _resume(request,state,view,checkpoint,observe_only,reply)
    if request.get('kind') in GROUND and request.get('planet'):
        world=I.world(request["planet"])
        if world!='space-platform' and (world!=actual or actor.get("surface",actual)!=actual):
            return reply("observe","需先观测目标地表。",_do("remote_view",planet=world),planet=world)
    if checkpoint is None:
        if "researched"not in request and research(state)is None:
            return reply("observe","请获取完整研究缓存后再规划。",STATE)
        initial=bind(request,state)
        initial.pop("inventory",None)
        initial["output"]="full"
        if initial.get("kind")=="reinforce":
            if "observed"in initial and "view"in initial:return reply("blocked","请只提供一个接替现场。")
            initial.pop("view",None)
            initial["observed"]=view
        if "view"in initial and initial.get("kind")in GROUND:
            v=initial.pop('view')
            import resource_site
            read=resource_site.site if initial["kind"]in ("extract","outpost") else survey.site
            initial['area']=read(v,**initial.pop("survey_options",{}))
    else:
        initial=checkpoint['request']
    q=projects.plan(initial)
    if not q["validation"]["ok"]:
        return reply("blocked","当前请求没有可执行的布局。",validation=q["validation"])
    if q.get("source_only"):
        return reply("source","该物品由上游直接提供。",inputs=q["feed_per_min"],supply_jobs=q["supply_jobs"])
    if q["kind"]=="reinforce":
        import reinforce
        try:connected=reinforce.verify(q,view)
        except ValueError as exc:return reply("conflict",str(exc))
        if q.get("satisfied"):return reply("satisfied",q["steps"][0],previous=q.get("previous"),branches=q["branches"])
    if q.get("satisfied"):
        if q.get("kind")=="reconcile":
            return reply("satisfied","选区内的完整目标实体已经到位。",report=q["report"])
        return reply("satisfied","已有实收达到目标，保留原厂。",measured=q.get("existing_per_min"))
    if "heating" in q["requires"]:
        return reply("blocked","尚有未覆盖供热的设备，先处理防冻。",supply_jobs=q.get("supply_jobs",[]))
    if q["kind"]in ("patch","ring")and q.get("before_sha256"):
        if actual!=q["planet"]or actor.get("surface",actual)!=actual:
            return reply("observe","需复核目标地表。",_do("remote_view",planet=q["planet"]),planet=q["planet"])
        progress=dict(request=initial,goal_sha256=projects.signature(request),before_sha256=q["before_sha256"],
                      request_sha256=q["request_sha256"])
        if checkpoint and any(checkpoint.get(k)!=progress[k]for k in ("before_sha256","request_sha256")):
            return reply("replan","升级对象或规划指纹变化，请复查旧现场。")
        if not q.get("upgrade_orders"):
            return reply("satisfied","没有符合条件的升级对象。")
        audit=projects.plan(dict(kind="upgrade_check",target=initial,observed=view,expect_sha256=q["before_sha256"]))
        stage=audit["stage"]
        pack=dict(checkpoint=progress,inspection=audit)
        if stage=="complete":return reply("measure","目标设备已升级，复查设置与实收。",**pack)
        if stage=="conflict":return reply("conflict","原厂设备状态有冲突，请暂停升级。",**pack)
        if stage in ("observe","construct"):return reply(stage,audit["steps"][0],STATE,**pack)
        batch=audit["remaining"][0]
        locked=I.validate_technology({batch["mapping"]["new"]:batch["count"]},[],research(state))
        if research(state)is None:return reply("observe","需要科技快照。",STATE,**pack)
        if locked:return reply("research","还需解锁目标设施。",locked=locked,**pack)
        return reply("upgrade","按本批映射和框选坐标原位升级，重新观测后再处理下一批。",batch=batch,**pack)
    if q.get("before_sha256") or (q.get("copies",1)>1 and not q.get("placements")):
        return reply("specialist","先复核原厂快照和各组的独立落点，再逐组确认。",steps=q.get("steps",[]))
    if q['kind'] not in GROUND or q.get("planet")=="space-platform":
        return reply("specialist","该工程需按专用步骤复核，不按普通地面蓝图放置。",steps=q.get('steps',[]))
    world=q["planet"]
    if world!=actual or actor.get("surface",actual)!=actual:
        return reply("observe","当前视野不是目标地表。",_do("remote_view",planet=world),planet=world)
    hash0=q.get("blueprint_sha256")
    d=q.get('design')or {}
    loc=placement(d)
    if not loc or not hash0:
        return reply("specialist","当前方案没有可直接放置的地面蓝图。",steps=q.get("steps",[]))
    checked=dict(request=initial,goal_sha256=projects.signature(request),blueprint_sha256=hash0,
                 request_sha256=q["request_sha256"])
    if checkpoint is not None and any(checked[k]!=checkpoint.get(k)for k in ("blueprint_sha256","request_sha256")):
        return reply("replan","构造副本或请求指纹变化，不能沿用上次落点。")
    site=inspect_site(d,view)
    extra=dict(checkpoint=checked,site=site,placement=loc,steps=q.get("steps",[]),requires=q["requires"])
    if site["truncated"]:return reply("observe","现场有实体未列出，请缩小视野后复核。",STATE,**extra)
    if site["rescan"]:return reply("observe","请复查列出的未覆盖地块和观测冲突点。",STATE,**extra)
    if site["mismatches"]or site["conflicts"]:
        return reply("conflict","目标格发生变化、未探明或已有设备设置不符。请重新勘察，保留现状。",**extra)
    if site['built']+site['ghosts']:
        if site['missing']:
            from reconcile import SUPPORTED
            if q["kind"]in SUPPORTED:
                extra["recovery_request"]=dict(kind="reconcile",target=initial,expected_blueprint=hash0,observed=view)
            return reply("partial","现场已有部分设施，按差异修复，避免重复覆盖。",**extra)
        if site['ghosts']:return reply("construct","等待施工完成，核对机器人、物料和供电。",STATE,**extra)
        if q["kind"]=="reinforce" and not connected:
            return reply("connect","新旧电杆未确认同网，请检查铜线并重新观测。",power=[r["merge"]["power"] for r in q["branches"] if r.get("merge")],**extra)
        import diagnose
        analysis=diagnose.analyze(q,[dict(view,surface=actual)])
        import mine_watch
        mine_watch.followup(q,analysis,initial)
        if analysis['findings']:
            return _diagnosis(analysis,actor,view,reply,**extra)
        if q["kind"]=="reinforce":
            try:extra["installation_receipt"]=reinforce.receipt(q,initial,view)
            except ValueError as exc:return reply("observe",str(exc),STATE,**extra)
        if analysis.get("mineral_readings"):extra["mineral_readings"]=analysis["mineral_readings"]
        return reply("measure","设施覆盖核对通过。下一步按出口实收和上游库存变化验收。",**extra)
    if q.get("copies",1)>1 or q.get("startup_shortfall") or d.get('heating',{}).get('uncovered'):
        return reply("prepare","先安排多组落点、启动物料或热管覆盖，再分组施工。",**extra)
    if q["kind"]in ("outpost","reinforce"):
        actual_bonus=(state.get("research")or{}).get("mining_productivity_pct")
        if actual_bonus is not None and abs(q["productivity_pct"]-actual_bonus)>1e-6:
            return reply("replan","采矿产能加成有变化，请重新核算矿区与电站。",**extra)
    if q["kind"]=="extract":
        field=q["extraction"]
        bonus=(state.get("research")or{}).get("mining_productivity_pct")
        if field["type"]!="shore" and bonus is not None and abs(bonus-field["productivity_pct"])>1e-6:
            return reply("replan","现场采矿产能加成与计划不符，请重新计算出带负载。",**extra)
        if not field["horizon_ok"]:
            return reply("prepare","当前矿区未达到交付目标或保障时长，请补扫、增设矿区或调整需求。",**extra)
    if q.get("kind")=="landing" and site["pad_seen"]:
        return reply("conflict","地表已有着陆舱，请复用。",**extra)
    if q.get('planet')=='aquilo'and d.get('ground',{}):
        return reply("prepare","请先核对混凝土和供热施工顺序。",**extra)
    return _paste(q,state,checkpoint,checked,loc,extra,observe_only,reply)


def _resume(request,state,view,checkpoint,observe_only,reply):
    """Recheck the actual per-batch observation even when a request carries an old snapshot."""
    import projects
    actor=state["self"]
    actual=view.get("surface")or actor.get("surface")
    src=request.get("target")
    if not isinstance(src,dict):return reply("blocked","需要原工区的固定请求。")
    desired=src.get("planet")or request.get("planet")or (src.get("area")or {}).get("surface")or "nauvis"
    desired=I.world(desired)
    if desired!=actual or actor.get("surface",actual)!=actual:
        return reply("observe","需在原工区的目标地表采集最新视野。",_do("remote_view",planet=desired))
    params={k:v for k,v in request.items()if k not in ("view","state","observed","inventory","output")}
    if checkpoint and checkpoint.get("original_sha256"):
        params["expected_blueprint"]=checkpoint["original_sha256"]
    q=projects.plan(dict(params,observed=view,output="full"))
    report=q["report"]
    pack=dict(report=report,original_sha256=q["original_sha256"],connections=q.get("connections"),
              batch=q.get("batch"),rescan=q.get("rescan",[]),link_back=q.get("link_back",[]),steps=q["steps"])
    if q.get("mineral_readings"):pack["mineral_readings"]=q["mineral_readings"]
    if q.get("rescan"):
        return reply("observe","补拍依赖端点、缺少细节或相互冲突的地块。",STATE,**pack)
    if not q["validation"]["ok"]:
        return reply("conflict"if report["conflicts"]else "blocked","保留现场。复核施工范围、批次上限和冲突。",validation=q["validation"],**pack)
    if report["ghosts"]:
        return reply("construct","先等待当前批次中已有的施工虚影完成。",STATE,**pack)
    if q.get("satisfied"):
        return reply("satisfied","选区内目标设备已到位。复查电力、进出料和实际产量。",**pack)
    wires=q.get("connections")or {}
    if wires.get("missing")or params.get("exact_links")and wires.get("routed"):
        return reply("reconnect","设备已到位，仍需核对实际连线。不要重复放置设备。",**pack)
    d=q.get("design")or {}
    loc=placement(d)
    if not loc:return reply("review","选区内没有可补建的完整设备。复核跨界设备和接线。",**pack)
    checked=dict(goal_sha256=projects.signature(request),original_sha256=q["original_sha256"],
                 before_sha256=q["before_sha256"],blueprint_sha256=q["blueprint_sha256"])
    if checkpoint and any(checkpoint.get(k)!=checked[k]for k in ("before_sha256","blueprint_sha256")):
        return reply("replan","设备或本批清单已有变化。请以最新现场开始下一批，保留当前手持蓝图。",**pack)
    pack.update(placement=loc,checkpoint=checked,requires=q["requires"])
    if desired=="aquilo":return reply("prepare","先复核冰面、混凝土和供热施工。",**pack)
    return _paste(q,state,checkpoint,checked,loc,pack,observe_only,reply)


def _paste(q,state,checkpoint,checked,loc,extra,observe_only,reply):
    import projects
    actor=state["self"]
    hash0=q["blueprint_sha256"]
    d=q["design"]
    # A full blueprint can be imported without construction materials.
    # The next step reports the shortfall before it recommends placing ghosts.
    inv=inventory(state)
    if inv is not None:
        temp=dict(total_materials=q["total_materials"],kind=q["kind"])
        projects._inventory(temp,inv)
        extra["shortage"]=temp["missing_materials"]
    rs=research(state)
    if rs is None:return reply("observe","缺少实际科技列表。",STATE,**extra)
    locked=I.validate_technology(q["total_materials"],[e["recipe"]for e in d["place"]if e.get("recipe")],rs)
    if locked:return reply("research","实际存档尚未解锁所需科技。",locked=locked,**extra)
    if observe_only:return reply("review","已核对地形和建筑清单，当前只检查。",**extra)
    if inv is None:return reply("observe","缺少背包槽位快照。",STATE,**extra)
    if extra.get("shortage"):return reply("supply","先补齐本次施工所需建材。",**extra)
    held=state["inv"].get('cursor_bp')
    # Give the scratch import its own label. Large previews expose only counts.
    # Preserve the original exported string and its evidence fingerprint.
    bp=yard.decode(d["blueprint"])
    bp["label"]="faiBuild · "+hash0[:16]+" · "+str(bp.get("label",""))[:80]
    pending=yard.encode(bp)
    signature=projects.signature(pending)
    if not held:
        if actor.get("cursor")or actor.get("cursor_ghost")or actor.get("cursor_record"):
            return reply("cursor","请保留当前手持物，确认空手后再导入。",**extra)
        checked["pending_import"]=signature
        return reply("import","导入后用这一步的 checkpoint 和新视野核对 cursor_bp。",_do("import_blueprint",string=pending),**extra)
    if (not checkpoint or checkpoint.get("pending_import")!=signature or actor.get("cursor_record")
            or actor.get("cursor_ghost") or not _cursor_matches(held,bp)):
        return reply("cursor","手中蓝图与待建清单不符，或缺少本次导入记录。",**extra)
    x,y=loc['click']
    return reply("place","只建议普通模式放置一次。放置后重新观测每个实体和虚影。",_do("place_blueprint",x=x,y=y,direction="north",mode="normal"),**extra)


def call(request=None,**kwargs):
    try:return advance(request or {},**kwargs)
    except (ValueError,KeyError,TypeError,AttributeError,IndexError)as e:
        return dict(kind="next",stage="blocked",reason="观测或请求无效，"+str(e)[:180],command=None,writes_to_game=False)
