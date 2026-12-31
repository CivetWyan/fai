"""An independent feed from a reserve kiln mine to the starter boiler belt."""
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.branches import connect,foundation,tech_for,reserve,outlets_to_protect
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_blocks import BELT,Block,tile,turn
from faiThink.planners.bus_layout import ground
from faiThink.planners.industry_bus import side_tap
from faiThink.skills.base import DELTAS,direction

STAGE="boiler-coal-feed"
SINK="bus-link-mine-coal-coal"


def source(wm):
    sites=wm.registry.projects
    if not (main:=sites.get(SINK)) or main.get("status") not in ("running","installed"):
        return
    for q in sites.values():
        if (q.get("reserve_ore")=="coal" and q.get("exhausted")==1 and q.get("kind")=="belt-mine"
                and q.get("transport")=="belt" and q.get("surface")==wm.surface
                and q.get("owner")=="self" and q.get("status") in ("running","installed","building")
                and any(r.get("block")=="link" and r["item"]==BELT for r in q["parts"])):
            return q


def targets(wm):
    """Keep the power inlet downstream of any earlier diversion to the same kiln."""
    sites=wm.registry.projects
    main=sites[SINK]
    if main.get("owner")!="self" or main.get("surface")!=wm.surface or main.get("transport")!="belt":
        return []
    taps=set()
    for r in sites.get("bus-crossfeed-coal",{}).get("parts",()):
        if r["item"].endswith("inserter"):
            u,v=DELTAS[r["direction"]]
            x,y=tile(position(r))
            taps.add((x+u,y+v))
    parts=main["parts"]
    start=max((i+1 for i,r in enumerate(parts) if tile(position(r)) in taps),default=0)
    return [r for r in parts[start:] if r["item"]==BELT]


def endpoints(wm):
    q=source(wm)
    if q:
        a=[position(r) for r in q["parts"] if r["item"]==BELT and r.get("block")=="link"]
        b=[position(r) for r in targets(wm)]
        return min(([s,d] for s in a for d in b if dist(s,d)<=30),key=lambda pair:dist(*pair),default=[])
    return []


def bypass(wm):
    from faiThink.plan.feed_repair import access
    q=source(wm)
    if not q or not endpoints(wm):
        raise ValueError("备用煤矿与主锅炉缺少就近接口")
    base=foundation(wm)
    root=wm.registry.projects.get("steam-1",{}).get("pole")
    report=audit([base],root)
    if report["issues"]:
        raise ValueError(report["issues"][0])
    pure={tile(position(r)) for r,m in zip(base.rows,report["materials"])
          if r["item"]==BELT and m==["coal"]}
    def live(pid,rows):
        for r in rows:
            pos=position(r)
            if r["item"]!=BELT or tile(pos) not in pure or not wm.visible(pos):
                continue
            e=wm.at(pos,BELT)
            if (wm.registry.owns(wm.surface,e) and e.get("dir")==direction(r["direction"])
                    and wm.registry.owned[slot_key(wm.surface,pos)]["project"]==pid):
                yield r
    land=ground(wm)[0]-reserve(wm.mem["factory_bus"].get("spares",()))-outlets_to_protect(base,[])
    rows=list(live(SINK,targets(wm)))
    points=[tile(position(r)) for r in live(q["id"],q["parts"]) if r.get("block")=="link"
            and any(dist(position(r),position(t))<=30 for t in rows)]
    choices=list(access(rows,land,2))
    if not points or not choices:
        raise ValueError("未看清两条输煤带和取料空间")
    choices.sort(key=lambda c:min(dist(c[:2],pt) for pt in points))
    poles=[position(r) for r in base.rows if r["item"]=="small-electric-pole"]
    fb=FaiBuild()
    last="煤矿支线布置超过短接预算"
    for demand in (180,150):
        for i in range(min(5,len(choices))):
            x,y,face,u,v=choices[i]
            target=Block("boiler-inlet")
            target.port("input","coal",x,y,turn(face,2),demand)
            try:
                tap=side_tap(STAGE,"coal",points,(x+u,y+v),land,poles,0,demand=demand)
                made,edges=connect(wm,fb,tech_for(wm),land,[tap],target.ports,[(tap.key,target.key,"coal")],STAGE)
                if sum(len(b.rows) for b in made)<=36:
                    return made,edges
            except ValueError as exc:
                last=str(exc)
    raise ValueError(last)


def due(wm,bus):
    if (wm.surface!="nauvis" or STAGE in bus.get("stages",{}) or bus.get("survey",{}).get(STAGE,0)>=3
            or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.registry.projects.get("bus-power",{}).get("owner")!="self"):
        return False
    dry=sum(e["project"]=="bus-power" and e.get("status")=="no_fuel"
            and 0<=wm.tick-e["last"]<36000 for e in wm.registry.local(wm.surface,"boiler"))
    if dry<2 or not (q:=source(wm)):
        return False
    # The outlet can be linked while the last rows of drills are being
    # populated. Require built belts on both sides before sending anyone.
    return bool((ends:=endpoints(wm)) and all(
        wm.registry.owned.get(slot_key(wm.surface,pos),{}).get("project")==pid
        for pos,pid in zip(ends,[q["id"],SINK])))
