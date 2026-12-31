"""A self-contained scrap line with bulk, unfiltered outlets on both sides."""
import math

from faiThink.core.registry import position
from faiThink.planners.power_poles import bridge
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS, footprint, part
from faiThink.skills.power import rotate


def link_power(wm,group,extra_rods=3,extra_batteries=8):
    """Join nearby island grids. Scatter additional rods on powered dry tiles."""
    site = Site(wm)
    poles = [tuple(position(d)) for p in group for d in p["parts"]
             if d["item"] in ("small-electric-pole","medium-electric-pole")]
    rods = [tuple(position(d)) for p in group for d in p["parts"] if d["item"]=="lightning-rod"]
    if not poles or not all(wm.visible(q) for q in poles):
        return []
    connected = [poles.pop(0)]
    rows = []
    while poles:
        dist,a,b = min((math.dist(a,b),a,b) for a in connected for b in poles)
        if dist>7.5:
            try:
                path = bridge(site,a,b,7.5)
            except ValueError:
                return []
            for d in path:
                rows.append(d)
                site.busy.update(footprint(d))
                connected.append(tuple(position(d)))
        connected.append(b)
        poles.remove(b)
    supplied = {(math.floor(x)+i,math.floor(y)+j) for x,y in connected
                for i in range(-2,3) for j in range(-2,3)}
    for _ in range(extra_rods):
        points = [(x+.5,y+.5) for x,y in supplied if site.free((x,y))]
        if not points:
            break
        pos = max(points,key=lambda v:(min((math.dist(v,r) for r in rods),default=0),v))
        rods.append(pos)
        rows.append(part("lightning-rod",*pos))
        site.busy.update(footprint(rows[-1]))
    # A battery needs only one tile in pole range. Keep the inner tiles for access.
    options = {(x+i,y+j) for x,y in supplied for i in (0,1) for j in (0,1)}
    candidates = [part("accumulator",x,y) for x,y in sorted(options)]
    for _ in range(extra_batteries):
        possible = [r for r in candidates if site.fits([r])]
        if not possible:
            break
        chosen = min(possible,key=lambda r:len(supplied.intersection(footprint(r))))
        rows.append(chosen)
        site.busy.update(footprint(chosen))
    return rows


def salvage_rows(x,y,turns=0,drills=2):
    # Feeding the two columns from opposite sides leaves room for two 3x3 drills.
    # Poles close both front ejection tiles. Arms take all products from the sides.
    names = tuple(DELTAS)
    def add(name,a,b,face="north"):
        i,j = rotate((a-1,b-3),turns)
        return part(name,x+i,y+j,names[(names.index(face)+turns)%4])
    rows = [add("lightning-rod",-.5,6.5),add("medium-electric-pole",-.5,4.5),
            add("medium-electric-pole",2.5,4.5),
            add("medium-electric-pole",.5,8.5),add("medium-electric-pole",1.5,8.5)]
    rows.extend(add("accumulator",i,j) for j in (10,12) for i in (-1,1,3))
    rows += [add("recycler",1,6,"south"),add("steel-chest",-1.5,5.5),
             add("fast-inserter",-.5,5.5,"east"),add("steel-chest",3.5,5.5),
             add("fast-inserter",2.5,5.5,"west")]
    for offset,face,u in [(-1.5,"east",.5),(3.5,"west",1.5)][:drills]:
        rows += [add("steel-chest",u,2.5),add("fast-inserter",u,3.5,"north"),
                 add("electric-mining-drill",offset,2.5,face)]
    return rows


def salvage_site(wm,number):
    site = Site(wm)
    patch = {(x,y):n for r in wm.view.get("resources",[]) if r["name"]=="scrap" for x,y,n in r["tiles"]}
    if not patch:
        return
    # A hand-placed drill needs scrap under its 3x3 footprint even when the
    # 5x5 mining area would reach a deposit. Use the latter for scoring only.
    amount = {}
    valid = set()
    for (x,y),n in patch.items():
        for i in range(x-2,x+3):
            for j in range(y-2,y+3):
                amount[i,j] = amount.get((i,j),0)+n
                if abs(x-i)<=1 and abs(y-j)<=1:
                    valid.add((i,j))
    options = []
    for drills in (2,1):
        for turn in range(4):
            template = salvage_rows(0,0,turn,drills)
            offsets = [tuple(map(math.floor,position(d))) for d in template if d["item"]=="electric-mining-drill"]
            cells = set().union(*(footprint(d) for d in template))
            for i,j in valid:
                x,y = i-offsets[0][0],j-offsets[0][1]
                if not all((x+u,y+v) in valid for u,v in offsets):
                    continue
                ore = [amount.get((x+u,y+v),0) for u,v in offsets]
                if min(ore)<100 or not all(site.free((x+u,y+v)) for u,v in cells):
                    continue
                score = math.dist((x,y),wm.pos)-min(36,sum(ore)/600)
                options.append((score,x,y,turn,drills))
        if options:
            break
    if options:
        _,x,y,turn,drills = min(options)
        rows = salvage_rows(x,y,turn,drills)
        if not site.fits(rows):
            raise ValueError("废料回收单元存在重叠")
        return wm.registry.register("fulgora-recovery-"+str(number),wm.surface,wm.tick,"salvage",rows,
               machine=position(rows[11]),outlets=[position(rows[i]) for i in (12,14)],
               drills=[position(d) for d in rows if d["item"]=="electric-mining-drill"],
               pole=position(rows[1]),burners=[],inputs=[],product="holmium-ore")
