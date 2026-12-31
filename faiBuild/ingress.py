"""Plan a separate incoming underground pair across a sealed sideload.
Coordinates here are absolute integer tiles, for all eight possible frames.
"""
import math
import geo
import tech
from router import UG

NAMES={0:"north",4:"east",8:"south",12:"west"}
DIRECTIONS={v:k for k,v in NAMES.items()}


def _tile(position):
    return tuple(map(math.floor,position))


def boxed(ports,occupied):
    result=[]
    for i,p in enumerate(ports):
        if p.get("kind")!="input"or p.get("fluid")or not p.get("feed_from"):continue
        x,y=_tile(p["feed_from"])
        if (x,y)not in occupied and all((x+u,y+v)in occupied for u,v in geo.VEC.values()):
            result.append(i)
    return result


def solve(ports,occ,ents,plan,*,mask=None,additional=(),reserve=()):
    """Choose a cleared entrance with a free approach. Reject conflicts with
    taps, outgoing belts and existing tunnels. Do not assume locked belts."""
    closed=list(dict.fromkeys([*boxed(ports,occ),*additional]))
    if not closed:return [],[]
    choices=list(UG)
    start=choices.index(plan.get("belt"))if plan.get("belt")in choices else 0
    unlocked=tech.Tech(plan.get("researched"))
    choices=[UG[b]for b in choices[start:] if unlocked.entity(UG[b][0])]
    taken=set(occ)|set(reserve)
    fed=set()
    spans=set()
    heat=set()
    for p in ports:
        if p.get("feed_from"):taken.add(_tile(p["feed_from"]))
        elif p.get("flow")is not None and p.get("belt_tile",p.get("belt")):
            d=DIRECTIONS.get(p["flow"],p["flow"])
            if d not in geo.VEC:continue
            x,y=_tile(p.get("belt_tile")or p["belt"])
            u,v=geo.VEC[d]
            taken.update((x+k*u,y+k*v)for k in (1,2))
    # Protect the projection of each existing pair in either direction.
    distance={u:r for u,s,r in UG.values()}
    for (x,y),j in occ.items():
        ent=ents[j]
        name=ent.get("n",ent.get("name"))
        if name=="heat-pipe":heat.add((x,y))
        if geo.etype(name)not in geo.BELT_TYPES:continue
        d=ent["d"]
        u,v=geo.VEC[d]
        if ent.get("type")!="input":
            fed.add((x+u,y+v))
            continue
        if name not in distance:continue
        for k in range(distance[name]+1):
            t=(x+u*k,y+v*k)
            spans.add((name,d%8,t))
            if k and t in occ:
                e=ents[occ[t]]
                if e.get("n",e.get("name"))==name and e["d"]%8==d%8:break
    found=[]
    denied=[]
    def clear(t):
        return t not in taken and t not in fed and (mask is None or t in mask)
    for i in closed:
        p=ports[i]
        x,y=_tile(p["feed_from"])
        a,b=_tile(p.get("belt_tile")or p["belt"])
        u,v=a-x,b-y
        d=next((k for k,w in geo.VEC.items()if w==(u,v)),None)
        def at(k):
            return (x-k*u,y-k*v)
        def attempt():
            if d is None or (x,y)in fed or mask is not None and (x,y)not in mask:return
            for name,_,reach in choices:
                for k in range(reach+1):
                    if (name,d%8,at(k))in spans:break
                    if k<2 or not all(clear(at(k+j)) for j in (0,1,2)):continue
                    if mask is not None and not all(at(h) in mask or at(h)in occ for h in range(k+1)):continue
                    taken.update((at(k),at(k+1),at(k+2)))
                    spans.update((name,d%8,at(h))for h in range(k+1))
                    add_heat=0
                    exposed=[]
                    if plan.get("planet")=="aquilo":
                        import heating
                        add_heat=2*heating.KW.get(name,0)
                        exposed=[list(t)for t in ((x,y),at(k))if not any((t[0]+r,t[1]+s)in heat for r,s in heating.ADJACENT)]
                    return dict(port=i,item=p["item"],belt=name,count=2,entry=list(at(k)),exit=[x,y],
                                direction=NAMES[d],feed_from=list(at(k+1)),span=k,heating_kw=add_heat,
                                needs_heat=exposed)
        result=attempt()
        if result:found.append(result)
        else:denied.append((p["item"],(x,y)))
    return found,denied



