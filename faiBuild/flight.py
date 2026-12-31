"""Mission routing and auditable launch manifests for player platforms.

Original local designs are re-read by hash, never regenerated from normalized
corpus entities. Their active schedules and remote requests are stripped from
the construction copy. A candidate does not authorize departure.
"""
import heapq
import math

import cargo
import geo
import industry as I
import project_assets as assets
import yard

MISSIONS={
    "white":("新地星白瓶驻留",("79bb738e","e0e8a5cc","a3ef0d7c")),
    "inner":("内行星航线",("35c01058","23620871","221a394b","5129be0b")),
    "cargo":("行星间货运",("35c01058","221a394b","b385c9a0","23620871","22b5c646")),
    "aquilo":("玄冥星补给",("22b5c646","b385c9a0","063cb872","c39de1d7")),
    "supply":("轨道长期投料",("35c01058","23620871","221a394b","22b5c646","b385c9a0")),
    "calcite":("驻留采集方解石",("7ec40cab","67d95a89")),
    "mining":("巡航采矿",("35c01058","2a8cc5cd","84ce4af1","221a394b")),
    "edge":("太阳系边缘",("e66d9d38","fd3dc7d7","29289596","ff43ccc5","42ac3b3e")),
    "promethium":("钷素科研往返",("e66d9d38","fd3dc7d7","29289596","ff43ccc5","42ac3b3e"))}
END={"aquilo":"aquilo","inner":"vulcanus","cargo":"gleba","mining":"gleba",
     "edge":"solar-system-edge","promethium":"solar-system-edge"}
STATIONARY={"white","supply","calcite"}
OUTER={"solar-system-edge","shattered-planet"}

# 2.1 renames the two ore recipes. Only recipe fields should be changed.
# Recipe names in 2.0 coincide with their *still current* output fluid IDs.
RECIPE_MIGRATION={"molten-iron":"iron-ore-melting","molten-copper":"copper-ore-melting"}


_FEED_LAYOUTS={"fd3dc7d7213885a0457e565b433f13aa6a710569","29289596c7507866d4202a2eb0c4a534552b717c"}


def _feed_split(bp,ident,mode):
    """Both priority outputs are upstream of the shared drive feed on these two layouts."""
    if ident not in _FEED_LAYOUTS or mode not in ("shared","drive"):
        raise ValueError("推进原料分流仅适用于已核对的两种远航布局。")
    index={e["entity_number"]:e for e in bp["entities"]}
    changes=[]
    for n,x,y in ((611,31,-50.5),(706,24,-48.5)):
        e=index[n]
        if (e["name"]!="turbo-splitter"or e.get("direction")!=8 or
                e.get("position")!={"x":x,"y":y}or e.get("output_priority")!="right"or
                any(e.get(k)for k in ("filter","input_priority","control_behavior"))):
            raise ValueError("原图分流器设置已变，不能沿用试验坐标。")
        if mode=="shared":e.pop("output_priority")
        else:e["output_priority"]="left"
        changes.append(dict(position=[x,y],old="right",new=e.get("output_priority","none")))
    return dict(mode=mode,changes=changes)


def _migrate(bp):
    import collections
    renames=collections.Counter()
    pad={(t["position"]["x"],t["position"]["y"])for t in bp["tiles"]
         if t["name"]=="space-platform-foundation"}
    required=set()
    for e in bp["entities"]:
        r=e.get("recipe")
        if r in RECIPE_MIGRATION:
            e["recipe"]=RECIPE_MIGRATION[r]
            renames[r]+=1
        if e["name"]!="asteroid-collector":
            continue
        # The collector requires two rows of three tiles on the inboard
        # side. The outboard row overhangs empty space by design.
        dx,dy={0:(0,1),4:(-1,0),8:(0,-1),12:(1,0)}[e.get("direction",0)]
        x,y=(math.floor(e["position"][k])for k in ("x","y"))
        for d in (0,1):
            for z in (-1,0,1):
                required.add((x+dx*d+dy*z,y+dy*d-dx*z))
    for x,y in sorted(required-pad):
        bp['tiles'].append(dict(name="space-platform-foundation",position=dict(x=x,y=y)))
    return dict(recipes={k:dict(to=RECIPE_MIGRATION[k],count=v)for k,v in renames.items()},
                added_foundation=len(required-pad))


def _pump_clock(bp):
    """Only adjust the propellant pump's timer in the identified c39 template.

    2.1 reports a value of 3 while waiting for departure. The legacy OR
    branch then accumulates T indefinitely and never permits the first flow.
    Keep the original four-tick pulse and both original signal networks.
    """
    indexed={e["entity_number"]:e for e in bp["entities"]}
    clock,out=indexed.get(901,{}),indexed.get(924,{})
    checks=clock.get("control_behavior",{}).get("decider_conditions",{}).get("conditions",[])
    if (out.get("name")!="pump" or clock.get("name")!="decider-combinator" or
            [901,3,924,1]not in bp["wires"] or [901,2,901,4]not in bp["wires"] or len(checks)!=8 or
            checks[0].get("first_signal",{}).get("name")!="signal-T" or checks[0].get("constant")!=4 or
            not all(q.get("first_signal",{}).get("type")=="space-location"for q in checks[1:])):
        raise ValueError("推进液时钟与已验证线路不符，未修改。")
    del checks[1:]
    return dict(entity=901,pump=924,period_ticks=4,retained_feedback=True)


