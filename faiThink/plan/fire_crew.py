"""Bundle an oil-front repair from known stocks, with bounded time away from factory work."""
from collections import Counter
from math import dist

from faiThink.config import prototypes
from faiThink.core.registry import contents,position,slot_key
from faiThink.planners.firewall import axis
from faiThink.planners.flame import TURRET,service
from faiThink.plan.economy import hand_bill
from faiThink.skills.base import craft,transfer,walk


def damaged(wm,lines):
    for p in lines:
        if (p.get("owner")!="self" or p.get("oil_span") or not p.get("installed")
                or p["status"] not in ("building","degraded","installed")
                or p.get("check_after",0)>wm.tick or not (basis:=axis(p))):
            continue
        center,face=basis
        missing=Counter(r["item"] for r in p["parts"]
                        if slot_key(wm.surface,position(r)) not in wm.registry.owned)
        if (dist(center,wm.local["base"])>165 or missing.total()>24
                or set(missing)-{TURRET,"pipe","pipe-to-ground"}):
            continue
        hits=[h for h in wm.local.get("breaches",()) if 0<=wm.tick-h["tick"]<72000 and dist(center,h["pos"])<35]
        score=max((min(h.get("lost",0),30)+min(h.get("waves",0)*3,24)
                   +15*(wm.tick-h["tick"]<12600) for h in hits),default=0)
        count=sum(r["item"]==TURRET for r in p["parts"])
        cost=dist(wm.pos,center)-score*2-45*(missing[TURRET]==count)
        yield cost,p,center,missing


def breached(wm,entry):
    """Reopen the oil-fed perimeter before replacing factories in a repeat breach."""
    _,p,center,missing=entry
    if (not missing[TURRET] or p.get("surface")!=wm.surface
            or wm.tick<wm.mem["factory_bus"].get("front_break",0)):
        return False
    guns=sum(r["item"]==TURRET for r in p["parts"])
    turn=wm.mem["factory_bus"].get("front_repair") or {}
    if turn.get("site")==p["id"] and turn.get("breached") and 0<=wm.tick-turn["start"]<8400:
        return True
    return bool(guns>=2 and missing[TURRET]==guns and
                any(h.get("lost",0)>=5 and h.get("waves",0)>=2 and 0<=wm.tick-h["tick"]<54000
                    and dist(h["pos"],center)<36 for h in wm.local.get("breaches",())))


def urgent(wm,lines):
    if not wm.mem.get("factory_bus") or wm.mem.get("goal")!="auto" or wm.surface!="nauvis":
        return False
    target=(wm.mem["factory_bus"].get("front_repair") or {}).get("site")
    return any((not target or target==entry[1]["id"]) and breached(wm,entry)
               for entry in damaged(wm,lines))