def corners(ports,occ,ents,plan,joins,mask=None):
    """Leave room for two feed tiles when there is an unobstructed side."""
    belt=plan.get("belt")
    if belt not in UG:return []
    used={i["port"]for i in joins}
    exclude=set(occ)
    for p in ports:
        at=p.get("belt")or p.get("pipe")
        if p.get("feed_from") and at:
            a,b=_tile(at)
            x,y=_tile(p["feed_from"])
            exclude.update(((x,y),(2*x-a,2*y-b)))
        elif at and p.get("flow") in DIRECTIONS:
            a,b=_tile(at)
            u,v=geo.VEC[DIRECTIONS[p["flow"]]]
            exclude.update(((a+u,b+v),(a+2*u,b+2*v)))
    for j in joins:
        exclude.update((tuple(j["entry"]),tuple(j["feed_from"])))
    fed=set()
    for (x,y),j in occ.items():
        e=ents[j]
        if geo.etype(e["n"]) in geo.BELT_TYPES and e.get("type")!="input":
            u,v=geo.VEC[e["d"]]
            fed.add((x+u,y+v))
    turns=[]
    for i,p in enumerate(ports):
        if i in used or p.get("kind")!="input" or not p.get("belt") or not p.get("feed_from"):continue
        x,y=_tile(p["feed_from"])
        a,b=_tile(p["belt"])
        if (x,y)in occ or (x,y)in fed or (2*x-a,2*y-b)not in occ:continue
        if abs(a-x)+abs(b-y)!=1:continue
        if mask is not None and (x,y)not in mask:continue
        d=next(k for k,w in geo.VEC.items()if w==(a-x,b-y))
        for h in ((d+4)%16,(d-4)%16):
            u,v=geo.VEC[h]
            path={(x+u,y+v),(x+u*2,y+v*2)}
            if path&exclude or path&fed or mask is not None and not path<=mask:continue
            if plan.get("planet")=="aquilo":
                import heating
                if not any((x+r,y+s)in occ and ents[occ[x+r,y+s]]["n"]=="heat-pipe"for r,s in heating.ADJACENT):continue
            turns.append(dict(port=i,item=p["item"],belt=belt,count=1,entry=[x,y],feed_from=[x+u,y+v],
                              direction=NAMES[d],turn=True))
            exclude.update(path)
            break
    return turns


def _thermal_branch(d, joins, mask):
    """Tie a new underground entrance to the heated network. Protect the
    final two approach squares at all ports, even for the other direction."""
    if d.get("heat_status") != "routed" or not any(v.get("needs_heat") for v in joins):
        return []
    import heating
    import yard
    heat = {_tile([e["x"], e["y"]]) for e in d["place"] if e["item"] == "heat-pipe"}
    if not heat:
        return []
    blocked = {t for e in d["place"] for t in yard.tiles(e)}
    for p in d["ports"]:
        at = p.get("belt") or p.get("pipe")
        if not at:
            continue
        a, b = _tile(at)
        if p.get("feed_from"):
            x, y = _tile(p["feed_from"])
            u, v = x-a, y-b
        elif p.get("flow") in DIRECTIONS:
            u, v = geo.VEC[DIRECTIONS[p["flow"]]]
        else:
            continue
        blocked.update((a+i*u, b+i*v) for i in range(1, 4))
    def open_tile(t):
        return t not in blocked and (mask is None or t in mask)
    extra = set()
    def tie(x, y):
        next_to = [(x+u,y+v) for u,v in heating.ADJACENT]
        if any(t in heat for t in next_to):
            return True
        parent = {t:None for t in next_to if open_tile(t)}
        todo = list(parent)
        for t in todo:
            if len(parent)>4096:
                return False
            for u,v in geo.VEC.values():
                other = t[0]+u,t[1]+v
                if other in heat:
                    while t is not None:
                        extra.add(t)
                        heat.add(t)
                        t = parent[t]
                    return True
                if other not in parent and open_tile(other):
                    parent[other] = t
                    todo.append(other)
        return False
    for join in joins:
        if join.get("needs_heat"):
            join["needs_heat"] = [p for p in join["needs_heat"] if not tie(*p)]
    return sorted(extra)


