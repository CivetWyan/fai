"""Short fluid headers with underground crossings. Keep the heat network connected to the tower."""
from collections import defaultdict,deque
import heapq
import itertools
import math

import geo
import heating
import industry as I
import layout
import router


class FitError(ValueError):
    pass


def add(t,v,n=1):
    return t[0]+n*v[0],t[1]+n*v[1]


def ports(recipe,name,x,y,d):
    boxes=geo.fluid_conns(name,d)
    for kind,key in (("input","ingredients"),("output","results")):
        available={a["index"]:a for a in boxes if a["ptype"]==kind}
        fluids=[v['name']for v in I.plan.R[recipe][key]if v["type"]=="fluid"]
        pins=geo.fluid_groups(available,layout.spread(available,len(fluids)),recipe,kind)
        if len(fluids)>len(pins):raise FitError("设备缺少流体接口。")
        for fluid,group in zip(fluids,pins):
            a=available[group[0]]
            yield fluid,add((x+a["col"],y+a["row"]),geo.VEC[a['side']])


class Network:
    def __init__(self,b,fluid_stubs,weight=20):
        self.b=b
        self.labels={}
        self.stubs=defaultdict(list)
        self.restrict=set(getattr(b,"sealed",()))
        self.under=set()
        self.weight=weight
        for fluid,t in fluid_stubs:
            if t in self.labels and self.labels[t]!=fluid:raise FitError("流体端点重叠。")
            if t in self.restrict or t in b.occ:raise FitError("流体端点被占用。")
            self._pipe(fluid,t)
            self.stubs[fluid].append(t)
        for e in b.ents:
            if e.get("recipe"):
                for a in geo.fluid_conns(e["name"],e['d']):
                    p=add((e["tx"]+a['col'],e["ty"]+a['row']),geo.VEC[a['side']])
                    if p not in b.occ:self.restrict.add(p)
        xs,ys=zip(*b.occ)
        self.box=min(xs)-3,min(ys)-3,max(xs)+3,max(ys)+3
        self.zone={(x,y)for x in range(self.box[0],self.box[2]+1)for y in range(self.box[1],self.box[3]+1)}
        self.edge={t for t in self.zone if t[0]in(self.box[0],self.box[2]) or t[1]in(self.box[1],self.box[3])}

    def _pipe(self,name,t):
        if t in self.labels:
            if self.labels[t]!=name:raise FitError("管道重叠。")
            return
        if any(self.labels.get(add(t,v),name)!=name for v in geo.VEC.values()):raise FitError("流体混接。")
        self.labels[t]=name
        self.b.add('pipe',*t)

    def _path(self,name,net,ends):
        free=self.zone-self.b.occ.keys()-self.restrict
        # The side ports of a pipe-to-ground are sealed. Only its explicit
        # open neighbour is above ground, and is already a labelled pipe.
        for t,label in self.labels.items():
            if label!=name:
                for v in geo.VEC.values():free.discard(add(t,v))
        ends=ends&(free|set(self.stubs[name]))
        if not ends:raise FitError("流体边缘不可达 "+name)
        allowed=free|ends
        pq=[]
        dist={}
        prev={}
        serial=itertools.count()
        near=not ends.issubset(self.edge)
        def heuristic(t):
            x,y=t
            if near:return 2*min(abs(x-u)+abs(y-v)for u,v in ends)
            a,b,c,d=self.box
            return 2*min(x-a,y-b,c-x,d-y)
        def push(p,t,c,jump):
            if dist.get(t,1e10)<=c:return
            dist[t]=c
            prev[t]=p,jump
            heapq.heappush(pq,(c+heuristic(t),next(serial),c,t))
        for start in sorted(net):push(None,start,0,None)
        while pq:
            _,_,c,t=heapq.heappop(pq)
            if c!=dist[t]:continue
            if t in ends:
                path=[]
                while t is not None:
                    parent,jump=prev[t]
                    path.append((t,jump))
                    t=parent
                return path[::-1]
            for d,v in geo.VEC.items():
                u=add(t,v)
                # A ground pipe just stepped over, or an underground mouth
                # just exited, cannot double as the next underground inlet.
                prev_tile,jump=prev[t]
                if u==prev_tile or jump and u==jump[1]:continue
                if u in allowed:
                    push(t,u,c+5,None)
                if u not in free:continue
                axis=d%8
                if (u,axis)in self.under:continue
                # A hop has a normal pipe at each end and two underground mouths.
                for k in range(2,router.PTG_MAX+2):
                    z=add(t,v,k)
                    if z not in self.zone or (z,axis)in self.under:break
                    if k<3 or z not in free:continue
                    end=add(z,v)
                    if end in allowed:push(t,end,c+self.weight+2*k,(u,z,d))
        raise FitError("无法布管 "+name)

    def _route(self,name,net,ends):
        path=self._path(name,net,ends)
        for t,jump in path[1:]:
            if jump:
                a,z,d=jump
                if a in self.b.occ or z in self.b.occ:raise FitError("地下管交叉。")
                self.b.add("pipe-to-ground",*a,(d+8)%16)
                self.b.add("pipe-to-ground",*z,d)
                for i in range(abs(a[0]-z[0])+abs(a[1]-z[1])+1):
                    key=add(a,geo.VEC[d],i),d%8
                    if key in self.under:raise FitError("地下管配对冲突。")
                    self.under.add(key)
            if t in self.b.occ and t not in self.labels:raise FitError("地下管出口受阻。")
            self._pipe(name,t)
            net.add(t)
        return path[-1][0]

    def route(self,inputs,outputs):
        nets={}
        for name,stubs in sorted(self.stubs.items(),key=lambda x:(-len(x[1]),x[0])):
            net=nets[name]={stubs[0]}
            remain=set(stubs[1:])-net
            while remain:
                self._route(name,net,remain)
                remain-=net
        for name in [*sorted(inputs),*sorted(outputs)]:
            if name not in nets:raise FitError("缺少流体接点 "+name)
            edge=self.edge-interior_corners(self.box)
            used={tuple(p["belt_tile"])for p in self.b.ports}
            edge={t for t in edge if all(abs(t[0]-u)+abs(t[1]-v)>1 for u,v in used)}
            p=self._route(name,nets[name],edge)
            d,v=next((d,v)for d,v in geo.VEC.items()if add(p,v)not in self.zone)
            self.b.port("input"if name in inputs else"output",name,p,step=v,flow=(d+8)%16 if name in inputs else d,fluid=True)
        return self.labels


