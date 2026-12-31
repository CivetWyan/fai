"""Illustrative deposits for the outpost workbench and disposable trial worlds."""
def field(w,*deposits,width=76,height=66,shore=None,rock=None):
    rows=[list("."*width)for i in range(height)]
    resources=[]
    liquids={}
    for item,x,y,r in deposits:
        pts=[]
        for i in range(-r,r+1):
            for j in range(-r,r+1):
                if i*i+j*j<=r*r:pts.append([x+i,y+j,1003+31*i-23*j])
        resources.append(dict(name=item,tiles=pts))
    if shore:
        item,x,y,m,n=shore
        tiles=[]
        for i in range(x,x+m):
            for j in range(y,y+n):
                rows[j][i]="~"
                tiles.append([i,j])
        liquids[item]=tiles
    if rock:
        x,y,m,n=rock
        for i in range(x,x+m):
            for j in range(y,y+n):rows[j][i]="^"
    return dict(surface=w,origin=[0,0],rows=["".join(r)for r in rows],resources=resources,liquids=liquids)


def cases():
    def plan(w,area,at,item,n,kind="line",**opts):
        return dict(kind="outpost",planet=w,area=area,anchor=at,plant=dict(kind=kind,item=item,per_min=n,**opts),productivity_pct=20)
    return dict(
        gear=plan("nauvis",field("nauvis",("iron-ore",13,12,6),rock=(20,17,9,3)),[29,30],"iron-gear-wheel",60,base="-coal"),
        steam=plan("nauvis",field("nauvis",("iron-ore",12,26,7),("coal",58,35,6),
            shore=("water",28,51,32,14)),[30,21],"iron-plate",60,"powered",options=dict(base="-coal")),
        circuit=plan("nauvis",field("nauvis",("iron-ore",21,10,7),("copper-ore",59,30,6),
            rock=(23,18,7,4)),[27,26],"electronic-circuit",60,base="-coal"),
        water=plan("fulgora",field("fulgora",("scrap",28,11,7),rock=(29,20,4,2)),[20,28],"water",300,"reclaim"),
        hot=plan("vulcanus",field("vulcanus",("calcite",21,10,5),("tungsten-ore",10,36,6),
              shore=("lava",47,7,19,32)),[29,20],"tungsten-plate",15),
        brick=plan("gleba",field("gleba",("stone",48,12,7)),[24,28],"stone-brick",30))
