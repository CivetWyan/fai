"""Private, short-horizon model control over existing verified game skills."""
import logging
from math import dist

from faiThink.core.registry import contents
from faiThink.llm.client import question
from faiThink.plan.milestones import PLAYBOOK
from faiThink.plan.front_report import blocks,field_choices,fire_choices,compact

LOG=logging.getLogger(__name__)
# Names are local capabilities. Only the short labels and live counters are sent.
TOOLS={
    "relief":("回援受袭区",("relief",)),
    "clear":("掩护推进清近巢",("push-nests","short-sortie","ordnance","personal-defense","replacement-armor")),
    "suit":("制装甲供电护盾",("assault-gear",)),
    "shops":("faiBuild防线备料",("wall-workshop","wall-inputs")),
    "ring":("主城闭环施工",("build-ring",)),
    "oilwall":("引油沿围墙布喷火塔",("ring-fire",)),
    "field":("分基地闭环施工",("field-ring",)),
    "trunk":("接通断带",("restore-trunk",)),
    "power":("修电网供煤",("restore-hub","start-coal","power-recovery","critical-steam","restore-span","restore-relay","connect-workshop","boiler-feed","fuel")),
    "haul":("faiBuild远矿双线",("rail-convert","freight-arrival","freight-build","rail-delivery","rail-survey")),
    "mines":("修矿场原料线",("repair-field","reuse-drills","mine-kit","ore-supply","finish-outpost","smelter-feed","ore-balance","oil-supply","field-repair")),
    "drones":("机器人抢修",("repair-delivery","repair-port","robot-rebuild","robot-repair")),
    "repair":("产线抢修",("launch-repair","circuit-feeds","silo-input","silo-stock","smelter-feed","isolate-fluid","repair-base","repair-near")),
    "stores":("修航材取料站",("flight-stores",)),
    "launch":("发射与太空科研",("launch-window","receive-packs","silo-modules","pack-gate","steel-gate")),
    "guard":("给驻防炮塔补弹维修",("ordnance","ammunition","weapon","local-repair","field-reload","armor","laser-stock","military-research")),
    "build":("faiBuild产线科研",("factory","lab-schedule","bootstrap","opening","electric","science","expedition","passage","research-recovery","lab-delivery","science-storage","boiler-install","power","warehouse","depleted","starter-repair")),
}

COMMANDS=dict(relief="回援",clear="清巢",suit="护盾",shops="防线备料",ring="主城墙",oilwall="供油布喷火塔",
              field="矿区墙",trunk="接断带",power="供电供煤",haul="远矿铁路",mines="修矿场",
              drones="机器人抢修",repair="修产线",stores="修取料站",launch="发射",guard="驻防补弹",build="产线")


def extend(name,skills):
    label,group=TOOLS[name]
    TOOLS[name]=(label,group+tuple(skills.split()))


extend("power","inspect-fuel sustain-coal top-up")
extend("mines","grow-mines inspect-reserve iron-recovery repair-supply sustain-plates")
extend("haul","rail rail-inspect rail-network")
extend("drones","robot-network provider-upgrade")
extend("repair","inspect-supply circuit-plates ore-for-concrete steel-capacity")
extend("guard","personal-defense replacement-armor guard-power ammo-stock ammunition-patrol arsenal brace breach defence-unlock defense field-post "
       "fishing guard-breach guard-sector industry-screen intercept laser-support magazines patrol "
       "perimeter personal preparedness prime-post protect rebuild-guards repair-post station-screen workshop-guard")
extend("launch","launch landing orbit flight voyage parcel passenger cold-flight homecoming")
extend("build","engine-stock gear-feed green-inputs extra-red inserter-feed late mall mall-refill "
       "materials mobility more-labs oil prepare-green red-inputs refining repair-research solar "
       "spare-inserters stock-control unblock-inserter")
BUILDINGS={"assembling-machine-2","assembling-machine-3","lab","steel-furnace","oil-refinery",
           "chemical-plant","rocket-silo","boiler","roboport","train-stop"}
# These are not choices about industrial policy. Do not defer emergency action or
# clearing a cursor to wait for the next order.
RESCUE={"fill-flame","wall-handover","rail-handover","sortie","restart","storage","wear-suit",
        "passing-ammo","save-battery","resume-pickup","delivery","group-deliveries","construction-exit"}


def observed_shift(wm):
    """Allow noncombat planning through one delayed view, never through a lost stream."""
    return wm.mode=="normal" or (wm.mode=="caution" and wm.lag<2*wm.cfg["reflex"]["lag_caution_ticks"]
            and wm.complete and wm.fresh("world","inv","self","view")
            and wm.me.get("health",0)>=.92*wm.me.get("max_health",250)
            and not wm.players and not wm.mem.get("shared") and not wm.local.get("sortie")
            and not any(e[1]=="unit" and dist(wm.pos,e[2:4])<72 for e in wm.view.get("enemies",()))
            and not any(0<=wm.tick-r["tick"]<600 and dist(wm.pos,r.get("pos") or wm.pos)<64
                        for r in wm.local.get("attacks",())))


