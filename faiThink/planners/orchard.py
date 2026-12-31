"""Locate agricultural towers around observed, mature crops on Gleba."""
import math

from faiThink.core.registry import position
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site
from faiThink.skills.base import footprint, part
from faiThink.skills.frontier import reachable, samples

FRUITS = {"yumako":"yumako-tree","jellynut":"jellystem"}
SOIL = {"yumako":"natural-yumako-soil","jellynut":"natural-jellynut-soil"}


def trees(wm,item):
    return [pos for _,pos in samples(wm,[FRUITS[item]])]


def remember(wm):
    """Remember landmarks, recheck the crop after arriving."""
    hints = wm.local.setdefault("groves",{})
    for item in FRUITS:
        group = {}
        for pos in trees(wm,item):
            key = ",".join(str(int(a//32)) for a in pos)
            group.setdefault(key,[]).append(pos)
        known = hints.setdefault(item,{})
        for key,r in list(known.items()):
            if key not in group and wm.visible(r["pos"]):
                del known[key]
        for key,points in group.items():
            mean = [sum(v)/len(v) for v in zip(*points)]
            known[key] = dict(pos=min(points,key=lambda p:math.dist(p,mean)),
                              count=len(points),tick=wm.view["t"])
    return hints


def best_grove(wm,item):
    options = remember(wm)[item].values()
    if not options:
        return
    return max(options,key=lambda v: min(v["count"],12)-math.dist(v["pos"],wm.pos)/25)["pos"]


def site(wm,item,source):
    area = Site(wm)
    wild = trees(wm,item)
    paths = reachable(wm)
    choices = []
    for x,y in {(math.floor(a)+i,math.floor(b)+j) for a,b in wild
                for i in range(-8,9) for j in range(-8,9)}:
        # Keep clear of the approach to each patch and maximize the first harvest.
        pos = [x+.5,y+.5]
        if math.dist(pos,source)>38 or (x,y) not in paths:
            continue
        row = part("agricultural-tower",*pos)
        if not area.fits([row]):
            continue
        count = sum(max(abs(x+.5-u),abs(y+.5-v))<=8.5 for u,v in wild)
        if not count:
            continue
        score = 8*count-math.dist(pos,source)-.07*paths[x,y]
        choices.append((score,x,y,row,count))
    for _,_,_,d,count in sorted(choices,reverse=True)[:50]:
        rows = [d]
        try:
            electrify(wm,rows,[d],source)
        except ValueError:
            continue
        return wm.registry.register("farm-"+item,wm.surface,wm.tick,"agriculture",rows,
                         machine=position(d),product=item,outlet=position(d),initial_trees=count)
    raise ValueError("果园附近没有可通电的塔位")
