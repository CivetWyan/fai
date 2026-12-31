"""Join recent overlapping visible views and reserve maintenance access on known land."""
from collections import Counter,deque
import math

import geo
import industry as I
import terrain


def _tick(value):
    return I.required(value,"tick",integer=True,hi=2**53-1,allow_zero=True)


def _hazards(rows,x0,y0,points,clearance):
    h,w=len(rows),len(rows[0])
    # Merge horizontal spans before painting neighboring observations.
    spans=[[]for _ in rows]
    for x,y in points:
        y-=y0
        x-=x0
        if x+clearance<0 or x-clearance>=w:continue
        for j in range(max(0,y-clearance),min(h,y+clearance+1)):
            dx=math.isqrt(clearance*clearance-(j-y)**2)
            a,b=max(0,x-dx),min(w,x+dx+1)
            if a<b:spans[j].append((a,b))
    for j,line in enumerate(spans):
        end=0
        for a,b in sorted(line):
            for i in range(max(a,end),b):
                if rows[j][i]!="?":rows[j][i]="!"
            end=max(end,b)


class _Footprints:
    """Index only visible tiles. Do not mix part of an old factory with a newer empty view."""
    def __init__(self,left,top,w,h):
        self.x,self.y,self.w,self.h=left,top,w,h
        self.by_tile={}
        self.entries={}
        self.bounds={}
        self.mixed=set()

    def add(self,v,t):
        import survey
        x,y=v["origin"]
        w,h=len(v["grid"][0]),len(v["grid"])
        sample={}
        for e in v.get("entities")or []:
            tiles=survey.footprint(e)
            cells=[(a-self.x,b-self.y) for a,b in tiles
                   if 0<=a-self.x<self.w and 0<=b-self.y<self.h]
            seen=[p for p in cells if 0<=(i:=p[0]+self.x-x)<w and 0<=(j:=p[1]+self.y-y)<h
                  and v["grid"][j][i]!="?"]
            if not seen:continue
            key=(*e["pos"],e.get("unit",e.get("unit_number")),e["name"],e.get("ghost"),
                 e.get("quality","normal"),e.get("dir"),e.get("recipe"),e.get("io"),
                 e.get("force"),e.get("upgrade_to"),e.get("upgrade_quality"),e.get("deconstruct"))
            previous=self.entries.get(key)
            if previous and t==previous[0]:
                both=previous[1].keys() & e.keys()
                if any(previous[1][k]!=e[k] for k in both & {"status","items","health","temp","frozen","input","fluid","use_filters","filter_mode","filters"}):
                    self.mixed.add((t,key))
                # Merge a same-tick GUI reading with its matching visible unit.
                base=e if previous[1].get("summary") else previous[1]
                info={k:r[k] for r in (previous[1],e) for k in ("use_filters","filter_mode","filters") if k in r}
                self.entries[key]=t,dict(base,**info) if info else base
            elif not previous or t>previous[0]:
                self.entries[key]=t,e
                self.bounds[key]=cells
            for cell in seen:sample.setdefault(cell,set()).add(key)
        return sample

    def accept(self,cell,values,simultaneous):
        if simultaneous and self.by_tile.get(cell)!=values:
            if values:self.by_tile.setdefault(cell,set()).update(values)
            return False
        if values:self.by_tile[cell]=values
        else:self.by_tile.pop(cell,None)
        return True

    def finish(self,rows,now,surface,collect):
        active={k for group in self.by_tile.values()for k in group}
        bad=set()
        by_unit={}
        for key in active:
            if key[2] is not None:
                other=by_unit.setdefault(key[2],key)
                if other!=key:bad.update((other,key))
            if (self.entries[key][0],key)in self.mixed or any(
                    key not in self.by_tile.get(p,())or rows[p[1]][p[0]]=="?" for p in self.bounds[key]):
                bad.add(key)
        for key in bad:
            for i,j in self.bounds[key]:rows[j][i]="?"
        if collect is not None:
            found=[]
            for key,(tick,e)in self.entries.items():
                if key in active and key not in bad and all(rows[j][i]!="?"for i,j in self.bounds[key]):
                    found.append(dict(e,observed_tick=tick))
            found.sort(key=lambda e:(*e["pos"],e["name"],str(e.get("unit"))))
            collect.update(surface=surface,t=now,entities=found,entities_total=len(found))
        return len(bad)


