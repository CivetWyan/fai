"""Read a dedicated elevated train's actual stops, inventory and track in one frame."""
from collections import Counter

import industry as I
import mine_watch
import reinforce
import survey


def field(row,key):
    if isinstance(row,dict):return row.get(str(key),row.get(key))
    if isinstance(row,list) and len(row)>=key:return row[key-1]


def matches(plan,train,ore):
    records=(train.get("schedule")or {}).get("records")or []
    if len(records)!=2:return False
    for row,expect in zip(records,plan["schedule"]):
        if row.get("station")!=expect["station"] or row.get("temporary"):return False
        waits=row.get("wait")or []
        if len(waits)!=1:return False
        entry=waits[0]
        desired,=expect["wait_conditions"]
        if field(entry,1)!=desired["type"]:return False
        if desired["type"]=="item_count":
            opt=field(entry,4)or {}
            if (not isinstance(opt,dict)or opt.get("cmp")!="≥"or opt.get("first")!=["item",ore]or
                    opt.get("constant")!=desired["condition"]["constant"]):return False
    return True


def count(items):
    stock=Counter()
    for part in items or []:
        if not isinstance(part,list)or len(part)<2 or not isinstance(part[0],str):raise ValueError("物料读数格式有误。")
        stock[part[0]]+=I.required(part[1],"现场箱内库存",integer=True,allow_zero=True,hi=1e8)
    return stock


