"""Tile-exact rectangular fortifications for industrial districts and remote yards.

Bounds are inclusive wall tiles. A battlement is complete only when all four
sides close. The inner maintenance walk and all future turret footprints are
reserved even while only alternate positions are occupied.
"""
from collections import Counter
from math import floor

FACES=("north","east","south","west")
NORMAL=dict(zip(FACES,((0,-1),(1,0),(0,1),(-1,0))))
TOWER="flamethrower-turret"
WALL="stone-wall"
GATE="gate"
PIPE="pipe"
TUNNEL="pipe-to-ground"
INSET=10


def box(points,margin=18,minimum=64):
    points=list(points)
    if not points or margin<INSET+3:
        raise ValueError("缺少保护对象或内侧通道")
    limits=[]
    for a in zip(*points):
        left,right=floor(min(a))-margin,floor(max(a))+margin
        extra=max(0,minimum-1-(right-left))
        left-=extra//2
        right+=extra-extra//2
        limits.append((left,right+int((right-left)%2==0)))
    return [limits[0][0],limits[1][0],limits[0][1],limits[1][1]]


def contains(bounds,point,margin=0):
    l,t,r,b=bounds
    x,y=map(floor,point)
    return l+margin<=x<=r-margin and t+margin<=y<=b-margin


def perimeter(bounds,depth=0):
    """Walk exactly once over the corners; depth increases outwards."""
    l,t,r,b=bounds
    l-=depth
    t-=depth
    r+=depth
    b+=depth
    for x in range(l,r):
        yield "north",x,t
    for y in range(t,b):
        yield "east",r,y
    for x in range(r,l,-1):
        yield "south",x,b
    for y in range(b,t,-1):
        yield "west",l,y


def frame(bounds,face):
    l,t,r,b=bounds
    dx,dy=NORMAL[face]
    left,right=(l,r) if dy else (t,b)
    edge=dict(north=t,east=r,south=b,west=l)[face]
    def cell(i,d=0):
        return (i,edge+d*dy) if dy else (edge+d*dx,i)
    return left+INSET,right-INSET,cell


def windows(start,stop,holes):
    """Use opposing underground ends on the rear row. A rail can never
    run across a turret body. Align both ends to whole future gun slots."""
    spans=[]
    for a,b in sorted(holes):
        if a>b:
            raise ValueError("无效的过线带")
        u=a-1-(a-1-start)%2
        v=b+1+(stop-b-1)%2
        if spans and u<=spans[-1][1]:
            u=spans.pop()[0]
        if u<start or v>stop or v-u>11:
            raise ValueError("门或轨道与供油转角冲突")
        spans.append((u,v))
    return spans


def access(bounds,face,rails,avoid):
    left,right,cell=frame(bounds,face)
    holes=[(i-1,i) for i in rails]
    center=(left+right)//2
    for i in sorted(range(left+5,right-5),key=lambda a:abs(a-center)):
        if any(abs(i-v)<9 for v in rails) or any(abs(i-v)<5 for v in avoid):
            continue
        try:
            spans=windows(left+1,right-1,[*holes,(i,i+1)])
        except ValueError:
            continue
        return i,spans
    raise ValueError("没有可连通的内外检修口")


def row(name,cell,face,kind,direction="north",**kw):
    x,y=cell
    return dict(item=name,x=x+.5,y=y+.5,direction=direction,face=face,layer=kind,**kw)


