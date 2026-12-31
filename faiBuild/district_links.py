"""Route single-item material links between fully transformed project blocks."""
from collections import defaultdict
import math

import geo
import industry as I
import layout
import orient
import router
import tech
import yard


def _tile(point):
    return tuple(map(math.floor,point))


def _step(a,b):
    return next(k for k,v in geo.VEC.items()if v==(b[0]-a[0],b[1]-a[1]))


class SiteRouter(router.Router):
    """Keep both ends and the entire buried corridor on surveyed land."""
    def __init__(self,rows,allowed,researched):
        b=layout.Build()
        for e in rows:
            pos=yard.tiles(e)[0]
            b.add(e["item"],*pos,I.DIR.get(e.get("direction"),0),type=e.get("type"))
        super().__init__(b,"transport-belt",tech.Tech(researched))
        self.allowed=allowed
        self.protect=defaultdict(set)
        for e in b.ents:self._remember(e)
        self.refresh()

    def _remember(self,e):
        if e["name"]=="pipe-to-ground":
            import pipe_segments
            tile=e["tx"],e["ty"]
            d=router.opp(e["d"])
            j=pipe_segments.buried_partner(self.b,self.b.occ[tile])
            if j is not None:
                for gap in range(1,router.PTG_MAX+1):
                    pos=router.add(tile,d,gap)
                    if self.b.occ.get(pos)==j:break
                    self.protect[e["name"],d%8].add(pos)
            return
        if geo.etype(e["name"])!="underground-belt"or e.get("type")!="input":return
        t=e["tx"],e["ty"]
        d=e["d"]
        # Also protect previously empty gaps inside buried runs. Placing a
        # shorter parallel pair there would silently steal an existing end.
        reach=next((m for u,_,m in router.UG.values()if u==e["name"]),11)
        for j in range(1,reach+1):
            pos=router.add(t,d,j)
            i=self.b.occ.get(pos)
            if i is not None:
                other=self.b.ents[i]
                if other["name"]==e["name"]and other["d"]==d and other.get("type")=="output":break
            self.protect[e["name"],d%8].add(pos)

    def free(self,t):
        return t in self.allowed and t not in self.b.occ and t not in self.reserved

    def ug_line_clear(self,t,d,k,kind):
        beyond=router.add(t,d,k+1)
        reserved=self.protect[kind,d%8]
        if t in reserved or beyond in reserved:return False
        for j in range(1,k+1):
            u=router.add(t,d,j)
            if u not in self.allowed:return False
            i=self.b.occ.get(u)
            if i is not None and self.b.ents[i]["name"]==kind and self.b.ents[i]["d"]%8==d%8:return False
        return True

    def from_inlet(self,start,finish,initial,target):
        """Start at the constrained end, but emit a forward, directed belt.

        A buried pair uses one search edge and two surface tiles. On reversal
        the old entrance is the new exit, not the preceding surface belt.
        """
        fed=self.fed
        self.fed=fed-{start}
        try:
            _,path=self.astar_belt([(finish,router.opp(target),0,None)],{start:router.opp(initial)})
        finally:
            self.fed=fed
        if not path or self.self_cross(path):
            return
        forward=[(start,initial,False)]
        for i in range(len(path)-2,-1,-1):
            tile,d,buried=path[i]
            if buried:
                entrance=router.add(path[i-1][0],d)
                forward.append((entrance,router.opp(d),True))
            else:
                forward.append((tile,router.opp(path[i+1][1]),False))
        return forward

    def connect(self,begin,end,reserved,belt,techs,*,longer=False,fast=False,from_inlet=False):
        self.reserved=reserved
        self.belt=belt
        self.alternate_exits=longer
        grade="fast-transport-belt" if fast and belt=="transport-belt" else belt
        self.ug,self.splitter,self.ug_max=router.UG[grade]
        self.allow_ug=techs.entity(self.ug)
        start,finish=begin[1],end[1]
        src,goal=begin[0],end[0]
        if not self.belt_ok(start,start=True) or not self.belt_ok(finish,start=start==finish):return
        initial=_step(src,start)
        target=_step(finish,goal)
        if from_inlet and start!=finish:
            path=self.from_inlet(start,finish,initial,target)
        else:
            _,path=self.astar_belt([(start,initial,0,None)],{finish:target})
        if not path or self.self_cross(path):return
        first=len(self.b.ents)
        self.lay_belt(path,target)
        return self.export(first)

    def export(self,first):
        made=[]
        for e in self.b.ents[first:]:
            d=e["d"]
            v=dict(item=e["name"],x=e["x"],y=e["y"],direction=orient.NAME[geo.VEC[d]],block="link")
            if e.get("type"):v["type"]=e["type"]
            made.append(v)
            self._remember(e)
        return made


