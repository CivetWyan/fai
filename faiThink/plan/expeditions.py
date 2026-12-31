"""Two-platform expeditions. A supply ship proves the return path before the player leaves."""
from collections import Counter

from faiThink.core.registry import contents
from faiThink.plan.milestones import record
from faiThink.planners.expedition import cleared, shuttle
from faiThink.skills.flight import flight, records, sail
from faiThink.skills.homecoming import return_trip
from faiThink.skills.orbit import supplies, vessel
from faiThink.skills.passenger import grounded
from faiThink.skills.unload import unload
from faiThink.skills.voyage import HISTORY, activate, cargo, go, source_on_fulgora

LANDINGS = {"vulcanus":"M6.1","fulgora":"M6.2","gleba":"M6.3"}
CONTRACTS = {"crew":"silo-shuttle","freight":"silo-freight"}


def pending(wm):
    """Keep a chosen first destination, then leave the perishable cargo for last."""
    history=wm.mem.get("expeditions",{})
    current=wm.mem.get("expedition",{}).get("planet") or wm.mem.get("destination")
    order=dict.fromkeys((current,"fulgora","vulcanus","gleba"))
    return [p for p in order if p in LANDINGS and not history.get(p,{}).get("home")]


def plan_next(wm):
    todo=pending(wm)
    if todo and todo[0]==wm.mem.get("destination"):
        todo=todo[:1]
    return next((p for p in todo if cleared(wm.done,destination=p)),None)


def isolated(wm):
    """The inventory must stay stable during passenger and freight handovers."""
    return (wm.mem.get("expedition") or {}).get("stage") in ("passenger","landing","collect","return")


def find(wm,contract):
    return next((p for p in wm.registry.projects.values() if p["kind"]=="orbital"
                 and p["plan"]["stage"]=="inner" and p.get("silo_id")==contract),None)


async def prepare(wm,planet,contract):
    q = find(wm,contract)
    if q and q.get("completed"):
        ship=vessel(wm,q)
        if not ship:
            raise ValueError("等待核实试航平台")
        if records(ship):
            return None,await sail(wm,q,ship)
    if q and q["plan"]["legs"][0]["end"]!=planet:
        # Keep the original physical ship. A new route still gets its own
        # uncrewed commissioning trip and its own set of arrival receipts.
        ship = vessel(wm,q)
        if (not ship or not q.get("completed") or not ship.get("paused") or records(ship)
                or not grounded(wm,"nauvis") or ship.get("location")!="nauvis"):
            raise ValueError("旧航次未安全结束")
        plan = await shuttle(wm.done,planet)
        if (not cleared(wm.done,plan,planet) or any(q["plan"][k]!=plan[k]
                for k in ("source_hash","material","rows","expected_weight"))):
            raise ValueError("新航线要求不同的船体")
        q.setdefault("roundtrips",[]).append({k:q.pop(k) for k in HISTORY if k in q})
        q["plan"] = plan
    if not q or not q.get("completed"):
        return None,await flight(wm,destination=planet,contract=contract)
    return q,None


async def deliver(wm,q):
    m,ship = q["mission"],vessel(wm,q)
    if not ship:
        raise ValueError("无法确认返航原料船")
    if not m["order"].get("provisioned"):
        ready,step = supplies(wm,wm.registry.projects[q["silo_id"]],m["order"],ship)
        if not ready:
            return step
    if not q.get("visits") or records(ship):
        return await sail(wm,q,ship)
    if (not ship.get("paused") or ship.get("speed") or ship.get("connection") or
            ship.get("location")!=m["planet"] or ship["hub"].get("contents_truncated")
            or Counter(m["kit"])-contents(ship["hub"],"contents")):
        raise ValueError("未核实原料船到站和完整货物")
    m.setdefault("waiting",wm.tick)


