"""Commission and fly a privately built cargo platform one scheduled stop at a time."""
import copy

from faiThink.core.registry import contents
from faiThink.planners.expedition import INNER, PROFILE, cleared, inspect_leg, shuttle
from faiThink.skills.base import Step
from faiThink.skills.launch import launch, opened, platform
from faiThink.skills.orbit import close, site, stage_project, supplies, vessel


def records(ship):
    return (ship.get("schedule") or {}).get("records") or []


def reserves(p):
    if p["plan"]["stage"]=="aquilo":
        from faiThink.skills.cold_flight import MINIMUM
        return MINIMUM[p.get("leg",1)-1],10
    return PROFILE["minimum"],PROFILE["engines"]


def possible(wm, p, ship):
    """Read-only preflight plus checks against the most recent frame before the write."""
    review = p.get("review") or {}
    segment = p["plan"]["legs"][p.get("leg",1)-1]
    drive = ship.get("drive") or {}
    if p["plan"]["stage"]=="aquilo":
        from faiThink.skills.cold_flight import authorized
        if (wm.mem.get("goal")!="cold-flight" or wm.me.get("physical_platform_index") or
                p.get("mission") or not authorized(p["plan"])):
            return False
    elif wm.mem.get("goal")!="flight" and not cleared(wm.done,p["plan"],p["plan"]["legs"][0]["end"]):
        return False
    if p.get("mission"):
        from faiThink.skills.voyage import aboard_ready
        if not aboard_ready(wm,p,ship):
            return False
    reserve,engines = reserves(p)
    return bool(ship.get("paused") and ship.get("location")==segment["start"] and
                not ship.get("speed") and not ship.get("connection") and
                not ship.get("damaged_tiles") and ship.get("weight")==p["plan"]["expected_weight"] and
                drive.get("paired")==drive.get("total")==engines and not drive.get("truncated") and
                not drive.get("damaged") and not drive.get("ghosts") and
                min(drive.get("fuel",0),drive.get("oxidizer",0))>=reserve and
                review.get("leg")==p.get("leg",1) and review.get("stage")=="review" and
                review.get("original_sha256")==p["plan"]["source_hash"] and
                0 <= wm.tick - p.get("reviewed",-1000) <= 600)


def observed(wm,step):
    p = wm.registry.projects.get(step.project)
    ship = vessel(wm,p) if p else None
    if not ship or ship["index"] != step.args["ident"]:
        return False
    e = step.expect
    if "paused" in e:
        return ship.get("paused") == e["paused"]
    return [r["station"] for r in records(ship)] == e["stops"]


def permission(wm,step):
    p = wm.registry.projects.get(step.project)
    if (not p or p["kind"]!="orbital" or p["plan"]["stage"] not in ("inner","aquilo") or not p.get("started")
            or wm.players or wm.mem.get("shared") or not wm.fresh("world") or step.channel!="act"):
        return "unverified ship"
    ship = vessel(wm,p)
    if not ship or ship.get("speed") or ship.get("connection"):
        return "platform in transit or missing"
    args = dict(kind=1,ident=ship["index"])
    i = p.get("leg",1)
    leg = p["plan"]["legs"][i-1]
    stops = [r["station"] for r in records(ship)]
    if step.name == "set_schedule_stopped" and step.args==dict(args,stopped=True):
        if ship["location"]==leg["end"] and stops==[leg["end"]] and p.get("departed")==i:
            return None
        return "unexpected arrival"
    if step.name == "remove_train_station" and step.args==dict(args,record=0):
        from faiThink.skills.voyage import last_home
        if (p.get("completed") and p.get("mission") and ship.get("paused") and
                ship.get("location")==leg["end"]=="nauvis" and stops==["nauvis"]
                and p.get("visits") and p["visits"][-1]["location"]=="nauvis"):
            return None
        if (ship["location"]==leg["start"] and ship.get("paused") and stops==[leg["start"]]
                and ((p.get("visits") and p["visits"][-1]["location"]==leg["start"])
                     or (i==1 and last_home(p) and leg["start"]=="nauvis"))):
            return None
        return "protect unrelated schedule"
    if not possible(wm,p,ship):
        return "preflight no longer valid"
    allowed=INNER+("nauvis",) if p["plan"]["stage"]=="inner" else ("nauvis","fulgora","aquilo")
    if (step.name=="add_train_station" and step.args==dict(args,station=leg["end"])
            and not stops and leg["end"] in allowed):
        return None
    if (step.name=="set_schedule_stopped" and step.args==dict(args,stopped=False)
            and stops==[leg["end"]]):
        return None
    return "invalid station or schedule"


def navigation(ship,p,name,reason,expected,**kw):
    args = dict(kind=1,ident=ship["index"],**kw)
    return Step(name,args,dict(kind="navigation",**expected),p["id"],reason,channel="act")