def merge(views,*,bounds=None,at_tick=None,max_age=1800,keep_resources=True,hazards=(),clearance=16,_capture=None):
    """Newest visible data wins. A clipped entity list invalidates only its visible cells."""
    import survey
    if not isinstance(views,list)or not 1<=len(views)<=128:raise ValueError("需要 1 至 128 个带时间和地表的视野。")
    if not isinstance(keep_resources,bool):raise ValueError("keep_resources 应为布尔值。")
    max_age=_tick(max_age)
    clearance=I.required(clearance,'clearance',hi=2048,integer=True,allow_zero=True)
    data=[]
    surface=None
    pixels=entities=0
    for v in views:
        if not isinstance(v,dict)or not v.get("surface"):raise ValueError("每张视野都需要 surface。")
        if surface and v["surface"]!=surface:raise ValueError("不能拼接不同地表。")
        surface=v["surface"]
        v=survey.expand_view(v)
        entities+=len(v.get("entities")or [])
        if entities>150000:raise ValueError("组合视野的实体总数过多，请分批巡检。")
        t=_tick(v.get("tick",v.get("t")))
        x,y=I.coord(v["origin"])
        w,h=survey._rows(v["grid"])
        pixels+=w*h
        if pixels>8_000_000:raise ValueError("拼图快照过多，请分批选取。")
        data.append((t,x,y,x+w,y+h,v))
    data.sort(key=lambda x:x[:5])
    now=data[-1][0]if at_tick is None else _tick(at_tick)
    if now<data[-1][0]:raise ValueError("存在晚于 at_tick 的快照。")
    if not bounds:
        left,top=min(v[1]for v in data),min(v[2]for v in data)
        right,bottom=max(v[3]for v in data),max(v[4]for v in data)
    else:
        left,top=I.coord(bounds[:2])
        right,bottom=I.coord(bounds[2:])
    w,h=right-left,bottom-top
    if w<1 or h<1 or w*h>1_000_000:raise ValueError("指定拼图范围需为 1 到 100 万格。")
    rows=[["?"]*w for _ in range(h)]
    # A byte per cell indexes a distinct capture time in this request.
    stamps=[bytearray(w) for _ in range(h)]
    distinct=sorted({r[0]for r in data})
    ids={t:i+1 for i,t in enumerate(distinct)}
    retired=clipped=overlap=used=0
    points={}
    # Simultaneous conflicting samples retain the more restrictive observation.
    rank={t:i for i,t in enumerate(".~oD#^R!?")}
    footprints=_Footprints(left,top,w,h)
    pads=False
    terr=set()
    territory_frames=0
    for t,x0,y0,x1,y1,v in data:
        if t<now-max_age:
            retired+=1
            continue
        for name,pt in survey._hazards(v):
            if pt:
                x,y=map(math.floor,pt)
                if left-clearance<=x<right+clearance and top-clearance<=y<bottom+clearance:
                    points[x,y]=dict(name=name,tile=[x,y],tick=t)
        if any((e.get("ghost")or e.get("name"))=="cargo-landing-pad" for e in v.get("entities",[])):pads=True
        a,b,c,d=max(left,x0),max(top,y0),min(right,x1),min(bottom,y1)
        if a>=c or b>=d:continue
        part=survey.from_view(dict(v,enemies=[]),bounds=[a,b,c,d],keep_resources=keep_resources)
        cut=bool(part.get("truncated"))
        if part.get("territory_checked"):
            territory_frames+=1
            terr.update(map(tuple,part.get("territory",())))
        clipped+=int(cut)
        used+=1
        sid=ids[t]
        sample={} if cut else footprints.add(v,t)
        for j,line in enumerate(part["rows"],b-top):
            raw=v['grid'][top+j-y0]
            chars=rows[j]
            stamp=stamps[j]
            for i,tag in enumerate(line,a-left):
                if raw[left+i-x0]=="?":continue
                if stamp[i]:
                    overlap+=1
                if not footprints.accept((i,j),sample.get((i,j)),stamp[i]==sid) or cut:tag="?"
                if stamp[i]==sid and rank[chars[i]]>=rank[tag]:continue
                chars[i]=tag
                stamp[i]=sid
    if not used:raise ValueError("所选范围内缺少有效期内的视野，请重新观测。")
    if len(points)*min(h,2*clearance+1)>2_000_000:raise ValueError("区域过大，请分片勘察。")
    disputed=footprints.finish(rows,now,surface,_capture)
    _hazards(rows,left,top,points,clearance)
    age=Counter()
    for j,line in enumerate(stamps):
        age.update(now-distinct[d-1]for i,d in enumerate(line) if d and rows[j][i]!="?")
    summary=dict(frames=len(data),used=used,expired=retired,clipped=clipped,max_age=max_age,
                 oldest_age=max(age,default=None),overlap=overlap,known=sum(age.values()),pending=w*h-sum(age.values()))
    summary.update(disputed=disputed)
    if _capture is not None:_capture['observations']=summary
    extra={}
    if surface=="vulcanus":
        visible=[]
        for x,y in sorted(terr):
            x0,y0=x*32-left,y*32-top
            if any("!" in r[max(0,x0):max(0,x0+32)] for r in rows[max(0,y0):max(0,y0+32)]):
                visible.append([x,y])
        extra.update(territory_checked=territory_frames==used,territory=visible)
    return survey.normalize(dict(origin=[left,top],rows=["".join(r)for r in rows],surface=surface,snapshot_tick=now,**extra,
                           observations=summary,hazards=list(hazards),observed=list(points.values()),pad_seen=pads))