def stock(wm,p,missing,total):
    """One trip can provision several threatened fronts. Never wait by an empty bin."""
    count=max(0,min(6,total)-wm.stock[TURRET])
    goal=max(0,min(2,missing[TURRET])-wm.stock[TURRET])
    pipes=missing["pipe"]+10*((missing["pipe-to-ground"]+1)//2)
    bins=(("defense-engines","engine-unit",5*goal,max(count*5,20)),
          ("defense-engines","pipe",pipes+10*goal,120),
          ("bus-pickup-regional-steel-plate","steel-plate",30*goal,max(count*30,120)),
          ("bus-metals","steel-plate",30*goal,max(count*30,120)))
    choices=[]
    for key,item,need,n in bins:
        depot=wm.registry.projects.get(key,{})
        pos=depot.get("bins",{}).get(item,{}).get("pos")
        have=wm.stock[item]
        if (not pos or have>=need or depot.get("owner")!="self" or depot.get("transport")!="belt"
                or depot.get("surface")!=wm.surface or depot.get("status") not in ("running","installed")):
            continue
        saved=wm.registry.owned.get(slot_key(wm.surface,pos))
        if not saved or saved["project"]!=key:
            continue
        row=wm.at(pos) if wm.visible(pos) else saved
        if (not row or wm.visible(pos) and (not wm.registry.owns(wm.surface,row) or row["type"]!="container")
                or not wm.visible(pos) and not 0<=wm.tick-saved["last"]<36000):
            continue
        stack=prototypes()["items"][item]["stack_size"]
        qty=min(((n-have+stack-1)//stack)*stack,contents(row)[item])
        if qty>=max(1,min(need-have,5 if item=="engine-unit" else 30)):
            choices.append((dist(pos,wm.pos),item,pos,qty))
    if choices:
        _,item,pos,n=min(choices)
        if not wm.visible(pos):
            return walk(wm,pos,"备齐受袭防线的喷火炮塔和输油管材料",4,p["id"])
        return transfer(wm,"take",wm.at(pos),item,n,p["id"],"成批补充喷火防线建材 "+item)


def first_gun(wm,lines):
    """Restore one gun before resupplying the pair on a completely exposed line."""
    from faiThink.plan.progress import safe_shift,survey_in_progress
    bus=wm.mem["factory_bus"]
    if (not wm.stock[TURRET] or wm.mem.get("goal")!="auto" or wm.me.get("cursor")
            or wm.mem.get("flame_infill") or wm.frames.get("inv",{}).get("opened")
            or wm.me.get("health",0)<.9*wm.me.get("max_health",250)
            or survey_in_progress(bus) or not safe_shift(wm,bus,transit=True)):
        return
    for _,p,center,missing in sorted(damaged(wm,lines),key=lambda entry:entry[0]):
        guns=[r for r in p["parts"] if r["item"]==TURRET]
        if (len(guns)<2 or missing[TURRET]!=len(guns) or missing.total()!=len(guns)
                or p.get("surface")!=wm.surface or dist(wm.pos,center)>150
                or not all(p.get("confirmed",{}).get(slot_key(wm.surface,position(r)))==TURRET for r in guns)
                or any(e[1] in ("unit","turret") and dist(center,e[2:4])<40
                       for e in wm.view.get("enemies",()))):
            continue
        age=wm.tick-p.get("cover_visit",-9000)
        if 3000<=age<9000:
            continue
        if age>=9000:
            p["cover_visit"]=wm.tick
        return service(wm,p)


def delivery(wm):
    """Keep one paid gun with its original work order for a bounded journey."""
    bus=wm.mem.get("factory_bus",{})
    order=bus.get("turret_delivery")
    if not order:
        return
    p=wm.registry.projects.get(order["site"])
    if (not 0<=wm.tick-order["at"]<4200 or not p or p["status"] not in ("building","planned","degraded","installed")
            or p.get("owner")!="self" or p.get("surface")!="nauvis" or wm.tick<p.get("check_after",0)
            or wm.tick<wm.mem.get("deferred",{}).get(order["job"],0)
            or not any(r["item"]==TURRET and slot_key("nauvis",position(r)) not in wm.registry.owned
                       for r in p["parts"])):
        bus.pop("turret_delivery",None)
        return
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.me.get("remote_view") or wm.me.get("cursor") or wm.mem.get("expedition") or wm.mem.get("cargo")
            or wm.local.get("sortie") or wm.local.get("staging_raid") or not wm.complete
            or not wm.fresh("view","self","inv","world") or wm.me.get("health",0)<200
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<45 for e in wm.view.get("enemies",()))
            or not (wm.stock[TURRET] or wm.queued[TURRET])):
        return
    return order["job"]


def finishing(wm):
    """A final turret in the queue cannot be installed at two opposite fronts."""
    from faiThink.plan.progress import safe_shift
    bus=wm.mem["factory_bus"]
    turn=bus.get("front_repair",{})
    if (not turn or not wm.queued[TURRET] or not 0<=wm.tick-turn["start"]<8400
            or not safe_shift(wm,bus,transit=True) or wm.me.get("cursor")):
        return False
    p=wm.registry.projects.get(turn["site"])
    return bool(p and axis(p) and p["status"]!="running" and dist(axis(p)[0],wm.pos)<20
                and any(r["item"]==TURRET and slot_key(wm.surface,position(r)) not in wm.registry.owned
                        for r in p["parts"]))


def propose(wm,lines):
    from faiThink.plan.progress import safe_shift,survey_in_progress
    bus=wm.mem["factory_bus"]
    if (wm.mem.get("goal")!="auto" or not safe_shift(wm,bus,transit=True) or survey_in_progress(bus)
            or wm.mem.get("flame_infill") or wm.me.get("cursor") or wm.tick<bus.get("front_break",0)
            or wm.frames["inv"]["main"].get("free",0)<6 or dist(wm.pos,wm.local["base"])>174
            or wm.queued and not wm.queued[TURRET] and not wm.queued["pipe-to-ground"]):
        return
    work=list(damaged(wm,lines))
    turn=bus.get("front_repair")
    def release(rest):
        bus.pop("front_repair",None)
        bus["front_break"]=wm.tick+rest
    if turn and not 0<=wm.tick-turn["start"]<8400:
        return release(6900)
    if not work:
        if turn:
            release(3600)
        return
    if not turn:
        if dist(wm.pos,wm.local["base"])>135:
            return
        turn=bus["front_repair"]=dict(start=wm.tick,completed=0)
    entry=min(work,key=lambda q:(q[1]["id"]!=turn.get("site"),not breached(wm,q),q[0]))
    _,p,center,missing=entry
    turn["breached"]=breached(wm,entry)
    turn["site"]=p["id"]
    if any(e[1]=="unit" and dist(center,e[2:4])<40 for e in wm.view.get("enemies",())):
        return
    if not wm.queued and missing:
        if step:=stock(wm,p,missing,sum(m[TURRET] for *_,m in work)):
            return step
        # The first turret needs oil immediately. Start its underground
        # crossings before the longer gun craft and install the tubes en route.
        pairs=(missing["pipe-to-ground"]-wm.stock["pipe-to-ground"]+1)//2
        if pairs>0 and wm.stock["pipe"]>=10*pairs+missing["pipe"] and wm.stock["iron-plate"]>=5*pairs:
            return craft(wm,"pipe-to-ground",pairs,p["id"],"抢修喷火炮塔前先备齐地下供油管")
        want=min(2,missing[TURRET])
        for n in range(want,wm.stock[TURRET],-1):
            cost=hand_bill({**missing,TURRET:n},wm.stock,wm.done)
            if not cost.missing and not cost.locked:
                return craft(wm,TURRET,n-wm.stock[TURRET],p["id"],"赶往受袭前线途中制作喷火炮塔")
        if not wm.stock[TURRET] and want and missing.total()==missing[TURRET]:
            return release(4200)
    if wm.queued[TURRET] and not wm.stock[TURRET] and missing.total()==missing[TURRET]:
        if dist(wm.pos,center)>15:
            return walk(wm,center,"携带在制炮塔恢复受袭防线",5,p["id"])
        return
    step=service(wm,p)
    if p["status"]=="running":
        turn["completed"]+=1
        if turn["completed"]>=2:
            release(5400)
    return step


def crossfire(wm,lines):
    """Cover the flamethrowers' dead zone from behind, including both open wall ends."""
    from faiThink.planners import defense
    from faiThink.skills.military import TOWER,AP,AMMO,reserve,rounds
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or not wm.complete or not wm.fresh("self","world","inv","view") or wm.me.get("remote_view")
            or wm.me.get("cursor") or wm.mem.get("expedition") or wm.mem.get("cargo")
            or wm.local.get("sortie") or wm.local.get("staging_raid") or wm.mode!="normal"
            or "gun-turret" not in wm.done or wm.mem.get("flame_infill")
            or any(e[1]=="unit" and dist(wm.pos,e[2:4])<32 for e in wm.view.get("enemies",()))):
        return
    if wm.queued and not wm.queued[TOWER] and not wm.stock[TOWER]:
        return
    ammo=max(reserve(wm,k) for k in (AMMO,AP))
    guns=wm.registry.local(wm.surface,TOWER)
    for line in lines:
        if (not line.get("front") or line.get("owner")!="self" or not (basis:=axis(line))
                or not line.get("installed") or line.get("status")=="abandoned"):
            continue
        center,(u,v)=basis
        if dist(center,wm.pos)>26 or not wm.visible(center):
            continue
        incidents=[a for a in wm.local.get("breaches",()) if dist(a["pos"],center)<26 and
                   0<=wm.tick-a["tick"]<72000 and a.get("lost",0)>=3 and a.get("waves",0)>=2]
        if not incidents:
            continue
        pid="guard-"+line["id"]
        count=2 if any(a.get("lost",0)>=10 and a.get("waves",0)>=3 for a in incidents) else 1
        post=wm.registry.projects.get(pid)
        protected=[e for e in guns if dist(e["pos"],center)<=12 and rounds(e)>=5]
        if len(protected)>=count or ammo<30:
            continue
        if not wm.stock[TOWER] and not wm.queued[TOWER]:
            bill=hand_bill({TOWER:1},wm.stock,wm.done)
            if bill.missing or bill.locked or wm.stock["iron-plate"]<60:
                continue
        if post and post.get("owner")!="self":
            continue
        step=defense.cover(wm,pid,center,-u,-v,count,radius=12)
        if step and step.name not in ("take","mine"):
            return step


