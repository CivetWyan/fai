"""One character and a checked manifest, from an established home silo to a new planet."""
import json
import math
from collections import Counter
from functools import cache

from faiThink.config import ROOT, prototypes
from faiThink.planners.expedition import INNER, cleared
from faiThink.planners.orbit import manifests
from faiThink.skills.flight import records, sail
from faiThink.skills.landing import PAD
from faiThink.skills.orbit import supplies, vessel
from faiThink.skills.parcel import land_pad
from faiThink.skills.passenger import arrange, board, disembark, grounded, onboard
from faiThink.core.registry import contents

HISTORY = ("leg","depart_tick","departed","completed","visits","in_transit","review",
           "reviewed","last_orbit","parcel","parcel_launch","mission")


@cache
def cargo(planet,kind="colony"):
    if planet not in INNER+("aquilo",) or kind not in ("colony","return_silo"):
        raise ValueError("没有登记这份行星物资清单")
    path = ROOT/"knowledge"/(planet+".json")
    if not path.is_file():
        raise ValueError("没有这颗行星的物资清单")
    amounts = json.loads(path.read_text(encoding="utf-8"))[kind]
    if not amounts or any(n<1 or k not in prototypes()["items"] for k,n in amounts.items()):
        raise ValueError("清单物品未收录或数量有误")
    if kind=="colony" and amounts.get(PAD)!=1:
        raise ValueError("首次登陆需要一座接驳站")
    manifests(amounts)
    return amounts


def occupied(bill):
    return sum(math.ceil(n/prototypes()["items"][k]["stack_size"]) for k,n in bill.items())


def return_manifest(planet):
    # The basic kit includes a silo and a passenger rocket. A separate rocket
    # is needed for the science packs, since a passenger travels empty-handed.
    bill = Counter(cargo(planet,"return_silo"))
    for item in prototypes()["recipes"]["rocket-part"]["ingredients"]:
        bill[item["name"]] += 50*item["amount"]
    manifests(bill)
    return dict(bill)


def activate(wm,q,planet,kind="colony"):
    """Archive each round, including its departure and arrival evidence, before reuse."""
    ship = vessel(wm,q)
    if (not ship or not grounded(wm,"nauvis") or not ship.get("paused") or ship.get("speed")
            or ship.get("connection") or ship.get("location")!="nauvis" or
            ship["hub"].get("contents_truncated") or not q.get("completed")
            or not cleared(wm.done,q["plan"],planet)):
        raise ValueError("等待完成已复核路线的往返试航")
    if ([r["location"] for r in q.get("visits",[])]!=[planet,"nauvis"]
            or any(r["stage"]!="arrived" or r["weight"]!=q["plan"]["expected_weight"]
                   for r in q["visits"])):
        raise ValueError("缺少到站凭据")
    kit = return_manifest(planet) if kind=="return_silo" else cargo(planet,kind).copy()
    hub = ship["hub"]
    inventory = contents(hub,"contents")
    if occupied(Counter(kit)-inventory)>hub.get("empty_slots",0):
        raise ValueError("舱位不足，保留飞船自身的生产库存")
    if any(inventory[k]>n for k,n in kit.items()):
        raise ValueError("飞船已存有与物资清单重叠的货物")
    q.setdefault("roundtrips",[]).append({k:q.pop(k) for k in HISTORY if k in q})
    pid = "journey-"+planet+"-"+str(q["index"])+"-"+str(len(q["roundtrips"]))
    q["mission"] = dict(id=pid,kind=kind,planet=planet,created=wm.tick,kit=kit,
                        order=dict(id=q["id"],origin="nauvis",plan=dict(material=kit)))


def last_home(q):
    rounds = q.get("roundtrips") or []
    return bool(rounds and rounds[-1].get("visits") and
                rounds[-1]["visits"][-1].get("location")=="nauvis" and rounds[-1].get("completed"))