def live_grid(wm,tool):
    """A model may work around a broken *part* of an otherwise live grid."""
    if (tool not in getattr(wm,"commanded",()) or wm.mem.get("decision_stop")
            or not observed_shift(wm) or not wm.fresh("world","view","self","inv")):
        return False
    from faiThink.plan.district import generator_running
    net=wm.mem.get("power",{})
    if (not net.get("network") or net.get("capacity_kw",0)<7200 or not generator_running(wm)):
        return False
    return not any(e.get("status")=="low_power" and e.get("electric_net")==net["network"]
                   and 0<=wm.tick-e["last"]<600 for e in wm.registry.local(wm.surface))


def compass(origin,point):
    x,y=[a-b for a,b in zip(point,origin)]
    return (("东" if x>0 else "西") if abs(x)>.38*abs(y) else "")+(
            ("南" if y>0 else "北") if abs(y)>.38*abs(x) else "")


def siege_choices(wm):
    from faiThink.planners.counter_siege import fronts
    for m in fronts(wm):
        label=compass(wm.local["base"],m["target"])
        role="污染内" if m["polluted"] else ("污染边" if m["fringe"] else "")
        area=blocks(wm,m["target"]) if m["boundary"] else ""
        title=f"{m['group']}巢{role}{area}距厂{m['works']}"
        from faiThink.planners.counter_siege import support,damage,salvage,carry
        if previous:=damage(wm,m["target"]):
            title+=f"上见血{previous[0]}→{previous[1]}"
        if guns:=support(wm,m):
            title+=f"掩护{len(guns)}"
        team=dict(m,guns=6+min(2,m["attempt"]))
        if need:=max(0,carry(wm,team)-wm.stock["gun-turret"]):
            if reuse:=salvage(wm,team):
                title+=f"可补弹旧塔{len(reuse)}"
            else:
                title+=f"需造{need}塔"
        yield dict(name="clear",command="清"+label+"巢",title=title,target=m["target"])


def packing(wm):
    """Return only the still-current manifest for our pad. No names or
    transport log entries from this object are included in a model request."""
    p=wm.registry.projects.get("silo-1",{})
    job=p.get("packing",{})
    stamp=job.get("stamp",{})
    rest=job.get("remaining",{})
    if (p.get("owner")=="self" and p.get("installed") and wm.surface==p.get("surface")
            and stamp.get("before")==len(p.get("departures",()))
            and rest and all(type(n) is int and 0<n<=stamp.get("cargo",{}).get(k,0) for k,n in rest.items())):
        return rest
    return {}


def fabricating(wm,tool):
    if tool=="launch":
        return bool(wm.queued.keys() & packing(wm).keys())
    if tool=="suit":
        from faiThink.plan.assault_gear import MODULAR,PANEL,BATTERY,SHIELD
        return bool(wm.mem.get("modular_order") and wm.queued.keys() & {MODULAR,PANEL,BATTERY,SHIELD})
    return False


