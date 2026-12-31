"""Reassess a built mining strip from current ore tiles without moving the strip."""
import math

import extraction as E
import industry as I
import resource_site as S
import survey
import terrain


def links(q):
    if "_mine_track"in q:return q["_mine_track"]["links"]
    if q.get("kind")=="outpost":return q["connections"]
    if q.get("kind")=="reinforce"and not q.get("satisfied"):
        sites=q["design"].get("source_sites")or [q["design"]["source_site"]]
        return [dict(item=r["item"],field=r["extraction"],site=sites[r["site_index"]],
                     demand_per_min=r["previous"]["demand_per_min"]) for r in q["branches"] if r.get("extraction")]
    if q.get("kind")=="extract":
        return [dict(item=q["item"],field=q["extraction"],site=q["design"]["source_site"],
                     demand_per_min=q["requested_per_min"])]
    return []


def solid(row,field,ore):
    machine=field["machine"]
    spec=S.RESOURCES[field["resource"]]
    fact=S.MACHINES[machine]
    speed=60*fact["speed"]/spec["time"]
    seq=[]
    for drill in field["drills"]:
        at=tuple(drill["tile"])
        cells=S.square(at,fact["radius"]).intersection(ore)
        seq.append(E.Spot(at,I.DIR[drill["direction"]],(),sum(ore[p]for p in cells),frozenset(cells)))
    rating=E.availability(seq,ore,machine,speed)
    nominal=field["nominal_per_machine"]
    row.update(expected_min=round(rating["full_speed_min"]/fact["drain"],5),reserve_policy=field.get("reserve_policy","conservative"))
    # Count the drills whose *own* reserves cover this interval. A depleted
    # fringe drill need not jeopardize a slow consumer with spare capacity.
    minutes=sorted((d["reserve_min"]for d in rating["drills"] if d["observed"]),reverse=True)
    need=max(1,math.ceil(row["demand_per_min"]/nominal-1e-9))
    late=sum(s>=row["horizon_min"]for s in minutes)
    row.update(rating,active_sites=len(minutes),demand_min=minutes[need-1] if len(minutes)>=need else 0,
               now_per_min=round(nominal*len(minutes),6),end_per_min=round(nominal*late,6))


def well(row,field,ore):
    spec=S.RESOURCES[field["resource"]]
    wells=[]
    for d in field["drills"]:
        stock=ore.get(tuple(d["tile"]),0)
        rec=E.well_rates(spec,stock,field["productivity_pct"]/100,row["horizon_min"])
        if not stock:rec.update(now_per_min=0,end_per_min=0)
        wells.append(dict(rec,tile=d["tile"],observed=stock))
    span=[v["full_speed_min"]for v in wells if v["full_speed_min"]is not None]
    row.update(drills=wells,stock=sum(ore.values()),active_sites=sum(bool(v["observed"])for v in wells),
               now_per_min=round(sum(d["now_per_min"]for d in wells),6),
               end_per_min=round(sum(d["end_per_min"]for d in wells),6),
               full_speed_min=min(span,default=None))


def inspect(q,observation,area=None):
    """A horizon starts at this reading. Never subtract hidden or sampled-out cells."""
    jobs=links(q)
    if not jobs:return [],set()
    area=area or S.site(observation)
    ore=S.readings(area)
    unknown=set(map(tuple,area["unknown_resources"]))
    frames=observation.get("views",[observation])
    no_layer=any(v.get("resource_grid")is None and "resources"not in v for v in frames)
    missing=set()
    result=[]
    for link in jobs:
        site,field=link["site"],link["field"]
        zone=set(map(tuple,site["survey"]))
        first=field["drills"][0]["tile"]
        point=[n+.5 for n in first]
        row=dict(item=link["item"],type=site["type"],machine=field["machine"],count=field["machine_count"],
                 at=point,demand_per_min=link["demand_per_min"],horizon_min=field["horizon_min"],
                 productivity_pct=field["productivity_pct"],status="unknown")
        result.append(row)
        blind={p for p in zone if p in unknown or terrain.zone(area,p)in (" ","?")}
        if no_layer and site["type"]!="shore":blind.update(zone)
        if blind:
            row.update(unseen=len(blind))
            missing.update(blind)
            continue
        if site["type"]=="shore":
            tiles=set(map(tuple,area["liquids"].get(link["item"],[])))
            if not set(map(tuple,site["intakes"]))<=tiles:
                row.update(status="shore_changed")
                continue
            row.update(active_sites=field["machine_count"],now_per_min=field["peak_per_min"],
                       end_per_min=field["horizon_per_min"])
        else:
            original={(x,y):n for x,y,n in site["deposits"]}
            visible={p:ore[p][1]for p in zone if p in ore}
            if any(ore[p][0]!=site["resource"]or n>original.get(p,0)for p,n in visible.items()):
                row.update(status="changed")
                continue
            if site["type"]=="solid":
                planned={tuple(d["tile"])for d in field["drills"]}
                overlap=[(x,y)for x,y,r in area["working_drills"]if (x,y)not in planned and
                         not S.square((x,y),r).isdisjoint(visible)]
                if overlap:
                    row.update(status="shared",other_drills=overlap[:10])
                    continue
                solid(row,field,visible)
            else:well(row,field,visible)
            row.update(original=sum(original.values()),decrease=sum(original.values())-row["stock"])
        now=row["now_per_min"]+1e-8>=row["demand_per_min"]
        future=row["end_per_min"]+1e-8>=row["demand_per_min"]
        row.update(status="depleted" if not now else "ok"if future else "reserve",
                   horizon_ok=future)
    return result,missing


