"""Check already installed factory endpoints from visible, directed links.

An external loader is allowed only when an existing terminal actually connects
to it. On vacant land the placement policy still reserves every input tile.
"""
import math
from collections import Counter,defaultdict
import geo
import industry as I
import terrain
import survey

BAD={"foreign","pending","obstructed","direction","fluid","changed","disconnected","occupied"}
UNKNOWN={"hidden","details","time"}
BELTS={"transport-belt","underground-belt","splitter","loader","loader-1x1","linked-belt"}


def positions(port):
    end=port.get("belt")or port.get("pipe")
    tap=port.get("feed_from")
    if end and not tap and port['kind']=="output"and port.get("belt"):
        d=port.get("flow")
        direction=geo.VEC.get(I.DIR.get(d,d))
        if direction:tap=[v+w for v,w in zip(end,direction)]
    return tuple(end or ()),tuple(tap or ())


def _matching(record,other):
    if not isinstance(record,dict)or record.get("off_view"):return None
    if record.get("pos")!=other.get("pos")and not (
            record.get("unit")is not None and record.get("unit")==other.get("unit")):return None
    if record.get("name") and record["name"]!=other["name"]:return False
    return record.get("unit") is None or other.get("unit") is None or record["unit"]==other["unit"]


def _links(e,other,fluid,source):
    """Return a positive match, a contradiction, or insufficient evidence."""
    if e.get("summary"):return "details"
    if fluid:
        links=list((e.get("links")or {}).values())
        if isinstance(e.get("above"),dict):links.append(e["above"])
        elif isinstance(e.get('above'),list):links.extend(e['above'])
        for p in e.get("ports")or []:
            if _matching(p.get("connected"),other):
                if p.get("flow")==("input"if source else "output"):return "direction"
                links.append(p["connected"])
        for r in links:
            match=_matching(r,other)
            if match is not None:return "connected"if match else"changed"
        # Not all fluid buildings publish a complete list of connections.
        return "details"
    field="belt_out"if source else "belt_in"
    if field not in e:return "details"
    links=e.get(field)or []
    for r in links:
        match=_matching(r,other)
        if match is not None:return "connected"if match else"changed"
    return "details"if any(r.get("off_view")for r in links)else "disconnected"


def _check(p,terminal,external):
    merge=p.get("merge")
    if merge:
        if (external.get("unit")!=merge["unit"]or external.get("name")!=merge["name"]
            or external.get("dir")!=merge["direction"]):return "changed"
        if (external.get("force")not in (None,"player")or external.get("upgrade_to")
            or external.get("deconstruct")or external.get("ghost")):return "pending"
        if not terminal:
            incoming=external.get("belt_in",[])
            if (external.get("shape")!="straight"or len(incoming)!=1 or
                incoming[0].get("unit")!=merge.get("previous_unit")):return "changed"
            return "reserved"
    if not terminal:return "occupied"
    if any(v.get("force")not in (None,"player") for v in (terminal,external)):return "foreign"
    if any(v.get("ghost")or v.get("upgrade_to")or v.get("deconstruct")for v in (terminal,external)):return "pending"
    if terminal.get("observed_tick")!=external.get("observed_tick"):return "time"
    fluid=bool(p.get("fluid")or p.get("pipe"))
    if fluid:
        for v in (terminal,external):
            if (v.get('type')or geo.etype(v["name"])) in ("pipe","pipe-to-ground","pump","storage-tank","infinity-pipe"):
                if any(k!=p["item"]and n>0 for k,n,*_ in v.get("fluid")or []):return "fluid"
        if (external.get("type")or geo.etype(external["name"]))in BELTS|{"container","electric-pole","inserter"}:
            return "obstructed"
    else:
        if (external.get("type")or geo.etype(external["name"]))not in BELTS:return "obstructed"
    a,b=(external,terminal)if p["kind"]=="input"else(terminal,external)
    if not fluid and (a.get("type")or geo.etype(a["name"]))=="transport-belt"and "dir"in a:
        delta=geo.VEC.get(a["dir"])
        if delta and tuple(math.floor(x)+y for x,y in zip(a['pos'],delta))not in set(survey.footprint(b)):
            return "direction"
    answers={_links(a,b,fluid,True),_links(b,a,fluid,False)}
    for result in ("changed","direction","disconnected","connected","details"):
        if result in answers:return result


def inspect(design,area,view):
    ports=design.get("ports")or []
    if not ports:return []
    anchors={tuple((s['x'],s['y'])):s["item"]for s in design.get("place",[])}
    by=defaultdict(list)
    at=defaultdict(list)
    target={tuple(map(math.floor,pt))for p in ports for pt in [positions(p)[1]]if pt}
    for e in view.get("entities")or []:
        if not e.get("pos")or e.get("type")in ("item-entity","resource","character","tile-ghost"):continue
        at[tuple(e['pos'])].append(e)
        for pt in survey.footprint(e):
            if pt in target:by[pt].append(e)
    output=[]
    for i,p in enumerate(ports):
        end,tap=positions(p)
        rec=dict(index=i,kind=p["kind"],item=p["item"],at=list(end),outside=list(tap),explicit=bool(p.get("feed_from")))
        output.append(rec)
        if not tap:
            rec["status"]="unmapped"
            continue
        point=tuple(map(math.floor,tap))
        zone=terrain.zone(area,point)
        present=by[point]
        terminal=next((e for e in at.get(end,[])if e.get("name")==anchors.get(end)),None)
        if zone in ("?"," "):result="hidden"
        elif zone in ("!","#","^","~","o","D"):result="obstructed"
        elif len(present)>1:result="occupied"
        elif present:
            other=present[0]
            rec.update(other=other["name"],unit=other.get("unit"))
            result=_check(p,terminal,other)
        else:result="occupied"if zone=="R"else"open"
        rec["status"]=result
    return output


def summary(rows):
    return dict(Counter(r["status"]for r in rows))