def view(wm,available,previous=None,pool=()):
    """Construct a new observation from allowlisted values, never from event text."""
    from faiThink.skills.military import reserve,AP
    from faiThink.planners.ordnance import loaded_rounds
    projects=wm.registry.projects
    base=wm.local.get("base") or wm.pos
    near=[r["pos"] for r in wm.local.get("nests",{}).values() if r["name"].endswith("-spawner")
          and dist(r["pos"],base)<220]
    loss=ore=industrial=exposed=0
    gap=999
    for p in projects.values():
        if p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("status")=="abandoned":
            continue
        if p.get("installed"):
            n=len(p.get("missing_units",{}))
            loss+=n
            if p.get("kind")=="belt-mine":
                ore+=n
            if p.get("stage") in ("processing-unit","low-density-structure","rocket-fuel","rocket-silo","processor-circuits"):
                industrial+=n
        if near and p.get("installed"):
            for r in p["parts"]:
                if r["item"] in BUILDINGS:
                    local=min(dist(q,(r["x"],r["y"])) for q in near)
                    gap=min(gap,local)
                    exposed+=int(local<=82)
    inv=wm.stock
    shots=loaded_rounds(wm)
    guns=inv["gun-turret"]
    stock=sum(contents(e)["rocket"] for e in wm.registry.sources(wm.surface,"rocket",wm.pos))
    rocket=projects.get("silo-1",{})
    stage=PLAYBOOK.get(wm.mem.get("milestone"),{}).get("name","开局")
    ctx=dict(阶段=stage[:16],生命=int(wm.me.get("health",0)),
             位置=list(map(round,wm.pos)),战损=loss,铁板=inv["iron-plate"],
             巢距厂=round(gap) if gap<999 else None,发射=len(rocket.get("departures",())))
    if wm.surface!="nauvis" or wm.me.get("remote_view"):
        ctx["地点"]=wm.surface if wm.surface in ("gleba","fulgora","vulcanus","aquilo","nauvis") else "太空平台"
    if previous:
        label,outcome,work,walk,failed=previous
        ctx["上轮"]=f"{label}{outcome} 操作{work}步行{walk}失败{failed}"
    if recent_attacks:=sum(0<=wm.tick-a["tick"]<3600 for a in wm.local.get("attacks",())):
        ctx["攻击"]=str(recent_attacks)+"次/分"
    titles=dict(clear=f"火箭装{shots}库{stock}穿甲{reserve(wm,AP)}塔{guns}",
                mines=f"损{ore}",repair=f"火箭损{industrial}矿损{ore}")
    grid=wm.frames["inv"].get("armor_grid") or {}
    shield=int(grid.get("shield",0))
    if "suit" in available:
        from faiThink.plan import assault_gear as gear
        titles["suit"]=gear.fitting(wm) or "材料齐"
        from faiThink.planners.counter_siege import underarmored
        if any(r.get("lost") and r.get("push") and underarmored(wm,r["target"])
               for r in wm.local.get("raids",())[-4:]):
            titles["suit"]+="阵亡区再战需盾"
    if "clear" in available and "push-nests" in pool:
        from faiThink.skills.military import slots,GUN
        from faiThink.planners.counter_siege import equipped
        if not equipped(wm):
            prep=[]
            if not any(k!="light-armor" for _,k,*_ in slots(wm,"armor")):
                prep.append("重甲")
            if not reserve(wm,GUN):
                prep.append("冲锋枪")
            if not reserve(wm,AP):
                prep.append("穿甲弹")
            titles["clear"]="先补"+("".join(prep) or "装备")
    if wm.local.get("siege_kit"):
        kit=wm.local["siege_kit"]
        carry=kit.get('carry',kit.get('guns',6))
        reloads=len(kit.get('reload',()))
        front=compass(base,kit["target"])
        titles["clear"]=f"{front}{kit.get('group',1)}巢整备穿甲{reserve(wm,AP)}/{(carry+reloads)*14+wm.cfg['reflex']['personal_ammo']}塔{guns}/{carry}鱼{inv['raw-fish']}/5"
        ctx["在途"]="清巢整备"
    if not wm.local.get("siege_kit"):
        titles["clear"]+=f"鱼{inv['raw-fish']}"
    if grid:
        titles["clear"]+=f"盾{shield}"
    if wm.local.get("sortie"):
        titles["clear"]+="交战中"
    if wm.mem.get("modular_order"):
        from faiThink.plan.assault_gear import fitting,charged
        if (status:=fitting(wm)) and not charged(wm,start=True):
            ctx["在途"]="装甲"+status
    ready=wm.local.get("siege_kit") or wm.local.get("sortie")
    targets=[]
    check_front=not ready and "clear" in available and "push-nests" in pool and equipped(wm)
    if check_front and (
            wm.tick>=wm.local.get("push_after",0) and dist(wm.pos,base)<=140):
        from itertools import islice
        targets=list(islice(siege_choices(wm),3))
        if targets:
            ctx["库存"]=titles["clear"]
    if wm.local.get("raids"):
        recent=wm.local["raids"][-1]
        ctx["上战"]="阵亡" if recent.get("lost") else "拆巢" if recent.get("cleared") else "击杀沙虫" if recent.get("worm_down") else "撤退"
        from faiThink.planners.counter_siege import damage
        if recent.get("target") and (hit:=damage(wm,recent["target"])):
            ctx["上战"]+=f"敌巢上见{hit[0]}→{hit[1]}"
        ctx["掩护塔"]=sum(e["project"].startswith("counterattack-") and dist(e["pos"],recent["target"])<=60
                      and 0<=wm.tick-e["last"]<=18000 for e in wm.registry.local(wm.surface,"gun-turret")) if "target" in recent else 0
    if wm.surface=="nauvis" and "mines" in available:
        from faiThink.plan.supply_chain import starved,missing
        from faiThink.plan.trunk import DRILL,ORE
        from collections import Counter
        for metal,tag in (("iron-plate","铁"),("copper-plate","铜")):
            if starved(wm,metal):
                titles["mines"]+=tag+"炉缺矿"
        pid=wm.mem.get("factory_bus",{}).get("current")
        current=projects.get(pid,{})
        ore=current.get("reserve_ore") or current.get("resource")
        job=wm.mem.get("active_job",{}).get("name")
        if (ore in ORE and current.get("kind")=="belt-mine" and current.get("installed")
                and current.get("owner")=="self" and current.get("surface")==wm.surface
                and job in TOOLS["mines"][1] and (lost:=missing(wm,current))):
            n=Counter(r["item"] for r in lost)
            side=compass(base,current.get("regional_mine") or [lost[0]["x"],lost[0]["y"]])
            label=side+ORE[ore]+"矿"
            titles["mines"]+=label+(f"缺矿机{n[DRILL]}" if n[DRILL] else "")+(
                                 f"缺带{n['transport-belt']}" if n['transport-belt'] else "")
            ctx["在途"]=f"抢修{label}携矿机{inv[DRILL]+wm.queued[DRILL]}"
    power=wm.mem.get("power",{})
    if power.get("network"):
        dark=sum(n.get("generation_kw")==0 and n.get("load_kw",0)>0 for n in power.get("networks",()))
        dry=sum(e.get("status")=="no_fuel" and 0<=wm.tick-e["last"]<=3600
                for e in wm.registry.local(wm.surface,"boiler"))
        low=sum(e.get("status")=="low_power" and e.get("electric_net")==power["network"] and 0<=wm.tick-e["last"]<1800
                for e in wm.registry.local(wm.surface))
        if wm.surface=="nauvis" and not wm.me.get("remote_view"):
            ctx["主网MW"]=round(power.get("capacity_kw",0)/1000,1)
            if low:
                ctx["低电"]=low
            from faiThink.plan.trunk import cold
            if dry_load:=cold(wm):
                ctx["有矿无煤铁炉"]=dry_load
        titles["power"]=f"孤网{dark}缺煤炉{dry}"
        from faiThink.plan.district import power_damage
        if damage:=power_damage(wm):
            from faiThink.plan.supply_chain import missing
            cost=wm.mem.get("shortage",{}).get("iron-plate",0)
            titles["power"]="电站缺"+str(len(missing(wm,damage)))+("备料缺铁"+str(int(cost)) if cost else "")
    cargo=None
    if rocket.get("installed"):
        from faiThink.plan.launch_window import paid_handover,cargo_work
        silo=next((e for e in wm.registry.local(wm.surface,"rocket-silo") if e.get("project")=="silo-1"),{})
        last=silo.get("rocket_observation",{})
        stage=f"井部件上见{int(last['parts'])}/50" if "parts" in last else "待备料"
        cargo=cargo_work(wm,rocket)
        if paid_handover(wm):
            titles["launch"]="可交付"
        elif cargo:
            titles["launch"]=stage+f"待配货{sum(cargo.values())}件"
        else:
            cargo=cargo_work(wm,rocket,inspection=True)
            titles["launch"]=("待复查" if cargo else "")+stage
        if pending:=packing(wm):
            cargo=pending
            total=sum(pending.values())
            paid=sum(min(n,inv[k]+wm.queued[k]) for k,n in pending.items())
            from faiThink.plan.economy import hand_bill
            bill=hand_bill(pending,inv,wm.done)
            ready=last.get("state")=="rocket_ready" and 0<=wm.tick-last.get("tick",-18000)<18000
            phase="火箭就绪" if ready else stage
            if fabricating(wm,"launch"):
                phase+="制作中"
            elif not bill.locked and not bill.missing:
                phase+=f"料齐可制{round(bill.seconds)}秒" if bill.seconds else "货齐可发"
                if ready:
                    ctx.setdefault("在途","发射待装船")
            titles["launch"]=phase+f"备货{paid}/{total}"
        if departures:=rocket.get("departures"):
            since=wm.tick-departures[-1].get("tick",wm.tick)
            if since>=10800:
                titles["launch"]+=f"距上发{since//3600}分"
        index=rocket.get("platform",{}).get("index")
        orbit=projects.get("orbit-white-"+str(index),{})
        if index and orbit and not orbit.get("started"):
            from faiThink.skills.launch import platform
            from faiThink.planners.industry_bus import FLOOR
            ship=platform(wm,rocket) or {}
            needed=orbit.get("plan",{}).get("material",{}).get(FLOOR,0)
            if ship.get("hub") and needed:
                missing=max(0,needed-contents(ship["hub"],"contents")[FLOOR])
                if missing:
                    titles["launch"]+=f"轨道缺地基{missing}"
                    line=projects.get("bus-"+FLOOR,{})
                    if line.get("missing_units"):
                        titles["drones"]="地基线损"+str(len(line["missing_units"]))
    if wm.local.get("nests") and gap<=85:
        ctx["受威胁设施"]=exposed
    factory=wm.mem.get("factory_bus",{})
    if "trunk" in available:
        from faiThink.plan import trunk
        if target:=trunk.order(wm,factory):
            _,ore,marks=target
            source=target[0]
            count=sum(e.get("project")==source and e.get("status") in ("working","waiting_for_space_in_destination")
                      for e in wm.registry.local(wm.surface,trunk.DRILL))
            titles["trunk"]=f"{trunk.ORE[ore]}缺{len(marks)}有带{inv[trunk.BELT]}上见开机{count}"
            if ore=="coal":
                titles["trunk"]+="供炉和电厂"

    if "haul" in available:
        plans=[v for v in factory.get("rail_previews",{}).values() if v.get("site")]
        if plans and "rail-convert" in pool:
            job=plans[0]["job"]
            from faiThink.plan.front_report import district
            zone=factory.get("enclosures",{}).get(job.get("field"))
            name=district(wm,job["field"],zone) if zone else ""
            titles["haul"]=name+str(len(job["roads"]))+"道长带改双线额定"+str(int(job["nominal"]))+"/分"
            if plans[0].get("scanned"):
                titles["haul"]+="勘测中"
        if "rail-convert" in pool and factory.get("dual_transfers"):
            p=projects.get(factory["dual_transfers"][-1],{})
            titles["haul"]=f"尚缺轨{p.get('rail_left',p.get('rail_cost',0))}" if not p.get("laid") else "站台接驳"
            if p.get("auto_tick"):
                titles["haul"]=f"核实卸货{len(p.get('unloaded',()))}/{len(p.get('splices',()))}厢"
            if p.get("switched"):
                titles["haul"]=f"已通车待收旧带{len(p.get('salvage',{}))}"
    turn=factory.get("port_service",{}).get("load",{})
    if turn and 0<=wm.tick-turn["at"]<3000 and "drones" in available:
        titles["drones"]="在途"+("已领料" if inv[turn["item"]] else "取料")
    current=factory.get("current")
    field=projects.get(current,{})
    if (field.get("kind")=="belt-mine" and field.get("missing_units") and
            any(dist(wm.pos,point)<100 for point in field.get("bbox",()))):
        titles["mines"]+=f"现场缺{len(field['missing_units'])}"
    if {"ring","field","shops","oilwall"} & set(available):
        from faiThink.plan import fortification as fort
        zones=factory.get("enclosures",{})
        if zones:
            ctx["围墙闭合区"]=str(sum(bool(z.get("sealed")) for z in zones.values()))+"/"+str(len(zones))
            ctx["可用墙"]=fort.inventory(wm)
            if inv["stone-wall"]:
                ctx["随身墙"]=inv["stone-wall"]
            brick=[r for r in wm.registry.local(wm.surface) if r["project"]=="bus-stone-brick"
                   and r["name"] in ("steel-furnace","stone-furnace") and 0<=wm.tick-r["last"]<5400]
            if brick and all(e.get("status")=="no_fuel" for e in brick):
                titles["power"]=titles.get("power","")+"砖炉断煤"
            if "oilwall" in available:
                titles["oilwall"]="已供"+str(sum(v.get("proven",{}).get("fuel",0) for v in zones.values()))
        if "ring" in available:
            main=zones.get("main",{})
            titles["ring"]="缺"+str(sum(main.get("gaps",{}).values()))
            if n:=main.get("crossings"):
                titles["ring"]+=f"穿带{len(n)}"
        if "shops" in available and (choice:=fort.recipe(wm,factory)):
            titles["shops"]="石墙" if choice[0]=="stone-wall" else "喷火塔"
            stage=[projects[k] for k in factory.get("stages",{}).get(choice[0],()) if k in projects]
            if stage:
                n=sum(len(p.get("confirmed",{}).keys()-p.get("missing_units",{}).keys()) for p in stage)
                total=sum(len(p["parts"]) for p in stage)
                titles["shops"]+=f"产线现存{n}/{total}件"
        if "wall-inputs" in pool:
            from faiThink.plan.missions import perimeter_feeds
            count=sum(len(lost) for p,lost in perimeter_feeds(wm,wm.mem.get("factory_bus",{}))
                      if (p.get("reserve_ore") or p.get("resource"))=="stone")
            titles["shops"]=f"修石料线{count}处"
    options=[]
    for name,(label,_) in TOOLS.items():
        if (name not in available or name=="clear" and not targets and (check_front or not near or not ready and (
                wm.tick<wm.local.get("push_after",0) or dist(wm.pos,base)>140))
                or name=="drones" and not loss):
            continue
        if name=="relief":
            from faiThink.plan.front_report import relief_choice
            if incident:=relief_choice(wm):
                options.append(incident)
            continue
        if name=="clear" and targets:
            options.extend(targets)
            continue
        if name=="clear" and ready and ready.get("target"):
            options.append(dict(name=name,title=titles["clear"],target=ready["target"]))
            continue
        if name=="stores":
            from faiThink.plan.flight_supply import outages,LABEL,for_manifest
            priority={item:n for _,item,_,n in for_manifest(wm,cargo)}
            entries=sorted(outages(wm),key=lambda a:list(priority).index(a[1]) if a[1] in priority else len(priority))
            for d,item,count in entries[:2]:
                opts=(f"本发缺{priority[item]}" if item in priority else "")+f"站损{count}距{round(d)}"
                options.append(dict(name=name,command="修"+LABEL[item]+"站",title=opts,target=item))
            continue
        if name=="drones" and "repair-delivery" in pool:
            from faiThink.plan.repair_network import sectors
            if entries:=sectors(wm):
                for pid,q,n,have in entries[:2]:
                    side=compass(base,q)
                    label=f"缺{n}件随身可补{have}件"
                    if (turn and 0<=wm.tick-turn.get("at",-3000)<3000
                            and factory.get("port_service",{}).get("port")==pid):
                        label+="在途"
                    options.append(dict(name=name,command=side+"站抢修",title=label,target=pid))
                continue
        if name=="oilwall" and factory.get("enclosures"):
            options.extend(fire_choices(wm,factory)[:2])
            continue
        if name=="field" and factory.get("enclosures"):
            from itertools import islice
            choices=list(islice(field_choices(wm,factory),4))
            options.extend(choices)
            if (choices and choices[0]["target"]==factory.get("field_order")
                    and choices[0]["near"]<=24 and inv["stone-wall"]):
                ctx.setdefault("在途",choices[0]["command"]+"施工")
            continue
        detail=titles.get(name,"")
        if name in ("shops","haul","build"):
            detail="faiBuild"+(detail or ("科研" if name=="build" else ""))
        options.append(dict(name=name,title=detail))
    compact(ctx,options,shield)
    counts={}
    for opt in options:
        cmd=opt.setdefault("command",COMMANDS[opt["name"]])
        counts[cmd]=counts.get(cmd,0)+1
        if counts[cmd]>1:
            opt["command"]=cmd+str(counts[cmd])
    # Compression never adds untrusted fields. The client enforces the same
    # hard ceiling independently after serialisation.
    if len(options)>14 or not question("Q10",ctx,options):
        while len(options)>14 or not question("Q10",ctx,options):
            # Keep at least one choice of each available kind.
            name=max(("stores","drones","oilwall","clear","field"),key=lambda k:sum(o["name"]==k for o in options))
            if sum(o["name"]==name for o in options)<2:
                break
            options.pop(max(i for i,o in enumerate(options) if o["name"]==name))
        for key in ("位置","上战","铁板","掩护塔","受威胁设施","攻击","主网MW"):
            if question("Q10",ctx,options):
                break
            ctx.pop(key,None)
        if not question("Q10",ctx,options):
            for o in options:
                if "target" not in o:
                    o["title"]=""
        for key in ("战损","上轮","巢距厂","上战","库存"):
            if question("Q10",ctx,options):
                break
            ctx.pop(key,None)
    return ctx,options