def _navigation_clock(bp,clock,pump,period=4):
    """Read both in-transit (2) and at-origin (3) hub location signals.

    While a ship is waiting to leave, the current location can already
    be the sum of the moving-from and moving-to signals. Handle that
    state without rewriting the pulse period or any supply conditions.
    """
    indexed={e["entity_number"]:e for e in bp["entities"]}
    src=indexed.get(clock,{})
    out=indexed.get(pump,{})
    rule=src.get("control_behavior",{}).get("decider_conditions",{})
    conditions=rule.get("conditions",[])
    checks=[c for c in conditions if c.get('first_signal',{}).get("type")=="space-location"]
    wire=[clock,3,pump,1]
    if (src.get("name")!="decider-combinator"or out.get("name")!="pump"or
            wire not in bp["wires"] and wire[2:]+wire[:2] not in bp["wires"] or
            [clock,2,clock,4]not in bp["wires"] or len(checks)!=7 or
            conditions[0].get("first_signal",{}).get("name")!="signal-T"or conditions[0].get("constant")!=period or
            not all(c.get("constant")==2 and c.get("comparator")=="≠"for c in checks)or
            out.get("control_behavior",{}).get("circuit_condition",{}).get("first_signal",{}).get("name")!="signal-T"):
        raise ValueError("未识别到预期的航点信号和推进液计时器，保留原蓝图。")
    # A destination value of either 2 or 3 must permit the pump timer to cycle.
    for c in checks:c["comparator"]="<"
    return dict(entity=clock,pump=pump,locations=len(checks),accepted_location_signals=[2,3],
                period_ticks=period,retained_feedback=True)


def _inboard_solar(bp,level):
    """Use the open spaces in the 22b5 ferry without covering collectors.

    Both halves must fit, have contact with existing foundation, and remain
    forward of the thruster row. Prefer the pairs with the most shared edges.
    """
    n=23*I.required(level,"solar_columns",integer=True,hi=3)
    ground={(t["position"]["x"],t["position"]["y"])for t in bp["tiles"]}
    occupied=set(ground)
    for e in bp["entities"]:
        w,h=geo.size(e['name'],e.get("direction",0))
        x,y=e["position"]["x"],e["position"]["y"]
        occupied.update((int(x-w/2)+u,int(y-h/2)+v)for u in range(w)for v in range(h))
    choices={}
    for y in range(-29,26,3):
        for x in range(1,38,3):
            pair=[{(t+i,y+j)for i in range(3)for j in range(3)}for t in (x,-x-3)]
            if not any(occupied&cells for cells in pair):
                choices[y,x]=pair
    seq=max(e["entity_number"]for e in bp["entities"])
    for _ in range(n):
        def rank(key):
            joined=min(sum((x+u,y+v)in ground for x,y in cells for u,v in geo.VEC.values())for cells in choices[key])
            return -joined,key
        if not choices or rank(key:=min(choices,key=rank))[0]==0:
            raise ValueError("找不到与原地板接通的内部光伏位置。")
        y,x=key
        for t,cells in zip((x,-x-3),choices.pop(key)):
            ground.update(cells)
            for i,j in sorted(cells):
                bp["tiles"].append(dict(name="space-platform-foundation",position=dict(x=i,y=j)))
            seq+=1
            bp["entities"].append(dict(entity_number=seq,name="solar-panel",position=dict(x=t+1.5,y=y+1.5)))
    return n*2


def _solar(bp,template,columns):
    """Use known clear positions, including the inner bays of the Aquilo ferry."""
    if not columns:return 0
    if template.startswith("22b5c646"):return _inboard_solar(bp,columns)
    bays=template.startswith("c39de1d7")
    freight=template.startswith("b385c9a0")
    if not (bays or freight or template.startswith("35c01058")):
        raise ValueError("该船没有验证过的太阳能扩展位置。")
    columns=I.required(columns,"solar_columns",integer=True,hi=2 if freight else 3 if bays else 6)
    occupied={(v['position']['x'],v['position']['y']) for v in bp['tiles']}
    top,bottom=(12,48)if freight else (-11,13)if bays else (-12,51)
    next_id=max(e["entity_number"]for e in bp["entities"])+1
    count=0
    for right in (False,True):
        for j in range(columns):
            if freight:x=36+3*j if right else -39-3*j
            elif bays:x=12+3*j if right else -15-3*j
            else:x=16+3*j if right else -14-3*j
            for y in range(top,bottom,3):
                for dx in range(3):
                    for dy in range(3):
                        if (x+dx,y+dy)in occupied:raise ValueError("太阳能扩建会覆盖原有平台。")
                        bp["tiles"].append(dict(name="space-platform-foundation",position=dict(x=x+dx,y=y+dy)))
                bp["entities"].append(dict(entity_number=next_id+count,name="solar-panel",position=dict(x=x+1.5,y=y+1.5)))
                count+=1
    return count