def reading(plan,snapshot,train_id):
    if not isinstance(snapshot,dict)or "views"in snapshot:raise ValueError("铁路、列车和车站要使用同一帧视野。")
    area,v=survey.capture(snapshot)
    tick=reinforce.frame_tick(v)
    if v.get("surface")!=plan["planet"]:raise ValueError("请使用目标星球的现场视野。")
    q=dict(tick=tick,reason="observe",examples=[])
    if area.get("truncated"):return q
    stops={}
    for name in plan["stations"]:
        found=[s for s in v["entities"] if s.get("type")=="train-stop"and s.get("station")==name]
        if len(found)>1:return dict(q,reason="names",examples=[z["pos"]for z in found[:4]])
        if not found:return q
        stops[name]=found[0]
    cells=plan["design"]["place"]
    dxdy={(stops[p["station"]]["pos"][0]-p["x"],stops[p["station"]]["pos"][1]-p["y"])
          for p in cells if p["item"]=="train-stop"}
    if len(dxdy)!=1:return dict(q,reason="track")
    dx,dy=next(iter(dxdy))
    if dx%2 or dy%2:return dict(q,reason="track")
    q["shift"]=[dx,dy]
    by={(e["name"],*e["pos"]):e for e in v["entities"]if e.get("pos") and e.get("unit")}
    rails={}
    boxes={"load":Counter(),"drop":Counter()}
    handles=[]
    drives={}
    units=[]
    faults=[]
    bad=[]
    for p in cells:
        name=p["item"]
        x,y=p["x"]+dx,p["y"]+dy
        e=by.get((name,x,y))
        if not e or e.get("summary"):
            q["examples"].append([x,y])
            continue
        units.append(e["unit"])
        if e.get("deconstruct")or e.get("ghost")or e.get("force")not in (None,"player"):
            bad.append([x,y])
        if e.get("status")in ("no_power","low_power","frozen"):faults.append([x,y])
        if name in ("straight-rail","rail-ramp","elevated-straight-rail"):
            rails[e["unit"]]=e
        if name=="steel-chest" and p.get("block")in boxes:boxes[p["block"]].update(count(e.get("items")))
        if name=="medium-electric-pole"and e.get("electric_net"):handles.append(e["electric_net"])
        if name in ("electric-mining-drill","big-mining-drill"):
            drives[e["unit"]]=e.get("status")
    q.update(seen=len(units),expected=len(cells))
    if q["examples"]:
        q.update(missing=len(q["examples"]),examples=q["examples"][:10])
        return q
    if bad:return dict(q,reason="site",examples=bad[:10])
    ore=plan["delivery"]["item"]
    q.update(rails=len(rails),grids=len(set(handles)),stops=[e["unit"]for e in stops.values()],
             loading=boxes["load"][ore],unloading=boxes["drop"][ore],mine_status=dict(Counter(drives.values())))
    if not v.get("rail_segments"):return q
    if not any(set(seg.get("rails")or [])==set(rails)for seg in v["rail_segments"]):
        return dict(q,reason="track")
    ends={s.get("rail")for s in stops.values()}
    if len(ends)!=2 or not ends<=rails.keys():return dict(q,reason="track")
    peers={}
    for uid,e in rails.items():
        linked={n for group in (e.get("links")or {}).values() for n in group.values()}
        if not linked<=rails.keys()or len(linked)!=(1 if uid in ends else 2):
            return dict(q,reason="track",examples=[e["pos"]])
        peers[uid]=linked
    reached=set()
    pending=[next(iter(ends))]
    while pending:
        a=pending.pop()
        if a in reached:continue
        reached.add(a)
        pending.extend(peers[a]-reached)
    if reached!=rails.keys()or any(i not in peers[j]for i in peers for j in peers[i]):
        return dict(q,reason="track")
    trains=[t for t in v.get("trains",[]) if any((t.get(end)or {}).get("rail")in rails for end in ("front_end","back_end"))]
    if len(trains)>1:return dict(q,reason="shared")
    if not trains:return q
    t=trains[0]
    if train_id is not None and t.get("id")!=train_id:return dict(q,reason="identity")
    cars=t.get("carriage_units")or []
    if len(cars)!=plan["delivery"]["wagons"]+2 or t.get("front_movers")!=1 or t.get("back_movers")!=1:
        return dict(q,reason="consist")
    stock=count(t.get("cargo"))
    foreign=set(stock)|set(boxes["load"])|set(boxes["drop"])
    foreign.discard(ore)
    import projects
    q.update(train_id=t["id"],state=t.get("state"),at=t.get("station"),loaded=stock[ore],
             target=(t.get("schedule")or {}).get("current"),foreign=sorted(foreign),
             stamp=projects.signature([t["id"],sorted(cars),units]),low_power=len(faults))
    if not matches(plan,t,ore):return dict(q,reason="schedule")
    if t.get("manual")is not False:return dict(q,reason="manual")
    if foreign:return dict(q,reason="cargo")
    if faults:return dict(q,reason="power",examples=faults[:8])
    if t.get("state")in ("no_path","path_lost","no_schedule"):return dict(q,reason="path")
    if t.get("state")=="destination_full":return dict(q,reason="full")
    engines=[e for e in v["entities"]if e.get("type")=="locomotive" and e.get("unit")in cars]
    if len(engines)!=2:return q
    if any(e.get("status")=="no_fuel" for e in engines):return dict(q,reason="fuel")
    q["fuel"]=[dict(count(e.get("fuel"))) for e in engines]
    if t.get("station")in stops:
        q["reason"]="load"if t["station"]==plan["stations"][0]else"unload"
    else:q["reason"]="transit"
    return q

ACTIONS={
    "observe":"同一帧需要两座车站、完整轨道和列车位置，请补扫后复核缺失设备。",
    "site":"现场出现拆除或归属变化，请复查施工状态。",
    "names":"可见范围内有重名车站，请先确认装卸站身份。",
    "track":"直轨、坡道或高架段与原专线不一致，检查缺口、支路及站台接轨。",
    "shared":"专线上出现多列车，请复核通行条件和调度。",
    "identity":"列车编号已变化，先核对车组，重新开始观测。",
    "consist":"车厢数量或两端机车方向与计划不符。",
    "schedule":"车站顺序或发车条件不一致，请核对时刻表。",
    "manual":"列车处于手动模式。复核车头燃料、站名和轨道后再决定是否启用自动运行。",
    "cargo":"车厢或站内缓冲箱出现其他物料，先确认来源和分流方式。",
    "power":"装卸设备、矿机或工厂欠电，请分别检查两岸电网。",
    "path":"机车无法按计划行驶，检查站台接轨、行驶方向及目的地。",
    "full":"目的站车位不足，请检查列车上限和占位车组。",
    "fuel":"至少一台机车缺燃料，请检查装车端的两处机车补给。",
    "load":"列车在装车站，继续检查矿机产出和站内库存。",
    "unload":"列车在卸车站，检查车厢清空、出站带和收货端库存。",
    "transit":"观察列车到站和卸货，不把车上物料算作下游收货。",
    "load_wait":"连续观测到站内装车量没有增加，请检查上游供矿和装车机械臂。",
    "unload_wait":"车厢存量未下降，复查站台缓冲箱、出站带和下游消耗。",
    "depleted":"现有矿机供料不足，先补充矿源并复查列车发车条件。",
    "reserve":"当前矿量无法覆盖下一段任务，请提前规划接替矿区。",
    "resources":"未核实装车矿区的矿格或采矿范围，复查供货条件。"
}


