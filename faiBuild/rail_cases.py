"""Survey-shaped rail trials. Dry stations, visible ore and a wet crossing."""
def make(world="fulgora",*,vertical=False,reverse=False,wagons=1,full=False,direct=False):
    sea="o"if world=="fulgora"else "~"
    def xy(x,y):
        if reverse:x=84-x
        if vertical:return [y,x]
        return [x,y]
    def tile(x,y):
        p,q=xy(x+.5,y+.5)
        return [int(p-.5),int(q-.5)]
    a=xy(-62,-56)
    b=xy(146,58)
    x0,y0=min(a[0],b[0]),min(a[1],b[1])
    x1,y1=max(a[0],b[0]),max(a[1],b[1])
    rows=[["."]*(x1-x0)for j in range(y0,y1)]
    for j in range(-56,58):
        for i in range(-62,146):
            x,y=tile(i,j)
            if 14+(j//8)%3<=i<69-(j//11)%3:rows[y-y0][x-x0]=sea
            elif ((i in (-44,-43)and -15<=j<=18)or (i in (78,79)and -45<=j<-21)
                  or (i in (-28,-27)and 9<=j<14)):rows[y-y0][x-x0]="#"
    ore={"fulgora":"scrap","nauvis":"iron-ore","gleba":"stone"}[world]
    target={"fulgora":dict(kind="reclaim",item="water",per_min=300,outlet_tanks=False),
            "nauvis":dict(kind="line",item="iron-gear-wheel",per_min=60,base="-coal"),
            "gleba":dict(kind="line",item="stone-brick",per_min=60)}[world]
    tiles=[[*tile(i,j),800+((i*17+j*53)%401)] for i in range(-36,-3)for j in range(16,32)]
    area=dict(origin=[x0,y0],rows=["".join(line)for line in rows],surface=world,
              resources=[dict(name=ore,tiles=tiles)])
    r=dict(kind="railworks",planet=world,start=xy(1,1),end=xy(83,1),item=ore,area=area,
           wagons=wagons,productivity_pct=20,horizon_min=120,dock_layout="standard",load_order="front",aisle=0)
    if not full and wagons==1:
        r.update(batch=600 if world=="fulgora"else 240,cycle_seconds=84)
    if direct:r["per_min"]=300*wagons if world=="fulgora"else 120*wagons
    else:r["plant"]=target
    return r


def shorelines():
    """A dry span at the requested centre with rocky terminal approaches."""
    result={}
    for key,name in (("small","delta"),("gear","lake"),("brick","lagoon")):
        r=cases()[key]
        a=r["area"]
        x0,y0=a["origin"]
        rows=[list(row)for row in a["rows"]]
        dx,dy=[(v>u)-(v<u) for u,v in zip(r["start"],r["end"])]
        for t,w in ((-10,0),(-16,0),(-19,0),(-13,1),(-9,2),(91,1),(99,-1),(100,0),(102,1)):
            x=r["start"][0]+t*dx-w*dy
            y=r["start"][1]+t*dy+w*dx
            rows[y-y0][x-x0]="#"
        a["rows"]=["".join(row)for row in rows]
        result[name]=dict(r,search=10,name="FB-Isles-"+name)
    return result


def alternate():
    result={}
    for key,r in cases().items():
        if key not in ("small","pair","double"):continue
        for field in ("dock_layout","load_order","aisle"):r.pop(field)
        r["name"]="FB-Quick-"+key
        result[key+"auto"]=r
    return result


def cases():
    return {"feed":dict(make(direct=True),name="FB-Raw-Scrap"),"small":make(),"full":dict(make(full=True),name="FB-Full-Scrap"),
            "double":make(wagons=2,vertical=True,direct=True),"pair":make(wagons=2,reverse=True),
            "gear":make("nauvis",vertical=True),"brick":make("gleba",reverse=True)}
