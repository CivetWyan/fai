"""Reserve a return belt round an existing landing pad and lab science intake.

Coordinates are integer tile indices. u points along the existing fourth lab
belt, v points outwards from the labs. Only the proposed tail turns in place.
No entity needs to move while planning the site.
"""

PACKS=("space-science-pack","electromagnetic-science-pack","metallurgic-science-pack",
       "agricultural-science-pack","cryogenic-science-pack")
STEPS={"north":(0,-1),"east":(1,0),"south":(0,1),"west":(-1,0)}
FACES={v:k for k,v in STEPS.items()}


def layout(start,heading,length):
    if heading not in STEPS or not isinstance(length,int) or length<3 or length%3:
        raise ValueError("invalid pad to lab belt")
    dx,dy=STEPS[heading]
    x,y=start
    def pos(u,v):
        return x+u*dx-v*dy,y+u*dy+v*dx
    corners=[(0,0),(length,0),(length,2),(0,2),(0,5),(-10,5),(-10,-5),(0,-5),(0,0)]
    belt={}
    for a,b in zip(corners,corners[1:]):
        i,j=pos(*a)
        m,n=pos(*b)
        step=(int(m>i)-int(m<i),int(n>j)-int(n<j))
        while (i,j)!=(m,n):
            if (i,j) in belt:
                raise ValueError("belt overlaps itself")
            belt[i,j]=FACES[step]
            i+=step[0]
            j+=step[1]
    # Two small poles cover all five arms, with room for a dedicated
    # spoilage outlet on the outer return opposite the pad.
    # Keep the purple-science T junction clear in the tile immediately
    # outside the top return belt. The intake is on the back of the pad.
    arms={pos(-9,k):dict(item=pack,direction=heading,reader=pos(-10,k))
          for k,pack in zip((-4,-2,-1,0,1),PACKS)}
    poles=[pos(-9,-3),pos(-9,2),pos(-5,6)]
    tail=pos(length,0)
    existing={pos(i,0) for i in range(1,length+1)}
    waste=dict(arm=pos(-11,0),direction=heading,pole=pos(-11,-1),tower=pos(-13,0))
    free=(set(belt)-existing-{pos(0,0)})|set(arms)|set(poles)
    future={waste["arm"],waste["pole"]}|{pos(i,j) for i in range(-14,-11) for j in range(-1,2)}
    return dict(belt=belt,arms=arms,poles=poles,tail=tail,existing=existing,
                waste=waste,reserve=free|future)


def gates(plan,limit=24):
    """A separate red wire per reader. Read the entire closed belt without summing the same pack twice."""
    import layout as drawing
    if not 1<=limit or (limit+2)*len(PACKS)>len(plan["belt"])*3:
        raise ValueError("insufficient circulating belt capacity")
    b=drawing.Build()
    for (x,y),arm in plan["arms"].items():
        reader=arm["reader"]
        item=arm["item"]
        b.add("transport-belt",*reader,4*list(STEPS).index(plan["belt"][reader]))
        b.add("fast-inserter",x,y,4*list(STEPS).index(arm["direction"]),
              filters=[item],override_stack_size=1,
              circuit=dict(enable_if=[item,"<",limit],read=list(reader),mode="entire_belt_hold"))
    return drawing.to_blueprint(b,dict(target=PACKS[0],per_min=30))