def design(target,observed,*,history=None,expected_blueprint=None,planet=None,train_id=None,wait_s=30):
    import projects
    if not isinstance(target,dict)or target.get("kind")not in ("shuttle","railworks")or set(target)&{"state","view"}:
        raise ValueError("铁路巡检需要固定的专列或矿区联运工程。")
    if history is not None and (not isinstance(history,list)or len(history)>30):raise ValueError("请按时间提供至多 30 帧历史。")
    if train_id is not None:train_id=I.required(train_id,"列车编号",integer=True,hi=2**53)
    wait=I.required(wait_s,"停滞观察秒数",lo=1,hi=3600)
    base=projects.plan(dict(target,output="full"))
    if not base["validation"]["ok"]or planet and I.world(planet)!=base["planet"]:
        raise ValueError("请复核原方案及地表。")
    if expected_blueprint and base["blueprint_sha256"]!=expected_blueprint:raise ValueError("原铁路方案已经变化。")
    track=[]
    begin=None
    runs=[]
    for frame in (history or [])+[observed]:
        v=reading(base,frame,train_id)
        if track:
            a=track[-1]
            gap=(v["tick"]-a["tick"])/60
            if gap<=0:raise ValueError("观测必须按游戏刻严格递增。")
            if a.get("stamp")and v.get("stamp") and a["stamp"]!=v["stamp"]:raise ValueError("车组或固定设施已经变化，请重新观测。")
            if gap>min(wait,30)or not a.get("stamp")or not v.get("stamp"):begin=None
            elif v["reason"]in ("transit","unload") and a["reason"]=="load"and v.get("target")==2:
                runs.append(dict(after=a["tick"],before=v["tick"],aboard=v["loaded"],state=v["state"]))
            if v["reason"]!=a["reason"]or v.get("loaded")!=a.get("loaded"):begin=None
        if begin is None:begin=v["tick"]
        track.append(v)
    stage=v["reason"]
    idle=(v["tick"]-begin)/60
    if stage in ("load","unload") and idle>=wait:stage+="_wait"
    minerals=[]
    if base["kind"]=="railworks"and stage in ("transit","load","unload","load_wait","unload_wait"):
        links=[reinforce.relocate(r,v["shift"])for r in base["connections"]]
        minerals,blind=mine_watch.inspect(dict(kind="outpost",connections=links),observed)
        labels={s["status"]for s in minerals}
        if blind or labels-{"depleted","reserve","ok"}:stage="resources"
        elif "depleted"in labels:stage="depleted"
        elif stage not in ("unload_wait","load_wait")and "reserve"in labels:stage="reserve"
    action=ACTIONS[stage]
    freight=base["delivery"]["item"]
    findings=[] if stage in ("transit","load","unload")else [I.issue("railcheck",action,"warning")]
    return dict(kind="railcheck",planet=base["planet"],item=base["item"],stage=stage,action=action,review_only=True,
                stations=base["stations"],freight_item=freight,train_id=v.get("train_id"),samples=track,latest=v,
                wait_s=wait,unchanged_s=round(idle,4),mineral_readings=minerals,observed_trips=runs,
                departure_items=base["delivery"].get("depart_at",base["delivery"]["per_train"]),
                original_sha256=base["blueprint_sha256"],steps=[action],validation=I.validation(findings),
                notes=["只列视野中可辨认的装车离站事件，可能漏过两次观测之间的往返。车厢和站台库存均不计入成品实收。"])
