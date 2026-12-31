"""Copper connections for a robot-built belt workshop, in final placement coordinates."""
from collections import Counter
from itertools import combinations
from math import dist

from faiThink.core.registry import position

REACH={"small-electric-pole":7.5,"medium-electric-pole":9}


def wires(rows):
    poles={i:r for i,r in enumerate(rows,1) if r["item"] in REACH}
    groups={i:{i} for i in poles}
    degree=Counter()
    spanning=[]
    edges=sorted((dist(position(a),position(b)),i,j) for (i,a),(j,b) in combinations(poles.items(),2))
    for d,i,j in edges:
        if groups[i] is groups[j] or max(degree[i],degree[j])>=5:
            continue
        if d>min(REACH[poles[i]["item"]],REACH[poles[j]["item"]]):
            continue
        group=groups[i]|groups[j]
        for k in group:
            groups[k]=group
        spanning.append([i,5,j,5])
        degree[i]+=1
        degree[j]+=1
    return spanning