def attach(d,area=None):
    """Promote each confirmed inlet to a physical pair in a project blueprint.
    The legacy test rig can still feed the inner one-tile stub directly."""
    if not d["validation"]["ok"] or not d.get("blueprint") or not d.get("ports"):return
    import integrity
    import yard
    p=d["plan"]
    if p.get("planet")=="space-platform":return
    connectors=list(d["validation"].get("connectors",[]))
    ents=[dict(n=e["item"],d=DIRECTIONS[e["direction"]],type=e.get("type"))for e in d["place"]]
    occ={t:j for j,e in enumerate(d["place"])for t in yard.tiles(e)}
    mask=None
    if area is not None:
        import survey,terrain
        area=survey.normalize(area)
        mask=terrain.parse(area)
        if connectors:
            connectors,denied=solve(d["ports"],occ,ents,p,mask=mask)
            if denied:raise ValueError("指定用地未给地下带接驳留下通道。请增加进料口的可用空间。")
    if not area or not (area.get("inputs")or area.get("outputs")or area.get("auto_ports")):
        connectors.extend(corners(d["ports"],occ,ents,p,connectors,mask))
        # A partially closed pocket may have room neither for two
        # straight feed tiles nor for a right angle. Try a longer pair.
        handled={z["port"]for z in connectors}
        more=[]
        for i,p0 in enumerate(d["ports"]):
            if i in handled or p0.get("kind")!="input"or not (p0.get("belt")and p0.get("feed_from")):continue
            x,y=_tile(p0["feed_from"])
            a,b=_tile(p0["belt"])
            if (2*x-a,2*y-b)in occ:more.append(i)
        if more:
            turns=[z for z in connectors if z.get("turn")]
            slots=set()
            for z in turns:
                a,b=z["entry"]
                x,y=z["feed_from"]
                slots.update(((x,y),(2*x-a,2*y-b)))
            joined,denied=solve(d["ports"],occ,ents,p,mask=mask,additional=more,reserve=slots)
            if {z["port"]for z in joined+turns}>=handled:
                connectors=joined+turns
    if not connectors:return
    bp=yard.decode(d["blueprint"])
    ox,oy=[min(e[k]for e in d['place'])-min(e['position'][k]for e in bp["entities"])for k in ("x","y")]
    n=max(e["entity_number"]for e in bp["entities"])
    for s in connectors:
        ends=(("entry",None),) if s.get("turn") else (("entry","input"),("exit","output"))
        for field,kind in ends:
            x,y=[v+.5 for v in s[field]]
            n+=1
            extra={"type":kind} if kind else {}
            bp["entities"].append(dict(entity_number=n,name=s["belt"],position=dict(x=x-ox,y=y-oy),
                                       direction=DIRECTIONS[s["direction"]],**extra))
            d["place"].append(dict(item=s["belt"],x=x,y=y,direction=s["direction"],**extra))
        d["materials"][s["belt"]]=d["materials"].get(s["belt"],0)+s["count"]
        port=d["ports"][s["port"]]
        port.update(belt=[c+.5 for c in s["entry"]],feed_from=[c+.5 for c in s["feed_from"]],
                    note=f"已用 {s['belt']} 接出进料口。从 feed_from 向 belt 送入物料。")
    branch = _thermal_branch(d, connectors, mask)
    if branch:
        for a,b in branch:
            n += 1
            bp["entities"].append(dict(entity_number=n, name="heat-pipe", position=dict(x=a+.5-ox, y=b+.5-oy)))
            d["place"].append(dict(item="heat-pipe", x=a+.5, y=b+.5, direction="north"))
        d["materials"]["heat-pipe"] += len(branch)
        d["notes"].append(f"进料接驳处增设 {len(branch)} 根热管，已接到现有热网。")
    d["blueprint"]=yard.encode(bp)
    d["connectors"]=connectors
    d["notes"].append("已用转弯或地下带绕开被占用的进料位置，新增接驳件已计入材料。")
    d["footprint"]=yard.bounds({t for e in d["place"]for t in yard.tiles(e)})
    x0,y0,x1,y1=d["footprint"]
    d["size"]=[x1-x0,y1-y0]
    if area is not None:
        d["clear"]=terrain.to_clear(area,d)
    checks=integrity.check(d,p)
    if "heating"in checks:
        import heating
        d["notes"]=[s for s in d["notes"]if not s.startswith("玄冥星防冻需 ")]
        d["heating"]=checks.pop("heating")
        d["notes"].append(heating.message(d["heating"]))
    if checks.get("connectors"):raise ValueError("当前接驳仍没有外部进料位置。请增加进料口的可用空间。")
    d["validation"]=checks