def _leg(src,dst):
    if src=="shattered-planet" or dst=="shattered-planet":
        raise ValueError("破碎星球方向仅支持采集折返，请设置 turn_km。")
    queue=[(0,[src])]
    visited=set()
    while queue:
        km,nodes=heapq.heappop(queue)
        a=nodes[-1]
        if a==dst:
            return nodes
        if a in visited:
            continue
        visited.add(a)
        for z in I.DATA["routes"]:
            next_stop={z["start"],z["end"]}-{a}
            if len(next_stop)==1 and not next_stop&visited:
                heapq.heappush(queue,(km+z["km"],nodes+sorted(next_stop)))
    raise ValueError("当前星图找不到这条航线")


def route(start,end=None,*,via=(),round_trip=False,turn_km=0):
    start=I.world(start,True)
    end=I.world(end or start,True)
    if not isinstance(via,(tuple,list)) or len(via)>24:
        raise ValueError("途经点需要至多 24 个航点")
    nodes=[start]
    for nxt in [*via,end]:
        nodes+=_leg(nodes[-1],I.world(nxt,True))[1:]
    if round_trip:
        nodes+=list(reversed(nodes[:-1]))
    legs=[]
    def segment(x,y,km=None,reversed=False):
        r=next(r for r in I.DATA["routes"] if {r["start"],r["end"]}=={x,y})
        return dict(start=y if reversed else x,end=x if reversed else y,
                    km=r["km"] if km is None else km,partial=km is not None,asteroids=r['asteroids'])
    turn=I.required(turn_km,"turn_km",hi=3999999,integer=True,allow_zero=True)
    if turn and end!="solar-system-edge":
        raise ValueError("采集折返应从太阳系边缘出发")
    for i,x in enumerate(nodes):
        if i:
            legs.append(segment(nodes[i-1],x))
        if turn and x=="solar-system-edge":
            legs.extend([segment(x,"shattered-planet",turn),segment(x,"shattered-planet",turn,True)])
            turn=0
    event=set()
    for n in set(nodes):
        event.update(I.LOCATIONS[n]["asteroids"])
    for q in legs:
        event.update(q["asteroids"])
    light={n:I.LOCATIONS[n]['space_solar_pct'] for n in sorted(set(nodes))}
    return dict(stops=nodes,legs=legs,total_km=sum(z["km"] for z in legs),
                solar_percent=light,min_solar_percent=min(light.values()),
                asteroid_sizes=sorted({k.split("-")[0] for k in event if not k.endswith("-chunk")}),
                chunks=sorted(k for k in event if k.endswith("-chunk")))


def _starter(bp):
    """Existing 10x10 starter pad including the hub, then 10 loose tiles."""
    hubs=[e for e in bp["entities"] if e["name"]=="space-platform-hub"]
    if len(hubs)!=1:
        raise ValueError("构造图需要唯一平台枢纽")
    hub=hubs[0]
    x,y=I.coord([hub["position"]["x"],hub["position"]["y"]])
    tiles={(t["position"]["x"],t["position"]["y"])for t in bp.get("tiles",[]) if t["name"]=="space-platform-foundation"}
    if not tiles:
        raise ValueError("蓝图没有太空平台地板")
    starter={(u,v)for u in range(x-5,x+5)for v in range(y-5,y+5)}
    built=starter&tiles
    available=sum(i["amount"]for i in I.DATA["constants"]["starter"] if i["name"]=="space-platform-foundation")
    weight=len(tiles|starter)*I.DATA['constants']['tile_weight']+I.EQUIPMENT["space-platform-hub"]["weight"]
    return dict(centre=[x,y],total_foundation=len(tiles),provided_foundation=len(built)+min(len(tiles-built),available),
                ship_foundation=max(0,len(tiles-built)-available),weight_kg=weight,hub_quality=hub.get("quality","normal"))