def reinforce(wm,lines):
    """Bring a pair and a pipe kit to a proven open flank before another rebuild."""
    from faiThink.plan.progress import safe_shift,survey_in_progress
    from faiThink.plan.siege import overrun
    from faiThink.planners.flame import fortify
    bus=wm.mem["factory_bus"]
    if (wm.mem.get("goal")!="auto" or not safe_shift(wm,bus,transit=True) or survey_in_progress(bus)
            or wm.me.get("cursor") or wm.mem.get("flame_infill") or not bus.get("siege_sites")
            or wm.frames["inv"]["main"].get("free",0)<7 or wm.tick<bus.get("flank_retry",0)):
        return
    turn=bus.get("flank_crew")
    def release(wait):
        bus.pop("flank_crew",None)
        bus["flank_retry"]=wm.tick+wait
    if turn and not 0<=wm.tick-turn["start"]<9600:
        return release(5400)
    if not turn:
        if (wm.queued or dist(wm.pos,wm.local["base"])>126 or any(
                p.get("status")!="running" and p.get("check_after",0)<=wm.tick for p in lines)):
            return
        from faiThink.plan.industry_screen import outer
        front=outer(wm) or overrun(wm)
        if not front or not lines:
            return
        # An approach must have a physical fuel supply nearby. Never dispatch
        # a steel collection for a remote, unsurveyed mine.
        from faiThink.planners.flame import sources
        if not any(dist(pos,front[0])<95 for pos,oil in sources(wm) if oil=="crude-oil"):
            return
        turn=bus["flank_crew"]=dict(start=wm.tick,sector=front)
    front=turn["sector"]
    center,tag=front[:2]
    pid="flame-"+tag
    if any(e[1]=="unit" and dist(center,e[2:4])<38 for e in wm.view.get("enemies",())):
        return
    if p:=wm.registry.projects.get(pid):
        if p.get("owner")!="self" or p["surface"]!=wm.surface or p["status"] in ("running","abandoned"):
            return release(4800)
        if wm.tick<p.get("check_after",0):
            return release(1800)
        return service(wm,p)
    if (wm.tick<wm.local.get("flame_retry",0) or wm.tick<wm.local.get("flame_deferred",{}).get(tag,0)):
        return release(1800)
    if not wm.queued and wm.stock[TURRET]<2:
        if step:=stock(wm,{"id":pid},Counter({TURRET:2,"pipe-to-ground":6,"pipe":8}),2):
            return step
        for n in range(2,wm.stock[TURRET],-1):
            bill=hand_bill({TURRET:n},wm.stock,wm.done)
            if not bill.locked and not bill.missing:
                return craft(wm,TURRET,n-wm.stock[TURRET],"flame","携带成对喷火炮塔封闭受袭缺口")
        if not wm.stock[TURRET]:
            return release(2700)
    if not wm.queued[TURRET] and not wm.stock[TURRET]:
        return
    return fortify(wm,[front],critical=True)
