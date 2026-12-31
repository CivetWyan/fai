"""Match measurements only to the exact exported block, planet and relevant task."""
from copy import deepcopy
import functools
import hashlib
import json
from pathlib import Path

INDEX=Path(__file__).with_name("data")/"project_evidence.json"


@functools.lru_cache(maxsize=1)
def _read(path,stamp,size):
    return json.loads(path.read_text(encoding="utf8"))


def library():
    # The preview process can outlive several completed game trials.
    try:stamp=INDEX.stat()
    except FileNotFoundError:return {"version":None,"records":[]}
    return _read(INDEX,stamp.st_mtime_ns,stamp.st_size)


library.cache_clear=_read.cache_clear


def lookup(q):
    h=q.get("blueprint_sha256")
    if not h or not q["validation"]["ok"]:return None
    world=q.get("planet")
    if q.get("kind")=="flight":world=q["route"]["stops"][0]
    result=[]
    for r in library()["records"]:
        if r["kind"]!=q["kind"] or r.get("sha256")!=h or r['world']!=world:continue
        if r["kind"]=="district"and r.get("goal")and r["goal"]!=q.get("goal"):continue
        if r["kind"]in ("line","reclaim","powered")and "requested"in r and (r["item"]!=q["item"] or abs(r["requested"]-q["per_min"])>1e-6):continue
        if "initial_cargo" in r and r['initial_cargo']!={v["item"]:v["count"]for v in q.get("initial_load",{}).get("manifest",[])}:continue
        if r.get("metered_per_min") and r["metered_per_min"]!=q.get("feed_per_min"):continue
        if (r.get("first_fill")or {})!=(q.get("first_fill")or {}):continue
        if r["kind"]=="outpost":
            if r.get("feed_per_min",{})!=q.get("feed_per_min",{}):continue
            if (r["item"]!=q["item"] or r["requested"]!=q["per_min"] or r["field_signature"]!=q["field_signature"]):continue
        if r["kind"]=="railworks":
            if bool(r.get("lightning_trial"))!=bool(q.get("shore_storage")):continue
            if (r["item"]!=q["item"] or r["requested"]!=q["per_min"]or r["field_signature"]!=q["field_signature"]
                or r["delivery"]!=q["delivery"]):continue
        if r["kind"]=="reinforce":
            active=[v["extraction"]["signature"]for v in q["branches"]if v.get("extraction")]
            if (r["product"]!=q["downstream"]["item"]or r["requested"]!=q["downstream"]["goal"]or
                r["fingerprint"]!=q["retained"]["fingerprint"]or r["target_digest"]!=q["retained"]["blueprint"]or
                r["branches_sha256"]!=active or r["kept"]!=q["retained"]["count"]):continue
        if r["kind"]=="extract":
            if (r["item"]!=q["item"] or r["requested"]!=q["requested_per_min"] or r["feed_per_min"]!=q["feed_per_min"]
                    or r["field_signature"]!=q["extraction"]["signature"]):continue
        if r["kind"]=="powered":
            if r["mode"]!=q["mode"] or r["production"]!=q["production"]:continue
            if r["power_budget"]!=q["electricity"]:continue
            if any(r["bootstrap"].get(k)!=q["bootstrap"].get(k) for k in (
                    "plant_stock","production_stock","initial_items","preheat_seconds","external_drive_mw",
                    "auto_prime","connected_heat")):continue
        if r.get("branches"):
            expected=[(p["item"],p["consumer"],p["per_min"]) for p in r["branches"]]
            proposed=[(p["item"],p["consumer"],p["feed_per_min"]) for p in q.get("port_feeds",())]
            if expected!=proposed:continue
            if any("block" in b and b["block"]!=p.get("block") for b,p in zip(r["branches"],q["port_feeds"])):continue
        if r["kind"]=="steady":
            if (r["block_sha256"]!=q["sample_sha256"] or r["block_case"]!=q["sample_case"] or
                    not q.get("combined") or q.get("measurement") is not None or r["copies"]!=q["copies"] or
                    r["item"]!=q["item"] or abs(r["requested"]-q["requested_per_min"])>1e-6):continue
        if r["kind"]=="chemistry":
            if "item" in r and (r["item"]!=q["item"] or abs(r["requested"]-q["per_min"])>1e-6):continue
            if "starter" in r and r["starter"]!=(q.get("startup") or {}).get("ingredients"):continue
            if r.get("auto_prime",False)!=q.get("auto_prime",False):continue
        if r["kind"]=="cold_launch" and (r["item"]!=q["load_item"] or r["batch"]!=q["batch"] or abs(q["per_block_per_min"]-r["requested"])>1e-8):continue
        if r["kind"]in ("cold","cold_launch") and any(q["startup_per_block"][k]!=r[k]for k in ("solid_fuel","robots")):continue
        if r["kind"] in ("island","salvage") and q["productivity_pct"]!=r["productivity_pct"]:continue
        if r["kind"]=="island" and q['robots_per_block']!=r['robots']:continue
        if r["kind"]=="reconcile" and r["original"]!=q["original_sha256"]:continue
        if r["kind"]=="expand" and (not q.get("combined") or q["copies"]!=r["copies"]):continue
        if r.get("with_train_sha256") and r["with_train_sha256"]!=hashlib.sha256(q.get("with_train_blueprint","").encode()).hexdigest():continue
        if r.get('mission') and r["mission"]!=q["mission"]:continue
        if r.get("station") and r["station"]!=q["route"]["stops"][-1]:continue
        if r.get('leg') and not any([l['start'],l['end']]==r['leg']and not l['partial'] for l in q["route"]["legs"]):continue
        result.append(deepcopy(r))
    if not result:return None
    return dict(game=library()["version"],environment="isolated",records=result,
                scope="只对应记录中的蓝图、地表和计量范围。其他地形、外部供料与不同规模需另外实测。")