def plan(bounds,*,rails=None,exclude=None,spacing=2,oil="crude-oil",teeth=4):
    """Plan all sides together. Rails are perpendicular straight track
    centre coordinates by side. Other supply lines go under the wall."""
    l,t,r,b=bounds
    if (not all(type(v) is int for v in bounds) or min(r-l,b-t)<45 or
            (r-l)%2!=1 or (b-t)%2!=1 or spacing not in (2,4) or teeth!=4):
        raise ValueError("防区尺寸、火焰塔间距或梅花桩排数不合法")
    if max(r-l,b-t)+5-2*INSET>320:
        raise ValueError("供油网超过跨度上限，需要拆分独立供油区域")
    rails=rails or {}
    exclude=exclude or {}
    if (set(rails)|set(exclude))-set(FACES):
        raise ValueError("未知防线方向")
    guns=[]
    pipes=[]
    belt=[]
    obstacles=[]
    gates={}
    passages={}
    spare=[]
    for face in FACES:
        dx,dy=NORMAL[face]
        left,right,cell=frame(bounds,face)
        tracks=sorted(set(rails.get(face,())))
        if any(type(i) is not int or i%2==0 for i in tracks):
            raise ValueError("轨道中心必须在奇数直轨上")
        door,spans=access(bounds,face,tracks,exclude.get(face,()))
        passages[face]=dict(door=door,tracks=tracks,tunnels=spans)
        for a,reason in [(door,"service")]+[(i-1,"rail") for i in tracks]:
            for i in (a,a+1):
                q=cell(i)
                if q in gates:
                    raise ValueError("重叠闸门")
                gates[q]=(face,reason)
        # One corner pipe bridges two perpendicular banks.
        if dy:
            for end in (left,right):
                pipes.append(row(PIPE,cell(end,-INSET),face,"oil",material=oil,corner=True))
        ends=set()
        for a,z in spans:
            for i,d in ((a,"west" if dy else "north"),(z,"east" if dy else "south")):
                pipes.append(row(TUNNEL,cell(i,-INSET),face,"oil",d,material=oil))
            ends.update(range(a,z+1))
        for n,i in enumerate(range(left+1,right,2)):
            if i in ends:
                continue
            x,y=cell(i,1-INSET)
            gun=dict(item=TOWER,x=x+(.5 if dx else 1),y=y+(.5 if dy else 1),
                     direction=face,face=face,layer="gun",material=oil)
            if spacing==2 or n%2==0:
                guns.append(gun)
            else:
                spare.append(gun)
                for j in (i,i+1):
                    pipes.append(row(PIPE,cell(j,-INSET),face,"oil",material=oil,reserved=True))
    for face,x,y in perimeter(bounds):
        q=(x,y)
        if q in gates:
            f,kind=gates[q]
            belt.append(row(GATE,q,f,"wall","east" if NORMAL[f][1] else "north",passage=kind))
        else:
            belt.append(row(WALL,q,face,"wall"))
    for depth in range(2,6):
        for face,x,y in perimeter(bounds,depth):
            if (x+y)%2:
                continue
            along=x if NORMAL[face][1] else y
            info=passages[face]
            if (info["door"]<=along<=info["door"]+1 or
                    any(i-1<=along<=i for i in info["tracks"])):
                continue
            obstacles.append(row(WALL,(x,y),face,"teeth",depth=depth))
    parts=belt+guns+pipes+obstacles
    return dict(bounds=list(bounds),spacing=spacing,oil=oil,parts=parts,spare=spare,passages=passages,
                counts=dict(Counter(r["item"] for r in parts)))


def cells(r):
    x,y=floor(r["x"]),floor(r["y"])
    if r["item"]!=TOWER:
        return {(x,y)}
    if NORMAL[r["direction"]][0]:
        return {(x+i,y+j) for i in (-1,0,1) for j in (-1,0)}
    return {(x+i,y+j) for i in (-1,0) for j in (-1,0,1)}


def audit(layout,assets,observed):
    """Use actual positions, orientation and fuel, not a blueprint receipt.
    Missing wall slots, empty turrets, lost pipes and uncovered assets
    are disjoint checks. No isolated local wall contributes to this count."""
    done=Counter()
    total=Counter()
    gaps={f:0 for f in FACES}
    for r in layout["parts"]:
        item=r["item"]
        phase=r["layer"]
        total[phase]+=1
        e=observed.get((r["x"],r["y"])) or {}
        if e.get("name")!=item or e.get("removing") or (item in (TOWER,TUNNEL,GATE)
                and e.get("direction")!=r["direction"]):
            if phase=="wall":
                gaps[r["face"]]+=1
            continue
        done[phase]+=1
        if item==TOWER and e.get("fluid")==layout["oil"] and e.get("amount",0)>0:
            done["fuel"]+=1
    outside=[q for q in assets if not contains(layout["bounds"],q,INSET+1)]
    sealed=done["wall"]==total["wall"] and not outside
    covered=sealed and done["fuel"]==total["gun"] and done["oil"]==total["oil"]
    return dict(sealed=sealed,covered=covered,complete=covered and not layout["spare"]
                and done["teeth"]==total["teeth"],done=dict(done),required=dict(total),
                gaps=gaps,outside=outside,spare=len(layout["spare"]))