def patch_checks(q,observed,area,index,missing,unknown):
    """Apply a fresh deposit check to missing entities, scoped to the repair."""
    allowed={}
    affects={}
    readings,blind=inspect(q,observed,area)
    for link,status in zip(links(q),readings):
        field,site=link["field"],link["site"]
        for x,y,n in site["deposits"]:allowed[x,y]=(site["resource"],n)
        for e in field["drills"]:
            affects[tuple(v+.5 for v in e["tile"])]=(link,status)
    ore=S.readings(area)
    unsure=set(map(tuple,area["unknown_resources"]))
    faults=[]
    for n in sorted(missing):
        _,s=index[n]
        point=s["x"],s["y"]
        name=s["item"]
        pts=set(survey.yard.tiles(s))
        reason=None
        if not pts.isdisjoint(unsure):
            reason="resource_unknown"
            unknown.update(pts&unsure)
        elif any(p not in allowed or ore[p][0]!=allowed[p][0]or ore[p][1]>allowed[p][1] for p in pts if p in ore):
            reason="resource_changed"
        if name in S.MACHINES:
            if point not in affects:raise ValueError("新矿机位置与原规划不符，请核对坐标。")
            row,status=affects[point]
            f=row["field"]
            if status["status"]not in ("ok","reserve"):
                reason="resource_"+status["status"]
                if status["status"]=="unknown":
                    unknown.update(blind.intersection(map(tuple,row["site"]["survey"])))
            elif f["type"]!="shore":
                unit=next(v for v in status["drills"]if tuple(t+.5 for t in v["tile"])==point)
                if not unit["observed"]:reason="resource_depleted"
        if reason:faults.append(dict(item=name,at=list(point),reason=reason))
    return readings,faults


def next_review(readings,observed_tick):
    """Last check before losing coverage of the next full planning period."""
    solids=[s for s in readings if s["type"]=="solid"]
    if not solids or any(s["status"]not in ("depleted","reserve","ok")for s in readings):return None
    rows=[]
    for s in solids:
        # Reserve minutes are rounded to 5 decimals. Round the deadline
        # down and leave one more tick instead of promising an extra frame.
        remaining=max(0,math.floor(3600*(s["demand_min"]-s["horizon_min"]))-1)
        rows.append(dict(at=s["at"],item=s["item"],minutes=s["demand_min"],coverage_min=s["horizon_min"],
                         review_tick=observed_tick+remaining))
    return dict(observed_tick=observed_tick,review_tick=min(a["review_tick"] for a in rows),sources=rows)


def update(q,observation,observed_tick,faults,missing):
    readings,blind=inspect(q,observation)
    missing.update(blind)
    if "_mine_track"in q:
        import reinforce
        reinforce.registered(q,observation,readings)
    for r in readings:
        reason=r["status"]
        if reason=="ok":continue
        category="site"if reason=="unknown"else "resources"
        at=tuple(r["at"])
        reason="resource_"+reason
        faults[category,reason,at,r["item"],None]=dict(at=list(at),reason=reason,item=r["item"],
            observed_tick=observed_tick,now_per_min=r.get("now_per_min"),end_per_min=r.get("end_per_min"),
            demand_per_min=r["demand_per_min"],horizon_min=r["horizon_min"])
    return readings


def followup(q,report,target):
    """Propose a review only. Rebind the live observation before choosing a route."""
    if (q.get("kind")not in ("extract","outpost")or report.get("stage")!="resources"
        or not target.get("area")or report["expected"]!=report["present"]or report.get("rescan")):return
    readings=report["mineral_readings"]
    sources=links(q)
    if len(readings)!=len(sources):return
    urgent=[]
    for link,row in zip(sources,readings):
        if row["status"]=="ok":continue
        if row["status"]not in ("reserve","depleted"):return
        site=link["site"]
        if site["type"]!="solid"or S.RESOURCES[site["resource"]].get("fluid"):return
        urgent.append(row)
    if not urgent:return
    if any(r["category"]in ("site","damage","configuration","construction","power","heat") for r in report["findings"]):return
    report["reinforcement_request"]=dict(kind="reinforce",target=target,expected_blueprint=q["blueprint_sha256"],
                                        horizon_min=max(r["horizon_min"]for r in urgent))
    if "_mine_track"in q:
        track=q["_mine_track"]
        report["reinforcement_request"].update(shift=track["shift"],installed=[rec for _,rec in track["past"]])
    report["action"]="原工区已建齐，矿量不足以覆盖下一周期。复查矿区余量和旧带后，试算保留原厂的接替支线。"
