"""Route an actual heat spine between a self-heated station and nearby consumers."""
from collections import deque

import district
import heating
import industry as I
import terrain
import yard


def _walk(start,network):
    dist={t:0 for t in sorted(start)}
    queue=deque(dist)
    while queue:
        t=queue.popleft()
        for n in heating._neighbors(t):
            if n in network and n not in dist:
                dist[n]=dist[t]+1
                queue.append(n)
    return dist


def _join(warm,goal,free):
    prev={t:None for t in sorted(warm)}
    front=deque(prev)
    while front:
        v=front.popleft()
        for n in heating._neighbors(v):
            if n in goal:
                path=[]
                while prev[v] is not None:
                    path.append(v)
                    v=prev[v]
                return path[::-1]
            if n not in free or n in prev:continue
            prev[n]=v
            front.append(n)
    return None


def install(design,area,*,protect_connections=False):
    """Join exposed heat-pipe components without occupying any service port."""
    rows=design["place"]
    sources=set()
    spines=set()
    blocked=set()
    for e in rows:
        tiles=yard.tiles(e)
        blocked.update(tiles)
        if e["item"]=="heat-pipe":
            spines.add(tiles[0])
            if e["block"].startswith("plant"):sources.add(tiles[0])
    if not sources:raise ValueError("工区缺少已接热源的发电机组。")
    free=terrain.parse(area)-blocked
    for p in design["ports"]:free-=district._access(p)
    if protect_connections:
        import geo
        for e in rows:
            if geo.etype(e["item"])=="inserter":
                free.difference_update(geo.inserter_ends(dict(n=e["item"],d=I.DIR[e["direction"]],x=e["x"],y=e["y"])))
    added=[]
    reached=_walk(sources,spines)
    while len(reached)<len(spines):
        path=_join(reached,spines-reached.keys(),free)
        if not path:raise ValueError("在已勘察的陆地上无法把所有热管接回热源。请调整工区间距。")
        added.extend(path)
        free.difference_update(path)
        spines.update(path)
        reached=_walk(sources,spines)
    if protect_connections:
        for e in rows:
            if e.get("block")!="link"or not I.ENERGY.get(e["item"],{}).get("heat_kw"):continue
            cells=yard.tiles(e)
            if any((x+i,y+j)in reached for x,y in cells for i,j in heating.ADJACENT):continue
            path=_join(reached,set(cells),free)
            if not path:raise ValueError("跨区供水管线有无法保温的管口，请调整相邻工区的位置。")
            added.extend(path)
            free.difference_update(path)
            spines.update(path)
            reached=_walk(sources,spines)
    # The internal pipes of the heat station are independently validated
    # by power.py. Check each additional consumer in its final orientation.
    customers=0
    for e in rows:
        if e["block"].startswith("plant") or not I.ENERGY.get(e["item"],{}).get("heat_kw"):continue
        if not any((x+dx,y+dy) in reached for x,y in yard.tiles(e)for dx,dy in heating.ADJACENT):
            raise ValueError("仍有低温设备未被接通的热管覆盖。")
        customers+=1
    bp=yard.decode(design["blueprint"])
    for x,y in added:
        bp['entities'].append(dict(entity_number=len(bp['entities'])+1,name="heat-pipe",position=dict(x=x+.5,y=y+.5)))
        rows.append(dict(item="heat-pipe",x=x+.5,y=y+.5,direction="north",block="heat"))
    if added:
        design["blueprint"]=yard.encode(bp)
        design["materials"]["heat-pipe"]=len(spines)
        design["footprint"]=yard.bounds(blocked|spines)
        x,y,u,v=design["footprint"]
        design["size"]=[u-x,v-y]
        design["clear"]=terrain.to_clear(area,design)
    return dict(connected=True,added=len(added),served=customers,furthest_hops=max(reached.values()),
                distribution_pipes=len(spines)-len(sources),status="routed")