def endurance(bp,propellant,fill_pct,segment_seconds=None):
    """Worst-case draw for a chosen fill setting without ongoing production."""
    spec=I.EQUIPMENT['thruster']
    low,high=spec["min_performance"],spec["max_performance"]
    frac=I.required(fill_pct,"fill_pct",hi=100)/100
    weight=max(0,min(1,(frac-low["fluid_volume"])/(high["fluid_volume"]-low["fluid_volume"])))
    use=low["fluid_usage"]*(1-weight)+high["fluid_usage"]*weight
    eff=low["effectivity"]*(1-weight)+high["effectivity"]*weight
    power=sum(1+.3*I.QUALITY[e.get("quality","normal")] for e in bp["entities"] if e["name"]=="thruster")
    if not power:
        return None
    rate=60*use*power
    items=("thruster-fuel","thruster-oxidizer")
    need=math.ceil(rate*segment_seconds) if segment_seconds else None
    result=dict(fill_pct=fill_pct,per_fluid_per_second=round(rate,5),
                thrust_gn=round(rate*eff/10,5),stock_per_fluid_for_leg=need,
                note="按指定充盈度持续推进，假定途中不生产。实际流量会随储备、控制电路和供料变化。")
    if propellant is not None:
        if set(propellant)-set(items):
            raise ValueError("推进库存仅支持 thruster-fuel 与 thruster-oxidizer")
        stock={k:I.required(propellant.get(k,0),k,allow_zero=True,hi=1e10) for k in items}
        least=min(stock,key=stock.get)
        result.update(stock=stock,limiting=least,seconds_at_setting=round(stock[least]/rate,3),
                      deficits={k:max(0,need-math.floor(v)) for k,v in stock.items()} if need else None)
    return result


def _safe_copy(bp,mission):
    bp.pop('schedules',None)
    bp.pop("description",None)
    bp["label"]="faiBuild · "+MISSIONS[mission][0]
    for e in bp["entities"]:
        if e["name"]=="space-platform-hub":
            for k in ("schedule","request_filters","logistic_sections","request_from_buffers"):
                e.pop(k,None)
            e["request_missing_construction_materials"]=False
    return bp