def reserve(area,access):
    """Keep a contiguous four-way walkway between specified service points."""
    if not isinstance(access,list)or not 1<=len(access)<=32:raise ValueError("需要 1 至 32 条检修通道。")
    x0,y0=area["origin"]
    rows=list(map(list,area["rows"]))
    pins={tuple(t["tile"])for key in ("inputs","outputs")for t in area.get(key,[])}
    reserved=set()
    routes=[]
    for entry in access:
        a,b=I.coord(entry["start"]),I.coord(entry["end"])
        r=I.required(entry.get('radius',0),"radius",integer=True,hi=6,allow_zero=True)
        def clear(x,y):
            return all(terrain.zone(area,(i,j))in ".I" and (i,j)not in pins
                       for i in range(x-r,x+r+1)for j in range(y-r,y+r+1))
        if not clear(*a)or not clear(*b):raise ValueError("通道端点或其净空被占用、越界或未勘察。")
        prev={a:None}
        todo=deque([a])
        checked={a}
        while todo and b not in prev:
            x,y=todo.popleft()
            for dx,dy in sorted(geo.VEC.values(),key=lambda z:abs(x+z[0]-b[0])+abs(y+z[1]-b[1])):
                t=x+dx,y+dy
                if t in checked:continue
                checked.add(t)
                if clear(*t):
                    todo.append(t)
                    prev[t]=(x,y)
        if b not in prev:raise ValueError("检修通道不连通，请调整端点、位置或宽度。")
        p=b
        path=[]
        while p is not None:
            path.append(p)
            x,y=p
            for j in range(y-r,y+r+1):
                for i in range(x-r,x+r+1):
                    rows[j-y0][i-x0]="A"
                    reserved.add((i,j))
            p=prev[p]
        path.reverse()
        turns=[list(t)for i,t in enumerate(path)if i in (0,len(path)-1) or
               path[i-1][0]+path[i+1][0]!=2*t[0] or path[i-1][1]+path[i+1][1]!=2*t[1]]
        routes.append(dict(start=a,end=b,width=2*r+1,length=len(path),waypoints=turns))
    out=dict(area,rows=["".join(r)for r in rows],service_routes=routes,access_tiles=len(reserved))
    out.pop("access",None)
    return out
