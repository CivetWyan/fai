"""Compose faiBuild bus taps before laying the trunks. All positions are tile centres."""
from dataclasses import dataclass, field
from math import floor

from faiThink.skills.base import DELTAS, footprint, part
from faiThink.skills.power import NAMES, plant, rotate

IRON, COPPER = "iron-plate", "copper-plate"
RED, GREEN = "automation-science-pack", "logistic-science-pack"
BELT = "transport-belt"


def tile(p):
    return tuple(map(floor, p))


def half(x, y):
    return [x + .5, y + .5]


def rotate_point(p, turns, dx=0, dy=0):
    x, y = rotate((p[0]-.5, p[1]-.5), turns)
    return [x + dx + .5, y + dy + .5]


def turn(name, turns):
    return NAMES[(NAMES.index(name)+turns)%4]


@dataclass
class Block:
    key: str
    rows: list = field(default_factory=list)
    ports: list = field(default_factory=list)
    lanes: list = field(default_factory=list)
    taps: list = field(default_factory=list)

    def add(self, name, x, y, facing="north", **opts):
        self.rows.append(part(name, x+.5, y+.5, facing, **opts))

    def port(self, kind, item, x, y, flow, rate):
        dx, dy = DELTAS[flow]
        sign = -1 if kind=="input" else 1
        self.ports.append(dict(block=self.key, kind=kind, item=item, flow=flow, belt=half(x,y),
                               feed_from=half(x+sign*dx,y+sign*dy), feed_per_min=rate))

    def cells(self, access=True):
        occupied=set()
        for r in self.rows:
            area=footprint(r)
            if occupied & area:
                raise ValueError(f"{self.key} 部件重叠 {occupied & area}")
            occupied |= area
        if access:
            for q in self.ports:
                a=tile(q["feed_from"])
                if a in occupied:
                    raise ValueError(f"{self.key} 接口被占用 {a}")
                occupied.add(a)
        return occupied

    def move(self, turns, dx, dy):
        def shift(xy):
            return rotate_point(xy,turns,dx,dy)
        def component(r):
            x,y=shift([r["x"],r["y"]])
            return dict(r, x=x,y=y,direction=turn(r["direction"],turns))
        result=Block(self.key)
        result.rows=[component(r) for r in self.rows]
        result.ports=[dict(p,belt=shift(p["belt"]),feed_from=shift(p["feed_from"]),
                           flow=turn(p["flow"],turns)) for p in self.ports]
        result.lanes=[dict(l,start=shift(l["start"]),end=shift(l["end"])) for l in self.lanes]
        result.taps=[dict(t,pos=shift(t["pos"])) for t in self.taps]
        return result


def simplify(row, section):
    # faiBuild's copper_to is a planning annotation in the source frame.
    # The small-pole graph is connected and checked again after siting.
    out={k:row[k] for k in ("item","x","y","direction","type","recipe") if k in row}
    out.setdefault("direction","north")
    out["section"]=section
    return out


def attach(fb, block, tech, lanes, target, rate, side, along, gap):
    """The splitter occupies precisely the indicated belt, never its neighbour."""
    edge=(max(lanes)+gap if side=="east" else min(lanes)-gap)
    bus={"lanes":[dict(item=name,flow="south",x=x,belt=BELT,**{"from":0,"to":along+64})
                  for x,name in lanes.items()]}
    plan=fb._call("bus_attach","design",target,rate,origin=(edge,along),bus=bus,researched=tech,
                  tier=1,base=",".join(lanes.values()),belt=BELT,metered=False)
    d=plan["design"]
    if (not d["validation"]["ok"] or not plan["validation"]["ok"] or plan["per_min"]<rate-.001
            or {t["item"] for t in plan["changes"]}!=set(lanes.values())
            or any(p["kind"]=="input" for p in d["ports"])):
        raise ValueError(f"{target} 总线支线未闭合")
    for t in plan["changes"]:
        if t["old"]!=BELT or t["new"]!="splitter" or lanes[t["tile"][0]]!=t["item"]:
            raise ValueError("分流器与原主干不相符")
        block.taps.append(dict(pos=half(*t["tile"]),item=t["item"],to=target))
    block.rows.extend(simplify(r,target) for r in d["place"])
    for p in d["ports"]:
        block.port("output",p["item"],*tile(p["belt"]),p["flow"],rate)