def _check(ident,mission,r,researched,maximum,payload_slots,allow_imports,omit_incompatible=False,
           navigation_trial=False):
    key,info=assets.find(ident)
    if info["kind"]!="platform":
        raise ValueError("指定的蓝图并非平台")
    c=info["counts"]
    rs={RECIPE_MIGRATION.get(n,n):m for n,m in info["recipes"].items()}
    issues=[]
    def reject(code,text,**detail):
        issues.append(I.issue(code,text,**detail))
    def note(code,text,**detail):
        issues.append(I.issue(code,text,"warning",**detail))
    legacy=info.get("quality_exclusions")or {}
    if legacy.get("modules"):
        if not omit_incompatible:
            reject("quality_recipe","原图在星岩再处理或动态切方的破碎机中使用品质插件。2.1 不允许星岩再处理配方使用品质插件，不能按旧版功能交付。",**legacy)
        else:
            note("quality_omitted","施工副本移除了再处理与动态切方设备上的品质插件，原图的品质提升与相关分拣逻辑不再保证。此配置仅用于单独试验。",**legacy)
            bp=assets.original(key)
            assert assets.quality_exclusions(bp["entities"],strip=True)==legacy
            info=assets.analyze(bp)
    sailing=bool(r["legs"])
    outer=bool(set(r["stops"]) & OUTER)
    cold="aquilo" in r["stops"]
    if key.startswith("c39de1d7") and sailing:
        reject("damage","内侧补光版实测飞往雷神星时损失 1013 格平台，下一航段折返。暂停作为航行方案。")
    if key.startswith("063cb872") and sailing:
        reject("fuel_trial","实测已供核燃料、冰和方解石，未能持续备齐两种推进液。先更换船型。")
    if key.startswith("e66d9d38") and cold and sailing:
        note("outer_loss","这张图从雷神星抵达玄冥星时，平台地板由 34384 格减至 22816 格。仅供对照，暂停自动选用。")
    if key.startswith("22b5c646") and cold and sailing:
        note("outer_loss","该施工副本在雷神星至玄冥星段有整船损失记录，不自动推荐用于该段。")
    if key.startswith("b385c9a0") and sailing:
        note("warmup","实测早期储罐已有推进液，十台推进器仍未双液齐备。须等每台进料就绪再复核。")
    if key.startswith("35c01058") and cold:
        reject("outer_trial","小型采矿船在雷神星至玄冥星航段有损毁记录，请改选外星航线专用平台。")
    if key.startswith("23620871"):
        if navigation_trial:
            note("navigation_trial","新地星起步版航点计时器试验。出发前需复核储备与四台推进器的双液供给。")
        elif sailing:
            reject("interlock","原控制电路在测试服满储液状态下连续 600 秒未能离港，暂不用于自动调度。")
        elif "fulgora" in r["stops"]:
            reject("damage","在雷神星直接建造后驻留出现损伤，保留为失败样本。")
    if not c.get('asteroid-collector'):
        reject("collection","缺少自给所需的星岩收集器。")
    if sailing:
        if not c.get("thruster"):
            reject("drive","所选蓝图为驻留平台。")
        if not all({k,"advanced-"+k}&rs.keys() for k in ("thruster-fuel","thruster-oxidizer")):
            reject("fuel","缺少推进剂或氧化剂的制造工序。")
        if not rs.get("ice-melting"):
            reject("water","航行所需的水没有落实。")
    if outer and not c.get("fusion-reactor"):
        reject("edge","该远航方案未配置可核对的聚变供电。")
    if cold and not (c.get("nuclear-reactor") or c.get("fusion-reactor")):
        note("dim","玄冥星上空日照弱，请先测量全速功耗和夜间储备。")
    if mission=="white" and not rs.get("space-science-pack"):
        reject("output","缺少太空科技包工序。")
    if mission=="promethium" and not rs.get("promethium-science-pack"):
        reject("output","缺少钷素科技包工序。")
    if mission=="calcite" and not rs.get("advanced-oxide-asteroid-crushing"):
        reject("calcite","需要高级冰质星岩破碎。")
    if mission=="mining" and not any(n.startswith("advanced-") and n.endswith("asteroid-crushing") for n in rs):
        note("mining","未验证这张图能独立持续采矿。")
    imported=set()
    if sailing and any(k.startswith("advanced-thruster") for k in rs) and "advanced-oxide-asteroid-crushing" not in rs:
        imported.add("calcite")
        note("calcite","高级推进剂配方需要方解石储备，这张图缺少自产方解石的破碎配方。")
    if mission=="white":
        for name,material in (("metallic","iron-plate"),("carbonic","carbon"),("oxide","ice")):
            if not any(n.endswith(name+"-asteroid-crushing") for n in rs):
                imported.add(material)
    if c.get("nuclear-reactor"):
        imported.add("uranium-fuel-cell")
    if c.get("fusion-reactor"):
        imported.update(("fusion-power-cell","fluoroketone-cold-barrel"))
        if not rs.get("fluoroketone-cooling"):
            reject("cooling","无法找到热氟酮冷却配方。")
        if not (rs.get("empty-fluoroketone-cold-barrel") and
                (c.get("solar-panel")or c.get("nuclear-reactor"))):
            note("prepared_only","原图缺少独立启动电源或冷氟酮倒桶工序。仅适用于已另行完成预充与启动的平台。")
        note("fusion","聚变堆需备启动电力和初装冷却剂。")
    if mission=="promethium":
        imported.update(("quantum-processor","biter-egg"))
    if imported and not allow_imports:
        reject("import","该蓝图需要外部补给。",items=sorted(imported))
    if imported:
        note("supplies","出发前需核对补给库存。",items=sorted(imported))
    grade=max((v['quality']for v in info["manifest"]),key=I.QUALITY.get)
    if I.QUALITY[grade]>I.QUALITY[maximum]:
        reject("quality","所需品质超过可用上限。",requires=grade)
    need=I.validate_technology([v['item']for v in info['manifest']],rs,researched)
    if need:
        reject("research","缺少设备或配方科技。",required=need)
    # Count only normal capacity, even on higher quality builds. The hub
    # inventory must be checked in game after all cargo bays have connected.
    slots=(I.DATA["constants"]["hub_slots"]+
           I.EQUIPMENT["cargo-bay"]["inventory_size_bonus"]*c.get("cargo-bay",0))
    if slots<payload_slots:
        reject("capacity","静态容量低于载荷所需格数。",minimum=payload_slots)
    elif payload_slots>slots*.7:
        note("capacity","货物占用超过七成仓位，需检查燃料、备用件和回程货物余量。")
    solar=I.ENERGY["solar-panel"]["output_kw"]*c.get("solar-panel",0)
    return dict(key=key,issues=issues,ok=not any(e["level"]=="error" for e in issues),grade=grade,
                commissioning_supplies=sorted(imported),estimated_slots=slots,
                solar_mw_normal=round(solar*r["min_solar_percent"]/100000,5),entities=info["size"])


def _start_budget(full,row,chosen,route,warnings,mode,provisions):
    # Explicitly distinguish an initial load tested on one design from a
    # computed minimum or the reserve one should still have on arrival.
    source="manual" if provisions is not None else "unsized"
    if provisions is None and full.startswith(("b385c9a0","22b5c646")):
        provisions={"uranium-fuel-cell":50,"ice":250}
        source="trial"
    if provisions is None and (full.startswith("e66d9d38") or full in _FEED_LAYOUTS):
        provisions={"fusion-power-cell":200,"fluoroketone-cold-barrel":200}
        source="trial"
    startup=cargo.manifest(provisions if provisions is not None else {})
    if any(e['quality']!='normal'for e in startup):
        raise ValueError("请用普通品质的开机物资，核对机械臂过滤和机器配方。")
    c=row["counts"]
    ns={r["item"]:r["count"]for r in startup}
    missing=[n for n in chosen["commissioning_supplies"]if not ns.get(n)]
    loads=cargo.pack(startup,mode=mode)
    warnings.extend(loads["validation"]["issues"])
    rated=chosen['solar_mw']*route["solar_percent"][route["stops"][0]]/route["min_solar_percent"] if route["min_solar_percent"] else 0
    count=c.get("fusion-reactor",0)
    demand=count*I.ENERGY["fusion-reactor"]["active_kw"]/1000
    coolant=ns.get("fluoroketone-cold-barrel",0)
    if count and rated<demand:
        warnings.append(I.issue("startup_power","起点太阳能额定功率低于全部聚变堆输入总功率。需核对储能、其他负载与分步启动。","warning"))
    if missing:
        warnings.append(I.issue("unbudgeted","仍有补给未计入初装货单，请单独核对数量、品质和时效。","warning",items=missing))
    return dict(source=source,manifest=startup,unbudgeted=missing,transport=loads,
                solar_at_origin_mw=round(rated,4),reactors=count,reactor_input_mw=demand,
                unbarrelling=bool(row["recipes"].get("empty-fluoroketone-cold-barrel")),
                cooling=bool(row["recipes"].get("fluoroketone-cooling")),
                initial_coolant=50*coolant,empty_barrels=coolant)