class Director:
    def __init__(self,wm,client,store):
        self.wm,self.client,self.store=wm,client,store
        wm.supervised=True
        self.order=None
        self.stopped=False
        self.in_flight=False
        self.pending=None
        self.skipped=set()
        self.previous=None
        self.cool=0
        self.last_alarm=-3600
        self.travel=None

    def stop(self,reason,options=()):
        self.stopped=True
        self.wm.commanded=()
        self.wm.field_targets=()
        self.wm.siege_target=None
        self.wm.repair_target=None
        self.wm.takeoff_target=None
        self.wm.oil_target=None
        self.wm.relief_target=None
        self.wm.mem["decision_stop"]=dict(at=self.wm.tick,error=reason,options=[o['name'] for o in options])
        self.wm.mem["waiting"]="DeepSeek 未提供有效决策，存档停服"
        self.store.commit(self.wm.tick,"decision_stop",self.wm.mem["decision_stop"],self.wm.mem)
        LOG.warning("DeepSeek 未提供有效决策 (%s)，存档退出",reason)

    def finish(self,outcome):
        o=self.order
        if not o:
            return
        used=o.get("used",o["route"][0])
        labels=o.get("commands",COMMANDS)
        head=labels[o["route"][0]]
        label=labels[used]
        if used!=o["route"][0]:
            label=head+"未执行转"+label if not o.get("primary") else head+"转"+label
        self.previous=[label,outcome,o["work"],o["walk"],o["failed"]]
        self.store.commit(self.wm.tick,"decision_result",dict(o,outcome=outcome))
        if not o["work"] and outcome in ("无可执行动作","受阻"):
            if used!="clear" or not self.wm.local.get("siege_kit"):
                self.skipped.add(used)
        else:
            self.skipped.clear()
        if not o.get("primary") and used!=o["route"][0]:
            self.skipped.add(o["route"][0])
        self.wm.commanded=()
        self.wm.trunk_target=None
        self.wm.field_targets=()
        self.wm.siege_target=None
        self.wm.repair_target=None
        self.wm.takeoff_target=None
        self.wm.oil_target=None
        self.wm.relief_target=None
        self.order=None
        self.pending=None
        self.travel=None

    async def request(self,ctx,options):
        wm=self.wm
        tick=wm.tick
        surface,remote=wm.surface,bool(wm.me.get("remote_view"))
        self.in_flight=True
        try:
            result=await self.client.suggest("Q10",ctx,options,tick,lambda:tick)
        finally:
            self.in_flight=False
        if not result:
            self.stop(self.client.last_error.get("Q10") or "unavailable",options)
            return False
        if (not wm.alive or wm.players or wm.mem.get("shared") or wm.mem.get("paused")
                or bool(wm.me.get("remote_view"))!=remote or wm.surface!=surface or not 0<=wm.tick-tick<1200):
            return False
        route=list(dict.fromkeys(options[i]["name"] for i in result))
        wm.commanded=tuple(route)
        wm.field_targets=tuple(options[i]["target"] for i in result
                               if options[i]["name"]=="field" and options[i].get("target"))
        wm.siege_target=next((options[i].get("target") for i in result
                              if options[i]["name"]=="clear"),None)
        wm.repair_target=next((options[i].get("target") for i in result
                               if options[i]["name"]=="drones"),None)
        wm.relief_target=next((options[i].get("target") for i in result if options[i]["name"]=="relief"),None)
        wm.oil_target=next((options[i].get("target") for i in result if options[i]["name"]=="oilwall"),None)
        wm.takeoff_target=next((options[i].get("target") for i in result
                                if options[i]["name"]=="stores"),None)
        if "trunk" in route:
            from faiThink.plan import trunk
            if offer:=trunk.order(wm,wm.mem.get("factory_bus",{})):
                wm.trunk_target=offer[0]
        self.order=dict(at=wm.tick,sample=tick,last=wm.tick,route=route,work=0,walk=0,legs=0,failed=0,
                        surface=surface,remote=remote)
        self.order["commands"]={k:next(options[i]["command"] for i in result if options[i]["name"]==k)
                                for k in route}
        raids=wm.local.get("raids",())
        if raids:
            self.order["last_raid_end"]=raids[-1].get("end",0)
        if wm.field_targets:
            self.order["fields"]=list(wm.field_targets)
        if wm.siege_target:
            self.order["target"]=wm.siege_target
        if wm.repair_target:
            self.order["port"]=wm.repair_target
        if wm.relief_target:
            self.order["relief_at"]=wm.relief_target["at"]
        if wm.oil_target:
            self.order["fuel_zone"]=wm.oil_target
        if wm.takeoff_target:
            self.order["outlet"]=wm.takeoff_target
        wm.mem.pop("decision_stop",None)
        self.store.commit(wm.tick,"decision_order",self.order)
        LOG.info("DeepSeek 任务 %s",",".join(route))
        return True

    async def resume(self):
        """Reconfirm control before any pending transfer, rescue or strategic action."""
        wm=self.wm
        latch=wm.mem.get("decision_stop")
        if not latch:
            return not self.stopped
        if (self.stopped or wm.players or wm.mem.get("shared") or wm.mem.get("paused")
                or wm.mem.get("goal")!="auto" or not wm.alive or not wm.fresh("self","inv","world")):
            return False
        names=set(latch.get("options",())) & set(TOOLS)
        ctx,options=view(wm,names or set(TOOLS))
        if not options:
            ctx,options=view(wm,set(TOOLS))
        return bool(options) and await self.request(ctx,options)

    def new_alarm(self,pool,order):
        if ("relief" not in pool or "relief" in order["route"] or self.wm.tick-self.last_alarm<3600
                or self.wm.tick-order["at"]<1200 or self.wm.frames["inv"].get("opened")):
            return False
        from faiThink.plan.front_report import alarm
        a=alarm(self.wm)
        if a and a["at"]>order["at"] and (a["hits"]>=10 or a["lost"]>=3):
            self.last_alarm=self.wm.tick
            return True
        return False

    async def select(self,jobs):
        """One order per objective, not one model call per click."""
        wm=self.wm
        # A long repair order can itself depend on another action the model
        # chose (for example, iron for the power plant needs a working coal belt).
        for j in jobs:
            if j.name=="power-recovery" and j.priority>=730:
                j.priority=729
        if self.stopped:
            return []
        if (wm.mem.get("shared") or wm.players
                or wm.mem.get("goal")!="auto" or wm.mem.get("paused") or wm.local.get("sortie")
                or wm.mem.get("pending") or wm.me.get("cursor") or wm.frames["inv"].get("cursor_bp")):
            if wm.local.get("sortie"):
                return [j for j in jobs if j.name in ("sortie","restart")]
            return jobs
        pool={j.name for j in jobs if j.ready and wm.tick>=wm.mem.get("deferred",{}).get(j.name,0)}
        names={k for k,(_,group) in TOOLS.items() if pool.intersection(group)}
        # A previously unknown plant or planet skill still needs an order.
        # Only physical rescue and completing an already open transfer are exempt.
        other=pool-RESCUE-set().union(*(group for _,group in TOOLS.values()))
        if other:
            names.add("build")
        if not self.order and "power" in names and len(names)>1 and wm.mem.get("factory_bus",{}).get("oil_connected"):
            from faiThink.plan.district import power_damage,generator_running
            if (not power_damage(wm) and not any(j in pool for j in ("restore-hub","start-coal"))
                    and generator_running(wm) and not any(n.get("generation_kw")==0 and n.get("load_kw",0)>300
                                for n in wm.mem.get("power",{}).get("networks",()))):
                names.discard("power")
        if self.order:
            o=self.order
            if o.get("focus") in ("launch","suit") and o.get("step")=="craft":
                # Only real completions count, never a motionless queue.
                pending=sum(wm.queued.values())
                if pending<o.get("queue_left",0):
                    o.update(last=wm.tick,legs=0)
                o["queue_left"]=pending
            raids=wm.local.get("raids",())
            if ("clear" in o["route"] and raids and raids[-1].get("push")
                    and o["at"]<=raids[-1]["end"] and raids[-1]["end"]>o.get("last_raid_end",-1)
                    and (not o.get("target") or dist(o["target"],raids[-1]["target"])<40)):
                recent=raids[-1]
                self.finish("阵亡" if recent.get("lost") else "确认拆巢" if recent.get("cleared") else "撤回")
            elif self.new_alarm(pool,o):
                self.finish("新袭击")
            elif o["surface"]!=wm.surface or o["remote"]!=bool(wm.me.get("remote_view")):
                self.finish("切换地点")
            elif o["failed"]>=2 or wm.tick-o["last"]>=2700 or o["legs"]>=5:
                self.finish("受阻")
            elif (wm.tick-o["at"]>=(16200 if o.get("focus") in ("field","ring","mines","oilwall","haul") else 9000 if self.travel else 5400)
                  or o["work"]>=(32 if o.get("focus") in ("field","ring","mines","oilwall","haul") else 15)
                  or o.get("job") in ("repair-base","repair-near") and o["work"]>=4):
                self.finish("已推进" if o["work"] else "复核")
        if not self.order:
            if wm.tick<self.cool or not observed_shift(wm) or not wm.alive:
                return [j for j in jobs if j.name in ("restart","sortie") or j.priority>=730]
            if not (names-self.skipped):
                self.skipped.clear()
            ctx,options=view(wm,names-self.skipped,self.previous,pool)
            if not options:
                if names:
                    self.skipped.clear()
                    ctx,options=view(wm,names,self.previous,pool)
                if not options:
                    return [j for j in jobs if j.name in RESCUE or j.priority>=730]
            await self.request(ctx,options)
            # The caller re-samples every job and the safety reflex after every answer.
            return []
        o=self.order
        allowed={}
        # Once an alternative is actually under way, let it reach its
        # destination instead of reversing course for each intermittent bin.
        order=list(o["route"])
        # An already-paid batch may complete during the vote itself. Keep
        # the order through a short queue instead of committing to a long
        # alternative journey for one frame. Emergency work remains live.
        primary=order[0]
        if not o.get("primary") and not o.get("used") and fabricating(wm,primary):
            o["focus"]=primary
        if o.get("focus") in order:
            order.insert(0,order.pop(order.index(o["focus"])))
        # The player can keep walking during hand-crafting, but an
        # inventory refresh or one short wait is not a reason to abandon
        # the primary objective for a second trip across the map.
        kit=wm.local.get("siege_kit")
        provisioning=bool(order[0]=="clear" and kit and "push-nests" in pool and
                          0<=wm.tick-kit["progress"]<4500)
        if (o.get("focus") and o["failed"]==0 and o.get("empty",0)<2
                and 0<=wm.tick-o["last"]<1200 and (wm.mode=="caution" or wm.queued or provisioning)):
            order=order[:1]
        for i,tool in enumerate(order):
            for job in (*TOOLS[tool][1],*(other if tool=="build" else ())):
                allowed.setdefault(job,(i,tool))
        if getattr(wm,"repair_target",None):
            for job in TOOLS["drones"][1]:
                if job!="repair-delivery" and allowed.get(job,(0,None))[1]=="drones":
                    allowed.pop(job,None)
        if provisioning:
            for job in ("personal-defense","replacement-armor","ordnance","short-sortie"):
                if allowed.get(job,(0,None))[1]=="clear":
                    allowed.pop(job,None)
        chosen=[]
        for job in jobs:
            if job.name in allowed:
                priority=729-allowed[job.name][0]
                if job.priority<730:
                    job.priority=priority
                chosen.append(job)
            elif job.name in RESCUE or job.priority>=730:
                chosen.append(job)
        self.pending=allowed
        return chosen

    def selected(self,step):
        if not self.order or not self.pending:
            return
        if not step:
            if not self.wm.queued and observed_shift(self.wm):
                self.order["empty"]=self.order.get("empty",0)+1
                if self.order["empty"]>=3:
                    self.finish("无可执行动作")
                    self.cool=self.wm.tick+300
            return
        job=self.wm.mem.get("active_job",{}).get("name")
        if job not in self.pending:
            return
        tool=self.pending[job][1]
        if self.order.get("used")!=tool:
            self.order.update(used=tool,empty=0)
            self.store.commit(self.wm.tick,"decision_tool",dict(name=tool,job=job,step=step.name,
                              at=self.order["at"],rank=self.order["route"].index(tool)+1))
        self.order["job"]=job
        self.order["tool"]=tool
        self.order["step"]=step.name
        if job=="push-nests":
            self.order["focus"]="clear"
        if tool in ("field","ring") or tool=="mines" and job in (
                "repair-supply","repair-field","finish-outpost","inspect-reserve","reuse-drills","mine-kit"):
            self.order["focus"]=tool
        if tool in ("suit","launch") and step.name in ("craft","equip_armor","put_equipment",
                "take","insert","open_gui","close_gui"):
            self.order["focus"]=tool
        if tool==self.order["route"][0]:
            self.order["primary"]=True

    def receipt(self,step,ok):
        o=self.order
        if (not o or not o.get("used") or step.project in ("reflex","start","chat")
                or self.wm.mem.get("active_job",{}).get("name")!=o.get("job")):
            return
        if not ok:
            o["failed"]+=1
        elif step.name=="walk_to":
            if o.get("tool") in ("launch","stores","trunk","field","ring","oilwall","haul","shops","drones","clear","suit","mines","relief"):
                o["focus"]=o["tool"]
            o["walk"]+=1
            o["legs"]+=1
            # A trip can take over a dozen pathfinding hops. Grant time
            # only for measured progress towards the same final destination.
            q=step.expect.get("destination") or step.expect.get("pos")
            if q and len(q)==2:
                remaining=dist(self.wm.pos,q)
                if self.travel and self.travel[0]==step.project and dist(self.travel[1],q)<6:
                    if remaining<=self.travel[2]-8:
                        o.update(last=self.wm.tick,legs=0)
                        self.travel=(step.project,q,remaining)
                else:
                    self.travel=(step.project,q,remaining)
        else:
            self.travel=None
            o["work"]+=1
            if step.name=="craft":
                o["queue_left"]=sum(self.wm.queued.values())
            o.update(last=self.wm.tick,legs=0,empty=0)
            if step.name in ("send_cargo_to_orbit","send_rocket_to_platform"):
                self.finish("已发射待收货")