def aboard_ready(wm,q,ship):
    m = q.get("mission")
    if not m:
        return True
    if q.get("leg",1)==2:
        if m.get("kind")=="return_silo":
            return bool(m.get("received"))
        p = wm.registry.projects.get(m.get("return_id"))
        export = m.get("export",{})
        return bool(p and p.get("boarded") and onboard(wm,p) and export.get("provisioned")
                    and not ship["hub"].get("contents_truncated")
                    and not Counter(export["plan"]["material"])-contents(ship["hub"],"contents"))
    if m.get("kind")=="return_silo":
        return (m["order"].get("provisioned") and not ship["hub"].get("contents_truncated")
                and not Counter(m["kit"])-contents(ship["hub"],"contents"))
    p = wm.registry.projects.get(m["id"])
    if not p or not p.get("boarded") or not onboard(wm,p):
        return False
    return (not ship["hub"].get("contents_truncated") and
            not Counter(m["kit"])-contents(ship["hub"],"contents"))


def source_on_fulgora(wm,q,ship):
    """Blue circuits also feed the silo. Source them from scrap before the first recycler."""
    m=q["mission"]
    item="processing-unit"
    if (m.get("planet")!="fulgora" or m.get("kind")!="colony" or m["order"].get("provisioned")
            or item not in m["kit"] or ship["hub"].get("contents_truncated") or not grounded(wm,"nauvis")):
        return
    silo=wm.registry.projects[q["silo_id"]]
    receipts=silo.get("departures",[])
    if (contents(ship["hub"],"contents")[item] or any(d.get("tick",0)>=m["created"] and
            item in d["cargo"] for d in receipts)):
        return
    pending=m["order"].get("order")
    if pending and item in pending["cargo"]:
        if len(receipts)!=pending["before"]:
            return
        from faiThink.skills.launch import opened
        row=opened(wm)
        if row.get("pos")!=silo["silo"] or not row.get("silo",{}).get("rocket_ready"):
            return
        loaded=contents(row["silo"],"rocket_cargo")
        if loaded[item] or loaded-Counter(pending["cargo"]):
            return
        if loaded:
            pending["cargo"]=dict(loaded)
        else:
            m["order"].pop("order")
    m.setdefault("local_supply",{})[item]=m["kit"][item]
    m["kit"]=dict(m["kit"])
    m["kit"].pop(item)
    m["order"]["plan"]["material"]=dict(m["kit"])
    wm.mem.pop("shortage",None)


async def go(wm,q):
    """Land only after observed arrival and deceleration, without starting the return leg."""
    m = q["mission"]
    if m.get("complete"):
        return
    planet = m["planet"]
    ship = vessel(wm,q)
    if not ship or wm.me.get("cargo_pod") or not wm.fresh("world","self"):
        return
    if not m["order"].get("provisioned"):
        source_on_fulgora(wm,q,ship)
        silo = wm.registry.projects[q["silo_id"]]
        ready, step = supplies(wm,silo,m["order"],ship)
        if not ready:
            return step
    p,step = arrange(wm,q,planet,m["id"])
    if not p:
        return step
    if not p.get("boarded"):
        if ship["hub"].get("contents_truncated") or Counter(m["kit"])-contents(ship["hub"],"contents"):
            raise ValueError("登船前重新清点物资")
        return board(wm,q,p)
    if not p.get("landed"):
        if not onboard(wm,p):
            raise ValueError("角色未在指定飞船内")
        if not q.get("visits"):
            return await sail(wm,q,ship)
        if q["visits"][-1]["location"]!=planet:
            raise ValueError("登陆目标发生变化")
        return disembark(wm,p)
    if not m.get("grounded") and grounded(wm,planet):
        # The very first frame on a new surface can be high above it in a pod.
        wm.local["base"] = list(wm.pos)
        m["grounded"] = wm.tick
    if not q.get("parcel",{}).get("installed"):
        ready,step = land_pad(wm,q,planet)
        if not ready:
            return step
    if records(ship):
        return await sail(wm,q,ship)
    if not m.get("received"):
        from faiThink.skills.unload import unload
        return unload(wm,q)
    m.setdefault("complete",wm.tick)


async def voyage(wm,planet="vulcanus",trial=True):
    if wm.players or wm.mem.get("shared") or not wm.fresh("world"):
        return
    q = next((r for r in wm.registry.projects.values() if r["kind"]=="orbital" and
              r["plan"]["stage"]=="inner" and r.get("started") and
              r["plan"]["legs"][0]["end"]==planet and (r.get("mission") or r.get("completed"))),None)
    if not q:
        raise ValueError("没有本局已验收的载人航线")
    if not q.get("mission"):
        activate(wm,q,planet)
    step = await go(wm,q)
    if q["mission"].get("complete") and trial:
        wm.mem["goal_complete"] = True
    return step
