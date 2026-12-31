"""Steady-state mass flows for a heated Aquilo district with local ammonia and closed cooling."""
from collections import Counter
import math

import geo
import industry as I
import plan

TARGETS=("cryogenic-science-pack","lithium","lithium-plate","quantum-processor",
         "fusion-power-cell","foundation","ice-platform","rocket-fuel","cryogenic-plant",
         "fluoroketone-cold","solid-fuel","water","ice","ammonia","fusion-reactor","fusion-generator")
SEPARATE="ammoniacal-solution-separation"
SOLID="solid-fuel-from-ammonia"
FUEL="ammonia-rocket-fuel"
CHILL="fluoroketone-cooling"
SYNTH="fluoroketone"
MELT="ice-melting"
POWER_MJ=I.ITEMS["solid-fuel"]["fuel_mj"]*I.EQUIPMENT["heating-tower"]["effectivity"]
TARGET_RECIPE={"rocket-fuel":FUEL,"fluoroketone-cold":CHILL,"solid-fuel":SOLID,"water":MELT,
               "ice":SEPARATE,"ammonia":SEPARATE}
# Don't assume a cryogenic factory before the first one is commissioned.
MACHINES={SEPARATE:"chemical-plant","lithium":"chemical-plant","lithium-plate":"electric-furnace",
          SOLID:"chemical-plant",FUEL:"chemical-plant",MELT:"chemical-plant",
          "quantum-processor":"electromagnetic-plant","ice-platform":"assembling-machine-3",
          "foundation":"assembling-machine-3","cryogenic-plant":"assembling-machine-3"}


def _clean(v):
    return {k:round(n,7)for k,n in sorted(v.items())if n>1e-8}


def _capacity(name,machine):
    info=plan.R[name]
    if not set([info['category'],*info.get('additional_categories',())]).intersection(geo.ENT[machine]["crafting_categories"]):
        raise ValueError(f"{machine} 无法在玄冥星执行 {name}。")
    return geo.ENT[machine]["crafting_speed"]*60/info["energy"]


def compute(item,rate,heat_mw,*,advanced=False):
    if item not in TARGETS:raise ValueError("当前玄冥星工区支持 "+"、".join(TARGETS))
    required=Counter({item:rate})
    machines={}
    crafts=Counter()
    stages=[]
    def machine(name):
        if advanced and name in (SEPARATE,"lithium",FUEL):return "cryogenic-plant"
        return MACHINES.get(name,"cryogenic-plant")
    def run(name,n):
        if n<=1e-10:return
        recipe=plan.R[name]
        m=machine(name)
        prod=plan.BASE_PROD.get(m,0)
        for q in recipe["ingredients"]:required[q["name"]]+=n*q["amount"]
        for q in recipe["results"]:required[q["name"]]-=n*plan.gross_out(q,prod)
        crafts[name]+=n
        machines[name]=m
    def fill(it,name):
        if required[it]<=1e-10:return
        made=plan.net_out(plan.R[name],it,plan.BASE_PROD.get(machine(name),0))
        if made<=0:raise ValueError("无有效主产物 "+it)
        run(name,required[it]/made)
    main=TARGET_RECIPE.get(item,item)
    if main not in (SEPARATE,SOLID):fill(item,main)
    if item in ("fusion-reactor","fusion-generator"):fill("quantum-processor","quantum-processor")
    # The 3 returned hot units in cryogenic science and 5 returned in the
    # processor recipe do not get the machine productivity multiplier.
    fill("fluoroketone-cold",CHILL)
    hot_credit=max(0,crafts[CHILL]*plan.R[CHILL]["ingredients"][0]["amount"]-required["fluoroketone-hot"])
    fill("fluoroketone-hot",SYNTH)
    fill("lithium-plate","lithium-plate")
    fill("lithium","lithium")
    fill("water",MELT)
    # Only spare ammonia becomes tower fuel. If ice sets the separation
    # rate, this oxidation sink prevents the full ammonia line stalling it.
    def coef(name,key):
        return plan.net_out(plan.R[name],key)
    ice=required["ice"]
    nh3=required["ammonia"]
    product_fuel=required["solid-fuel"]
    unit_mj=POWER_MJ
    cost=-coef(SOLID,"ammonia")
    from_ice=ice/coef(SEPARATE,"ice")*coef(SEPARATE,"ammonia")
    thermal_fuel=heat_mw*60/unit_mj
    burn=max(thermal_fuel,(from_ice-nh3)/cost-product_fuel,0)
    if burn>40*60/unit_mj+1e-6:
        raise ValueError("本组氨平衡或供热超过单塔容量，请分组。")
    required["solid-fuel"]+=burn
    fill("solid-fuel",SOLID)
    run(SEPARATE,max(ice/coef(SEPARATE,"ice"),required["ammonia"]/coef(SEPARATE,"ammonia")))
    excess_ice=max(0,-required["ice"])
    if any(abs(v)>1e-5 for k,v in required.items() if k in
           ("ammonia","solid-fuel","fluoroketone-hot","fluoroketone-cold","lithium","water","lithium-plate")):
        raise ValueError("工区中间物料未闭合。")
    for name,n in reversed(crafts.items()):
        m=machines[name]
        cap=_capacity(name,m)
        stages.append(dict(recipe=name,machine=m,crafts_per_min=round(n,7),machines=math.ceil(n/cap-1e-10),
                           machine_crafts_per_min=cap))
    native=_clean({k:v for k,v in required.items()if k in I.resources.LOCAL["aquilo"]})
    imports=_clean({k:v for k,v in required.items()if k not in I.resources.LOCAL["aquilo"]})
    for k in imports:
        if plan.is_fluid(k):raise ValueError(f"尚未接通 {k} 本地流体。")
    return dict(stages=stages,native_per_min=native,imports_per_min=imports,feed_per_min={**native,**imports},
                heat_mw=round(heat_mw,6),burn_per_min=round(burn,6),burn_mw=round(burn*unit_mj/60,6),
                power_fuel_per_min=round(thermal_fuel,6),excess_ice_per_min=round(excess_ice,6),
                hot_return_per_min=round(hot_credit,6),solid_process_per_min=round(product_fuel,6),
                ammonia_process_per_min=round(nh3,6),ice_process_per_min=round(ice,6))
