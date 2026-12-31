"""Resume an explicitly cloned preflight T2 game on a separate loopback port."""
import argparse
import asyncio
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))

from faiThink.core.store import Store, latest, save_base, save_dir
from faiThink.io.faido import FaiDo
from faiThink.planners.expedition import shuttle
from faiThink.tests.ingame.server import PREFLIGHT, PROFILES


async def prepare(profile="crossing"):
    original = dict(host="127.0.0.1",port=34228,name="ThinkShip",ctl=47928)
    port = PROFILES[profile][0]
    target = dict(original,port=port,ctl=port+13700)
    if (save_base(target)/"latest.json").exists():
        raise SystemExit("replay checkpoint already exists")
    path = latest(save_base(original))/"world.sqlite"
    with sqlite3.connect(path.as_uri()+"?mode=ro",uri=True) as src:
        old = json.loads(src.execute("SELECT data FROM snapshot WHERE id=1").fetchone()[0])
    vessel = old["projects"]["orbit-inner-1"]
    silo = old["projects"][vessel["silo_id"]]
    client = FaiDo(target)
    st = await client.ensure_running()
    for _ in range(60):
        obs = await client.state("self","world")
        if obs.get("self") and (obs.get("world") or {}).get("platforms"):
            break
        await asyncio.sleep(.5)
    else:
        raise SystemExit("no platform observation at the preflight checkpoint")
    st = await client.ensure_running()
    ship = next(e for e in obs["world"]["platforms"] if e["index"]==vessel["index"])
    t = st["server_tick"]
    if not (vessel["started"]<t and obs["self"]["physical_surface"]=="nauvis" and
            ship["name"]==silo["platform"]["name"] and ship["surface"]==vessel["surface"]
            and ship["hub"]["unit"]==vessel["hub"] and ship["weight"]==vessel["plan"]["expected_weight"]
            and ship.get("paused") and not ship.get("schedule") and ship.get("location")=="nauvis"
            and not ship["drive"]["ghosts"] and not ship["drive"]["damaged"]):
        raise SystemExit("preflight identities no longer match")
    for key in ("leg","review","reviewed","last_orbit","depart_tick","departed","visits","completed","in_transit"):
        vessel.pop(key,None)
    destination = PREFLIGHT[profile]
    if destination!=vessel["plan"]["legs"][0]["end"]:
        tech = set(vessel["plan"]["goal"]["researched"])
        tech.add("planet-discovery-"+destination)
        plan = await shuttle(tech,destination)
        if any(plan[k]!=vessel["plan"][k] for k in ("source_hash","expected_weight","rows","material")):
            raise SystemExit("the new destination changed the physical design")
        vessel["plan"] = plan
    projects = {p["id"]:p for p in (silo,vessel)}
    # Import construction receipts only. The voyage, onboard stocks, research,
    # counters, and position must be observed again on the separate test server.
    owned = {k:dict(r,last=r["first"]) for k,r in old["owned"].items()
             if r["project"] in projects and r["first"]<=t}
    memory = dict(tick=t,projects=projects,owned=owned,shared=False,goal="flight",goal_complete=False)
    with Store(save_dir(target,t)) as store:
        store.commit(t,"T2_preflight_copy",dict(origin=original["port"],unit=vessel["hub"]),memory)
    print("preflight copy",t,ship["name"],ship["weight"],len(owned))


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("profile",choices=PREFLIGHT,default="crossing",nargs="?")
    asyncio.run(prepare(parser.parse_args().profile))
