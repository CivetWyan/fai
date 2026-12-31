"""Add an independent petroleum gas consumer to a belted refinery.

The gas plant feeds the very same solid fuel belt as the light oil plants.
A full plastic/sulfur outlet can then no longer stop light oil production
as long as rocket fuel is being consumed. No change to existing pipes.
"""

GAS="petroleum-gas"
RECIPE="solid-fuel-from-petroleum-gas"
FACES=("north","east","south","west")
VECTORS=((0,-1),(1,0),(0,1),(-1,0))


def branch(rows,*,offset=3):
    """Find the free upstream end of the solid fuel belt. Work in local coordinates."""
    plants=[r for r in rows if r.get("recipe")=="solid-fuel-from-light-oil"]
    if not plants or not any(r.get("recipe")=="advanced-oil-processing" for r in rows):
        return
    if any(r.get("recipe")==RECIPE for r in rows):
        return
    direction=plants[0]["direction"]
    if direction not in FACES or not all(r["direction"]==direction for r in plants):
        return
    turn=FACES.index(direction)
    dx,dy=VECTORS[turn]
    def face(k):
        return FACES[(turn+k)%4]
    end=max(plants,key=lambda r:dx*r["y"]-dy*r["x"])
    def xy(u,v):
        return end["x"]-u*dy-v*dx,end["y"]+u*dx-v*dy
    cells={(r["x"],r["y"]):r for r in rows}
    def get(u,v):
        return cells.get(xy(u,v),{})
    def belt(u):
        r=get(u,3)
        return r.get("item")=="transport-belt" and r["direction"]==face(-1)
    if offset not in (3,5) or not all(map(belt,range(1,5))):
        return
    pole=get(0,2).get("item")
    if pole not in ("small-electric-pole","medium-electric-pole"):
        return
    # Two underground pairs bridge the cracking and light oil headers.
    # Verify an unbroken surface connection to the labelled gas outlet.
    for u in (4,offset+(1 if offset==5 else -1)):
        for height in range(6,25):
            if get(u,-height).get("item")!="pipe":
                continue
            for i in range(u,u+20):
                header=get(i,-height)
                if header.get("item")!="pipe" or header.get("fluid",GAS)!=GAS:
                    break
                if header.get("fluid")==GAS and header.get("interface")=="output":
                    break
            else:
                continue
            if header.get("interface")!="output" or header.get("fluid")!=GAS:
                continue
            span=height-3
            mouths=[(1,0),(span+1,2)] if span<=10 else [(1,0),(11,2),(12,0),(span+1,2)]
            if span==11 or any(get(u,-height+j).get("item")=="pipe-to-ground" for j in range(1,span+2)):
                continue
            arm=min(offset,4)
            wire=arm+1
            positions=[(arm,2),(wire,2),*((i,j) for i in range(offset-1,offset+2) for j in (-1,0,1)),
                       *((u,-height+j) for j,k in mouths)]
            if any(get(i,j) for i,j in positions):
                continue
            def part(item,a,b,k=0,**kw):
                x,y=xy(a,b)
                return dict(item=item,x=x,y=y,direction=face(k),section="rocket-fuel",**kw)
            parts=[part("pipe-to-ground",u,-height+j,k,fluid=GAS) for j,k in mouths]
            parts.extend([part(pole,wire,2),part("chemical-plant",offset,0,recipe=RECIPE),
                          part("fast-inserter",arm,2)])
            return dict(parts=parts,supply=list(xy(u,-height)),delivery=list(xy(arm,3)),
                        gas_per_min=1200,solid_per_min=60)
