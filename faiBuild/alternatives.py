"""Compare manufacturable builds under identical delivery, site, power and import constraints."""
from collections import Counter
from itertools import combinations
import copy
import math

import industry as I
import geo
import cargo
import yard

MACHINES=("electromagnetic-plant","foundry","cryogenic-plant")
OBJECTIVES={
    "ores":("ore_per_min","solid_per_min","fluid_per_min","peak_mw","tiles"),
    "power":("peak_mw","ore_per_min","tiles"),
    "space":("rectangle","tiles","peak_mw","ore_per_min"),
    "imports":("offworld_kg_per_min","equipment_kg","peak_mw","ore_per_min")
}


def _wiki(recipe,machine):
    old={"iron-ore-melting":"molten-iron","copper-ore-melting":"molten-copper"}.get(recipe,recipe)
    record=I.plan.ref.WIKI.get(old,{})
    ingredients=set(x["name"]for x in I.plan.R[recipe]["ingredients"])
    votes=I.plan.ref.votes(recipe,machine)
    return dict(recipe=recipe,machine=machine,player_examples=votes,source=record.get("source"),
                matches_ingredients=ingredients==set(record.get("ingredients",[])),
                listed=machine in record.get("producers",[]))


def _fits(recipe,machine):
    info=I.plan.R.get(recipe)
    if not info:return False
    cat={info.get("category","crafting"),*(info.get('additional_categories') or [])}
    return bool(cat.intersection(geo.ENT[machine].get("crafting_categories")or []))


def _variants(raw,world,stock,supply_calcite,tech):
    selected={s["recipe"]for s in raw["stages"]}
    # A dedicated farm, loop or ignition stage can serve a whole block.
    # It need not have a single chosen product.
    products={raw['target']}|{s["planned_for"]for s in raw["stages"] if s.get("planned_for")}
    can={}
    for m in MACHINES:
        home=I.plan.ref.WIKI[m]["crafted_on"]
        if stock is not None and stock.get(m,math.inf if home==world else 0)<=0:continue
        if not tech.entity(m)or I.plan.surface_ok(geo.GD['surface_conditions'].get(m),world):continue
        if m=="foundry":
            if world not in ("nauvis","vulcanus","gleba")or (world!="vulcanus"and supply_calcite<=0):continue
            recipes={}
            for k in sorted(products):
                for rn in I.plan.recipes_for(k):
                    if rn.startswith('casting-')and _fits(rn,m)and tech.recipe(rn):
                        recipes[k]=rn
                        break
            if not recipes:continue
            for metal in ("iron","copper"):
                fluid="molten-"+metal
                if any(any(x['name']==fluid for x in I.plan.R[v]["ingredients"])for v in recipes.values()):
                    recipes[fluid]=(fluid+"-from-lava"if world=="vulcanus"else metal+"-ore-melting")
            if all(tech.recipe(rn)for rn in recipes.values()):can[m]=recipes
        else:
            mapped={}
            for rn in sorted(selected):
                if not _fits(rn,m)or not tech.recipe(rn):continue
                ref=_wiki(rn,m)
                if ref["listed"] and ref["matches_ingredients"] and ref["player_examples"]:
                    mapped[rn]=m
            if mapped:can[m]=mapped
    for n in range(1,len(can)+1):
        for group in combinations(can,n):
            machine={}
            recipe={}
            for m in group:
                if m=="foundry":recipe.update(can[m])
                else:machine.update(can[m])
            yield list(group),recipe,machine


def _score(q,label,steps,stock,max_mw,world,goal):
    d=q.get("design")or {}
    p=d.get("plan")or {}
    relevant=Counter({k:d.get('materials',{}).get(k,0)for k in MACHINES if d.get('materials',{}).get(k)})
    origins=q.get("imported_machines",{})
    inputs=q.get("feed_per_min",{})
    reasons=[]
    if not q["validation"]["ok"]or not d.get("place"):
        reasons.append("布局、配方或供给检查未通过")
    if q.get("per_min") is None or q["per_min"]+1e-5<goal:reasons.append("未达到指定交付量")
    if d.get("heating",{}).get("uncovered"):reasons.append("无法接通全部供热")
    if stock is not None:
        for m,n in relevant.items():
            if stock.get(m,0 if m in origins else math.inf)<n:reasons.append(f"{m} 缺少 {n-stock.get(m,0)} 台")
    peak=q.get("peak_mw",0)
    if max_mw is not None and peak>max_mw+1e-6:reasons.append("超出供电预算")
    imported=dict(q.get("imports_per_min",{}))
    if world!="vulcanus" and "calcite"in inputs:imported["calcite"]=inputs['calcite']
    fluid=sum(v for k,v in inputs.items()if I.plan.is_fluid(k))
    solid=sum(v for k,v in inputs.items()if not I.plan.is_fluid(k))
    # On Fulgora the means of the sorted products share a single scrap stream.
    if q.get("sorted_per_min"):
        solid+=q["native_per_min"]["scrap"]-sum(q["sorted_per_min"].values())-inputs.get("scrap",0)
    ores=sum(v for k,v in inputs.items()if k in ("iron-ore","copper-ore","coal","stone","uranium-ore","tungsten-ore","calcite"))
    if world=="fulgora":ores=q.get("native_per_min",{}).get("scrap",0)
    kg=sum(n*I.ITEMS[k]['grams']/1000 for k,n in imported.items()if k in I.ITEMS)
    mass=sum(v['count']*I.ITEMS[k]['grams']/1000 for k,v in origins.items()if k in I.ITEMS)
    cells={t for e in d.get("place",[])for t in yard.tiles(e)}
    box=yard.bounds(cells)
    rect=(box[2]-box[0])*(box[3]-box[1]) if box else 0
    usage=[_wiki(s["recipe"],s["machine"]) for s in p.get("stages",[]) if s["machine"] in relevant]
    return dict(label=label,selected=steps,feasible=not reasons,reasons=reasons,per_min=q.get("per_min"),
                inputs=inputs,imports=imported,equipment=dict(relevant),equipment_origins=origins,evidence=usage,
                ore_per_min=round(ores,6),solid_per_min=round(solid,6),fluid_per_min=round(fluid,6),
                peak_mw=peak,tiles=len(cells),rectangle=rect,equipment_kg=round(mass,5),offworld_kg_per_min=round(kg,5),
                production_machines=sum(s["machines"] for s in p.get("stages",[])))


