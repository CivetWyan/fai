"""One driving end, checked station connections and one commodity for each physical car."""
from collections import Counter
from math import dist

from faiThink.core.registry import contents,position
from faiThink.io.faibuild import FaiBuild
from faiThink.skills import railway
from faiThink.skills.base import Step,direction,walk
from faiThink.skills.freight import matched,receipt
from faiThink.skills.logistics_self import supply


def train(wm,p):
    units=p.get("cars",[])
    if len(units)<2 or len(units)!=len(p["rolling"]) or len(units)!=len(set(units)):
        return
    for tr in wm.view.get("trains",()):
        if (tr.get("carriage_units")==units and tr.get("front_stock")==units[0] and
                tr.get("front_movers")==1 and tr.get("back_movers")==0
                and tr["id"]==p.get("train_id",tr["id"])):
            return tr


def cargo(wm,p,tr):
    rows=[]
    for slot,unit in enumerate(p["cars"][1:],1):
        e=wm.find(unit)
        if (not e or e.get("force") or e.get("summary") or e.get("train_id")!=tr["id"]
                or e["name"]!=p["rolling"][slot]["item"]):
            raise ValueError("未能逐厢核实货车身份")
        field="fluid" if e["name"]=="fluid-wagon" else "items"
        rows.append(dict(slot=slot,wagon=e["name"],contents=dict(contents(e,field))))
    FaiBuild()._call("rail_network","check_cargo",p["service"]["manifest"],rows)
    return rows


def verify(wm,p):
    """Measure actual rail IDs under each stop and signal, even after a repair."""
    checks=p.setdefault("rail_checks",{})
    linked={e["unit"] for r in p["rails"] if (e:=receipt(wm,p,position(r),r["item"]))}
    goals=[]
    parent=wm.registry.projects.get(p.get("shared_with"))
    if p.get("shared_with"):
        if (not parent or parent.get("owner")!="self" or parent.get("surface")!=wm.surface
                or parent.get("extension",{}).get("project")!=p["id"] or not parent.get("produced_tick")):
            raise ValueError("共用机车补给站未经验证")
        linked.update(e["unit"] for r in parent["rails"] if (e:=receipt(wm,parent,position(r),r["item"])))
        depot=next(r for r in parent["stops"] if r["role"]=="fuel")
        stop=receipt(wm,parent,position(depot),"train-stop")
        fuel=parent.get("rail_checks",{}).get("fuel",{})
        if (not stop or stop["unit"]!=fuel.get("unit") or not fuel.get("rails")
                or fuel.get("name")!=parent["names"][2] or not set(fuel["rails"])<=linked):
            raise ValueError("共用燃料站或轨道回执改变")
        checks["fuel"]=dict(fuel)
    for r in p["stops"]+p["signals"]:
        pos=position(r)
        key=r.get("role",str(pos))
        old=receipt(wm,p,pos,r["item"])
        if not old:
            raise ValueError("车站或信号未安装")
        if wm.visible(pos):
            e=wm.at(pos,r["item"])
            if (not matched(wm,p,e) or e.get("dir")!=r["direction"]):
                raise ValueError(f"车站或信号方向改变 {pos}")
            if r["item"]=="train-stop":
                track=receipt(wm,p,r["track"],"straight-rail")
                if (not track and parent and key=="drop" and p["shared_order"].get("load_siding_only")
                        and any(position(row)==r["track"] for row in parent["rails"])):
                    track=receipt(wm,parent,r["track"],"straight-rail")
                if not track or not e.get("station") or e.get("rail")!=track["unit"]:
                    raise ValueError(f"站台未在指定轨道上 {pos}")
                if "names" in p:
                    idx=("load","drop","fuel").index(key)
                    if p["names"][idx]!=e["station"]:
                        from faiThink.skills.rail_recovery import replacement_name,restore_stop
                        if replacement_name(wm,p,checks.get(key),key,e):
                            p["names"][idx]=e["station"]
                        elif step:=restore_stop(wm,p,r):
                            p["renaming"]=e["unit"]
                            return step
                        else:
                            p["retry"]=wm.tick+1200
                            raise ValueError("装卸站或补给站名称与既有时刻表不一致")
                    if p.get("renaming")==e["unit"]:
                        p.pop("renaming")
                        if (wm.frames["inv"].get("opened") or {}).get("unit")==e["unit"]:
                            return Step("close_gui",{},dict(kind="gui_closed"),p["id"],"本站已恢复原名")
                checks[key]=dict(unit=e["unit"],rails=[e["rail"]],name=e["station"])
            else:
                if not e.get("rails") or not set(e["rails"])<=linked:
                    raise ValueError(f"信号未接入双线 {pos}")
                checks[key]=dict(unit=e["unit"],rails=e["rails"])
        q=checks.get(key,{})
        if q.get("unit")!=old["unit"] or not set(q.get("rails",()))<=linked:
            goals.append(pos)
    if goals:
        return walk(wm,min(goals,key=lambda pos:dist(pos,wm.pos)),"核对双线信号和站台接轨",5,p["id"])
    names=[checks[k]["name"] for k in ("load","drop","fuel")]
    if (len(set(names))!=3 or ("names" in p and p["names"]!=names)
            or parent and set(names[:2]).intersection(parent["names"])):
        raise ValueError("矿站、卸货站与燃料站需要三个独立名称")
    p.update(names=names,built=wm.tick)


