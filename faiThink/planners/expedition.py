"""Freeze an actual, technology-compatible faiBuild plan for an inner round trip."""
import asyncio
import json
from collections import Counter

from faiThink.config import ROOT
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.orbit import FLOOR, HUB, decode, stage

INNER = ("vulcanus","fulgora","gleba")
PROFILE = json.loads((ROOT/"knowledge"/"inner_flight.json").read_text(encoding="utf-8"))
STARTER = "space-platform-starter-pack"
SUPPLIES = {"repair-pack": 40, "firearm-magazine": 600}


# This smaller research set generates the same audited hull. An actual round
# trip with this vessel and two arrival receipts is still required by voyage.
FULGORA_TECH = (
    "rocket-silo",
    "construction-robotics",
    "solar-energy",
    "electric-energy-accumulators",
    "electric-energy-distribution-1",
    "logistics-2",
    "lamp",
    "circuit-network",
    "advanced-combinators",
    "efficiency-module-2",
    "space-science-pack",
    "space-platform-thruster",
    "planet-discovery-fulgora",
    "logistic-system",
    "fast-inserter",
    "gun-turret",
    "repair-pack",
)


def flight_research(destination):
    if destination not in INNER:
        raise ValueError("起步飞船仅用于内行星")
    return tuple("planet-discovery-"+destination if t=="planet-discovery-fulgora" else t
                 for t in FULGORA_TECH)


def route_ready(known,destination):
    if destination not in INNER or "planet-discovery-"+destination not in known:
        return False
    if set(PROFILE["technologies"])<=set(known):
        return True
    from faiThink.plan.research_planner import order_for
    return not order_for(flight_research(destination),set(known))


def cleared(known, plan=None, destination="vulcanus"):
    """The unmodified campaign uses only a configuration with real round-trip evidence."""
    if not route_ready(known,destination):
        return False
    route = next((r for r in PROFILE["rounds"] if r["stops"]==["nauvis",destination,"nauvis"]),None)
    if not route:
        return False
    if plan is None:
        return True
    if (plan.get("source_hash")!=PROFILE["source_hash"] or
            plan.get("expected_weight")!=PROFILE["expected_weight"] or
            plan["goal"].get("template")!=PROFILE["template"] or
            len(plan.get("legs",[]))!=2):
        return False
    return all((leg["start"],leg["end"])==(route["stops"][i],route["stops"][i+1]) and
               leg["km"]==route["distance"] and not leg["partial"] for i,leg in enumerate(plan["legs"]))


def target(tech, destination):
    if destination not in INNER:
        raise ValueError("起步飞船仅用于内行星")
    return dict(kind="flight",mission="inner",start="nauvis",end=destination,round_trip=True,
                template=PROFILE["template"], navigation_trial=True,researched=sorted(tech),mode="mixed",
                include_blueprint=True)


async def shuttle(tech, destination="vulcanus"):
    goal = target(tech,destination)
    return await assemble(tech,goal,"inner",SUPPLIES)


async def assemble(tech,goal,kind,stock):
    destination=goal["end"]
    discovery=("stellar-discovery-" if destination=="solar-system-edge" else "planet-discovery-")+destination
    if discovery not in tech:
        raise ValueError("未解锁目的地 "+discovery)
    plan = await FaiBuild().plan(dict(goal,output="full"))
    if (plan.get("status") == "blocked" or not plan.get("validation",{}).get("ok") or
            not plan.get("blueprint") or not plan.get("blueprint_sha256")):
        issues = plan.get("validation",{}).get("issues",[])
        failure = next((r for r in issues if r.get("level")=="error"),{})
        raise ValueError(str(failure.get("required") or failure.get("message") or plan.get("error") or "未确定飞船"))
    bp = decode(plan["blueprint"])
    hubs = [e for e in bp["entities"] if e["name"] == HUB]
    if (len(hubs)!=1 or hubs[0]["position"] != {"x":0,"y":0} or bp.get("schedules")
            or hubs[0].get("request_filters") or hubs[0].get("request_missing_construction_materials")):
        raise ValueError("船体含有未确认的枢纽设置或航线")
    draft = stage(bp,kind,plan["blueprint_sha256"])
    bill = Counter(draft["material"])
    for row in bp["entities"]:
        for spec in row.get("items",[]):
            if spec["id"].get("quality","normal") != "normal":
                raise ValueError("未知插件品质")
            bill[spec["id"]["name"]] += sum(r.get("count",1) for r in spec["items"]["in_inventory"])
    wanted = Counter({d["item"]:d["count"] for d in plan["manifest"]})
    wanted.pop(STARTER)
    wanted[FLOOR] += 10  # stock of the new hub is counted at dispatch
    if bill != wanted or not plan["migration"].get("navigation",{}).get("retained_feedback"):
        raise ValueError("船体施工量或航点计时器与原计划不一致")
    draft.update(material=dict(bill+Counter(stock)),goal=goal,legs=plan["route"]["legs"],
                 expected_weight=plan["starter"]["weight_kg"],request_hash=plan["request_sha256"])
    return draft


async def inspect_leg(wm, p, leg, minimum=PROFILE["minimum"], reserve=None):
    """Revalidate the frozen design and the latest hub, hull and per-thruster observations."""
    plan = p["plan"]
    result = await asyncio.to_thread(FaiBuild()._call,"commission","design",plan["goal"],
                  wm.frames["world"],platform=p["index"],leg=leg,expected_blueprint=plan["source_hash"],
                  now_tick=wm.tick,minimum_propellant=minimum,reserve=reserve)
    return {k:result[k] for k in ("leg","stage","action","arrived","trial_only","original_sha256",
                                  "segment","missing","progress","endurance","findings")}
