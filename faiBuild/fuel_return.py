"""Return recovered solid fuel to the two locomotive positions at the receiving stop."""
import heapq
import itertools

import district
from extraction import step
import geo
import industry as I
import tech
import yard

# LuaEntityPrototype.max_underground_distance in 2.1.26, including the exit.
REACH={"underground-belt":5,"fast-underground-belt":7,"express-underground-belt":9,"turbo-underground-belt":11}


def piece(name,t,d,**kw):
    return dict(item=name,x=t[0]+.5,y=t[1]+.5,direction=I.DIRNAME[d],block="return_fuel",**kw)


def squares(rows):
    return {t for e in rows for t in yard.tiles(e)}


def reach(start,face,goal,dest,free,under,avoid,belt,buried):
    """Route with turns above ground and straight, paired underpasses only."""
    if start not in free or goal not in free:return
    def h(p):return 10*(abs(p[0]-goal[0])+abs(p[1]-goal[1]))
    initial=start,face
    cost={initial:0}
    prev={initial:None}
    todo=[(h(start),0,initial)]
    while todo and len(prev)<=20000:
        _,spent,state=heapq.heappop(todo)
        if cost.get(state)!=spent:continue
        pt,incoming=state
        if pt==goal:
            if incoming==(dest+8)%16:continue
            rows=[piece(belt,pt,dest)]
            while prev[state]:
                state,edge=prev[state]
                rows.extend(reversed(edge))
            if len(squares(rows))==len(rows):return rows[::-1]
            continue
        def offer(p,out,weight,edge):
            candidate=p,out
            total=spent+weight
            if total>=cost.get(candidate,1e12):return
            prev[candidate]=state,edge
            cost[candidate]=total
            heapq.heappush(todo,(total+h(p),total,candidate))
        for d in geo.VEC:
            if d==(incoming+8)%16:continue
            to=step(pt,d)
            if to in free:
                offer(to,d,10+int(d!=incoming),[piece(belt,pt,d)])
        if not buried or pt in avoid:continue
        # The predecessor enters the input from the back. Leave a normal
        # belt after the output for a turn. Never tunnel into unknown tiles.
        blocked=False
        for j in range(1,REACH[buried]+1):
            p=step(pt,incoming,j)
            if p not in under or p in avoid:break
            if p not in free:blocked=True
            elif blocked and j>1 and step(p,incoming)in free:
                offer(step(p,incoming),incoming,10*(j+1)+42,
                      [piece(buried,pt,incoming,type="input"),piece(buried,p,incoming,type="output")])


def isolated(rows,buried):
    """Every new entrance must have one forward exit and vice versa."""
    if not buried:return True
    active=[r for r in rows if r["item"]==buried]
    for a in active:
        d=I.DIR[a["direction"]]
        pt=district._pt((a["x"],a["y"]))
        sign=1 if a["type"]=="input"else -1
        peers={district._pt((b["x"],b["y"])):b for b in active if b["direction"]==a["direction"]and b is not a}
        matches=[peers[p]for j in range(1,REACH[buried]+1)if (p:=step(pt,d,sign*j))in peers]
        if len(matches)!=1 or matches[0]["type"]==a["type"]:return False
    return True


def branch_line(base,face,belt,split,first,second,sides):
    rows=[]
    exits=[]
    for j in range(1,second+2):
        t=step(base,face,j)
        if j in (first,second):
            out=(face+sides[len(exits)])%16
            pair=step(t,out)
            e=piece(split,t,face)
            e["x"]+=(pair[0]-t[0])*.5
            e["y"]+=(pair[1]-t[1])*.5
            if set(yard.tiles(e))!={t,pair}:raise ValueError("分流器占地与朝向不符。")
            rows.append(e)
            begin=step(pair,face)
            rows.append(piece(belt,begin,out))
            exits.append((step(begin,out),out))
        else:rows.append(piece(belt,t,face))
    return rows,exits


def route(work,source,ports,fuel,mask,belt,researched):
    if len(fuel)!=2 or source.get("fluid") or source["item"]!="solid-fuel":
        raise ValueError("回送需要一个固体燃料副产物出口和两个机车燃料口。")
    split=belt.replace("transport-belt","splitter")
    underground=belt.replace("transport-belt","underground-belt")
    valid=tech.Tech(researched)
    if not valid.entity(split):raise ValueError("请先解锁配套的分流器。")
    buried=underground if valid.entity(underground)else None
    base=district._pt(source["belt"])
    main=I.DIR[source["flow"]]
    reserved=set()
    for p in ports:
        if p is not source:reserved.update(district._access(p))
    avoid=set()
    for e in work:
        typ=geo.etype(e["item"])
        d=I.DIR[e["direction"]]
        if typ=="inserter":
            reserved.update(geo.inserter_ends(dict(n=e["item"],d=d,x=e["x"],y=e["y"])))
        if typ in geo.BELT_TYPES:
            for t in yard.tiles(e):
                if t!=base and e.get("type")!="input":reserved.add(step(t,d))
                if e["item"]==buried:
                    for i in range(-REACH[buried],REACH[buried]+1):avoid.add(step(t,d,i))
    free=mask-reserved-squares(work)
    goals=[(district._port(p),I.DIR[p["flow"]])for p in fuel]
    if not all(pt in free for pt,d in goals):raise ValueError("机车燃料接驳格被挡住。")
    choices=[]
    attempts=0
    for first,second in ((1,3),(1,4),(2,4),(1,5),(2,5),(3,5),(2,6),(3,6),(4,6),(4,7),(5,7),(6,8),(7,9),(8,10)):
        last=step(base,main,second+1)
        spare={step(last,main),step(last,main,2)}
        if not spare<=free:continue
        for sides in itertools.product((4,-4),repeat=2):
            line,exits=branch_line(base,main,belt,split,first,second,sides)
            taken=squares(line)
            if not taken<=free or len(taken)!=len(line)+2:continue
            open_set=free-taken-spare
            if not all(pt in open_set for pt,d in exits):continue
            for a,b in itertools.product((0,1),repeat=2):
                if attempts>=32:break
                attempts+=1
                i,j=a,b
                (p,d),(q,back)=exits[i],exits[1-i]
                (t,target),(u,other)=goals[j],goals[1-j]
                one=reach(p,d,t,target,open_set-{q,u},mask,avoid,belt,buried)
                if not one:continue
                two=reach(q,back,u,other,open_set-squares(one),mask,avoid,belt,buried)
                if not two:continue
                rows=line+one+two
                if not isolated(rows,buried):continue
                pairs=sum(e["item"]==buried for e in rows)//2
                score=(len(rows)+5*pairs,pairs,len(rows))
                output=dict(source,belt=[last[0]+.5,last[1]+.5],block="return_fuel",
                            note="两条机车补料带均满后，剩余固体燃料仍需持续收货。")
                plan=dict(from_belt=list(base),overflow=list(last),feeds=[list(v)for v,d in goals],
                          splitters=2,underground_pairs=pairs,belts=len(rows)-2-2*pairs)
                choices.append((score,rows,output,plan))
        if choices or attempts>=32:break
    if not choices:raise ValueError("固体燃料出口无法同时绕回两台机车并保留溢流，请换侧或扩大卸车区。")
    return min(choices,key=lambda v:v[0])[1:]