def fuel_ok(interrupt,station,threshold):
    cond=interrupt.get("conditions") or []
    targets=interrupt.get("targets") or []
    if len(cond)!=1 or len(targets)!=1:
        return False
    # Factorio's JSON encoder serialises Lua sparse arrays as objects.
    # Fuel rules have no ticks at index 3, but keep the circuit test at 4.
    rule=cond[0]
    if isinstance(rule,dict):
        rule=[rule.get(str(i)) for i in range(1,5)]
    if (not isinstance(rule,list) or len(rule)<4 or rule[:2]!=["fuel_item_count_any","and"]
            or targets[0].get("station")!=station or targets[0].get("allows_unloading")
            or interrupt.get("inside_interrupt") or not isinstance(rule[3],dict)):
        return False
    test=rule[3]
    waits=targets[0].get("wait",[])
    return (test.get("constant")==threshold and test.get("cmp")=="<" and not test.get("second")
            and (test.get("first") or [])[:2]==["virtual","signal-fuel-parameter"]
            and len(waits)==2 and waits[0][0]=="fuel_full" and waits[1][:3]==["time","or",3600])


def next_order(p,tr):
    """Only append missing fields in our own fresh timetable. Never rewrite another train's interrupt."""
    pid=p["id"]
    load,drop,fuel=p["names"]
    sch=tr.get("schedule",{})
    records=sch.get("records",[])
    ident=tr["id"]
    args=dict(kind=0,ident=ident)
    def step(name,kw,why,**extra):
        return Step(name,kw,dict(kind="rail_schedule",**extra),pid,why,"act")
    if len(records)>2 or sch.get("group") or tr.get("group"):
        raise ValueError("保留其他时刻表或共享列车组")
    for i,station in enumerate((load,drop)):
        marker=dict(index=i,station=station)
        if len(records)<=i:
            return step("add_train_station",dict(args,station=station),"添加专属装卸站",**marker)
        r=records[i]
        if r.get("station")!=station or r.get("temporary"):
            raise ValueError("装卸站名发生变化")
        if r.get("allows_unloading")!=bool(i):
            return step("set_schedule_record_allow_unloading",dict(args,record=i,allow=bool(i)),
                        "只在卸货站允许卸货",**marker)
        wait=r.get("wait",[])
        conditions=p["service"]["schedule"]["records"][i]["wait_conditions"]
        if len(wait)>len(conditions):
            raise ValueError("装卸等待条件已由其他人修改")
        for j,wanted in enumerate(conditions):
            kind=wanted["type"]
            if len(wait)<=j:
                return step("change_train_wait_condition",dict(args,op=0,wtype=kind,record=i),
                            "设置满载或卸空条件与最长停站时间",**marker,at=j)
            if wait[j][0]!=kind:
                raise ValueError("装卸等待条件不匹配")
            if j and wait[j][:3]!=[kind,"or",wanted["ticks"]]:
                return step("train_set_wait_condition",dict(train=ident,record=i,index=j,type=kind,
                            ticks=wanted["ticks"],compare_or=True),"限时放行避免站台长时间阻塞",**marker,at=j)
    fuel_rule=p["service"]["schedule"]["interrupts"][0]
    threshold=fuel_rule["conditions"][0]["condition"]["constant"]
    title=fuel_rule["name"]+"-"+str(p["cars"][0])
    rules=sch.get("interrupts") or []
    if not rules:
        return step("add_train_interrupt",dict(args,name=title),"创建此机车的独立燃料中断")
    if len(rules)!=1 or rules[0]["name"]!=title:
        raise ValueError("保留已有的其他列车中断")
    if not fuel_ok(rules[0],fuel,threshold):
        if rules[0].get("conditions") or rules[0].get("targets"):
            raise ValueError("补给中断未通过燃料和目的地核验")
        return step("set_refuel_interrupt",dict(train=ident,index=0,name=title,station=fuel,threshold=threshold),
                    f"燃料少于 {threshold} 件转去补给，燃料满或超时离站")
    return step("set_schedule_stopped",dict(args,stopped=False),"启用单向机车双线右行")


