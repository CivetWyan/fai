"""Harvest the map's native crops and confirm the first agricultural unlocks."""
import math

from faiThink.core.registry import contents
from faiThink.planners.orchard import FRUITS, best_grove, remember, site
from faiThink.skills.base import craft, transfer, walk
from faiThink.skills.build import build_list
from faiThink.skills.frontier import explore, harvest
from faiThink.skills.planet_grid import solar

BRUSH = ("stingfrond","cuttlepop","teflilly","sunnycomb","slipstack","funneltrunk","hairyclubnub","lickmaw")
SHELLS = ("small-stomper-shell","medium-stomper-shell","big-stomper-shell")


def forage(wm,amount,pid):
    if wm.stock["spoilage"]<amount:
        return harvest(wm,BRUSH,pid,"采集当地枯枝和腐烂物")


def orchard(wm,item):
    pid = "farm-"+item
    farm = wm.registry.projects.get(pid)
    if not farm:
        if not wm.stock["agricultural-tower"] and not wm.queued["agricultural-tower"]:
            if step := forage(wm,20,pid):
                return False,step
        near = best_grove(wm,item)
        if not near:
            return False,explore(wm,[FRUITS[item]],pid)
        if math.dist(wm.pos,near)>28:
            return False,walk(wm,near,"复核果园边界",project=pid)
        ready,step = solar(wm,near,2,district=pid)
        if not ready:
            return False,step
        source = wm.registry.projects["solar-"+pid+"-1"]["pole"]
        farm = site(wm,item,source)
    if farm["status"]=="running":
        return True,None
    if farm["status"] in ("building","degraded"):
        ready,step = build_list(wm,farm)
        if not ready:
            return False,step
        farm.update(status="commissioning",started=wm.tick)
    tower = wm.at(farm["machine"])
    if not tower:
        return False,walk(wm,farm["machine"],"清点农业塔出货",project=pid)
    if wm.registry.owns(wm.surface,tower) and tower.get("electric_net"):
        output = contents(tower,"output")
        if output[item]:
            farm.update(status="running",first_output=wm.tick,observed=dict(output))
            return True,None
        if output:
            key,n = max(output.items(),key=lambda r:r[1])
            if key!="...":
                return False,transfer(wm,"take",tower,key,n,pid,"清理果园副产物")
        if wm.tick-farm["started"]>18000:
            raise ValueError("农业塔尚无目标果实，核对电源、地块与收获范围")
    return False,None


def opening(wm,trial):
    if wm.surface!="gleba" or not wm.complete or not wm.fresh("view","inv","research"):
        return
    remember(wm)
    if "biochamber" not in wm.done:
        if wm.queued["nutrients-from-spoilage"]:
            return
        if wm.stock["nutrients"]>=10:
            return
        if step := forage(wm,100,"gleba-start"):
            return step
        return craft(wm,"nutrients-from-spoilage",10,"gleba-start","完成营养素科技触发")
    for item in ("yumako","jellynut"):
        ready,step = orchard(wm,item)
        if not ready:
            return step
    wm.local.setdefault("orchard_ready",wm.tick)
    if trial:
        wm.mem["goal_complete"]=True
        return
    from faiThink.skills.agriculture import production
    return production(wm)