async def advance(wm,store,destination=None):
    if wm.players or wm.mem.get("shared") or not wm.fresh("self","world"):
        return
    state = wm.mem.get("expedition")
    if destination and state and state["planet"]!=destination:
        raise ValueError("已有前往其他行星的远征，保留原航线")
    if not state:
        planet = destination or plan_next(wm)
        if not planet or not grounded(wm,"nauvis"):
            return
        if not cleared(wm.done,destination=planet) or planet not in LANDINGS:
            raise ValueError("航线或科技未通过往返核对")
        if "landing-"+planet in wm.registry.projects:
            raise ValueError("目标星球已有接驳站，不能按首次登陆重复派送")
        cargo(planet)
        contracts = dict(CONTRACTS)
        # A first-flight trial uses the first silo's own name. A science
        # platform is not an eligible substitute for a returning shuttle.
        existing = find(wm,"silo-1")
        if existing and existing.get("completed") and not find(wm,contracts["crew"]):
            contracts["crew"] = "silo-1"
        if not destination:
            wm.mem["destination"]=planet
        state = wm.mem["expedition"] = dict(planet=planet,stage="prepare",started=wm.tick,
                                           contracts=contracts)
    planet = state["planet"]
    if state["stage"]=="prepare":
        for role,contract in state.get("contracts",CONTRACTS).items():
            if role in state:
                continue
            q,step = await prepare(wm,planet,contract)
            if not q:
                return step
            state[role] = q["id"]
        state["stage"] = "freight"
    crew,freight = [wm.registry.projects[state[k]] for k in CONTRACTS]
    if crew["index"]==freight["index"]:
        raise ValueError("两份清单不能占用同一平台")
    if state["stage"]=="freight":
        if not freight.get("mission"):
            activate(wm,freight,planet,"return_silo")
        if not freight["mission"].get("waiting"):
            return await deliver(wm,freight)
        if not crew.get("mission"):
            activate(wm,crew,planet)
        order,ship = crew["mission"]["order"],vessel(wm,crew)
        if not ship:
            raise ValueError("无法确认载人船")
        source_on_fulgora(wm,crew,ship)
        ready,step = supplies(wm,wm.registry.projects[crew["silo_id"]],order,ship)
        if not ready:
            return step
        if wm.mem.get("cargo") or wm.queued:
            return
        if step := await deliver(wm,freight):
            return step
        state["stage"] = "passenger"
    if state["stage"] in ("passenger","landing"):
        if not crew["mission"].get("complete"):
            return await go(wm,crew)
        state.update(stage="outpost",landed=wm.tick)
        wm.mem.setdefault("landings",{})[planet]=dict(tick=wm.tick,mission=crew["mission"]["id"],
                                                       platform=crew["index"])
    if state["stage"]=="outpost":
        if not grounded(wm,planet):
            return
        if destination:
            if not freight["mission"].get("waiting") or not crew["mission"].get("received"):
                raise ValueError("尚未核实两船到站与登陆物资")
            wm.mem["goal_complete"] = True
            return
        milestone = LANDINGS[planet]
        if milestone not in wm.mem["finished"] and not record(wm,store,milestone):
            return
        state["stage"] = "collect"
    if state["stage"]=="collect":
        if not freight["mission"].get("received"):
            freight.setdefault("parcel",dict(crew["parcel"]))
            return unload(wm,freight)
        state["stage"] = "return"
    if state["stage"]=="return":
        if not crew["mission"].get("returned"):
            return await return_trip(wm,crew)
        state["stage"] = "recover"
    if state["stage"]=="recover":
        ship = vessel(wm,freight)
        if not ship:
            raise ValueError("无法复核返航原料船")
        if not freight.get("completed") or records(ship):
            return await sail(wm,freight,ship)
        if ship.get("location")!="nauvis" or ship.get("connection") or not ship.get("paused") or ship.get("speed"):
            raise ValueError("等待原料船返航停稳")
        freight["mission"].setdefault("returned",wm.tick)
        state.update(home=wm.tick,stage="complete")
        wm.mem.setdefault("expeditions",{})[planet] = wm.mem.pop("expedition")
        if not destination:
            wm.mem.pop("destination",None)
            if todo:=pending(wm):
                wm.mem["destination"]=todo[0]
            store.commit(wm.tick,"expedition_home",dict(planet=planet),wm.mem)
