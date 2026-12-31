"""Clear one-tile paths across straight belts and pipes for Aquilo heating."""
import heapq
import geo
import router
import tech

STEP=tuple(geo.VEC.values())


def _protect(b):
    """Never redirect an existing branch, arm, reader or underground pair."""
    lock={tuple(q["belt_tile"])for q in b.ports}
    hands=set()
    under=set()
    reach={name:k for name,_,k in router.UG.values()}
    for e in b.ents:
        name=e["name"]
        x,y=e["tx"],e["ty"]
        t=(x,y)
        if geo.etype(name)=="inserter":hands.update(geo.inserter_ends(dict(e,n=name)))
        if e.get("circuit"):
            lock.add(t)
            c=e["circuit"]
            for key in ("read","read_belt"):
                v=c.get(key)
                if not v:continue
                for a in v if isinstance(v[0],(tuple,list))else [v]:lock.add(tuple(a))
        if name=="pipe-to-ground":d,k=router.opp(e["d"]),11
        elif name in reach and e.get("type")=="input":d,k=e["d"],reach[name]
        else:continue
        for i in range(k+1):
            a=router.add(t,d,i)
            under.add((a,d%8,name))
            if i and a in b.occ:
                q=b.ents[b.occ[a]]
                if q["name"]==name and q["d"]%8==d%8:break
    return lock,hands,under


def candidates(b,p):
    locked,hands,under=_protect(b)
    allowed=tech.Tech(p.get("researched"))
    result={}
    def tile(t):
        return b.ents[b.occ[t]] if t in b.occ else None
    def feeds(e,d):
        return (e and geo.etype(e["name"])in geo.BELT_TYPES and
                e.get("type")!="input" and e["d"]==d)
    def pipe(e,d):
        return e and (e['name']=="pipe"or e['name']=="pipe-to-ground"and e['d']==d)
    def offer(t,d,name,ug):
        liquid=name=="pipe"
        a,z=router.add(t,d,-1),router.add(t,d)
        prev=tile(router.add(t,d,-2))
        after=tile(router.add(t,d,2))
        if liquid:
            if not pipe(prev,d)or not pipe(after,router.opp(d)):return
        else:
            if not feeds(prev,d) or not after or geo.etype(after["name"])not in geo.BELT_TYPES:return
            if after.get("type")=="output"or after["d"]==router.opp(d):return
        for v in (a,t,z):
            e=tile(v)
            if not e or e["name"]!=name or not liquid and e["d"]!=d:return
            if v in locked or (v,d%8,ug) in under:return
            for side in ((d+4)%16,(d-4)%16):
                other=tile(router.add(v,side))
                if not other:continue
                face=router.opp(side)
                if liquid:
                    if pipe(other,face)or other["name"]!="pipe-to-ground"and other["name"] in geo.FB:return
                elif feeds(other,face):return
        result[t]=(a,z,ug,d)
    unlocked={n:u for n,(u,_,_)in router.UG.items() if allowed.entity(u)}
    pipes=allowed.entity("pipe-to-ground")
    for t,i in sorted(b.occ.items()):
        if t in hands or t in locked:continue
        e=b.ents[i]
        n=e["name"]
        if n in unlocked:offer(t,e["d"],n,unlocked[n])
        if pipes and n=="pipe":
            offer(t,4,n,"pipe-to-ground")
            offer(t,8,n,"pipe-to-ground")
    return result


def _neighbors(t):
    x,y=t
    for u,v in STEP:yield x+u,y+v


def _reachable(free,edge):
    seen=set(edge)
    todo=list(edge)
    for a in todo:
        for b in _neighbors(a):
            if b in free and b not in seen:
                todo.append(b)
                seen.add(b)
    return seen


def solve(b,p,free,edge,covered,demand,adjacent):
    """Cross as few corridors as possible. A wall may have several lanes.
    Keep changes in a proposal until every consumer has an exterior path."""
    choices=candidates(b,p)
    if not choices:return {}
    # Newly opened squares can heat their immediate neighbors. The middle
    # belt segment itself is replaced and no longer needs its own heating.
    for x,y in choices:
        hits={b.occ.get((x+i,y+j))for i,j in adjacent}
        hits.add(b.occ[x,y])
        covered[x,y]=hits & demand
    virtual=set(free)
    chosen={}
    seen=_reachable(virtual,edge)
    missing=demand.difference(*(covered.get(t,()) for t in seen))
    while missing:
        # Expand outward only through candidate crossings. Walkable pockets
        # cost zero, so a useful tunnel can be found behind another row.
        targets={t for t in choices.keys() | (virtual-seen) if not missing.isdisjoint(covered.get(t,()))}
        if not targets:return {}
        todo=[(1,t)for t in choices if any(n in seen for n in _neighbors(t))]
        heapq.heapify(todo)
        cost={t:1 for _,t in todo}
        prev={t:None for _,t in todo}
        end=None
        while todo:
            c,t=heapq.heappop(todo)
            if cost[t]!=c:continue
            if t in targets:
                end=t
                break
            for n in _neighbors(t):
                if n in seen or (n not in choices and n not in virtual):continue
                price=c+int(n in choices)
                if price>=cost.get(n,1<<25):continue
                cost[n],prev[n]=price,t
                heapq.heappush(todo,(price,n))
        if end is None:return {}
        path=[]
        while end is not None:
            if end in choices:path.append(end)
            end=prev[end]
        busy=set()
        for t in reversed(path):
            a,z,ug,d=choices[t]
            if not busy.isdisjoint((t,a,z)):break
            busy.update((t,a,z))
            chosen[t]=choices[t]
            virtual.add(t)
        if not busy:return {}
        choices={t:c for t,c in choices.items()if busy.isdisjoint((t,c[0],c[1]))}
        seen=_reachable(virtual,edge)
        missing.difference_update(*(covered.get(t,())for t in seen))
    free.update(chosen)
    return chosen


def apply(b,t,edit):
    prev,end,ug,d=edit
    if ug=="pipe-to-ground":
        b.ents[b.occ[prev]].update(name=ug,d=router.opp(d))
        b.ents[b.occ[end]].update(name=ug,d=d)
    else:
        b.ents[b.occ[prev]].update(name=ug,type="input")
        b.ents[b.occ[end]].update(name=ug,type="output")
    b.ents[b.occ[t]].update(name="heat-pipe",d=0)
