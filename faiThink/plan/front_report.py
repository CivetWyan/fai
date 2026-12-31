"""Local geometry and supply reports for bounded strategic decisions."""
from math import dist

from faibuild.perimeter import contains


def district(wm,key,zone):
    from faiThink.plan.director import compass
    if key=="main":
        return "主城"
    materials={"iron-ore":"铁","copper-ore":"铜","coal":"煤","crude-oil":"油","stone":"石"}
    l,t,r,b=zone["bounds"]
    axis=compass(wm.local.get("base") or wm.pos,[(l+r)/2,(t+b)/2])
    return axis+("".join(materials.get(k,"矿") for k in zone.get("products",())[:2]) or "矿")


def margin(point,zone):
    x,y=point
    l,t,r,b=zone["bounds"]
    return round(min(dist(point,q) for q in ((l,max(t,min(b,y))),(r,max(t,min(b,y))),
                                              (max(l,min(r,x)),t),(max(l,min(r,x)),b))))


def blocks(wm,point):
    zones=wm.mem.get("factory_bus",{}).get("enclosures",{})
    closest=sorted((margin(point,z),k) for k,z in zones.items()
                   if z.get("bounds") and not z.get("blocked") and not z.get("complete"))
    names=[district(wm,k,zones[k]) for gap,k in closest[:2] if gap<=58]
    return "挡"+"和".join(names)+"墙" if names else ""


def fire_choices(wm,factory):
    from faiThink.plan import ring_fire
    from faiThink.planners.ring_oil import best
    entries=[]
    for key in ring_fire.candidates(wm,factory):
        z=factory["enclosures"][key]
        feed=wm.registry.projects.get(ring_fire.feed_id(key),{})
        if not feed and not (z.get("tap") or best(wm,z)):
            continue
        name=district(wm,key,z)
        gap=margin(wm.pos,z)
        if feed and feed.get("status")!="running":
            n=len(feed.get("confirmed",{}))-len(feed.get("missing_units",{}))
            title=f"接油{max(0,n)}/{len(feed['parts'])}"
        elif feed:
            ready=z.get('proven',{}).get('fuel',0)
            total=z.get("required",{}).get("gun",0)
            n,_=ring_fire.paid_batch(wm,5)
            title=f"已供油{ready}/{total}塔随身{wm.stock['flamethrower-turret']}可制{n}"
        else:
            title=f"可接油距墙{gap}"
        entry=dict(name="oilwall",command=name+"喷火墙",title=title,target=key)
        entries.append(((feed.get("status")!="degraded",gap>64,
                         factory.get("fire_zone")!=key,not bool(feed),gap),entry))
    return [v for _,v in sorted(entries,key=lambda a:a[0])]


def field_choices(wm,factory):
    from faiThink.plan import fortification as fort
    choices=[]
    for key in fort.fields(wm,factory):
        zone=factory["enclosures"][key]
        if not fort.stocked(wm,zone):
            continue
        name=district(wm,key,zone)
        title="补外桩" if zone.get("sealed") else "缺"+str(sum(zone.get("gaps",{}).values()))
        hits=sum(a.get("pos") is not None and 0<=wm.tick-a["tick"]<7200
                 and contains(zone["bounds"],a["pos"]) for a in wm.local.get("attacks",()))
        if hits:
            title+=f"受击{hits}"
        if factory.get("field_order")==key:
            title+="在建"
        gap=margin(wm.pos,zone)
        title+="距墙"+str(gap)
        choices.append(dict(name="field",command=name+"墙",title=title,target=key,near=gap))
    # Keep an on-site choice ahead of a distant interrupted construction order.
    yield from sorted(choices,key=lambda entry:entry["near"]>64)


def compact(ctx,options,shield):
    # When multiple tools overlap, give each task a chance to surface by
    # keeping local targets and dropping the least informative repetitions.
    for name in ("suit","guard","stores","drones","repair"):
        if len(options)<=14:
            break
        if name=="suit" and (shield<180 or ctx.get("在途","").startswith("装甲")):
            continue
        if name=="guard" and ("攻击" in ctx or not any(o["name"]=="clear" for o in options)):
            continue
        if name in ("stores","drones") and sum(o["name"]==name for o in options)<2:
            continue
        if name=="repair" and not any(o["name"]=="drones" for o in options):
            continue
        index=next((i for i in reversed(range(len(options))) if options[i]["name"]==name),None)
        if index is not None:
            options.pop(index)


