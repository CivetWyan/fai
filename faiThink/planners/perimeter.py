"""Plan independent enclosures around production, mining and loading facilities."""
from collections import Counter,defaultdict
from math import dist,floor
from functools import lru_cache

from faibuild import perimeter as fb
from faiThink.core.registry import position,slot_key,contents
from faiThink.skills.base import direction,footprint

CORE={"assembling-machine-1","assembling-machine-2","assembling-machine-3","steel-furnace",
      "stone-furnace","electric-furnace","oil-refinery","chemical-plant","lab","roboport",
      "rocket-silo","cargo-landing-pad","boiler","steam-engine","steam-turbine","nuclear-reactor",
      "centrifuge","foundry","electromagnetic-plant","biochamber","cryogenic-plant","offshore-pump"}
MINE={"pumpjack","electric-mining-drill","big-mining-drill"}
LINES={"transport-belt","fast-transport-belt","underground-belt","fast-underground-belt"}
TRACK={"straight-rail","curved-rail-a","curved-rail-b","half-diagonal-rail"}
POLES={"small-electric-pole","medium-electric-pole","big-electric-pole","substation"}


def facilities(wm):
    """Collect original footprints, including repairable losses and approved
    expansions. A raid or a temporary mining hiatus cannot shrink a wall."""
    for key,p in wm.registry.projects.items():
        if (p.get("surface")!=wm.surface or p.get("owner")!="self"
                or p.get("status")=="abandoned" or p.get("perimeter")):
            continue
        for r in p["parts"]+p.get("rails",[]):
            if slot_key(wm.surface,position(r)) not in p.get("dry_slots",{}):
                yield key,p,r


def spread(points):
    return tuple((min(i)+max(i))*.5 for i in zip(*points))


def districts(wm):
    """Cluster adjacent resource rows first. Match each loading station to
    its source, even when there is a long belt between the apron and drills."""
    home=wm.local["base"]
    main=[(floor(home[0]),floor(home[1]))]
    lots=defaultdict(list)
    kinds={}
    terminals=[]
    for key,p,r in facilities(wm):
        name=r["item"]
        if name in CORE:
            main.extend(footprint(r))
        elif name in MINE:
            lots[key].extend(footprint(r))
            kinds[key]="crude-oil" if name=="pumpjack" else (
                p.get("reserve_ore") or p.get("resource") or p.get("product") or "ore")
        elif name=="train-stop" and p["status"]!="retired":
            stop=next((s for s in p.get("stops",[]) if isinstance(s,dict) and position(s)==position(r)),{})
            if stop.get("role")=="load":
                terminals.append((p.get("mine"),p.get("product"),position(r),p))
            else:
                main.extend(footprint(r))
                if stop.get("role")=="drop":
                    main.extend(footprint(row).pop() for row in p["parts"]
                                if row["item"] in ("iron-chest","steel-chest","fast-inserter") and dist(position(row),position(r))<28)
    groups=[]
    for key,lot in lots.items():
        center=spread(lot)
        if (abs(center[0]-home[0])<=137 and abs(center[1]-home[1])<=137
                and not any(mid==key for mid,_,_,_ in terminals)):
            main.extend(lot)
            continue
        close=[g for g in groups if any(dist(center,c)<64 for c in g["centers"])]
        row=dict(ids=[key],centers=[center],assets=list(lot),products={kinds[key]},stops=[])
        for g in close:
            groups.remove(g)
            row["products"].update(g["products"])
            for k in ("ids","centers","assets"):
                row[k].extend(g[k])
        groups.append(row)
    for mid,ore,q,p in terminals:
        if not groups:
            main.append(q)
            continue
        match=min(groups,key=lambda g:(mid not in g["ids"],ore not in g["products"],
                                       min(dist(c,q) for c in g["centers"])))
        if min(dist(c,q) for c in match["centers"])>206 and mid not in match["ids"]:
            match=dict(ids=[p["id"]],centers=[q],assets=[],products={ore or "freight"},stops=[])
            groups.append(match)
        match["stops"].append(q)
        match["assets"].extend(footprint(r).pop() for r in p["parts"] if dist(position(r),q)<=23)
        match["assets"].append(q)
    out=dict(main=dict(assets=main,ids=[],products=["factory"],stops=[]))
    for g in groups:
        g["products"]=sorted(g["products"])
        out["field-"+min(g["ids"])]=g
    return out


def draft(key,site,home):
    a=site["assets"]
    if key=="main":
        # Reserve a full production block around the spawn before oil. The
        # final wall takes the union of this envelope and actual facilities.
        x,y=map(floor,home)
        a=[*a,(x-115,y-96),(x+110,y+112)]
        return fb.box(a,21)
    # Room for the loop, unloading equipment and service lane of a yard.
    return fb.box(a,20,minimum=108 if site["stops"] or dist(spread(a),home)>275 else 78)


def indices(rows):
    """Keep a single obstacle map for all candidate sides and rail offsets."""
    xs=defaultdict(list)
    ys=defaultdict(list)
    for _,p,r in rows:
        item=r["item"]
        if item in (fb.WALL,fb.GATE) or p.get("perimeter"):
            continue
        if item in TRACK:
            if item=="straight-rail" and direction(r.get("direction"))%4==0:
                item="track-x" if direction(r.get("direction"))%8==4 else "track-y"
                x,y=map(floor,position(r))
                xs[x].append((y,item))
                ys[y].append((x,item))
                continue
            x,y=map(floor,position(r))
            for i in range(-4,5):
                xs[x+i].append((y,"curve"))
                ys[y+i].append((x,"curve"))
            continue
        for x,y in footprint(r):
            xs[x].append((y,item))
            ys[y].append((x,item))
    return xs,ys