def observed(wm,p,step):
    tr=train(wm,p)
    args,e=step.args,step.expect
    if not tr or tr["id"]!=args.get("ident",args.get("train")):
        return False
    if step.name=="set_schedule_stopped":
        return tr.get("manual")==args["stopped"]
    sch=tr.get("schedule",{})
    if step.name in ("add_train_interrupt","set_refuel_interrupt"):
        rules=sch.get("interrupts",[])
        return (len(rules)==1 and rules[0]["name"]==args["name"] and (step.name=="add_train_interrupt"
                or fuel_ok(rules[0],args["station"],args["threshold"])))
    recs=sch.get("records",[])
    i=e["index"]
    if i>=len(recs) or recs[i].get("station")!=e["station"]:
        return False
    if step.name=="add_train_station":
        return True
    if step.name=="set_schedule_record_allow_unloading":
        return recs[i].get("allows_unloading")==args["allow"]
    wc=recs[i].get("wait",[])
    at=e["at"]
    return bool(len(wc)>at and (wc[at][0]==args["wtype"] if step.name=="change_train_wait_condition"
                 else wc[at][:3]==[args["type"],"or",args["ticks"]]))


def allowed(wm,p,step):
    if p.get("shared_with") and (not p.get("connected") or p.get("switch_hold")):
        return False
    if step.name=="build":
        i=len(p.get("cars",[]))
        if i>=len(p["rolling"]):
            return False
        car=p["rolling"][i]
        return (step.args==railway.car_args(car) and step.expect==dict(kind="car",item=car["item"],pos=car["pos"])
                and railway.cursor(wm)==p.get("held")==car["item"] and dist(wm.pos,car["pos"])<=7
                and not railway.car_near(wm,car["item"],car["pos"])
                and all(matched(wm,p,wm.at(position(r),r["item"])) for r in p["rails"]
                        if dist(position(r),car["pos"])<=3))
    tr=train(wm,p)
    if (not tr or not tr.get("manual") or tr.get("speed")!=0 or not p.get("primed")
            or tr["id"]!=p.get("train_id")):
        return False
    try:
        cargo(wm,p,tr)
        from faiThink.skills.rail_safety import clear
        return next_order(p,tr)==step and (step.name!="set_schedule_stopped" or clear(wm,p))
    except ValueError:
        return False


def reconcile(wm,p):
    """Recover a release interrupted after the client applied it. No second toggle."""
    if (p.get("auto_tick") or not p.get("primed") or not p.get("train_id") or not p.get("built")
            or p.get("owner")!="self" or not p.get("names") or p["surface"]!=wm.surface or wm.players
            or wm.mem.get("shared") or not wm.fresh("world") or len(p.get("cars",()))!=len(p["rolling"])
            or wm.frames["world"].get("t",0)<p["primed"]):
        return False
    for tr in wm.frames["world"].get("trains",()):
        if (tr.get("id")!=p["train_id"] or tr.get("surface")!=wm.surface or tr.get("manual") is not False
                or tr.get("carriages")!=len(p["cars"]) or tr.get("front_name")!="locomotive"):
            continue
        try:
            if next_order(p,tr).name!="set_schedule_stopped":
                return False
        except (ValueError,KeyError,IndexError,TypeError):
            return False
        p.update(auto_tick=wm.tick,release_observed=wm.frames["world"]["t"])
        return True
    return False


