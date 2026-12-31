"""Use slack in an existing reserve ore line before opening a third remote mine."""
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.planners.bus_blocks import BELT,Block,tile,turn
from faiThink.planners.branches import foundation,outlets_to_protect,reserve
from faiThink.planners.bus_audit import audit
from faiThink.planners.site_select import Site,spiral
from faiThink.skills.base import DELTAS,direction,part

ORE="iron-ore"
KEY="bus-crossfeed-"+ORE
POLE="small-electric-pole"


def deficit(wm):
    """Do not treat a blackout, a single starved furnace or an idle drill as reserve capacity."""
    from faiThink.plan.feed_repair import deposits
    from faiThink.plan.regional import furnace_capacity
    groups=list(deposits(wm,ORE))
    if len(groups)!=2:
        return
    def rate(rows):
        return min(450,30*sum(e.get("status") in ("working","waiting_for_space_in_destination") for e in rows))
    banks=("bus-iron-plate","bus-second-iron-plate")
    projects=wm.registry.projects
    for idx,key in enumerate(banks):
        bank=projects.get(key,{})
        donor=projects.get(banks[1-idx],{})
        if (bank.get("status")!="running" or donor.get("status")!="running"
                or not any(e.get("status")=="no_minable_resources" for e in groups[idx])
                or not any(e.get("status")=="working" and 0<=wm.tick-e["last"]<=1800 for e in groups[idx])
                or furnace_capacity(bank,"iron-plate")-rate(groups[idx])<90
                or rate(groups[1-idx])-furnace_capacity(donor,"iron-plate")<150):
            continue
        blocked=sum(e.get("status")=="waiting_for_space_in_destination" and 0<=wm.tick-e["last"]<=1800
                    for e in groups[1-idx])
        if blocked<3:
            continue
        hot=[e for e in wm.registry.local(wm.surface) if e["project"]==key
             and e["name"].endswith("-furnace") and 0<=wm.tick-e["last"]<=7200]
        if (len(hot)>=6 and sum(e.get("status")=="no_ingredients" for e in hot)*2>=len(hot)
                and any(e.get("status")=="working" for e in hot)):
            return idx


def crossing(wm,index):
    """Allow a right-angle turn after a single arm at a buried crossing."""
    from faiThink.plan.feed_repair import live_belts
    base=foundation(wm)
    root=wm.registry.projects.get("steam-1",{}).get("pole")
    report=audit([base],root)
    if report["issues"]:
        return
    pure={tile(position(r)) for r,m in zip(base.rows,report["materials"]) if r["item"]==BELT and m==[ORE]}
    sinks={tile(position(r)):r for r in live_belts(wm,ORE,index) if tile(position(r)) in pure}
    if not sinks:
        return
    site=Site(wm)
    site.busy.update(reserve(wm.mem["factory_bus"].get("spares",())))
    site.busy.update(outlets_to_protect(base,[]))
    powered=[position(r) for r in base.rows if r["item"]==POLE
             and wm.registry.owned.get(slot_key(wm.surface,position(r)),{}).get("electric_net")]
    choices=[]
    for p in wm.registry.projects.values():
        if (p.get("reserve_ore")!=ORE or p.get("exhausted")!=1-index or p.get("owner")!="self"
                or p.get("surface")!=wm.surface or p["status"] not in ("installed","running")):
            continue
        for r in p["parts"]:
            src=position(r)
            if r["item"]!=BELT or r.get("material")!=ORE or tile(src) not in pure or not wm.visible(src):
                continue
            e=wm.at(src,BELT)
            if not wm.registry.owns(wm.surface,e) or e.get("dir")!=direction(r["direction"]):
                continue
            dx,dy=DELTAS[r["direction"]]
            for face,(u,v) in DELTAS.items():
                if dx*u+dy*v:
                    continue
                x,y=tile(src)
                arm=part("fast-inserter",src[0]+u,src[1]+v,turn(face,2))
                for flow,(i,j) in DELTAS.items():
                    if u*i+v*j:
                        continue
                    rows=[arm]
                    for n in range(9):
                        dest=x+2*u+n*i,y+2*v+n*j
                        if dest in sinks:
                            if n and sinks[dest]["direction"]!=turn(flow,2):
                                choices.append((n,rows))
                            break
                        if not site.free(dest):
                            break
                        rows.append(part(BELT,dest[0]+.5,dest[1]+.5,flow,material=ORE))
    for _,rows in sorted(choices,key=lambda pair:pair[0]):
        if not site.fits(rows):
            continue
        x,y=position(rows[0])
        if not any(max(abs(x-a),abs(y-b))<=2 for a,b in powered):
            pole=next((q for dx,dy in spiral(2) if any(dist((x+dx,y+dy),a)<=7.5 for a in powered)
                       and site.fits([*rows,q:=part(POLE,x+dx,y+dy)])),None)
            if not pole:
                continue
            rows=[pole,*rows]
        block=Block(KEY[4:],rows)
        if not audit([base,block],root)["issues"]:
            return block


def balance(wm,store):
    """Sample the two banks first. Only place the short link on a clear, current view."""
    from faiThink.skills.district import construct
    from faiThink.plan.district import power_damage
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or wm.mem.get("goal")!="auto" or not bus.get("oil_connected") or wm.mem.get("cargo")
            or wm.mem.get("expedition") or "fast-inserter" not in wm.done or not wm.complete
            or not wm.fresh("inv","view","world") or wm.mode!="normal" or power_damage(wm)
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<36 for e in wm.view.get("enemies",()))):
        return
    p=wm.registry.projects.get(KEY)
    if p:
        if (p.get("balance") and p.get("owner")=="self" and p["status"] in ("planned","building","degraded")
                and p["surface"]==wm.surface):
            bus["current"]=KEY
            return construct(wm,p)
        return
    state=bus.setdefault("iron_balance",{})
    if wm.tick<state.get("next",0):
        return
    state["next"]=wm.tick+300
    index=deficit(wm)
    if index is None:
        state.pop("samples",None)
        return
    # Three distinct live views, even after a controller restart.
    if state.get("view")==wm.view.get("t"):
        return
    state["view"]=wm.view.get("t")
    if state.get("index")!=index or not 0<=wm.tick-state.get("at",-1801)<=1800:
        state.pop("samples",None)
    state.update(at=wm.tick,index=index,samples=state.get("samples",0)+1)
    if state["samples"]<3 or wm.queued:
        return
    state["next"]=wm.tick+1800
    block=crossing(wm,index)
    if not block:
        return
    p=wm.registry.register(KEY,wm.surface,wm.tick,"district",block.rows,district=KEY[4:],
                           transport="belt",label="向缺料冶炼区分流富余铁矿",balance=True,exhausted=index)
    bus["jobs"].append(KEY)
    bus["count"]+=len(block.rows)
    bus["current"]=KEY
    bus.pop("installed",None)
    store.commit(wm.tick,"crossfeed",dict(ore=ORE,exhausted=index,parts=block.rows,fresh=False,balance=True),wm.mem)
    return construct(wm,p)
