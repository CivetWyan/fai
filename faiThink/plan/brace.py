"""Use a carried gun from the current side of cover after a forced retreat."""
from math import dist

from faiThink.planners.site_select import Site,spiral
from faiThink.skills.base import part,place
from faiThink.skills.military import TOWER,MAGAZINES,reserve,rounds,unload


def brace(wm):
    front=wm.local.get("swarm_front")
    if (not front or not 0<=wm.tick-front["tick"]<=1800 or wm.surface!="nauvis" or wm.players
            or wm.mem.get("shared") or wm.mem.get("goal")!="auto" or not wm.stock[TOWER]
            or wm.mode!="normal" or wm.me.get("remote_view") or not wm.complete
            or not wm.fresh("self","inv","world","view") or wm.local.get("sortie")
            or not any(hit.get("lost") and 0<=wm.tick-hit["tick"]<3600
                       and dist(hit["pos"],front["center"])<=26 for hit in wm.local.get("attacks",()))):
        return
    group=[e[2:4] for e in wm.view.get("enemies",()) if e[1]=="unit" and dist(e[2:4],front["center"])<24]
    if len(group)<5:
        return
    target=min(group,key=lambda q:dist(q,wm.pos))
    gap=dist(target,wm.pos)
    if not 14<=gap<=36:
        return
    guns=[g for g in wm.registry.local(wm.surface,TOWER) if dist(g["pos"],wm.pos)<=14]
    if (any(not rounds(g) and dist(g["pos"],wm.pos)<10 for g in guns)
            or sum(rounds(g)>=4 and dist(g["pos"],target)<18 for g in guns)>=2):
        return
    key=next((k for k in MAGAZINES if wm.stock[k]>=10 or reserve(wm,k)>=22),None)
    if not key:
        return
    if wm.stock[key]<10:
        return unload(wm,"guard-sector",20,minimum=10,item=key,split_only=True)
    # Stay within insertion distance so that loading cannot trigger a
    # second trip through the fire lane. Keep an unobstructed retreat.
    radius=min(8,wm.me.get("reach",0)-1.7,wm.me.get("build_distance",0)-1)
    if radius<3:
        return
    x,y=map(round,wm.pos)
    site=Site(wm)
    options=[]
    for dx,dy in spiral(8):
        point=[x+dx,y+dy]
        d=dist(point,target)
        if (not 2<=dist(point,wm.pos)<=radius or not 11<=d<=min(29,gap-2)
                or any(dist(point,q)<10 for q in group)
                or sum(dist(point,g["pos"])<=8 for g in guns)>=3):
            continue
        pid=f"guard-brace-{point[0]}-{point[1]}"
        row=part(TOWER,*point)
        if pid not in wm.registry.projects and site.fits([row]):
            options.append((abs(d-14)+.05*dist(point,wm.pos),pid,row))
    if not options:
        return
    _,pid,row=min(options)
    wm.registry.register(pid,wm.surface,wm.tick,"defense",[row],protects="front")
    return place(row,pid,"从撤退侧架设近身掩护，不穿越虫群")
