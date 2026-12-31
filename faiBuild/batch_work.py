"""Bounded construction passes over a fixed blueprint and observable wire endpoints."""
from collections import defaultdict,Counter

import geo
import industry as I
import router
import survey
import yard


def endpoint(index,num,connector=None):
    z=index[num][1]
    r=dict(item=z["item"],position=[z["x"],z["y"]])
    if connector is not None:r["connector"]=connector
    return r


def _tunnels(index):
    ends={}
    for num,(raw,e)in index.items():
        if geo.etype(e["item"]) in ("underground-belt","pipe-to-ground"):
            d=I.DIR.get(e.get("direction"),e.get("direction",0))
            ends[(e["x"],e["y"])]=(num,e["item"],d,raw.get("type",e.get("type")))
    reach={r[0]:r[2]for r in router.UG.values()}
    visited=set()
    for (x,y),(n,name,d,kind)in ends.items():
        pipe=geo.etype(name)=="pipe-to-ground"
        if n in visited or not pipe and kind!="input":continue
        dx,dy=geo.VEC[(d+8)%16 if pipe else d]
        for i in range(1,1+(11 if pipe else reach.get(name,5))):
            other=ends.get((x+i*dx,y+i*dy))
            if not other or other[1]!=name or other[2]!=(d if not pipe else (d+8)%16):continue
            if other[0]not in visited and (pipe or other[3]=="output"):
                visited.update((n,other[0]))
                yield n,other[0]
            break


def links(bp,index):
    for a,ac,b,bc in bp.get('wires',[]):
        kind="power" if ac==bc==5 else "circuit"
        yield kind,a,ac,b,bc
    for a,b in _tunnels(index):yield "tunnel",a,None,b,None


def select(index,edges,missing,retained,limit,focus):
    """Keep underground pairs and red/green components together.

    Power links may cross batches. A visible, retained endpoint may already
    be part of any group. Outside-window dependencies wait for another scan.
    """
    group=defaultdict(set)
    held=set()
    for kind,a,ac,b,bc in edges:
        if kind=="power":continue
        if a in missing and b in missing:
            group[a].add(b)
            group[b].add(a)
        elif a in missing and b not in retained:held.add(a)
        elif b in missing and a not in retained:held.add(b)

    def point(n):
        e=index[n][1]
        return e['x'],e["y"]
    if not focus:
        x,y=zip(*(point(i)for i in missing))
        focus=[min(x),min(y)]
    def rank(n):
        x,y=point(n)
        return (abs(x-focus[0])+abs(y-focus[1]),y,x,n)
    free=set(missing)
    included=set()
    waits=set()
    largest=minimum=0
    for n in sorted(missing,key=rank):
        if n not in free:continue
        pending=[n]
        units=set()
        while pending:
            i=pending.pop()
            if i not in free:continue
            free.remove(i)
            units.add(i)
            pending.extend(group[i])
        if not units.isdisjoint(held):
            waits.update(units)
            continue
        size=len(units)
        largest=max(size,largest)
        if size+len(included)<=limit:included.update(units)
        elif not minimum or size<minimum:minimum=size
    waiting=set()
    for kind,a,ac,b,bc in edges:
        if kind=="power":continue
        for i,j in ((a,b),(b,a)):
            if i in waits and j not in missing and j not in retained:
                waiting.update(yard.tiles(index[j][1]))
    plan=dict(limit=limit,focus=list(focus),selected=len(included),remaining=len(missing)-len(included),
              blocked_by_window=len(waits),largest_group=largest,minimum_next_group=minimum,
              rescan=survey.rescan(waiting))
    return included,plan


def _color(spec,connector):
    if geo.etype(spec["item"])in ("arithmetic-combinator","decider-combinator","selector-combinator"):
        return {1:"input_red",2:"input_green",3:"output_red",4:"output_green"}.get(connector)
    return {1:"red",2:"green"}.get(connector)


