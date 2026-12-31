"""Give each exported fluid a physically reachable buffer at the edge."""
import geo
import router
import tech


def _points(inlet,direction,side):
    dx,dy=geo.VEC[direction]
    def at(x,y):
        return inlet[0]+dx*x-side*dy*y,inlet[1]+dy*x+side*dx*y
    tank={at(u,v)for u in (1,2,3)for v in (0,1,2)}
    corner=min(x for x,y in tank),min(y for x,y in tank)
    outlet=at(4,2)
    external=at(5,2)
    # The two opposite corners of a tank are open. Align one to the
    # incoming pipe and leave a straight connection beyond the other.
    orientation=(direction-4+(4 if side<0 else 0))%8
    return corner,orientation,outlet,external,tank|{outlet,external,at(6,2)}


def _possible(b,net):
    x,y=zip(*b.occ)
    lo,hi=min(x),max(x)
    top,bottom=min(y),max(y)
    result=set()
    for i in net:
        e=b.ents[i]
        if e["name"]!="pipe":continue
        x,y=e["tx"],e["ty"]
        for bump in (0,2,-2,4,-4):
            for gap,v,p in ((hi-x,4,(hi+1,y+bump)),(x-lo,12,(lo-1,y+bump)),
                            (y-top,0,(x+bump,top-1)),(bottom-y,8,(x+bump,bottom+1))):
                result.add((gap+abs(bump),v,p))
    return sorted(result)


def _header(b,port,r):
    net=set(port.get("net",()))
    # A single machine header may not have needed routing yet.
    work=[tuple(port["belt_tile"])]
    while work:
        t=work.pop()
        i=r.fluid.get(t)
        if i is None or i in net or b.ents[i]["name"]!="pipe":continue
        net.add(i)
        work+= [router.add(t,v)for v in geo.VEC]
    return net


def _attach(b,port,plan,unlocked,mirror):
    r=router.Router(b,plan["belt"],unlocked)
    r.refresh(keep_ports={id(port)})
    r.reserved.update(r.arm|r.fed)
    for q in b.ports:
        if q is port or "feed_from" not in q:continue
        t=q["belt_tile"]
        f=q["feed_from"]
        r.reserved.add((2*f[0]-t[0],2*f[1]-t[1]))
    net=_header(b,port,r)
    if not net:raise ValueError("找不到可用的出口管网。")
    x,y=zip(*b.occ)
    if not getattr(b,"box",None):r.box=min(x)-12,min(y)-12,max(x)+12,max(y)+12
    attempts=0
    for _,direction,inlet in _possible(b,net):
        if not r.pipe_ok(inlet,net):continue
        for side in (1,-1):
            corner,d,out,feed,used=_points(inlet,direction,side)
            halo={router.add(t,v)for t in used for v in geo.VEC}-used-{inlet}
            if not all(r.free(t) for t in used):continue
            if any(t in r.fluid or t in r.fluid_feed for t in halo):continue
            # Keep other lines and their already reserved external approaches clear.
            reserved=r.reserved
            r.reserved=reserved|used|halo
            r.block=set()
            path=None
            for _ in range(3):
                path=r.astar_pipe(net,set(),end_tile=inlet)
                if not path:break
                dup=r.self_cross(path)
                if not dup:break
                r.block|=dup
                path=None
            r.block=set()
            r.reserved=reserved
            attempts+=1
            if not path or (any(z[2]for z in path)and not unlocked.entity("pipe-to-ground")):
                if attempts>24:raise ValueError("无法为 "+port["item"]+" 布置独立储罐管路。")
                continue
            r.lay_pipe(path)
            b.add("storage-tank",*corner,d^4 if mirror else d,duty="outlet:"+port["item"])
            b.add("pipe",*out)
            port.update(belt_tile=list(out),feed_from=list(feed),buffer="storage-tank",
                        note="外接用料或排出管道。储罐只提供短时缓冲，满罐会导致停机。")
            return
    raise ValueError("没有空间为 "+port["item"]+" 放置独立储罐与外接管口。")


def attach(b,p,mirror=False):
    unlocked=tech.Tech(p.get("researched"))
    if not unlocked.entity("storage-tank"):raise ValueError("尚未解锁储液罐。")
    ports=[q for q in b.ports if q["kind"]=="output"and q.get("fluid")]
    if not ports:raise ValueError("这条线没有外排液体。")
    for q in ports:_attach(b,q,p,unlocked,mirror)
    b.notes.append("全部液体出口已接入边缘储罐。仍要按计划流量持续排出，不能用空罐代替下游。")



def manifest(d):
    """Read the final positions after rotation and section replication."""
    from collections import defaultdict
    import plan
    p=d.get("plan") or {}
    groups=defaultdict(list)
    for e in d.get("place",[]):
        if e["item"]!="storage-tank" or not str(e.get("duty","")).startswith("outlet:"):continue
        name=e["duty"].split(':',1)[1]
        groups[name].append(e)
    limits=[]
    for name,tanks in sorted(groups.items()):
        ports=[x for x in d["ports"] if x.get("buffer") and x["item"]==name]
        rate=p.get("per_min") if name==p.get("target") else plan.line_surplus(p["stages"],name)*60
        for tank in tanks:
            x,y=tank["x"],tank["y"]
            port=min(ports,key=lambda e:abs(e["pipe"][0]-x)+abs(e["pipe"][1]-y))
            ports.remove(port)
            q=dict(item=name,tank=[x,y],capacity=25000,pipe=port["pipe"],feed_from=port["feed_from"])
            if rate and rate>0 and len(tanks)==1:
                q.update(per_min=round(rate,6),empty_fill_seconds=round(25000*60/rate,1))
            limits.append(q)
    return limits