def alarm(wm):
    """One spatially coherent, recent report. Do not combine unrelated strikes."""
    if wm.surface!="nauvis" or not wm.local.get("base"):
        return
    recent=[r for r in wm.local.get("attacks",()) if r.get("pos") and 0<=wm.tick-r["tick"]<1200]
    if not recent:
        return
    latest=max(recent,key=lambda a:a["tick"])
    around=[a for a in recent if dist(a["pos"],latest["pos"])<=42]
    lost=sum(bool(a.get("lost")) for a in around)
    if len(around)<4 and not lost:
        return
    return dict(pos=latest["pos"],at=latest["tick"],hits=len(around),lost=lost)


def relief_choice(wm):
    from faiThink.plan.director import compass
    if a:=alarm(wm):
        q=a["pos"]
        zones=wm.mem.get("factory_bus",{}).get("enclosures",{})
        name=next((district(wm,k,z) for k,z in zones.items()
                   if z.get("bounds") and contains(z["bounds"],q)),"")
        side=compass(wm.local["base"],q)
        if not name or name=="主城":
            name=name+side
        from faiThink.plan.supply_chain import missing
        from faiThink.core.registry import position
        units=sum(e[1]=="unit" and dist(e[2:4],q)<=42 for e in wm.view.get("enemies",()))
        near=[(p,r) for p in wm.registry.projects.values() if p.get("owner")=="self" and
              p.get("surface")==wm.surface and p.get("missing_units") and p.get("status")!="abandoned"
              for r in missing(wm,p) if dist(position(r),q)<42]
        info="断铁带" if any((p.get("resource") or p.get("reserve_ore"))=="iron-ore"
                         and r["item"]=="transport-belt" for p,r in near) else ""
        if units:
            info+=f"见{units}虫"
        return dict(name="relief",command="回援"+(name or "基地"),
                    title=f"20秒受击{a['hits']}附近缺{len(near)}{info}距{round(dist(wm.pos,q))}",target=a)


def respond(wm):
    from faiThink.plan.director import observed_shift
    from faiThink.plan.fortification import resident
    from faiThink.plan.security import intercept
    from faiThink.skills.base import walk
    from faiThink.skills.military import GUN,MAGAZINES,slots,select
    incident=getattr(wm,"relief_target",None)
    if (not incident or "relief" not in getattr(wm,"commanded",()) or wm.mem.get("decision_stop")
            or not resident(wm) or not observed_shift(wm) or wm.frames["inv"].get("opened")
            or not wm.fresh("view","self","world","inv") or not wm.complete
            or wm.me.get("health",0)<.9*wm.me.get("max_health",250)):
        return
    q=incident["pos"]
    now=alarm(wm)
    if now and dist(now["pos"],q)<=42 and now["at"]>=incident["at"]:
        q=now["pos"]
    elif not 0<=wm.tick-incident["at"]<5400:
        return
    gun=next((i for i,k,*_ in slots(wm,"guns") if k==GUN and any(
        j==i and ammo in MAGAZINES and n>=10 for j,ammo,n,*_ in slots(wm,"ammo"))),None)
    if gun is None or any(dist(n["pos"],q)<52 for n in wm.local.get("nests",{}).values()):
        return
    if wm.me.get("gun_index")!=gun:
        return select(gun,"defence","回援前切至有弹冲锋枪")
    visible=[e for e in wm.view.get("enemies",()) if e[1]=="unit" and dist(e[2:4],q)<42]
    if visible:
        return intercept(wm,incident=q)
    if (wm.visible(q) or dist(wm.pos,q)<56 or not now and wm.tick-incident["at"]>3600
            or any(e[1]=="unit" and dist(e[2:4],wm.pos)<40 for e in wm.view.get("enemies",()))):
        return
    # Stop at the edge of visual range for a fresh hostile-strength check.
    approach=[b+(a-b)*45/dist(wm.pos,q) for a,b in zip(wm.pos,q)]
    return walk(wm,approach,"回援受袭区，先在外围确认来敌",tol=3,project="defence")