def design(item,per_min,*,planet="nauvis",equipment=None,calcite_per_min=0,max_mw=None,objective="ores",
           researched=None,base=None,supply=None,reserve_pct=0,layout="rows",tier=None,belt=None,origin=(0,0),area=None):
    import projects
    if objective not in OBJECTIVES:raise ValueError("目标应为 ores、power、space 或 imports。")
    world=I.world(planet)
    if world=="space-platform":raise ValueError("平台任务请按船体任务比较。")
    rate=I.required(per_min,"per_min",hi=20000)
    cap=None if max_mw is None else I.required(max_mw,'max_mw',allow_zero=True)
    stock=None
    if equipment is not None:
        if not isinstance(equipment,dict)or set(equipment)-set(MACHINES):
            raise ValueError("请按设备名填写可用的电磁工厂、铸造厂和低温工厂数量。")
        stock={k:I.required(v,k,integer=True,allow_zero=True)for k,v in equipment.items()}
    calcite=I.required(calcite_per_min,'calcite_per_min',allow_zero=True)
    techs=I.research(researched)
    tech=I.tech.Tech(techs)
    args=dict(item=item,per_min=rate,planet=world,base=base,researched=techs,supply=supply,
              reserve_pct=reserve_pct,layout=layout,tier=tier,belt=belt,origin=origin,area=area)
    normal=projects.line(**args)
    if normal["source_only"]:raise ValueError("选择需要加工的产品。")
    base_plan=normal['design'].get('plan')or I.plan.plan(item,rate,base=base,planet=world,researched=techs)
    trials=[]
    def add(label,required,result,params):
        t=_score(result,label,required,stock,cap,world,rate)
        trials.append((t,result,params))
    add("既有工艺",[],normal,args)
    for required,recipes,machines in _variants(base_plan,world,stock,calcite,tech):
        params=dict(args,recipe_override=recipes,machine_override=machines)
        if 'foundry'in required and world!='vulcanus':
            params['base']=sorted(set(base)|{"calcite"})if isinstance(base,(list,tuple)) else ",".join(filter(None,[base,"calcite"]))
            params['supply']=dict(supply or {},calcite=min((supply or {}).get("calcite",calcite),calcite))
        label=" + ".join(I.plan.ref.WIKI[k].get('zh')or k for k in required)
        try:candidate=projects.line(**params)
        except (ValueError,KeyError)as e:
            trials.append((dict(label=label,feasible=False,reasons=[str(e)],selected=required),{},params))
            continue
        add(label,required,candidate,params)
    eligible=[v for v in trials if v[0]["feasible"]]
    scores=[v[0] for v in trials]
    if not eligible:
        return dict(kind='compare',item=base_plan["target"],planet=world,alternatives=scores,objective=objective,
                    validation=I.validation([I.issue("feasibility","现有条件不能满足目标，请核对设备、场地、热量与功率。")]))
    def rank(t):
        return tuple(t[0][v] for v in OBJECTIVES[objective])
    best,q,params=min(eligible,key=rank)
    q=copy.deepcopy(q)
    issues=list(q["validation"]["issues"])
    if stock is None and best["equipment_origins"]:
        issues.append(I.issue("transport","按可运入设备估算，需要另行核对库存。","warning"))
    if best["imports"].get("calcite")and world!="vulcanus":
        q["provided_per_min"].pop('calcite',None)
        q["imports_per_min"]['calcite']=best["imports"]["calcite"]
    delta={k:round(scores[0][k]-best[k],6) for k in OBJECTIVES[objective] if scores[0]["feasible"]}
    cargo_load={m:r["count"]for m,r in best['equipment_origins'].items() if r["count"]}
    return dict(q,kind="compare",objective=objective,priority=OBJECTIVES[objective],selection=best["label"],
                selected_request=dict(params,kind="line"),alternatives=scores,saved_vs_baseline=delta,
                equipment_transport=cargo.pack(cargo_load)if cargo_load else None,
                validation=I.validation(issues),notes=q['notes']+[
                  "所有候选均按相同交付量核对，已剔除减产、缺设备、超出供电和供热未覆盖的方案。",
                  "按 priority 字段依次比较。固体、流体、用电和设备运输单独核算。功率为主线设备估计，不含开采与外部上游。"])
