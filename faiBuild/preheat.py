"""Read-only commissioning advice for observed heated Aquilo districts."""
from collections import Counter
import math

import industry as I
import reinforce
import survey


def _liquid(e,name):
    values=e.get("fluid")or []
    if not isinstance(values,list) or any(not isinstance(row,(list,tuple))or len(row)<2 for row in values):
        raise ValueError("请复核设备流体名称和存量。")
    return sum(I.required(row[1],"流体读数",allow_zero=True,hi=1e10)for row in values if row[0]==name)


def _nets(e):
    return set(e.get("fluid_nets")or [])|({e["fluid_net"]}if e.get("fluid_net")is not None else set())


def _temperature(e):
    value=e.get("temp")
    if type(value)not in (int,float)or not math.isfinite(value):raise ValueError("请补充热管、换热器和热源的温度读数。")
    return value


def status(snapshot,rows,*,melt,threshold):
    import foreman
    if not isinstance(snapshot,dict)or "views"in snapshot:
        raise ValueError("热网和管网编号只在同一帧有效。请提供覆盖完整工区的一帧原始视野。")
    area,view=survey.capture(snapshot)
    tick=I.required(view.get("tick",view.get("t")),"观测时刻",integer=True,allow_zero=True,hi=1e16)
    if view.get("surface")!="aquilo"or area.get("truncated"):raise ValueError("请重新观测玄冥星完整工区。")
    report=foreman.inspect_site(dict(place=rows,ports=[]),snapshot)
    if report["built"]!=len(rows)or report["mismatches"]or report["rescan"]:
        raise ValueError("设备未齐或与原方案不符，先完成工区核对。")
    by=reinforce.index(view)
    stamp=reinforce.fingerprint(rows,by)
    found=[by[e["x"],e["y"]]for e in rows]
    def select(name):return [e for e in found if e["name"]==name]
    heat=select("heat-pipe")
    cells=select("heat-exchanger")
    engines=select("steam-turbine")
    plant=select("heating-tower")+select("nuclear-reactor")
    melts=[by[e["x"],e["y"]]for e in rows if e.get("recipe")=="ice-melting" and
            (e.get("block")=="melt"or e.get("source_block")=="melt")]
    if not heat or not cells or not engines or not plant:raise ValueError("目标没有完整的热源、热管、换热器或汽轮机。")
    supply=set.union(*[_nets(e)for e in melts]) if melts else set()
    networks={e["id"]:e for e in view.get("fluid_networks")or []}
    header=[n for n in supply if any(n in _nets(e)for e in cells)]
    dirty=any(set(networks.get(n,{}).get("fluids")or [])-{"water"}for n in header)
    linked=sum(bool(set(header)&_nets(e))for e in cells)
    known=bool(melts and all(_nets(e) for e in melts+cells) and
               all(i in networks for e in melts+cells for i in _nets(e)))
    disconnected=any(not set(header)&_nets(e)for e in melts)
    nets={e["electric_net"]for e in found if e.get("electric_net")}
    grid=len(nets)==1 and all(e.get("electric_net")for e in engines+melts)
    meters=sum(e.get("type")=="electric-energy-interface"and e.get("electric_net")in nets for e in view["entities"])
    initial=[e for e in found if e.get("frozen")or e.get("status")=="frozen"]
    minimum=min(heat,key=_temperature)
    statuses=Counter(e.get("status")for e in found if e.get("status"))
    low=statuses["low_power"]+statuses["no_power"]
    steam=sum(_liquid(e,"steam")for e in engines)
    water=sum(_liquid(e,"water")for e in cells)
    filled=sum(_liquid(e,"water")>0 for e in cells)
    active=sum(e.get("status")=="working"for e in engines)
    producing=sum(e.get("status")=="working"or _liquid(e,"steam")>0 for e in engines)
    reason="ready"
    if not grid:reason="network"
    elif melt and not known:reason="unseen"
    elif melt and (dirty or disconnected or linked<len(cells)):reason="plumbing"
    elif any(e.get("status")in ("no_fuel","out_of_fuel") for e in plant):reason="fuel"
    elif any(not e.get("status")for e in cells+engines+plant):reason="readings"
    elif initial or _temperature(minimum)<threshold:reason="thaw"
    elif low:reason="power"
    elif not water:reason="water"
    elif not producing:reason="heat"
    elif filled<len(cells)or producing<len(engines)or statuses["low_temperature"]:reason="distribution"
    elif not active:reason="load"
    return dict(tick=tick,reason=reason,stamp=stamp,networks=len(nets),auxiliary_visible=meters,
            seen=len(found),frozen=len(initial),low_power=low,heat_pipes=len(heat),
            minimum=_temperature(minimum),coldest=minimum["pos"],source=min(map(_temperature,plant)),
            exchanger_min=min(map(_temperature,cells)),water=round(water,4),filled=filled,exchangers=len(cells),
            melt_linked=linked if melt else None,steam=round(steam,4),active=active,wet=producing,turbines=len(engines),
            stations_working=sum(e.get("status")=="working"for e in plant),
            cold_examples=[e["pos"]for e in initial[:5]],
            unfilled=[e["pos"]for e in cells if not _liquid(e,"water")])