def design(mission="white",*,start=None,end=None,via=(),round_trip=None,turn_km=0,ferry_from=None,
           researched=None,quality="normal",template=None,payload=None,allow_imports=True,
           mode="auto",cruise_km_s=None,include_blueprint=True,propellant=None,fill_pct=80,drop=None,solar_columns=None,
           solar_quality=None,hub=None,spare_slots=0,omit_incompatible=False,provisions=None,feed_priority="original",
           navigation_trial=False):
    if mission not in MISSIONS or quality not in I.QUALITY:
        raise ValueError("未知任务或品质")
    if mission=="supply" and not start:
        start="fulgora"
    start=I.world(start or "nauvis",True)
    end=I.world(end or END.get(mission,start),True)
    if mission=="promethium":
        if not turn_km:
            raise ValueError("钷素科研需要明确向破碎星球方向试航的折返距离 turn_km，不能按抵达边缘计算。")
        if end!="solar-system-edge":
            raise ValueError("钷素试航的终点应填太阳系边缘。")
    if round_trip is None:
        round_trip=mission in ("promethium","mining","cargo","supply")
    if ferry_from is not None and mission!="supply":
        raise ValueError("ferry_from 仅适用于异地装配的驻留投料船。")
    if mission in STATIONARY and (start!=end or (via and not ferry_from) or turn_km):
        raise ValueError("驻留任务只允许指定同一个轨道。")
    r=route(ferry_from or start,end,via=via,round_trip=False if ferry_from else round_trip,turn_km=turn_km)
    if mission not in STATIONARY and not r["legs"]:
        raise ValueError("航行任务至少需要两个不同的航点。")
    payload=cargo.pack(payload or {},mode=mode,hub=hub,spare_slots=spare_slots)
    researched=I.research(researched)
    if not isinstance(omit_incompatible,bool)or (omit_incompatible and not template):
        raise ValueError("仅在显式选择旧图 template 时允许布尔参数 omit_incompatible。")
    choices=MISSIONS[mission][1]
    if mission=="cargo" and ("aquilo" in r["stops"] or r["min_solar_percent"]<100):
        choices=("b385c9a0","063cb872","22b5c646")
    if template:
        choices=(template,)
    if not isinstance(navigation_trial,bool) or (navigation_trial and (
            not template or not assets.find(template)[0].startswith("23620871") or
            mission not in ("inner","cargo") or not r["legs"] or
            set(r["stops"])-{"nauvis","fulgora","vulcanus","gleba"})):
        raise ValueError("航点试验仅适用于明确选择 23620871 的内行星航线。")
    scores=[_check(k,mission,r,researched,quality,payload["storage_slots"]+payload.get("spare_slots",0),allow_imports,omit_incompatible,navigation_trial) for k in choices]
    for s in scores:
        s["automatic_candidate"]=s["ok"]and not any(i["code"]in ("outer_loss","quality_omitted","prepared_only")for i in s["issues"])
        if not template and s["ok"] and not s["automatic_candidate"]:
            s["ok"]=False
            s["issues"].append(I.issue("departure","该配置不满足自动选型条件，请查看启动与试航记录。"))
    # Prioritize engineering feasibility and the mission-specific ordering,
    # then the number of supply dependencies. Locked designs are never built.
    def score(t):
        return (not t["ok"],sum(x['level']=="error" for x in t["issues"]),len(t["commissioning_supplies"]))
    chosen=min(scores,key=score)
    full,row=assets.find(chosen["key"])
    warnings=chosen["issues"]+payload["validation"]["issues"]
    if mission=="supply" and not ferry_from and start!="nauvis":
        warnings.append(I.issue("cold_start","本地装配需在采集和供电稳定前维持平台完好。建议设置 ferry_from 从新地星暖机后再飞来。","warning"))
    if drop is not None and mission not in ("supply","cargo","mining","white","calcite"):
        raise ValueError("请在投料、采矿、货运或驻留任务中填写地面需求。")
    deliveries=cargo.manifest(drop or {})
    delivery_slots=cargo.usage(deliveries)[1]
    if deliveries:
        if end in OUTER:
            raise ValueError("投料目的地必须有地面接收站。")
        if delivery_slots>80:
            warnings.append(I.issue("pad","接收需求超过普通着陆舱 80 格，请扩容或分批投放。","warning",slots=delivery_slots))
        local={product.get("name")for k in row["recipes"] for product in
               I.plan.R.get(RECIPE_MIGRATION.get(k,k),{}).get("results",[]) if isinstance(product,dict)}
        for entry in deliveries:
            key=entry['item'],entry['quality']
            if key[0] not in local or key[1]!='normal':
                have=sum(load["copies"]*v["count"] for load in payload["loads"]for v in load["items"]
                         if (v["item"],v["quality"])==key)
                if have<entry["count"]:
                    warnings.append(I.issue("supply","要求投放的物品没有对应的载荷或生产工序。",item=key[0],short=entry['count']-have))
    if r['asteroid_sizes']:
        warnings.append(I.issue("exposure","航线或驻留轨道有大于碎片的星岩。必须在游戏中试航并检查损伤和维护库存。","warning"))
    if cruise_km_s is not None:
        speed=I.required(cruise_km_s,"cruise_km_s",hi=9999)
        r.update(assumed_speed_km_s=speed,cruise_minutes=round(r["total_km"]/speed/60,3))
    bp=assets.original(full)
    migration=_migrate(bp)
    if navigation_trial:
        # This hull uses the same location signals as the larger ferry but a
        # 30-tick clock. Preserve its existing stores condition and feedback.
        migration["navigation"]=_navigation_clock(bp,271,332,period=30)
        chosen["automatic_candidate"]=False
    if feed_priority!="original":
        if not template:raise ValueError("测试推进分流时请指定原图 template。")
        migration["feed_priority"]=_feed_split(bp,full,feed_priority)
        warnings.append(I.issue("split_trial","调整了两处原料分流，仅用于启动和负载验证。检查其他车间是否仍能收到原料。","warning"))
        if full.startswith("fd3dc7d7"):
            chosen["automatic_candidate"]=False
            warnings.append(I.issue("turnaround","此分流版本在新地星上空已完成启动，飞抵雷神星后未通过平台完整性检查。暂不继续外星段。","warning"))
    elif full in _FEED_LAYOUTS:
        warnings.append(I.issue("startup_trial","原图在新地星上空空仓启动时，曾持续 100 分钟未得到两种推进液。出发前需逐台核对供料。","warning"))
    if omit_incompatible:
        removed=assets.quality_exclusions(bp["entities"],strip=True)
        if removed["modules"]:migration["omitted_quality"]=removed
    bays=full.startswith("c39de1d7")
    freight=full.startswith("b385c9a0")
    ferry=full.startswith("22b5c646")
    if bays:
        migration["propellant_clock"]=_pump_clock(bp)
        warnings.append(I.issue("timer","施工副本保留四刻脉冲，已移除与当前版本不兼容的航点数值判断。","info"))
    if freight or ferry:
        migration["navigation"]=_navigation_clock(bp,1198,1197) if freight else _navigation_clock(bp,2003,2074)
        warnings.append(I.issue("navigation","停靠时同时读取起点和终点会得到航点信号 3。已在施工副本中兼容 2 和 3。逐台确认推进器实际收到两种推进液。","info"))
    station=full.startswith("35c01058") and mission=="supply" and end=="fulgora"
    if solar_quality is not None and solar_quality not in I.QUALITY:
        raise ValueError("请指定有效的太阳能板品质。")
    if solar_columns is None:
        solar_columns=3 if ferry else 2 if freight else 1 if bays else 3 if station and not I.QUALITY.get(solar_quality,0) else 0
    else:
        solar_columns=I.required(solar_columns,"solar_columns",integer=True,hi=6,allow_zero=True)
    if solar_columns:
        count=_solar(bp,full,solar_columns)
        migration["added_solar"]=count
        migration["added_foundation"]+=9*count
        if bays or freight or ferry:
            warnings.append(I.issue("bootstrap","利用船内空位补充太阳能，保持原有船宽。先装入核燃料电池并等待取冰、供水和两种推进液就绪。","info"))
        else:
            warnings.append(I.issue("width","加宽会改变平台阻力和受损风险。实测三列扩展版途中损失过底板和太阳能板，须准备备件。","warning"))
    elif bays:
        warnings.append(I.issue("bootstrap","原船两块太阳能板实测无法自行启动。请增加内侧太阳能板。"))
    elif freight:
        warnings.append(I.issue("bootstrap","无启动电源的原船实测无法取用枢纽中的燃料。请为其增加太阳能板。"))
    elif ferry:
        warnings.append(I.issue("bootstrap","原船 14 块太阳能板实测无法同时启动采集与制水，需额外供电。"))
    if solar_quality and solar_quality!="normal":
        required_tech={"uncommon":"quality-module","rare":"quality-module","epic":"epic-quality","legendary":"legendary-quality"}[solar_quality]
        if I.QUALITY[solar_quality]>I.QUALITY[quality] or researched is not None and required_tech not in I.tech.closure(researched):
            warnings.append(I.issue("quality","所需太阳能板超出品质或科技上限。",required=required_tech))
        for e in bp["entities"]:
            if e['name']=="solar-panel" and I.QUALITY[e.get("quality","normal")]<I.QUALITY[solar_quality]:
                e["quality"]=solar_quality
        migration['solar_quality']=solar_quality
    if solar_columns or solar_quality or omit_incompatible:
        row=dict(assets.analyze(bp),sha256=row["sha256"])
        chosen=dict(chosen,entities=row["size"],grade=max(row["qualities"],key=I.QUALITY.get),solar_mw_normal=round(
            I.ENERGY["solar-panel"]["output_kw"]*row["counts"].get("solar-panel",0)*r["min_solar_percent"]/100000,5))
    count=sum(1+.3*I.QUALITY[e.get("quality","normal")]for e in bp["entities"] if e["name"]=="solar-panel")
    chosen=dict(chosen,solar_mw=round(count*I.ENERGY["solar-panel"]["output_kw"]*r["min_solar_percent"]/100000,5))
    if station and chosen['solar_mw']<=5.976:
        warnings.append(I.issue("brownout","实测普通 83 板配置在雷神星驻留后蓄电池耗尽，采集停机。"))
    elif station and chosen['solar_mw']<14.94:
        warnings.append(I.issue("balance","需要实测储能和各收集器供电，当前方案未通过长时驻留验证。","warning"))
    init=_start_budget(full,row,chosen,r,warnings,mode,provisions)
    init["slots_with_payload"]=payload["storage_slots"]+payload.get("spare_slots",0)+init["transport"]["storage_slots"]
    if init["slots_with_payload"]>chosen["estimated_slots"]:
        warnings.append(I.issue("capacity","按开机物资、货物与预留位分开装箱时静态容量不足。",needed=init["slots_with_payload"]))
    if not allow_imports and init["manifest"]:
        warnings.append(I.issue("import","开机物资需要地面发射。"))
    starter=_starter(bp)
    seconds=(max(leg['km'] for leg in r["legs"])/speed if cruise_km_s is not None and r['legs'] else None)
    fuel=endurance(bp,propellant,fill_pct,seconds) if r["legs"] else None
    if fuel and (fuel.get("seconds_at_setting")==0 or any((fuel.get("deficits") or {}).values())):
        warnings.append(I.issue("propellant","按给定库存和推进工况，至少一种推进液不足。请补充或验证途中自给。","warning"))
    manifest=[]
    for v in row["manifest"]:
        if v["item"]=="space-platform-foundation":
            v=dict(v,count=starter["ship_foundation"])
        if v["item"]=="space-platform-starter-pack":
            v=dict(v,quality=starter['hub_quality'])
        if v["count"]:
            manifest.append(v)
    construction=cargo.pack(manifest,mode=mode)
    warnings+=construction["validation"]["issues"]
    checks=I.validation(warnings)
    platforms=dict(kind="flight",mission=mission,planet="space-platform",route=r,
        template=full,source_sha256=row['sha256'],feed_priority=feed_priority,migration=migration,metrics=chosen,alternatives=scores,starter=starter,
        construction=construction,manifest=manifest,payload=payload,initial_load=init,propulsion=fuel,validation=checks,departure_authorized=False,
        steps=["在起点轨道建平台，核对枢纽品质。","按枢纽中心导入蓝图，先运地板，再运建筑与模组。",
               "核对供电、采集、补给与货仓连接，确认没有残留虚影。","单独核对任务和补给请求，短时试航或驻留，检查实际库存变化与损伤。"],
        notes=["使用本地玩家原图，构造副本已移除原航程和枢纽物流请求。保留蓝图内部控制线与模组。",
               "建材、开机装载与业务载荷分开统计。开机试验用量仅作参考，尚未扣除设备已经使用的燃料与冷却剂。",
               "太阳能按最低日照和所选品质估算，仓位按普通品质估算。",
               "航时只按显式给定的巡航速度计算，未包含加速、制动、等待和卸货。"])
    if include_blueprint and checks["ok"]:
        platforms["blueprint"]=yard.encode(_safe_copy(bp,mission))
    if deliveries:
        platforms["drop"]=dict(planet=end,requests=deliveries,slots=delivery_slots,
            pad="cargo-landing-pad",extra_bays_normal=math.ceil(max(0,delivery_slots-80)/20),
            rule="在地面接收站设置最低库存。枢纽进入轨道停稳后观察投送，按地面实收核对。")
        platforms['steps'].append("确认地面接收站已清空所需格数，再配置需求并计量实收。")
        platforms["supply_jobs"]=[dict(kind="landing",planet=end,requests=deliveries,spare_slots=0)]
        platforms['notes'].append("投放为目标库存。配方存在不保证产品已入舱或能达到连续投料速度。")
    if ferry_from:
        platforms["station"]=end
    return platforms