def side(bounds,face,idx):
    lo,hi,cell=fb.frame(bounds,face)
    dx,dy=fb.NORMAL[face]
    vertical=bool(dx)
    by=idx[0 if vertical else 1]
    cuts=set()
    avoid=set()
    penalty=0
    for d in range(-13,6):
        at=cell(0,d)[0 if vertical else 1]
        for k,name in by.get(at,()):
            if not lo-15<=k<=hi+15:
                continue
            if name==("track-x" if vertical else "track-y"):
                if not lo+2<k<hi-2:
                    return
                if -12<=d<=4:
                    cuts.add(k)
                continue
            if name.startswith("track-") or name=="curve":
                return
            if name in LINES:
                avoid.add(k)
                penalty+=int(d in (-10,0))*3+int(name.endswith("underground-belt"))
            elif name in POLES:
                penalty+=int(d in (-10,-9,-8,0,2,3,4,5))*9
                avoid.add(k)
            elif name in ("pipe","pipe-to-ground"):
                penalty+=int(-12<=d<=-7 or d>=0)*14
                avoid.add(k)
            elif name in CORE or name in MINE or name in ("train-stop","rail-signal","rail-chain-signal"):
                return
            else:
                penalty+=int(d>=0 or d<=-8)*24
    try:
        fb.access(bounds,face,cuts,avoid)
    except ValueError:
        return
    return penalty,sorted(cuts),sorted(avoid)


def fit(bounds,idx,*,limit=42,protected=None):
    """Move the whole side to a straight rail window. Never leave a hole
    at a turnout, a signal or a corner to make the preview look complete."""
    b=list(bounds)
    for face,j,sign in (("east",2,1),("west",0,-1),("north",1,-1),("south",3,1)):
        choices=[]
        for extra in range(-4,limit+1,2):
            t=b.copy()
            t[j]+=sign*extra
            # A new loading or fuelling platform may move two opposite
            # faces. Allow the opposite side to consume its own 4-tile
            # margin before enforcing the final fluid envelope.
            if (t[2]-t[0]>335+(4 if face=="east" else 0)
                    or t[3]-t[1]>335+(4 if face!="south" else 0)):
                continue
            if protected:
                u,v,s,z=protected
                if max(t[0]-s,u-t[2],t[1]-z,v-t[3])<12:
                    continue
            if candidate:=side(t,face,idx):
                choices.append((candidate[0]+abs(extra),t))
        if not choices:
            raise ValueError("需重新规划直轨过墙位置 "+face)
        b=min(choices)[1]
    rails={}
    avoid={}
    for f in fb.FACES:
        result=side(b,f,idx)
        if not result:
            raise ValueError("转角无法通过 "+f)
        _,rails[f],avoid[f]=result
    return dict(bounds=b,rails=rails,exclude=avoid)


@lru_cache(24)
def assemble(bounds,tracks,avoid,spacing):
    return fb.plan(bounds,rails=dict(tracks),exclude=dict(avoid),spacing=spacing)


def layout(zone,spacing=2):
    def entries(name):
        return tuple((k,tuple(v)) for k,v in zone.get(name,{}).items())
    return assemble(tuple(zone["bounds"]),entries("rails"),entries("exclude"),spacing)


def anchored(wm,key,site,idx,protected):
    """Retain a built footprint through changes in route scores.

    Recheck the safety margin, new tracks, obstacles and neighbouring districts.
    The actual parts take precedence over a newer, unbuilt preview. A gate for
    a reserved track may already be installed before the railway reaches it.
    """
    prior=wm.mem.get("factory_bus",{}).get("enclosures",{}).get(key,{})
    votes=Counter()
    for p in wm.registry.projects.values():
        bounds=p.get("outline")
        if (p.get("perimeter")!=key or p.get("surface")!=wm.surface or p.get("owner")!="self"
                or p.get("status") in ("abandoned","retired") or not bounds or len(bounds)!=4):
            continue
        n=len(p.get("confirmed",{}).keys()-p.get("missing_units",{}).keys())
        if n:
            votes[tuple(bounds)]+=n
    for bounds,_ in votes.most_common():
        if not all(fb.contains(bounds,q,margin=fb.INSET+4) for q in site["assets"]):
            continue
        if protected:
            l,t,r,b=bounds
            u,v,s,z=protected
            if max(l-s,u-r,t-z,v-b)<12:
                continue
        rails={}
        avoid={}
        for face in fb.FACES:
            check=side(bounds,face,idx)
            if not check:
                break
            _,tracks,excluded=check
            reserved=prior.get("rails",{}).get(face,())
            rails[face]=sorted(set(tracks).union(reserved))
            avoid[face]=prior.get("exclude",{}).get(face,excluded)
        else:
            area=dict(bounds=list(bounds),rails=rails,exclude=avoid)
            try:
                layout(area)
            except ValueError:
                continue
            return area


def draft_all(wm):
    sites=districts(wm)
    idx=indices(facilities(wm))
    zones={}
    for name,site in sites.items():
        bounds=draft(name,site,wm.local["base"])
        try:
            protected=zones.get("main",{}).get("bounds")
            area=anchored(wm,name,site,idx,protected) or fit(bounds,idx,protected=protected)
            counts=layout(area)["counts"]
        except ValueError as e:
            area=dict(bounds=bounds,blocked=str(e))
            counts={}
        zones[name]=dict(area,counts=counts,products=site["products"],sources=site["ids"],
                         stations=len(site["stops"]),assets=len(site["assets"]))
    for name,zone in zones.items():
        l,t,r,b=zone["bounds"]
        for other,x in zones.items():
            if name==other:
                continue
            u,v,s,z=x["bounds"]
            if max(l-s,u-r,t-z,v-b)<12:
                zone["blocked"]="防区重叠 "+other
    return zones