ACTION={
    "network":"核对机组与制水设备的电杆和可见电网编号，暂不切断启动外电。",
    "readings":"缺少热源、换热器或汽轮机的运行状态，请重新观测。",
    "unseen":"没有足够的同帧管网信息，补扫融冰出口和换热器。",
    "plumbing":"制水区到换热器的管网断开或有异液，请沿埋管两端复核。",
    "fuel":"检查热源燃料是否到位及供料臂是否已解冻。",
    "thaw":"保留启动电力，复查最冷热管和冻结设备，继续预热。",
    "power":"当前电力不足，复查启动电源和用电设备，暂缓增加负荷。",
    "water":"换热器尚未收到水，检查取液、分离、融冰和氨的去向。",
    "heat":"水已进换热器，继续升温并核对蒸汽输出。",
    "distribution":"已有机组获得蒸汽，继续核对每条换热支路的供水和蒸汽。",
    "load":"机组具备蒸汽，尚未看到汽轮机实际带负荷。请复查负载分配。",
    "stabilize":"继续采样。确认同一工区持续供水、产汽和解冻后再试运行。",
    "trial":"可以分步试减启动外电。现场复查电力满足率、汽轮机和成品实收，欠电或降温时恢复启动供电。"
}

def design(target,observed,*,history=None,planet=None,expected_blueprint=None,shift=(0,0),stable_s=60):
    import projects
    if (not isinstance(target,dict)or target.get("kind")not in ("powered","outpost")
        or set(target)&{"state","view"}or target.get("planet")!="aquilo"or planet not in (None,"aquilo")):
        raise ValueError("请传入玄冥星固定落点的自供热工区请求。")
    if history is not None and (not isinstance(history,list)or len(history)>24):
        raise ValueError("请传入最多 24 帧独立且按时序排列的预热历史。")
    window=I.required(stable_s,"复查时长",lo=1,hi=3600)
    q=projects.plan(dict(target,output="full"))
    if not q["validation"]["ok"]or not q.get("bootstrap")or q.get("mode")not in ("tower","fission"):
        raise ValueError("原规划没有可核对的自供热机组。")
    if expected_blueprint and expected_blueprint!=q["blueprint_sha256"]:raise ValueError("机组蓝图发生变化，请重新核对。")
    return evaluate(q,observed,history or [],I.coord(shift),window)


def evaluate(q,observed,history,offset,window):
    """Evaluate a fixed, verified plan. Each new observation still needs a full identity check."""
    rows=[dict(e,x=e["x"]+offset[0],y=e["y"]+offset[1])for e in q["design"]["place"]]
    threshold=q["heat_distribution"]["check_threshold_c"]
    local=bool(q.get("local_water"))
    readings=[]
    begin=None
    for frame in (history or [])+[observed]:
        g=status(frame,rows,melt=local,threshold=threshold)
        if readings:
            prev=readings[-1]
            if prev["tick"]>=g["tick"]:raise ValueError("观测必须按游戏刻严格递增。")
            if prev["stamp"]!=g["stamp"]:raise ValueError("不同观测中设备编号或配置变化，需重新开始预热核对。")
            if (g["tick"]-prev["tick"])/60>min(120,window):begin=None
        if g["reason"]!="ready":begin=None
        elif begin is None:begin=g["tick"]
        readings.append(g)
    span=round((g["tick"]-begin)/60,4) if begin is not None else 0
    stage=g["reason"]if begin is None else "trial"if span>=window else "stabilize"
    action=ACTION[stage]
    if stage=="thaw"and g["water"]>0:action="换热器已收到水。"+action
    if stage=="trial"and not q["bootstrap"]["external_drive_mw"]:
        action="可以分步加料。现场复查电力、汽轮机和成品实收，欠电或降温时减载。"
    issues=[]if stage=="trial"else [I.issue("warmup",action,"warning")]
    return dict(kind="preheat",planet="aquilo",stamp=g["stamp"],original_sha256=q["blueprint_sha256"],shift=list(offset),
                mode=q["mode"],item=q["item"],water_from_ice=local,required_s=window,stable_s=span,
                heating_threshold=threshold,bootstrap=q["bootstrap"],action=action,stage=stage,review_only=True,
                samples=readings,latest=g,steps=[action],validation=I.validation(issues),
                notes=["同一帧核对管网编号和换热器，按可见汽轮机状态检查带载。只建议试运行，不推断已切断外电或持续达产。"])