def charge(wm,p):
    """One commissioning charge for an empty, newly built locomotive at its own siding."""
    from faiThink.skills.rail_network import project
    from faiThink.skills.base import transfer
    parent=wm.registry.projects.get(p.get("shared_with"))
    if (not project(wm,p) or not project(wm,parent) or not p.get("connected")
            or not p.get("built") or p.get("switch_hold") or p.get("auto_tick")
            or p.get("train_id") or p.get("primed") or p.get("initial_coal")!=20
            or not p.get("shared_order",{}).get("load_siding_only") or wm.me.get("driving")
            or not parent.get("produced_tick") or parent.get("status")!="running"
            or parent.get("interrupted") or parent.get("extension",{}).get("project")!=p["id"]
            or not p.get("names") or p["names"][2]!=parent["names"][2]
            or not p.get("rail_checks",{}).get("fuel")
            or p["rail_checks"]["fuel"]!=parent.get("rail_checks",{}).get("fuel")):
        return
    tr=train(wm,p)
    if (not tr or not tr.get("manual") or tr.get("speed")!=0 or tr.get("group") or tr.get("driver")
            or tr.get("schedule",{}).get("records") or tr.get("schedule",{}).get("interrupts")
            or tr.get("schedule",{}).get("group") or set(parent["cars"])&set(p["cars"])):
        return
    for car,unit in zip(p["rolling"],p["cars"]):
        row=wm.find(unit)
        if (not row or row.get("force") or row.get("summary") or row.get("ghost")
                or row.get("driver") or row.get("passenger") or row.get("deconstruct")
                or row.get("name")!=car["item"] or row.get("train_id")!=tr["id"]
                or dist(row["pos"],car["pos"])>.6):
            return
    engine=wm.find(p["cars"][0])
    if engine["name"]!="locomotive" or contents(engine,"fuel"):
        return
    from faiThink.planners.rail_audit import reproduce
    try:
        if reproduce(p)["services"][0]["rolling"]!=p["rolling"]:
            return
        cargo(wm,p,tr)
    except (ValueError,KeyError,IndexError):
        return
    n=p["initial_coal"]
    if wm.stock["coal"]<n:
        return
    # A train's schedule window can reject individual fuel-slot clicks.
    # Ctrl-right-click a half stack when available. Stay below the shared
    # station's first service threshold, and verify the burner and backpack.
    largest=max((count for _,item,count,*_ in wm.frames["inv"]["main"]["slots"] if item=="coal"),default=0)
    if not 1<=largest<=50:
        return
    split=largest>25
    n=(largest+1)//2 if split else largest
    step=transfer(wm,"fuel",engine,"coal",n,p["id"],"新机车首次点火，后续由共用补给站加煤")
    step.args["stationary_train"]=tr["id"]
    step.expect.update(starter_train=tr["id"],delta=-n,split_stack=split)
    return step


def spare_engines(wm,p,targets):
    """At an empty construction pickup, collect only blocked engine outputs for this locomotive."""
    from faiThink.core.registry import slot_key
    from faiThink.plan.workshop_flame import surplus
    from faiThink.skills.logistics_self import workshop_bill
    if (not p.get("connected") or p.get("switch_hold") or not p.get("shared_with")
            or p.get("auto_tick") or p.get("cars") or not targets.get("locomotive")
            or wm.stock["locomotive"] or wm.queued or wm.me.get("cursor")
            or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.surface!="nauvis" or wm.me.get("remote_view") or not wm.complete
            or not wm.fresh("self","view","world","inv") or wm.frames["inv"]["main"]["free"]<4):
        return
    depot=wm.registry.projects.get("defense-engines",{})
    pos=depot.get("bins",{}).get("engine-unit",{}).get("pos")
    if (not pos or depot.get("owner")!="self" or depot.get("surface")!=wm.surface or dist(wm.pos,pos)>54
            or depot.get("status") not in ("installed","running")):
        return
    box=wm.registry.owned.get(slot_key(wm.surface,pos),{})
    if (box.get("project")!=depot["id"] or not 0<=wm.tick-box.get("last",-1800)<1800
            or contents(box)["engine-unit"]):
        return
    amount=workshop_bill(wm,targets).missing["engine-unit"]
    if amount and (step:=surplus(wm,p["id"],amount)):
        step.reason="核对并领取已满输出槽中的机车发动机"
        return step