def connect(rows,ports,mask,islands,requests,issues,researched,demands,offers=None,*,longer=False):
    from district import _port,_access
    endpoints={}
    paired=set()
    techs=tech.Tech(researched)
    for src,dst,item in requests:
        feeds=[p for p in ports if p["block"]==src and p["kind"]=="output" and p["item"]==item]
        uses=[p for p in ports if p["block"]==dst and p["kind"]=="input" and p["item"]==item]
        detail=dict(source=src,target=dst,item=item)
        if len(feeds)!=1 or len(uses)!=1:
            issues.append(I.issue("transfer","接入需要唯一的供料口和收料口。",**detail))
            continue
        a,z=feeds[0],uses[0]
        if id(a)in paired or id(z)in paired:
            issues.append(I.issue("tap","多路连接应先单独规划分流与合流。",**detail))
            continue
        rate=z.get("feed_per_min",demands.get(dst.split("#")[0],{}).get(item,0))
        liquid=bool(a.get("fluid") and z.get("fluid"))
        point="pipe" if liquid else "belt"
        if not a.get(point) or not z.get(point) or bool(a.get("fluid"))!=bool(z.get("fluid")):
            issues.append(I.issue("interface","跨区接口类型或位置不符。",**detail))
            continue
        if liquid:
            belt=None
            supply=(offers or {}).get(src.split("#")[0],{}).get(item)
            if supply is not None and supply+.0001<rate:
                issues.append(I.issue("flow_rate","上游流量不足，无法满足用液端的进料预算。",**detail,required=rate,available=supply))
                continue
        else:
            # Use the conservative one-lane capacity. A short stub might side-load.
            belt=next((n for n,v in I.plan.BELTS.items()if v*30>=rate and techs.entity(n)),None)
            if not belt:
                issues.append(I.issue("capacity","单侧带速或当前科技无法满足供料，请拆分。",**detail))
                continue
        start,end=_port(a),_port(z)
        if start not in islands or islands.get(end)!=islands[start]:
            issues.append(I.issue("connection","接口间没有连续的已勘察陆地，请改用跨岛运输。",**detail))
            continue
        avoid=set()
        for p in ports:
            if p is a or p is z:continue
            # A pipe can turn on its first free tile. Reserving a second
            # tile here would cover the neighbouring steel belt inlet on
            # refined concrete, even when blocked_ports accepts the block.
            if p.get("fluid"):avoid.add(_port(p))
            else:avoid.update(_access(p))
        other={_port(p)for p in ports if p.get('fluid')and p is not a and p is not z}
        endpoints[src,dst,item]=((_tile(a[point]),start),(_tile(z[point]),end),avoid,belt,rate,other)
        paired.update((id(a),id(z)))
    if not endpoints:return [],ports,[]
    route=list(endpoints)
    choices=[route]
    if len(route)>1:
        bylen=sorted(route,key=lambda k:math.dist(endpoints[k][0][1],endpoints[k][1][1]))
        choices.extend([bylen,list(reversed(bylen)),list(reversed(route))])
    seen=set()
    best=None
    for order in choices:
        if tuple(order) in seen:continue
        seen.add(tuple(order))
        obj=SiteRouter(rows,mask,researched)
        extra=[]
        edges=[]
        failures=[]
        for key in order:
            a,z,avoid,belt,rate,other=endpoints[key]
            src,dst,item=key
            if belt is None:
                import pipe_segments
                first=len(obj.b.ents)
                route_spec,error=pipe_segments.route(obj,a,z,avoid,other,techs)
                if error:
                    failures.append(I.issue("pipe",error,source=src,target=dst,item=item))
                    continue
                result=obj.export(first)
                edges.append(dict(source=src,target=dst,item=item,start=a[1],end=z[1],tiles=len(result),
                                  fluid=True,pipe="pipe",demand_per_min=rate,**route_spec))
                extra+=result
                continue
            # A boxed-in receiving port can reject a 200-tile route in a few
            # steps. Starting at the mine would explore the entire map first.
            reverse=longer and dst=="existing-inlet" and len(order)==1 and math.dist(a[1],z[1])>90
            result=obj.connect(a,z,avoid,belt,techs,longer=longer,from_inlet=reverse)
            # Optionally reuse the same surface belts and bridge a longer
            # occupied span. The higher tier must actually be available.
            if not result and longer and belt=="transport-belt" and techs.entity("fast-underground-belt"):
                result=obj.connect(a,z,avoid,belt,techs,longer=True,fast=True,from_inlet=reverse)
            if not result:
                failures.append(I.issue("connection","找不到可用的陆地物流通道，请增加间隔或换用跨岛运输。",source=src,target=dst,item=item))
                continue
            buried=sum(t.get("type")=="input"for t in result)
            edges.append(dict(source=src,target=dst,item=item,start=a[1],end=z[1],tiles=len(result),
                              underground_pairs=buried,belt=belt,demand_per_min=rate))
            extra+=result
        score=(len(failures),len(extra)+sum(3*e['underground_pairs']for e in edges))
        if best is None or score<best[0]:best=score,edges,extra,failures
        if not failures:break
    _,edges,extra,failures=best
    issues+=failures
    return edges,[p for p in ports if id(p)not in paired],extra
