"""Stage loaded cover ahead of exposed launch workshops, including sites under repair."""
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.planners import defense
from faiThink.planners.site_select import Site
from faiThink.skills.base import part
from faiThink.skills.military import MAGAZINES,TOWER,reserve,rounds


def sites(wm,bus):
    from faiThink.plan.space_program import WORKS,LAB_WORKS
    from faiThink.planners.industry_bus import CPU_GREEN
    eligible={CPU_GREEN,*(k for k,_ in (*WORKS,*LAB_WORKS))}
    for key in bus["stages"]:
        if key not in eligible:
            continue
        p=wm.registry.projects.get("bus-"+key)
        if (not p or p.get("surface")!=wm.surface or p.get("owner")!="self"
                or p.get("transport")!="belt" or p.get("kind")!="belt-line"
                or p.get("status") not in ("building","planned","degraded","installed","running")
                or p["id"] not in bus["jobs"] or not p.get("confirmed")):
            continue
        machines=[position(r) for r in p["parts"] if r["item"] in
                  ("oil-refinery","chemical-plant","assembling-machine-2","assembling-machine-3")]
        if not machines:
            continue
        q=[sum(a)/len(machines) for a in zip(*machines)]
        d=dist(q,wm.local["base"])
        if not 80<=d<=165 or dist(wm.pos,q)>68 or not wm.visible(q):
            continue
        lost=[name for k,name in p["confirmed"].items() if k not in wm.registry.owned]
        damaged=len(lost)>=8 or any(name in ("oil-refinery","chemical-plant","assembling-machine-2",
                                             "assembling-machine-3") for name in lost)
        if not damaged and p.get("installed") and p.get("produced_tick"):
            # A restored machine still needs the guns that were destroyed
            # beside it. Replace a paid post while passing the site.
            post=wm.registry.projects.get("guard-workshop-"+p["id"],{})
            if (not wm.stock[TOWER] or dist(wm.pos,q)>36 or not any(
                    k not in wm.registry.owned and name==TOWER for k,name in post.get("confirmed",{}).items())):
                continue
        yield p,q,d,damaged


def shielded_receipt(wm,bus):
    """A minor hit on a fuelled forward battery may leave its rear pickup safe."""
    from faiThink.planners.firewall import axis,armed,TURRET
    from faiThink.planners.industry_bus import FLOOR
    pid="bus-"+FLOOR
    launch=wm.registry.projects.get("silo-1",{})
    order=launch.get("packing",{})
    if (wm.surface!="nauvis" or wm.mode!="normal" or wm.mem.get("goal")!="auto"
            or wm.players or wm.mem.get("shared") or wm.me.get("remote_view") or wm.me.get("driving")
            or not wm.complete or not wm.fresh("self","inv","view","world")
            or wm.me.get("health",0)<.96*wm.me.get("max_health",250) or not launch.get("departures")
            or set(order.get("remaining",{}))!={FLOOR}
            or order.get("stamp",{}).get("before")!=len(launch["departures"])):
        return False
    projects=wm.registry.projects
    line=projects.get("flame-"+pid,{})
    pickup=projects.get("bus-pickup-"+FLOOR,{})
    box=pickup.get("bins",{}).get(FLOOR,{}).get("pos")
    if (not box or not wm.visible(box) or dist(wm.pos,box)>63 or line.get("workshop_spur")!=pid
            or any(p.get("owner")!="self" or p.get("surface")!=wm.surface
                   or p.get("status") not in ("running","installed") for p in (line,pickup))
            or not line.get("oil") or not (basis:=axis(line)) or not armed(wm,line)):
        return False
    center,(u,v)=basis
    def behind(q):
        return (center[0]-q[0])*u+(center[1]-q[1])*v>=6
    if (not behind(box) or not behind(wm.pos) or any(e[1] in ("unit","turret") and
            (dist(e[2:4],wm.pos)<47 or dist(e[2:4],box)<30) for e in wm.view.get("enemies",()))):
        return False
    hits=[a for a in wm.local.get("attacks",()) if 0<=wm.tick-a["tick"]<1200
          and dist(wm.pos,a.get("pos") or wm.pos)<55]
    live=[position(r) for r in line["parts"] if r["item"]==TURRET and
          (row:=wm.at(position(r),TURRET)) and row.get("health",1400)>=.85*row.get("max_health",1400)]
    if (len(live)<2 or not hits or any(h.get("name")!=TURRET or h.get("lost")
            or h.get("pos") not in live or wm.tick-h["tick"]<120 for h in hits)
            or max(h["tick"] for h in hits)<wm.mem.get("under_attack",0)):
        return False
    return sum(dist(g["pos"],box)<15 and rounds(g)>=8 and 0<=wm.tick-g.get("last",-180)<180
               for g in wm.registry.local(wm.surface,TOWER))>=2