def commission(wm,p):
    if step:=verify(wm,p):
        return step
    if p.get("shared_with") and (not p.get("connected") or p.get("switch_hold")):
        return
    pid=p["id"]
    rolling=p["rolling"]
    i=len(p.get("cars",()))
    held=railway.cursor(wm)
    if not i and not held and p.get("trial_fuel") and not p.get("trial_started"):
        from faiThink.skills.base import transfer
        if wm.mem.get("goal")!="rail":
            raise ValueError("试车燃料箱仅限独立试车")
        pos=p["trial_fuel"]
        if not wm.visible(pos):
            return walk(wm,pos,"确认试车补给站的储煤箱",4,pid)
        box=wm.at(pos,"wooden-chest")
        if not matched(wm,p,box):
            raise ValueError("试车补给箱未核实")
        if contents(box)["coal"]<40:
            ready,step=supply(wm,{"coal":80},pid)
            if not ready:
                return step
            return transfer(wm,"insert",box,"coal",80,pid,"为试车补给站备煤")
        p["trial_started"]=wm.tick
    if held:
        if held!=p.get("held"):
            raise ValueError("其他物品不参与编组")
        if i>=len(rolling) or held!=rolling[i]["item"]:
            return railway.stow(p)
    if i<len(rolling):
        if not held:
            targets=Counter(c["item"] for c in rolling[i:])
            if p.get("initial_coal"):
                targets["coal"]=p["initial_coal"]
            if step:=spare_engines(wm,p,targets):
                return step
            ready,step=supply(wm,targets,pid)
            if not ready:
                return step
        car=rolling[i]
        return railway.prepare(wm,p,car["item"],1,car["pos"])
    tr=train(wm,p)
    if p.get("auto_tick"):
        p.update(status="running" if p.get("produced_tick") else "installed")
        return
    if not tr or not tr.get("manual") or tr["speed"]!=0:
        if (not tr and p.get("connected") and p.get("initial_coal") and not p.get("primed")
                and not p.get("train_id") and wm.stock["coal"]<p["initial_coal"]
                and dist(wm.pos,wm.local["base"])<110 and not wm.visible(rolling[0]["pos"])):
            if step:=supply(wm,{"coal":p["initial_coal"]},pid)[1]:
                return step
        if not all(wm.visible(c["pos"]) for c in rolling):
            return walk(wm,rolling[0]["pos"],"核对单向机车与车厢编号",4,pid)
        raise ValueError("需要确认机车在前、每节车厢编号与顺序一致")
    cargo(wm,p,tr)
    engine=wm.find(p["cars"][0])
    if not engine or not contents(engine,"fuel")["coal"]:
        if p.get("initial_coal"):
            if wm.stock["coal"]<p["initial_coal"]:
                return supply(wm,{"coal":p["initial_coal"]},pid)[1]
            return charge(wm,p)
        if dist(wm.pos,p["fuel_belt"])>12:
            return walk(wm,p["fuel_belt"],"检查机车补给带",4,pid)
        p["retry"]=wm.tick+600
        return
    p.update(train_id=tr["id"],primed=wm.tick)
    step=next_order(p,tr)
    if step.name=="set_schedule_stopped":
        from faiThink.skills.rail_safety import leave
        return leave(wm,p,pid) or step
    return step