def _toward(here,spec,pin,other,peer,to,kind):
    if here.get("summary"):return None
    target=other.get("unit",other.get("unit_number"))
    if kind=="power":
        if "wires"not in here:return None
        rows=here.get("wires")or []
    elif kind=="tunnel":
        if "pair"not in here:return None
        rows=[here["pair"]] if here.get("pair")else []
    else:
        name=_color(spec,pin)
        if not name or not _color(peer,to):return None
        circuit=here.get("circuit_wires")or {}
        if name not in circuit and not here.get("wires_checked"):return None
        rows=(circuit.get(name)or {}).get("wires")or []
    for r in rows:
        if not isinstance(r,dict)or r.get("off_view"):continue
        if r.get("unit") is not None and target is not None and r["unit"]!=target:continue
        if r.get("pos")is not None and tuple(r["pos"])!=tuple(other["pos"]):continue
        if r.get("name")and r["name"]!=other["name"]:continue
        if r.get("pos")is None and (r.get("unit")is None or target is None):continue
        if kind=="circuit"and r.get("at")!=_color(peer,to):continue
        return True
    if any(not isinstance(r,dict)or r.get("off_view")for r in rows):return None
    return False


def _power_routes(index,seen):
    # Use only reciprocal, observed pole-to-pole wires in the same snapshot.
    # A switch, a remote unobserved pole or an unrelated network cannot certify a path.
    poles={n:e for n,e in seen.items()if geo.etype(index[n][1]["item"])=="electric-pole"and not any(
           e.get(k) for k in ("ghost","summary","upgrade_to","deconstruct"))and e.get("force")in (None,"player")}
    pos={tuple(e["pos"]):n for n,e in poles.items()}
    arcs=set()
    for n,e in poles.items():
        for t in e.get("wires")or []:
            other=pos.get(tuple(t.get("pos")or ()))
            if not other or other==n or t.get("off_view"):continue
            v=poles[other]
            if e.get("observed_tick")!=v.get("observed_tick"):continue
            if not t.get("unit")or t["unit"]!=v.get("unit",v.get("unit_number")):continue
            if t.get("name") and t["name"]!=v["name"]:continue
            arcs.add((n,other))
    graph=defaultdict(set)
    for a,b in arcs:
        if (b,a)in arcs:graph[a].add(b)
    root={}
    for n in poles:
        if n in root:continue
        root[n]=n
        queue=[n]
        for p in queue:
            for u in graph[p]:
                if u not in root:
                    root[u]=n
                    queue.append(u)
    def route(a,b,detail):
        if a not in root or root[a]!=root.get(b):return None
        if not detail:return []
        parent={a:None}
        queue=[a]
        for p in queue:
            if p==b:break
            for u in sorted(graph[p]):
                if u not in parent:queue.append(u);parent[u]=p
        path=[]
        while b is not None:
            path.append(poles[b]["pos"])
            b=parent[b]
        return path[::-1]
    return route


def audit(index,edges,seen):
    route=None
    alternates=[]
    counts=Counter()
    problems=[]
    revisit=set()
    by=defaultdict(Counter)
    for kind,a,ac,b,bc in edges:
        v=seen.get(a)
        w=seen.get(b)
        if not v or not w or v.get("ghost")or w.get("ghost"):
            state="pending"
        elif v.get("observed_tick")!=w.get("observed_tick"):state="unknown"
        else:
            x,y=index[a][1],index[b][1]
            first=_toward(v,x,ac,w,y,bc,kind)
            second=_toward(w,y,bc,v,x,ac,kind)
            if {first,second}=={True,False}:state="disputed"
            elif True in (first,second):state="confirmed"
            elif False in (first,second):state="missing"
            else:state="unknown"
        if state=="missing" and kind=="power":
            if route is None:route=_power_routes(index,seen)
            path=route(a,b,len(alternates)<20)
            if path is not None:
                state="routed"
                if path:alternates.append(path)
        counts[state]+=1
        by[kind][state]+=1
        if state in ("disputed","missing","unknown"):
            if state!="missing":
                for i in (a,b):revisit.update(yard.tiles(index[i][1]))
            problems.append(dict(kind=kind,state=state,start=endpoint(index,a,ac),end=endpoint(index,b,bc)))
    problems.sort(key=lambda x:x["state"]!="missing")
    return dict(total=len(edges),confirmed=counts["confirmed"],pending=counts["pending"],missing=counts["missing"],
                routed=counts["routed"],alternate_paths=alternates,
                unknown=counts["unknown"],disputed=counts["disputed"],by_kind={k:dict(v)for k,v in by.items()},
                problems=problems[:100],truncated=len(problems)>100,rescan=survey.rescan(revisit))
