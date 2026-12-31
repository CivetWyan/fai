"""Time-bounded physical planning. Send only the surveyed factory, no credentials."""
import asyncio
from dataclasses import asdict
import json
import os
import subprocess
import sys

from faiThink.config import ROOT,settings
from faiThink.core.blackboard import World
from faiThink.planners.bus_blocks import Block
from faiThink.planners.bus_layout import plan


def snapshot(w):
    tech=sorted(w.done)
    # Only carry the evidence of a fresh, private scene, never the
    # player list. Without it the solver treats the factory's own repair
    # ghosts as foreign neighbours and rejects good belt connections.
    private=not w.players and not w.mem.get("shared") and w.fresh("world")
    observed={"world":{"t":w.frames["world"]["t"]}} if private else {}
    return dict(frames={**observed,"self":{"surface":w.surface,"pos":w.pos,"t":w.tick},
                        "view":w.view,"research":{"researched":tech,"researched_count":len(tech)}},
                status=dict(server_tick=w.tick,mirror_tick=w.tick-w.lag),
                memory=dict(projects=w.registry.projects,owned=w.registry.owned,factory_bus=w.mem.get('factory_bus'),
                            power={k:v for k,v in w.mem.get("power",{}).items()
                                   if k in ("capacity_kw","load_kw","network")},
                            surfaces={w.surface:w.local},forbidden=w.mem.get("forbidden",[])),
                distance=w.cfg["social"]["keep_distance"])


def solve(data):
    cfg=settings()
    cfg["social"]["keep_distance"]=data["distance"]
    w=World(cfg,data["memory"])
    w.observe(data["status"],data["frames"])
    if data.get("stage"):
        from faiThink.planners import branches,industry_bus,green_support
        stage=data["stage"]
        if isinstance(stage,dict) and stage.get("regional")=="regional-station":
            from faiThink.planners.regional import station
            blocks,edges=station(w,stage["scans"],stage["target"],stage["source"],
                                 key=stage.get("key","regional-station"))
        elif isinstance(stage,dict) and stage.get("regional")=="laboratory":
            from faiThink.planners.regional import laboratory
            blocks,edges=laboratory(w,stage["scans"],stage["item"])
        elif isinstance(stage,dict) and stage.get("regional")=="silo":
            from faiThink.planners.regional import silo
            blocks,edges=silo(w,stage["scans"])
        elif isinstance(stage,dict) and stage.get("regional")=="smelter":
            from faiThink.planners.nauvis_metals import smelter
            blocks,edges=smelter(w,stage["scans"],stage["target"],stage["source"],stage["item"],
                                 stage=stage.get("key"),starter=bool(stage.get("starter")))
        elif isinstance(stage,dict) and stage.get("regional")=="mine":
            from faiThink.planners.regional import mine_link
            blocks,edges=mine_link(w,stage["scans"],stage["target"],stage["source"],
                                   stage["ore"],stage["index"],stage["key"],shared=stage.get("shared"))
        elif isinstance(stage, dict):
            from faiThink.plan.feed_repair import reroute
            blocks,edges=reroute(w,**stage)
        elif stage in ("circuit-copper-feed","green-copper-feed","processor-iron-feed"):
            from faiThink.planners.circuit_feeds import bypass
            blocks,edges=bypass(w,stage)
        elif stage=="boiler-coal-feed":
            from faiThink.planners.boiler_feed import bypass
            blocks,edges=bypass(w)
        elif stage=="blue-iron-feed":
            from faiThink.planners.blue_iron import bypass
            blocks,edges=bypass(w)
        elif stage=="military-iron-feed":
            from faiThink.planners.flow import bypass
            blocks,edges=bypass(w)
        elif stage in green_support.RECIPES:
            blocks,edges=green_support.bypass(w,stage)
        elif stage in industry_bus.LABELS:
            blocks,edges=industry_bus.expand(w,stage)
        else:
            fn={"station":branches.station,"kiln":branches.metallurgy,"second":branches.supplement,"blue":branches.chemical}[stage]
            blocks,edges=fn(w)
    else:
        blocks,edges=plan(w,variants=4)
    return dict(blocks=[asdict(b) for b in blocks],edges=edges)


async def propose(local,live,folder,timeout=35,*,stage=None):
    from faiThink.reflex.reflex import emergency
    surface=local.surface
    raw=json.dumps(dict(snapshot(local),stage=stage),separators=(",",":")).encode()
    process=await asyncio.create_subprocess_exec(
        sys.executable,"-X","utf8","-m","faiThink.planners.survey_worker",
        cwd=ROOT.parent,creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0,
        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    task=asyncio.create_task(process.communicate(raw))
    try:
        async with asyncio.timeout(timeout):
            while True:
                if (live.mem.get("paused") or not live.alive or live.surface!=surface
                        or (folder/"stop.request").is_file() or emergency(live)):
                    # Do not penalize an otherwise valid site for a raid. The
                    # main loop will re-observe and pick the emergency action.
                    raise InterruptedError("暂停勘察，优先处理现场情况")
                if task.done():
                    break
                await asyncio.wait([task],timeout=.4)
            output,errors=task.result()
            if process.returncode:
                lines=errors.decode("utf8","replace").splitlines()
                reason=lines[-1][:120] if lines else f"规划进程退出，返回码 {process.returncode}"
                raise ValueError("工地规划失败 "+reason)
            result=json.loads(output)
            if result.get("error"):
                raise ValueError(result["error"])
            return [Block(**b) for b in result["blocks"]],result["edges"]
    except TimeoutError:
        raise ValueError(f"当前选址超过 {timeout} 秒，切换勘察位置") from None
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await asyncio.gather(task,return_exceptions=True)
        await process.wait()


if __name__=="__main__":
    try:
        answer=solve(json.load(sys.stdin))
    except ValueError as exc:
        answer=dict(error=str(exc)[:300])
    print(json.dumps(answer,separators=(",",":")))