def campaign(plan):
    if plan.get("kind")not in ("chain","freight") or not plan["validation"]["ok"]:return None
    hashes=[s.get("blueprint_sha256")for s in plan["tasks"]]
    rows=[deepcopy(v) for v in library()['records'] if v.get("kind")==plan["kind"] and v["world"]==plan["planet"]
          and v["request_sha256"]==plan["request_sha256"] and v["tasks"]==hashes]
    if not rows:return None
    if plan["kind"]=="freight":
        return dict(game=library()["version"],environment="isolated",records=rows,
                    scope="按同一发射区、船型与接收站的完整运输试验核对。供给货物、井口原料及电力，地面接收后另行出库。")
    return dict(game=library()["version"],environment="isolated",records=rows,
                scope="终端与上游交付试验。工区间使用等量搬运，未验证实体运输路径、开采与独立发电。只计完整到货批次。")


def assess(q):
    """Report measured operating limits separately from static feasibility."""
    records=(q.get("evidence")or {}).get("records")or []
    ranked=[]
    for r in records:
        scope=r["scope"]
        if scope in ("boosted","scheduled_pickup") or r.get("collection_limited"):continue
        unit="items_per_min"
        if q["kind"] in ("chain","island","district","cold_launch")and "launches_per_min"in r:
            unit="launches_per_min"
            goal=r.get("planned",r.get("requested",(r.get("goal")or {}).get("launches_per_min")))
            actual=r["launches_per_min"]
        elif q["kind"]in ("line","cold","chemistry","steady","reclaim","powered","extract","outpost","railworks")and "requested"in r:
            import plan
            if plan.is_fluid(q.get("item")):unit="fluid_per_min"
            goal,actual=r["requested"],r["per_min"]
        else:continue
        if q["kind"]=="cold":goal=q.get("per_block_per_min",goal)
        if q["kind"]=="island":goal=q["launches_per_min"]/q.get("copies",1)
        if not isinstance(goal,(int,float))or goal<=0:continue
        # For sparse outputs (e.g. fusion equipment) interval measurements
        # complement the last-half count. A longer replenishment check
        # supersedes an initial run made from the same stocks.
        rank=2 if scope in ("intervals","endurance","physical_delivery","port_metered","oil_restart","combined_delivery","scrap_to_product","onsite_power") else 1
        if scope=="metered_delivery":rank=3
        duration=r.get("seconds",r.get("duration_s",0))
        passed=bool(r.get("passed",True) and actual>=goal*.98)
        ranked.append(dict(scope=scope,rank=rank,case=r['case'],unit=unit,requested=goal,observed=actual,
                           duration_s=duration,trial_passed=passed,meets_request=actual>=goal,
                           shortfall=round(max(0,goal-actual),7),
                           fraction=round(actual/goal,6)))
    if not ranked:return None
    rank=max(r["rank"]for r in ranked)
    chosen=min((r for r in ranked if r["rank"]==rank),key=lambda r:r["fraction"])
    return dict(chosen,per_block=q.get("copies",1)>1 and q["kind"]not in ("steady","reclaim"),compared=len(ranked),lower_priority=sum(r["rank"]<rank for r in ranked),
                requires_retest=not chosen["trial_passed"]or not chosen["meets_request"])


