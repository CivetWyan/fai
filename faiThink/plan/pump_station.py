"""Shorten an owned buried feed for a powered booster. Keep the downstream guns in place."""
from math import dist
from collections import Counter

from faiThink.core.registry import position,slot_key,contents
from faiThink.planners.pump_station import station,extent,exceeded,OIL,UNDER
from faiThink.skills.base import Step,walk,direction


def request(wm):
    # Read the actual game-reported bounding box. A pressure problem
    # cannot be inferred from the fill level of a single disconnected pipe.
    over=[n["extent"] for n in wm.view.get("fluid_networks",()) if OIL in n.get("fluids",())
          and exceeded(n.get("extent"))]
    if not over:
        return
    for p in wm.registry.projects.values():
        if (p.get("kind")!="flame" or not p.get("mine_spur") or not p.get("on_trunk")
                or p.get("owner")!="self" or p.get("surface")!=wm.surface or p.get("oil")!=OIL
                or p["status"]=="abandoned" or wm.tick<p.get("pump_retry",0)
                or not p.get("source") or any(r["item"]=="pump" for r in p["parts"])):
            continue
        for x,y,a,b in over:
            if any(r["item"]=="flamethrower-turret" and x<=r["x"]<=a and y<=r["y"]<=b
                    and ((a-x>320 and min(a-r["x"],r["x"]-x)<2)
                         or (b-y>320 and min(b-r["y"],r["y"]-y)<2)) for r in p["parts"]):
                return dict(pid=p["id"],started=wm.tick,bounds=[x,y,a,b])


def owned(wm,p,pos,name):
    e=wm.at(pos,name)
    if (e and e.get("unit") and wm.registry.owns(wm.surface,e) and not e.get("summary")
            and not e.get("deconstruct") and not e.get("upgrade_to") and not e.get("force")
            and wm.registry.owned.get(slot_key(wm.surface,pos),{}).get("project")==p["id"]):
        return e


def refit(wm):
    if (wm.mem.get("goal")!="auto" or wm.surface!="nauvis" or wm.players or wm.mem.get("shared")
            or wm.mode!="normal" or not wm.complete or not wm.fresh("view","self","world","inv")
            or wm.local.get("sortie") or wm.me.get("remote_view") or wm.me.get("driving")
            or wm.mem.get("expedition") or wm.mem.get("cargo") or "fluid-handling" not in wm.done
            or any(e[1]=="unit" and dist(e[2:4],wm.pos)<32 for e in wm.view.get("enemies",()))):
        return
    bus=wm.mem.get("factory_bus")
    if not bus:
        return
    order=bus.get("booster_order")
    if not order:
        if wm.tick<bus.get("pump_inspect",0):
            return
        bus["pump_inspect"]=wm.tick+120
        order=request(wm)
        if not order:
            return
        bus["booster_order"]=order
    pid=order["pid"]
    p=wm.registry.projects.get(pid)
    if (not p or p.get("surface")!=wm.surface or p.get("owner")!="self" or p.get("status")=="abandoned"
            or not p.get("source") or not p.get("mine_spur")):
        bus.pop("booster_order",None)
        return
    def postpone():
        p["pump_retry"]=wm.tick+1800
        bus.pop("booster_order",None)
    def action(step):
        if step and 0<=wm.tick-wm.mem.get("failures",{}).get(step.key,{}).get("tick",-900)<600:
            return postpone()
        return step
    old=order.get("cut")
    if not old and not 0<=wm.tick-order["started"]<7200:
        return postpone()
    if not old and "kit" in order:
        from faiThink.skills.logistics_self import supply
        need=Counter(r["item"] for r in order["kit"])
        # The confirmed ground tube being shortened pays for its own
        # replacement. build_list will recheck inventory after pickup.
        need[UNDER]-=1
        ready,step=supply(wm,need,pid)
        if not ready:
            return action(step)
    if dist(wm.pos,p["source"])>12:
        return action(walk(wm,p["source"],"检查超长原油支路，核对隔离泵位置",5,pid))
    if not old:
        design=station(wm,p["parts"],p["source"],installed=True)
        if not design:
            return postpone()
        pos=position(design["old"])
        joint=owned(wm,p,pos,UNDER)
        other=owned(wm,p,design["joint"],UNDER)
        if (not joint or not other or (joint.get("pair") or {}).get("pos")!=design["joint"]
                or (other.get("pair") or {}).get("pos")!=pos or not exceeded(extent(wm,joint))
                or joint.get("dir")!=direction(design["old"]["direction"])):
            return postpone()
        if order.get("kit")!=design["kit"]:
            order.update(design)
            return
        if wm.frames["inv"]["main"].get("free",0)<1:
            return postpone()
        step=Step("pickup",dict(entity=joint["unit"]),dict(kind="absent",name=UNDER,pos=pos),
                  pid,"回收超长原油支线入口，保留原出口并缩短地下段")
        if action(step):
            order["cut"]=joint["unit"]
            return step
        return
    pos=position(order["old"])
    if not p.get("pressure_split"):
        if not wm.visible(pos):
            return
        if wm.at(pos,ghosts=True):
            if not 0<=wm.tick-order["started"]<7200:
                return postpone()
            order.pop("cut",None)
            return
        i=order["index"]
        if p["parts"][i]!=order["old"]:
            return postpone()
        p["parts"][i:i+1]=order["kit"]
        p.get("confirmed",{}).pop(slot_key(wm.surface,pos),None)
        p.update(pressure_split=wm.tick,status="building",check_after=0)
        for k in ("shopping","shopping_left"):
            p.pop(k,None)
    from faiThink.skills.build import build_list
    ready,step=build_list(wm,dict(p,parts=order["kit"]))
    if not ready:
        if wm.tick-p["pressure_split"]>5400:
            return postpone()
        return action(step)
    pump,mouth=order["kit"][:2]
    e=owned(wm,p,position(pump),"pump")
    out=owned(wm,p,position(mouth),UNDER)
    entry=owned(wm,p,position(p["parts"][order["index"]-1]),"pipe")
    if (e and e.get("electric_net") and e.get("status") not in ("no_power","not_connected_to_electric_network")
            and e.get("dir")==direction(pump["direction"])
            and entry and out and (out.get("pair") or {}).get("pos")==order["joint"] and contents(out,"fluid")[OIL]>0
            and extent(wm,entry) and extent(wm,out) and not exceeded(extent(wm,entry))
            and not exceeded(extent(wm,out))):
        p["pump_online"]=dict(tick=wm.tick,upstream=extent(wm,entry),downstream=extent(wm,out))
        bus.pop("booster_order",None)
    elif wm.tick-p["pressure_split"]>5400:
        postpone()
