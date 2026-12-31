"""Only map pollution, actual alerts and visible enemies contribute to a threat estimate."""
import math
from collections import Counter

from faiThink.core.registry import slot_key


def chunk(pos):
    return (math.floor(pos[0]/32), math.floor(pos[1]/32))


def radar_nests(wm):
    radar = wm.frames.get("radar", {})
    if radar.get("surface") != wm.surface:
        return
    t = radar.get("t", 0)
    nests = wm.local.setdefault("nests", {})
    visible, seen = set(), set()
    for cell in radar.get("chunks", []):
        if not any(r[0] == "..." for r in cell.get("en", [])):
            visible.add(tuple(cell["c"]))
        for row in cell.get("en", []):
            if len(row)<3 or not row[0].endswith(("-spawner","-worm-turret")):
                continue
            pos = row[1:3]
            key = slot_key(wm.surface, pos)
            seen.add(key)
            if wm.visible(pos) and wm.view.get("t",0)>=t:
                continue
            if nests.get(key,{}).get("tick",-1)<t:
                nests[key]=dict(name=row[0],pos=pos,tick=t)
    for key, nest in list(nests.items()):
        if nest["tick"]<t and chunk(nest["pos"]) in visible and key not in seen:
            del nests[key]


def recover_incidents(wm,store):
    """Bring pre-upgrade saves forward from the bot's own event log, once."""
    if wm.surface!="nauvis" or "breaches" in wm.local:
        return
    wm.local["breaches"]=[]
    events=[r["event"] for r in reversed(store.recent("event",1200)) if r.get("event")]
    known=[e for e in events if e.get("kind")=="alert" and e.get("pos")
           and e.get("surface")==wm.surface and 0<=wm.tick-e.get("tick",0)<wm.cfg["reflex"]["incident_ticks"]]
    if known:
        wm.local["attacks"]=[]
        for event in known:
            alert(wm,event)


def alert(wm, event):
    kind = event.get("type", "entity_under_attack")
    if kind not in ("entity_destroyed", "entity_under_attack", "turret_out_of_ammo", "turret_out_of_ammunition"):
        return
    pos = event["pos"]
    local = wm.local
    tick = min(wm.tick,event.get("tick") or wm.tick)
    if kind.startswith("turret_out"):
        local.setdefault("empty_guns", {})[slot_key(wm.surface,pos)] = tick
        return
    log = local.get("attacks", [])
    lost = kind=="entity_destroyed"
    record = dict(pos=pos, tick=tick, lost=lost, name=event.get("proto") or event.get("target"))
    if lost:
        from faiThink.plan.field_repair import remember_loss
        remember_loss(wm,record)
    local["attacks"] = (log+[record])[-120:]
    wm.mem["under_attack"] = tick
    areas = local.setdefault("breaches", [])
    areas[:] = [a for a in areas if wm.tick-a["tick"] < wm.cfg["reflex"]["incident_ticks"]]
    area = min(areas,key=lambda a: math.dist(a["pos"],pos),default=None)
    if not areas or tick-max(a["tick"] for a in areas)>1200:
        local["repairs"]=0
    if not area or math.dist(area["pos"],pos)>24:
        area = dict(pos=pos,tick=tick,hits=0,lost=0,waves=1)
        areas.append(area)
        del areas[:-24]
    elif tick-area["tick"] > 1200:
        area["waves"] += 1
    area.update(tick=tick, hits=area["hits"]+1, lost=area["lost"]+int(lost))
    if lost:
        area["last_loss"] = record["name"]


def incident(wm):
    horizon = wm.cfg["reflex"]["incident_ticks"]
    areas = [r for r in wm.local.get("breaches",[]) if 0<=wm.tick-r["tick"]<horizon]
    if areas:
        def priority(a):
            age = wm.tick-a["tick"]
            return (age<1200, (a["lost"]*4+min(16,a["hits"])+a["waves"]*6)/(1+age/1800))
        return max(areas,key=priority)
    # Older A/B snapshots kept just the positions of the last 40 attacks.
    log = [r for r in wm.local.get("attacks",[]) if 0<=wm.tick-r["tick"]<horizon]
    if log:
        recent = [r for r in log if math.dist(r["pos"],log[-1]["pos"])<=24]
        return dict(pos=log[-1]["pos"],tick=log[-1]["tick"],hits=len(recent),
                    lost=sum(bool(r.get("lost")) for r in recent),waves=1)


def cloud(wm):
    chart = wm.frames.get("charted", {})
    if chart.get("surface")!=wm.surface or wm.tick-chart.get("t",0)>4800:
        return {}
    return {(x,y):v for x,y,v in chart.get("pollution",[]) if v>0}


def assess(wm):
    attack, pollution = incident(wm), cloud(wm)
    home = wm.local["base"]
    anchor = attack["pos"] if attack else home
    clusters = wm.local.get("nests", {})
    candidates = []
    for nest in clusters.values():
        if not nest["name"].endswith("-spawner"):
            continue
        pos = nest["pos"]
        distance = math.dist(anchor,pos)
        if distance > 300:
            continue
        x,y = chunk(pos)
        inside = pollution.get((x,y),0)
        fringe = max((pollution.get((x+i,y+j),0) for i,j in ((1,0),(-1,0),(0,-1),(0,1))),default=0)
        # A distant nest on the far side of the factory is not evidence of the
        # current breach. Scout the polluted edge on the attacked side first.
        aligned=sum((a-b)*(x-b) for a,b,x in zip(anchor,home,pos))>=0
        if not inside and not (attack and aligned and (fringe or distance<150)):
            continue
        score = (160 if inside else 65 if fringe else 0) - distance
        score += min(25,inside) + min(30,math.dist(home,pos)-distance)
        candidates.append((score, pos, inside, fringe))
    result = dict(attack=attack, cells=len(pollution),peak=max(pollution.values(),default=0),
                  risk=0,source=None,reason="例行巡检")
    if candidates:
        _,pos,value,near = max(candidates)
        nearby = Counter(r["name"] for r in clusters.values() if math.dist(pos,r["pos"])<=38)
        score = sum(n*(2 if k.endswith("-spawner") else 3 if k.startswith("small-") else 12)
                    for k,n in nearby.items())
        source = dict(pos=pos, pollution=value, nearby=near, count=dict(nearby))
        result.update(source=source,risk=score,reason="污染覆盖虫巢" if value else "疑似来袭方向，需侦察")
    if attack:
        result["reason"] = f"受袭 {attack['hits']} 次警报，损失 {attack['lost']} 处 · "+(
            result["reason"] if candidates else "暂无可确认的虫巢")
    wm.local["defense_report"] = result
    return result