def sheltered(wm,bus):
    """Verify local protection on the factory side of a nearby stationary group."""
    if (wm.mode!="normal" or not wm.fresh("self","inv","view","world") or not wm.complete
            or wm.me.get("health",0)<.9*wm.me.get("max_health",250)
            or (wm.tick-wm.mem.get("under_attack",-1800)<1800
                and not any(a["tick"]>=wm.mem["under_attack"] and a.get("pos")
                            for a in wm.local.get("attacks",())))
            or any(0<=wm.tick-a["tick"]<1800 and dist(wm.pos,a.get("pos") or wm.pos)<55
                   for a in wm.local.get("attacks",()))):
        return False
    near=[e[2:4] for e in wm.view.get("enemies",()) if dist(wm.pos,e[2:4])<48]
    if not near or any(dist(wm.pos,q)<27 for q in near):
        return False
    for k in bus.get("stages",()):
        line=wm.registry.projects.get("bus-"+k,{})
        if (not line.get("robot_done") or not line.get("installed") or line.get("surface")!=wm.surface
                or line.get("owner")!="self" or line.get("status")=="abandoned" or not line.get("bbox")):
            continue
        centre=[(a+b)/2 for a,b in zip(*line["bbox"])]
        if dist(centre,wm.pos)>19 or any(dist(centre,q)<33 for q in near):
            continue
        guards=[g for g in wm.registry.local(wm.surface,TOWER) if dist(g["pos"],centre)<19
                and dist(g["pos"],wm.pos)<19 and 0<=wm.tick-g.get("last",-180)<180 and rounds(g)>=8
                and all(dist(g["pos"],q)>=24 for q in near)]
        if len(guards)>=2:
            return True
    return False


def protect(wm):
    bus=wm.mem.get("factory_bus",{})
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or not bus.get("oil_connected")
            or "blue" not in bus.get("stages",{}) or wm.players or wm.mem.get("shared")
            or wm.me.get("remote_view") or wm.mem.get("cargo") or wm.mem.get("expedition")
            or wm.local.get("sortie") or wm.local.get("staging_raid") or wm.mode!="normal"
            or not wm.complete or not wm.fresh("world","view","self","inv") or "gun-turret" not in wm.done
            or wm.queued and not wm.queued[TOWER] or sum(reserve(wm,k) for k in MAGAZINES)<32
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<40 for e in wm.view.get("enemies",()))):
        return
    from faiThink.plan.district import power_damage
    from faiThink.plan.economy import hand_bill
    if power_damage(wm):
        return
    paid=wm.stock[TOWER] or wm.queued[TOWER]
    active=wm.mem.get("active_job",{}).get("name")=="workshop-guard"
    if not active and (wm.queued or wm.local.get("sector_order") and paid):
        return
    for line,q,d,damaged in sorted(sites(wm,bus),key=lambda s:(not s[3],dist(wm.pos,s[1]))):
        pid="guard-workshop-"+line["id"]
        p=wm.registry.projects.get(pid)
        if (p and (p.get("owner")!="self" or p["surface"]!=wm.surface or p["kind"]!="defense")
                or any(dist(q,n["pos"])<55 for n in wm.local.get("nests",{}).values())
                or any(e[1]=="unit" and dist(q,e[2:4])<38 for e in wm.view.get("enemies",()))):
            continue
        guns=[g for g in wm.registry.local(wm.surface,TOWER) if dist(g["pos"],q)<15]
        lasers=sum(g.get("status")=="working" and dist(g["pos"],q)<21
                   for g in wm.registry.local(wm.surface,"laser-turret"))
        if len(guns)+lasers>=2 or any(rounds(g)<5 for g in guns):
            continue
        if not paid:
            # Leave the last plates for a replacement belt or repair kit.
            bill=hand_bill({TOWER:1,"iron-plate":20 if damaged and not guns else 45},wm.stock,wm.done)
            if bill.locked or bill.missing:
                continue
        if not p or all(slot_key(wm.surface,position(r)) in wm.registry.owned for r in p["parts"]):
            if p and len(p["parts"])>=2:
                continue
            if wm.local.get("post_retry",{}).get(pid,0)>wm.tick:
                continue
            u,v=[(x-y)/d for x,y in zip(q,wm.local["base"])]
            offset=4 if guns else -3
            near=[q[0]+7*u-offset*v,q[1]+7*v+offset*u]
            rows=Site(wm).locate([part(TOWER,0,0)],near,radius=5,land_only=False)
            if not rows or dist(q,position(rows[0]))>=15:
                wm.local.setdefault("post_retry",{})[pid]=wm.tick+3600
                continue
            if p:
                p["parts"].extend(rows)
                p["status"]="building"
            else:
                p=wm.registry.register(pid,wm.surface,wm.tick,"defense",rows,protects=line["id"])
        step=defense.service(wm,p)
        if step and (step.name in ("place","move_items","insert") or
                     step.name=="craft" and step.args.get("recipe")==TOWER or
                     paid and step.name=="walk_to" and dist(step.expect["pos"],q)<dist(wm.pos,q)):
            return step