def interior_corners(box):
    a,b,c,d=box
    return {(a,b),(a,d),(c,b),(c,d)}


def heat(b,roots):
    """All branches start at one of the actual four heat connectors."""
    source=set(roots)
    need={i for i,e in enumerate(b.ents)if I.ENERGY.get(e['name'],{}).get("heat_kw")}
    demand=sum(I.ENERGY[b.ents[i]['name']]["heat_kw"] for i in need)
    if demand>40000:raise FitError("单工区供热功率不足。")
    xs,ys=zip(*b.occ)
    used=set(b.occ)-source
    keep=set(heating._reserve(b.ports,b.occ))
    fy,ty=min(ys)-1,max(ys)+2
    free={(x,y)for x in range(min(xs)-1,max(xs)+2)for y in range(fy,ty)
          if (x,y)not in used and (x,y)not in keep}
    covered=defaultdict(set)
    for t,i in b.occ.items():
        if i in need:
            for v in heating.ADJACENT:
                u=add(t,v)
                if u in free:covered[u].add(i)
    tree=set(source)
    for t in tree:need.difference_update(covered[t])
    while need:
        prev=dict.fromkeys(sorted(tree))
        queue=deque(prev)
        best=None
        while queue:
            choices=[]
            for _ in range(len(queue)):
                t=queue.popleft()
                for v in geo.VEC.values():
                    u=add(t,v)
                    if u not in free or u in prev:continue
                    prev[u]=t
                    queue.append(u)
                    hits=covered.get(u,set())&need
                    if hits:choices.append((len(hits),u))
            if choices:
                best=max(choices)[1]
                break
        if best is None:
            e=b.ents[min(need)]
            raise FitError(f"热管无法到达 {e['name']} {(e['tx'],e['ty'])}。")
        while best not in tree:
            tree.add(best)
            need.difference_update(covered[best])
            best=prev[best]
    for t in sorted(tree-source):b.add("heat-pipe",*t)
    dist={t:1 for t in source}
    q=deque(source)
    while q:
        t=q.popleft()
        for v in geo.VEC.values():
            u=add(t,v)
            if u in tree and u not in dist:
                dist[u]=dist[t]+1
                q.append(u)
    assert tree==set(dist)
    return dict(demand_kw=demand,pipes=len(tree),longest_hops=max(dist.values()),
                threshold_c=heating.FACTS["threshold_c"],uncovered=0,status="integrated")