def drops(wm,p,tr,manifest):
    """Verify each wagon by its own unloading delta and belt, on one
    observed stop. Empty wagons never inherit another car's receipt."""
    route=p["service"]["manifest"]
    exits=p.get("outlets",())
    visit=p.get("traffic_log",{}).get("arrived")
    seen=wm.view.get("t",0)
    if (not visit or not wm.complete or not wm.fresh("view","world") or not 0<=wm.tick-seen<=360
            or tr.get("state")!="wait_station" or tr.get("speed") or tr.get("station")!=p["names"][1]
            or p["traffic_log"].get("last_stop")!="drop" or wm.players or wm.mem.get("shared")
            or not p.get("auto_tick",0)<=p.get("visits",{}).get(p["names"][0],-1)<visit
            or len(route)!=len(exits) or len(manifest)!=len(route) or len({tuple(x) for x in exits})!=len(route)):
        return
    identity=[p["auto_tick"],tr["id"],*p["cars"]]
    if p.get("verified_train")!=identity:
        p.update(verified_train=identity,unloaded={},drop_samples={})
    samples=p["drop_samples"]
    done=p["unloaded"]
    for i,(row,service,q) in enumerate(zip(manifest,route,exits),1):
        k=str(i)
        if row["slot"]!=i or service["slot"]!=i or row["wagon"]!="cargo-wagon":
            return
        item=service["item"]
        n=row["contents"].get(item,0)
        outlet=wm.at(q,"transport-belt")
        if not matched(wm,p,outlet) or outlet.get("summary"):
            continue
        unit=outlet["unit"]
        observation=samples.get(k,{})
        if observation.get("visit")!=visit or observation.get("unit")!=unit:
            samples[k]=dict(visit=visit,unit=unit,count=n,tick=seen)
            continue
        kinds={name for lane in outlet.get("belt",{}).values() for name,amount in lane if amount>0}
        if (seen>observation["tick"] and n<observation["count"] and kinds=={item}):
            done[k]=dict(item=item,quantity=observation["count"]-n,unit=unit,tick=seen,
                         wagon=p["cars"][i],visit=visit)
    if all(str(i) in done and done[str(i)]["wagon"]==p["cars"][i]
           and done[str(i)]["item"]==r["item"] and matched(wm,p,e:=wm.at(q,"transport-belt"))
           and e["unit"]==done[str(i)]["unit"]
           for i,(r,q) in enumerate(zip(route,exits),1)):
        p.update(status="running",started=wm.tick,produced_tick=wm.tick,receipt=manifest)
        if p.pop("replacing",None):
            p["restored_at"]=wm.tick
        p.pop("drop_samples",None)


def monitor(wm,p,*,passive=False):
    """Use world data only to schedule observations. A train passing by proves no delivery."""
    tr=next((t for t in wm.frames["world"].get("trains",()) if t["id"]==p["train_id"]
             and t["surface"]==wm.surface),None)
    if not tr or tr.get("manual") or not p.get("auto_tick"):
        if p.get("auto_tick"):
            p["interrupted"]="manual" if tr else "unobserved"
        return
    from faiThink.skills.rail_traffic import observe,approach
    observe(wm,p,tr)
    stop=tr.get("station")
    if stop in p["names"]:
        p.setdefault("visits",{})[stop]=wm.tick
    if tr.get("state") in ("no_path","no_schedule","no_fuel"):
        p["interrupted"]=tr["state"]
    else:
        p.pop("interrupted",None)
    local=train(wm,p)
    if local and not local.get("manual"):
        engine=wm.find(p["cars"][0])
        if (engine and engine.get("name")=="locomotive" and not engine.get("summary")
                and not engine.get("force") and engine.get("train_id")==p["train_id"] and "fuel" in engine):
            reading=dict(tick=wm.tick,stock=dict(contents(engine,"fuel")))
            p["engine_fuel"]=reading
            log=p.get("traffic_log",{})
            if (stop==p["names"][2] and local.get("station")==stop
                    and log.get("last_stop")=="fuel" and log.get("tick")==wm.frames["world"].get("t",wm.tick)):
                visit=log.get("arrived")
                if visit and p.get("refuel",{}).get("visit")!=visit:
                    p["refuel"]=dict(visit=visit,first=reading)
                if visit:
                    p["refuel"]["latest"]=reading
    if local and not local.get("manual") and stop in p["names"] and local.get("station")==stop:
        try:
            readings=cargo(wm,p,local)
        except ValueError as exc:
            p["interrupted"]=str(exc)
            return
        p.setdefault("manifests",{})[stop]=dict(tick=wm.tick,wagons=readings)
    if p.get("produced_tick"):
        return
    if not local or not wm.visible(p["outlet"]) or stop!=p["names"][1]:
        if not passive:
            return approach(wm,p,tr)
        return
    if not local or local.get("station")!=stop or local.get("manual"):
        return
    manifest=cargo(wm,p,local)
    if p.get("conversion"):
        return drops(wm,p,local,manifest)
    outlet=wm.at(p["outlet"],"transport-belt")
    if not matched(wm,p,outlet):
        return
    kinds={name for lane in outlet.get("belt",{}).values() for name,n in lane if n>0}
    if (kinds=={p["product"]} and p["names"][0] in p.get("visits",{})
            and any(row["contents"].get(p["product"],0)>0 for row in manifest)):
        p.update(status="running",started=wm.tick,produced_tick=wm.tick,receipt=manifest)
        if p.pop("replacing",None):
            p["restored_at"]=wm.tick