def trunk(block, lanes, end, rates):
    taps={tile(t["pos"]):t for t in block.taps}
    splitters={cell for r in block.rows if r["item"]=="splitter" for cell in footprint(r)}
    if len(taps)!=len(block.taps) or not taps.keys()<=splitters:
        raise ValueError("两个支线在同一格取料或漏放分流器")
    for x,item in lanes.items():
        block.port("input",item,x,0,"south",rates[item])
        for y in range(end+1):
            if (x,y) not in taps:
                block.add(BELT,x,y,"south",section="trunk",material=item)
        block.lanes.append(dict(item=item,start=half(x,0),end=half(x,end)))
    block.cells()


def smelters(fb, tech):
    b=Block("smelting")
    attach(fb,b,tech,{3:"coal",6:"iron-ore"},IRON,285,"east",4,12)
    attach(fb,b,tech,{0:"copper-ore",3:"coal"},COPPER,110,"west",7,12)
    trunk(b,{0:"copper-ore",3:"coal",6:"iron-ore"},14,
          {"copper-ore":110,"coal":180,"iron-ore":285})
    b.port("output","coal",3,14,"south",135)
    return b


def science(fb, tech, layout="opposite"):
    b=Block("production")
    lanes={0:COPPER,3:IRON}
    attach(fb,b,tech,lanes,RED,34,"east",5,12)
    attach(fb,b,tech,lanes,GREEN,36,"west" if layout=="opposite" else "east",
           9 if layout=="opposite" else 38,14)
    end=max(tile(t["pos"])[1] for t in b.taps)+10
    trunk(b,lanes,end,{IRON:270,COPPER:90})
    # Keep both main belts open below the final taps for additional districts.
    return b


def laboratory(count=16):
    """Opposite side-loading puts the two science packs on separate belt lanes."""
    if count<2 or count%2:
        raise ValueError("实验室成对布置")
    b=Block("laboratory")
    for side,pack,flow in ((-1,RED,"east"),(1,GREEN,"west")):
        b.port("input",pack,2*side,0,flow,36)
        for x in (1,2):
            b.add(BELT,x*side,0,flow,material=pack)
        for i in range(count//2):
            y=3*i+2
            b.add("lab",side*3,y)
            b.add("inserter",side,y,flow)
            if i%2==0:
                b.add("small-electric-pole",side,y+1)
    for y in range(3*(count//2)+1):
        b.add(BELT,0,y,"south",material="packs")
    b.cells()
    return b


def steam_row(n=5):
    """One water intake, one automatic feed belt and two engines per boiler."""
    b=Block("power")
    for i in range(n):
        row=plant(5*i,0,0,2)
        if i:
            row[0]=part("pipe",5*i+.5,.5)
        b.rows.extend(row)
        b.add("burner-inserter",5*i+3,1,"south")
    for x in range(3,n*5+1):
        b.add(BELT,x,2,"west",material="coal")
    b.port("input","coal",n*5,2,"west",n*27)
    b.cells()
    return b


def extraction(fb, area, tech, ore, rate, *, minimum=None, flow=None):
    q=fb._call("extraction","design",planet="nauvis",item=ore,per_min=rate,area=area,
               researched=tech,belt=BELT,machine="electric-mining-drill",horizon_min=25,flow=flow)
    d=q["design"]
    required = rate if minimum is None else minimum
    if not q["validation"]["ok"] or q["per_min"]<required-.001:
        raise ValueError(f"{ore} 可见矿区缺少持续出矿能力")
    b=Block("mine-"+ore)
    b.rows=[simplify(r,ore) for r in d["place"]]
    if len(d["ports"])!=1 or d["ports"][0]["kind"]!="output":
        raise ValueError(f"{ore} 矿带出口不唯一")
    p=d["ports"][0]
    b.port("output",ore,*tile(p["belt"]),p["flow"],min(rate,q["per_min"]))
    b.cells()
    return b