def pickup_check(q,slots=None):
    """Compare only the recorded start, pause and restart schedule on this layout."""
    if q.get("kind")!="powered":return None
    rows=[r for r in (q.get("evidence")or{}).get("records",[]) if r.get("scope")=="scheduled_pickup"
          and r.get("requested")==q.get("per_min") and r.get("item")==q.get("item")
          and (r.get("initial_wait_s"),r.get("pause_s"),r.get("reopen_s"))==(1200,3600,5700)]
    if not rows and slots is None:return None
    cases={}
    for r in rows:cases.setdefault(r["slots"],[]).append(r)
    results=[]
    for k,data in sorted(cases.items()):
        caps={v["capacity"]for v in data}
        if len(caps)!=1:continue
        passed=all(v["passed"]and not v["missed"] for v in data)
        delays=[v["resume_s"]for v in data if v["resume_s"]is not None]
        results.append(dict(slots=k,capacity=caps.pop(),passed=passed,trials=len(data),cases=[v["case"]for v in data],
             missed_max=max(v["missed"]for v in data),before_max=max(v["before"]["misses"]for v in data),
             after_max=max(v["after"]["misses"]for v in data),late_max=max(v["late"]["misses"]for v in data),
             at_reopen_min=min(v["hold_at_open"]for v in data),resume_s_max=max(delays)if len(delays)==len(data)else None))
    chosen=next((v for v in results if v["passed"]),None)
    selected=next((v for v in results if v["slots"]==slots),None)
    status=("recommendation" if chosen else "unproven") if slots is None else (
              "unverified" if not selected else "passed" if selected["passed"]else "short")
    return dict(status=status,requested_slots=slots,point=q.get("receipt_points",[]),external=True,
        initial_wait_s=1200,pause_s=3600,reopen_s=5700,proven_through_s=min([r["seconds"]for r in rows],default=None),
        suggested_slots=chosen["slots"]if chosen else None,suggested_capacity=chosen["capacity"]if chosen else None,
        tested=results,selected=selected,
        note="图外成品箱。按第 20 分钟开始取货、第 60 分钟停取、停 35 分钟再恢复的实测比较。只推荐已有试验全部通过的最小已测格数。其他箱容和节奏需要复核。")


def flight_progress(plan):
    """Only a matching mission and full, uncut leg can receive passage credit."""
    records=(plan.get("evidence")or {}).get("records")or []
    legs=[]
    for spec in plan['route']['legs']:
        route=[spec['start'],spec['end']]
        logs=[r for r in records if not spec['partial'] and r.get('leg')==route]
        proof=[r for r in logs if r.get('arrived',True)]
        intact=[r for r in proof if r.get('undamaged')]
        times=[r["seconds"]for r in intact if r.get("checked")and r.get("seconds",0)>0]
        legs.append(dict(first_observed_s=times[0]if times else None,checked_trials=len(times),
                         fastest_s=min(times,default=None),slowest_s=max(times,default=None),start=route[0],end=route[1],partial=spec['partial'],tested=bool(logs),
                         arrived=bool(proof),intact=bool(intact),checked=any(r.get('checked')for r in intact),
                         failures=len(logs)-len(intact)))
    # Match a continuous, ordered sequence on one physical platform.
    # Joining legs from unrelated trials would overstate what was demonstrated.
    wanted=[[v["start"],v["end"]]for v in legs]
    verified=[]
    if legs and not any(v["partial"]for v in legs):
        for key in {r.get("platform_key")for r in records if r.get("platform_key")}:
            series=sorted([r for r in library()["records"]if r.get("platform_key")==key and
                           r.get("sha256")==plan.get("blueprint_sha256")],key=lambda r:r["first_tick"])
            for j in range(len(series)-len(legs)+1):
                section=series[j:j+len(legs)]
                if (all(r in records for r in section) and [r["leg"]for r in section]==wanted and
                    all(r.get("arrived")and r.get("undamaged")and r.get("checked")for r in section) and
                    all(a["last_tick"]<=b["first_tick"]for a,b in zip(section,section[1:]))):
                    verified.append(dict(platform=key,first_tick=section[0]["first_tick"],last_tick=section[-1]["last_tick"],
                                      seconds=(section[-1]["last_tick"]-section[0]["first_tick"])/60))
    round_trip=bool(verified and len(legs)>1 and legs[0]["start"]==legs[-1]["end"])
    starts=[r for r in records if r["scope"]=="power_start"]
    return dict(assembled=any(r["scope"] in ("assembly","flight_leg","station","orbital_production")for r in records),
                legs=legs,all_arrived=bool(legs) and all(l['arrived']for l in legs),
                all_intact=bool(legs) and all(l['intact']for l in legs),
                stationed=any(r['scope'] in ("station","orbital_production")for r in records),
                startup_tested=bool(starts),startup_verified=any(s.get("passed")for s in starts),
                startup_ready_s=min((s["ready_s"]for s in starts if s.get("passed")and "ready_s"in s),default=None),
                complete_journey_verified=bool(verified),verified_journeys=sorted(verified,key=lambda v:(v['platform'],v['first_tick'])),
                complete_round_trip_verified=round_trip)
