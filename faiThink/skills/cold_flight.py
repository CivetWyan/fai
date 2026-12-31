"""Uncrewed four-leg acceptance run via Fulgora. No changes to the source vessel."""
from collections import Counter

from faiThink.planners.expedition import assemble
from faiThink.planners.orbit import HUB, decode, stage
from faiThink.skills.base import Step
from faiThink.skills.flight import sail
from faiThink.skills.launch import launch, opened, platform
from faiThink.skills.orbit import close, site, stage_project, supplies, vessel

HULL="9372b58666cb374aa06b61bf7c81ed03aa4c2325c0a7fcccf253b831d3324591"
ROUTE=("nauvis","fulgora","aquilo","fulgora","nauvis")
MINIMUM=(80000,160000,160000,80000)
STARTUP={"ice":250,"uranium-fuel-cell":50,"repair-pack":80}


def authorized(plan):
    legs=plan.get("legs",[])
    return (plan.get("stage")=="aquilo" and plan["source_hash"]==HULL and
            plan.get("expected_weight")==1436000 and len(legs)==4 and
            all((s["start"],s["end"])==ROUTE[i:i+2] and not s.get("partial") and
                s["km"]==(15000 if i in (0,3) else 30000) for i,s in enumerate(legs)))


def bay_plan(design):
    """First add eight connected bays so the rest of the bill fits the hub."""
    bp=decode(design["string"])
    sub={k:bp[k] for k in ("item","version")}
    rows=[]
    for d in bp["entities"]:
        x,y=d["position"]["x"],d["position"]["y"]
        if d["name"]==HUB or (d["name"]=="cargo-bay" and abs(x) in (6,10) and abs(y)==2):
            rows.append(dict(d,entity_number=len(rows)+1))
    tiles=[r for r in bp["tiles"] if -12<=r["position"]["x"]<12 and -5<=r["position"]["y"]<5]
    if len(rows)!=9 or len(tiles)!=240:
        raise ValueError("冷区飞船的初始货舱占地已改变")
    sub.update(entities=rows,tiles=tiles)
    return stage(sub,"bays",design["source_hash"])


async def plan(tech):
    if not {"planet-discovery-fulgora","planet-discovery-aquilo"}<=set(tech):
        raise ValueError("尚未研究玄冥星和雷神星航线")
    goal=dict(kind="flight",mission="aquilo",template="b385c9a0",start="nauvis",end="aquilo",
              round_trip=True,mode="mixed",researched=sorted(tech),include_blueprint=True)
    hull=await assemble(tech,goal,"aquilo",STARTUP)
    if not authorized(hull):
        raise ValueError("需重新核验玄冥星试航船体和航程")
    bays=bay_plan(hull)
    total=Counter(hull["material"])
    if Counter(bays["material"])-total:
        raise ValueError("货舱与实际船体用量不匹配")
    hull["material"]=dict(total-Counter(bays["material"]))
    return bays,hull


async def trial(wm):
    if (wm.players or wm.mem.get("shared") or not wm.fresh("world","self")
            or wm.me.get("physical_platform_index") or wm.mem.get("goal")!="cold-flight"):
        return
    ps=wm.registry.projects
    silo=ps.get("silo-1")
    if not silo:
        return launch(wm)
    ship=platform(wm,silo)
    if not ship or not ship.get("hub"):
        return launch(wm)
    key="orbit-aquilo-"+str(ship["index"])
    bays_id="orbit-bays-"+str(ship["index"])
    if key not in ps:
        if wm.surface!="nauvis" or wm.me.get("remote_view") or any(
                p.get("kind")=="orbital" and p.get("index")==ship["index"] for p in ps.values()):
            raise ValueError("冷区试航要求独立的新地星初始平台")
        bays,hull=await plan(wm.done)
        stage_project(wm,silo,ship,bays)
        stage_project(wm,silo,ship,hull)
        ps[key]["retained"]=[[d["x"],d["y"]] for d in bays["rows"]]
    craft=ps[key]
    if not authorized(craft["plan"]) or not vessel(wm,craft) or not vessel(wm,ps[bays_id]):
        raise ValueError("试航平台或航程已改变")
    for p in (ps[bays_id],craft):
        if p.get("started"):
            continue
        ready,step=supplies(wm,silo,p,ship)
        if not ready:
            return step
        if opened(wm):
            return Step("close_gui",{},dict(kind="gui_closed"),silo["id"],"关闭发射界面")
        return site(wm,p)
    if wm.me.get("remote_view"):
        return close(wm,craft)
    if craft.get("completed"):
        if [r["location"] for r in craft.get("visits",[])]!=list(ROUTE[1:]):
            raise ValueError("冷区试航缺少航段到站记录")
        wm.mem["goal_complete"]=True
        return
    return await sail(wm,craft,ship)