async def sail(wm,p,ship):
    i = p.setdefault("leg",1)
    legs = p["plan"]["legs"]
    leg = legs[i-1]
    t = wm.frames["world"]["t"]
    if p.get("completed"):
        if records(ship):
            return navigation(ship,p,"remove_train_station","清除已完成的返航停靠点",dict(stops=[]),record=0)
        return
    if (p.get("reviewed",-600)+300 <= t or (p.get("review") or {}).get("leg")!=i
            or ship.get("location")!=p.get("last_orbit")):
        p["review"] = await inspect_leg(wm,p,i,minimum=reserves(p)[0])
        p.update(reviewed=t,last_orbit=ship.get("location"))
    review = p["review"]
    target = leg["end"]
    if ship.get("location")==target and not ship.get("connection") and not ship.get("speed"):
        if p.get("departed")!=i or not review.get("arrived"):
            raise ValueError("缺少对应的离港记录")
        if not ship.get("paused"):
            return navigation(ship,p,"set_schedule_stopped","停靠目标轨道",dict(paused=True),stopped=True)
        if review["stage"]!="arrived":
            return
        p.setdefault("visits",[]).append(dict(location=target,tick=t,weight=ship["weight"],
                                                stage=review["stage"],from_tick=p["depart_tick"]))
        if i<len(legs):
            p["leg"] = i+1
            return
        p["completed"] = t
        return
    stops = [r["station"] for r in records(ship)]
    if not ship.get("paused"):
        if stops != [target]:
            raise ValueError("航行途中时刻表发生变化")
        p.setdefault("depart_tick",t)
        p["departed"] = i
        if ship.get("connection"):
            p.setdefault("in_transit",{})[str(i)] = dict(tick=t,from_=leg["start"],to=target,
                                                          distance=ship.get("distance"),speed=ship.get("speed"))
        return
    if stops==[leg["start"]] and (i>1 or p.get("roundtrips")):
        return navigation(ship,p,"remove_train_station","移除已完成的航点",dict(stops=[]),record=0)
    if not possible(wm,p,ship):
        return
    if not stops:
        return navigation(ship,p,"add_train_station","设置下一航点",dict(stops=[target]),station=target)
    if stops != [target]:
        raise ValueError("已有其他航线，保留原计划")
    p["depart_tick"] = t
    return navigation(ship,p,"set_schedule_stopped","按已复核的航程出发",dict(paused=False),stopped=False)


def launch_contract(wm,pid="silo-shuttle"):
    """Use the existing ground silo with a new platform identity and separate receipts."""
    if pid not in wm.registry.projects:
        base = wm.registry.projects["silo-1"]
        if base["status"]!="running" or not platform(wm,base):
            raise ValueError("等待确认发射中心")
        p = wm.registry.register(pid,wm.surface,wm.tick,"silo",copy.deepcopy(base["parts"]),
            silo=base["silo"], transport=base.get("transport"), inputs=copy.deepcopy(base["inputs"]),site=base["id"],
            platform=dict(name="faiThink-"+wm.me["name"]+"-"+str(wm.tick)))
        p.update(status="commissioning",started=wm.tick)
    return pid


async def flight(wm,trial=False,*,destination="vulcanus",contract="silo-shuttle"):
    if wm.players or wm.mem.get("shared") or not wm.fresh("world"):
        return
    if not trial and not cleared(wm.done,destination=destination):
        return
    pid = "silo-1" if trial else launch_contract(wm,contract)
    silo = wm.registry.projects.get(pid)
    if not silo:
        raise ValueError("需要已核验的发射井")
    ship = platform(wm,silo)
    if not ship or not ship.get("hub") or not any(d["first"] for d in silo.get("departures",[])):
        return launch(wm,pid=pid)
    key = "orbit-inner-"+str(ship["index"])
    p = wm.registry.projects.get(key)
    if not p:
        if wm.surface!="nauvis" or wm.me.get("remote_view"):
            raise ValueError("需要在新地星发起新任务")
        plan = await shuttle(wm.done,destination)
        if not trial and not cleared(wm.done,plan,destination):
            raise ValueError("飞船方案与已完成往返验收的版本不同")
        p = stage_project(wm,silo,ship,plan)
    if not vessel(wm,p):
        raise ValueError("航行平台已更换")
    if p.get("completed"):
        if trial:
            wm.mem["goal_complete"] = True
        return
    if p.get("started"):
        if wm.me.get("remote_view"):
            return close(wm,p)
        return await sail(wm,p,ship)
    ready, step = supplies(wm,silo,p,ship)
    if not ready:
        return step
    if opened(wm):
        return Step("close_gui",{},dict(kind="gui_closed"),pid,"关闭发射界面")
    return site(wm,p)
