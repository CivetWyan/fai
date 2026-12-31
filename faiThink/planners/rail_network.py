"""Translate a working 1-1-1 corridor to a two-track right-hand loop alongside it."""
from collections import Counter
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.railway import point,face
from faiThink.skills.base import DELTAS,footprint,part

BELT="transport-belt"
ARM="fast-inserter"
POLE="medium-electric-pole"


def interfaces(wm,old):
    """Hold the original conveyor junctions open while a parallel line is built."""
    if (old.get("side")!=1 or old.get("length",0)<200 or not old.get("inlet") or not old.get("outlet")
            or old["heading"] not in [list(q) for q in DELTAS.values()] or not old.get("produced_tick")):
        raise ValueError("需要核实旧线两端矿带与煤带")
    material=old["product"]
    def expect(u,v,item,flow):
        pos=point(old["origin"],old["heading"],u,v)
        key=slot_key(wm.surface,pos)
        e=wm.registry.owned.get(key)
        return (e and e.get("project")==old["id"] and e.get("name")==BELT
                and any(r.get("material")==item and r["item"]==BELT and position(r)==pos and
                        r["direction"]==face(*flow) for r in old["parts"]))
    x,y=old["heading"]
    if (not expect(12.5,2.5,material,(-y,x)) or not expect(13.5,20.5,"coal",(y,-x))
            or not all(expect(old["length"]-i,4.5,material,(x,y)) for i in (15.5,14.5,13.5))):
        raise ValueError("既有装卸带、煤带未通过物资和产权核验")
    return material


def equipment(q):
    """Separate each wagon's buffer, arms/pumps and outward-facing belt or pipe port."""
    rows=[]
    for d in q["signals"]+q["stops"]:
        rows.append(part(d["item"],d["x"],d["y"],d["direction"]))
    return rows+[dict(d) for d in q["equipment"]]


def bypass(wm,old,*,lead=37,tail=23):
    """The apron coordinates refer to the two couplers, never to a fixed map or train ID."""
    ore=interfaces(wm,old)
    x,y=heading=old["heading"]
    length=old["length"]-lead-tail
    start=point(old["origin"],heading,lead,10)
    fb=FaiBuild()
    q=fb._call("projects","plan",dict(kind="rail_network",origin=start,heading=heading,length=length,
               trains=[dict(id="ore",wagons=[ore])],name="FAI-"+old["district"],
               researched=sorted({"railway","automated-rail-transportation"}&wm.done)))
    if not q["validation"]["ok"]:
        raise ValueError("双线货运图未通过校验")
    import rail_network
    rows=equipment(q)
    def at(u,v):
        return point(old["origin"],heading,u,v)
    f,b,s,n=(face(*v) for v in (heading,(-x,-y),(-y,x),(y,-x)))
    def add(item,u,v,d="north",**kw):
        rows.append(part(item,*at(u,v),d,**kw))
    def line(a,v,z,d,material=ore):
        h=1 if z>=a else -1
        for i in range(int(abs(z-a))+1):
            add(BELT,a+i*h,v,d,material=material)
    def tunnel(u,v,a,c,d):
        for x,y,other,io in ((u,v,at(a,c),"input"),(a,c,at(u,v),"output")):
            add("underground-belt",x,y,d,material=ore,type=io,partner=other)
    # Discharge into the other side of the turning belt at the existing junction.
    line(lead+13.5,5.5,22.5,b)
    for v in (5.5,4.5,3.5):
        add(BELT,21.5,v,n,material=ore)
    line(21.5,2.5,20.5,b)
    tunnel(19.5,2.5,14.5,2.5,b)
    add(BELT,13.5,2.5,b,material=ore)
    for u in (lead+2.5,lead+7.5,lead+14.5):
        add(POLE,u,7.5)
    # Coal for the interrupt station, fed from the industrial branch.
    add(ARM,14.5,20.5,b,material="coal",fuel_tap=True)
    line(15.5,20.5,18.5,f,"coal")
    for v in range(20,38):
        add(BELT,19.5,v+.5,s,material="coal")
    line(19.5,38.5,lead+20.5,f,"coal")
    add(ARM,lead+20.5,37.5,s,material="coal",refuel=True)
    for u,v in ((16.5,9.5),(16.5,16.5),(16.5,21.5),(18.5,27.5),(18.5,34.5),(18.5,39.5)):
        add("small-electric-pole",u,v)
    for u in range(24,lead+19,7):
        add("small-electric-pole",u+.5,39.5)
    add(POLE,lead+21.5,39.5)
    # Three taps to the old load belt, followed by two short tunnels
    # under the two different track directions. Do not disturb a live rail.
    field=lead+length
    for i in (15.5,14.5,13.5):
        add(ARM,old["length"]-i,5.5,n,material=ore,ore_tap=True)
    add(POLE,old["length"]-16.5,5.5)
    under=field-17.5
    line(old["length"]-13.5,6.5,under+1,b)
    add(BELT,under,6.5,s,material=ore)
    tunnel(under,7.5,under,11.5,s)
    add(BELT,under,12.5,s,material=ore)
    tunnel(under,13.5,under,18.5,s)
    add(BELT,under,19.5,s,material=ore)
    line(under,20.5,field-8.5,f)
    for u,v in ((field-14.5,7.5),(field-14.5,12.5),(field-14.5,18.5),
                (field-7.5,18.5),(field-1.5,19.5)):
        add(POLE,u,v)
    occupied=set()
    for row in rows:
        cells=footprint(row)
        if cells & occupied:
            raise ValueError(f"站台工位重叠 {position(row)}")
        occupied.update(cells)
    reserved=set().union(*(rail_network.clearance(d) for d in q["rail"]))
    if any((d["x"],d["y"]) in {tuple(position(r)) for r in rows} for d in q["rail"]):
        raise ValueError("站台工位与轨道中心重叠")
    service=q["services"][0]
    layout=dict(rails=q["rail"],sections=q["sections"],rolling=service["rolling"],service=service,
                stops=q["stops"],signals=q["signals"],materials=dict(Counter(r["item"] for r in rows)),
                product=ore,previous=old["id"],transport="belt",label="双线右行铁路 "+ore,
                reserved_cells=sorted(map(list,reserved)),origin=start,heading=heading,length=length,
                outlet=at(lead+6.5,5.5),inlet=at(field-14.5,20.5),fuel_belt=at(lead+20.5,38.5),
                rail_cost=q["materials"]["rail"],spacing=q["spacing"],traffic="right")
    return rows,layout,occupied|reserved


def select(wm,old,scans):
    from faiThink.planners.regional import corridor_area
    _,land=corridor_area(wm,FaiBuild(),scans)
    failures=[]
    for lead in (37,39,35,41,43):
        for tail in (23,25,27,29,31,21):
            try:
                parts,spec,required=bypass(wm,old,lead=lead,tail=tail)
            except ValueError as exc:
                failures.append(str(exc))
                continue
            if not (missing:=required-land):
                return parts,spec
            failures.append(f"缺少 {len(missing)} 格净空 {sorted(missing)[:3]}")
    raise ValueError("另选双线路基 "+str(failures[:3]))
