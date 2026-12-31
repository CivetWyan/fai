"""Shared game data and contracts for AI project planning. No calls to the game."""
from collections import Counter
import math
import json
from pathlib import Path

import geo
import plan
import planet_resources as resources
import tech

DATA = json.loads(Path(__file__).with_name("data").joinpath("industry.json").read_text(encoding="utf8"))
ITEMS, ENERGY = DATA["items"], DATA["energy"]
EQUIPMENT, LOCATIONS = DATA["equipment"], DATA["locations"]
QUALITY = DATA["quality"]
BUILD_ITEM = {v["builds"]: k for k,v in ITEMS.items() if "builds" in v}
NAMES = {v:k for k,v in resources.NAMES.items()}
NAMES.update({"雷星":"fulgora", "火山星":"vulcanus", "冰星":"aquilo", "太空":"space-platform",
              "宇宙边缘":"solar-system-edge", "太阳系边缘":"solar-system-edge",
              "破碎星球":"shattered-planet", "破碎星":"shattered-planet"})
DIR = {"north":0, "east":4, "south":8, "west":12}
DIRNAME = {v:k for k,v in DIR.items()}


def world(name, orbit=False):
    name = NAMES.get(name, name)
    if name not in (LOCATIONS if orbit else resources.LOCAL):
        raise ValueError(f"无法识别{'航点' if orbit else '地表'} {name}")
    return name


def required(value, key, lo=0, hi=1e7, *, integer=False, allow_zero=False):
    if value is None or isinstance(value, bool):
        raise ValueError(f"{key} 需要数值")
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{key} 需要数值") from None
    if not math.isfinite(v) or v < lo or v > hi or (not allow_zero and v == 0) or (integer and not v.is_integer()):
        raise ValueError(f"{key} 的取值超出范围或精度不符")
    return int(v) if integer else v


def coord(value, key="坐标"):
    if not isinstance(value, (tuple,list)) or len(value) != 2:
        raise ValueError(f"{key} 需要 [x,y]")
    return tuple(required(x, key,-1000000,1000000,integer=True,allow_zero=True) for x in value)


def research(value):
    """Accept a faiDo research snapshot, a list of technologies or a comma-separated string."""
    if isinstance(value, dict):
        value = value.get("completed", value.get("researched"))
        if value is None:
            raise ValueError("科技快照需要 completed 或 researched")
    if isinstance(value, str):
        value = [k.strip() for k in value.replace("，",",").split(",") if k.strip()]
    if value is not None:
        if not isinstance(value,(tuple,list,set)) or any(not isinstance(k,str) for k in value):
            raise ValueError("科技必须是已完成的科技名列表")
        unknown = set(value) - set(tech.T)
        if unknown:
            raise ValueError("无法识别科技 " + "、".join(sorted(unknown)[:6]))
        return sorted(set(value))


def count_materials(place):
    return dict(Counter(BUILD_ITEM.get(e['item'], e['item']) for e in place))


def power_draw(place):
    """Normal quality, all consumers working. Buffer charge is separate."""
    count = Counter(e["item"] for e in place)
    sums = Counter()
    for n, c in count.items():
        spec = ENERGY.get(n,{})
        if geo.etype(n) == 'lightning-attractor':
            continue  # internal buffer loss, not a continuous grid load
        for key in ("active_kw","drain_kw","heat_kw"):
            sums[key] += c*spec.get(key,0)
    return {
        'active_mw':round(sums['active_kw']/1000,6), 'idle_mw':round(sums['drain_kw']/1000,6),
        'peak_mw':round((sums['active_kw']+sums['drain_kw'])/1000,6),
        'heating_mw':round(sums['heat_kw']/1000,6)}


def validate_technology(materials, recipes, researched):
    needed = set(recipes) | set(materials)
    # Tracks and entities placed by another item use the actual item recipe.
    t = tech.Tech(researched)
    return {k:tech.techs_unlocking(k) for k in sorted(needed) if not t.recipe(k) and k in tech.R}


def source(planet, item, rate, researched=None):
    """Resolve a continuous input without claiming that its upstream line was built."""
    if rate <= 0:
        raise ValueError("持续需求必须大于零")
    if item in resources.LOCAL[planet]:
        method = resources.LOCAL[planet][item]
        out = dict(kind=method, label=resources.METHODS[method], per_min=rate, inputs={item:rate}, recipes=[])
        if method == 'scrap':
            out['scrap_per_min'] = rate / resources.SCRAP[item]
        return out
    p = plan.plan(item,rate,planet=planet,researched=researched)
    ok = bool(p.get("stages")) and not p.get("extra_inputs") and not p.get("upstream_inputs")
    if ok:
        result = dict(kind='made', label="另建上游", per_min=rate,
                      inputs={k:b["recommended"] for k,b in p["input_budget"].items()},
                      net_inputs={k:b["net"] for k,b in p["input_budget"].items()}, imports=p.get("imports",{}),
                      recipes=[s["recipe"] for s in p["stages"]])
        if p.get("scrap_budget"):
            result["scrap_per_min"]=p["scrap_budget"]["per_min"]
        return result
    # An explicit import is a prerequisite, never a local water or gas source.
    if item in ITEMS and ITEMS[item]['grams'] <= DATA['constants']['lift_grams']:
        return dict(kind='import',label="需要外运或既有库存",per_min=rate,inputs={},recipes=[])
    return dict(kind='missing',label="缺少可用的上游",per_min=rate,inputs={},recipes=[])


def input_contract(planet, per_min, researched=None):
    result = {k:source(planet,k,round(v,8),researched) for k,v in sorted(per_min.items()) if v>0}
    shared=[]
    if (planet=="aquilo" and "solid-fuel-from-ammonia" in result.get("solid-fuel",{}).get("recipes",[])
            and result.get("water",{}).get("recipes")==["ammoniacal-solution-separation","ice-melting"]):
        # Ammonia and ice leave the same separator. Only the larger of
        # the two feed demands sets its load, including partial reuse.
        brine="ammoniacal-solution"
        u=result["water"]
        f=result["solid-fuel"]["inputs"][brine]
        w=u["inputs"][brine]
        common=min(f,w)
        u["inputs"]={brine:round(w-common,6)} if w>common else {}
        u["from_other_outputs"]={"ice":round(common*.1,6)}
        if not u["inputs"]:
            u["recipes"]=["ice-melting"]
        shared.append(dict(recipe="ammoniacal-solution-separation",input_per_min={brine:max(f,w)},
                           make_per_min={"ice":round(.1*max(f,w),6),"ammonia":max(f,w)},
                           unused_per_min={"ice":round(.1*max(0,f-w),6),"ammonia":round(max(0,w-f),6)}))
    local, shipments = Counter(), Counter()
    for item, q in result.items():
        if q['kind']=='import':
            shipments[item] += q['per_min']
        for k,qty in q['inputs'].items():
            if k in q.get('imports', {}):
                shipments[k] += qty
            else:
                local[k] += qty
    base, sorted_out = {}, {}
    for k,v in local.items():
        if planet=='fulgora' and k in resources.SCRAP:
            sorted_out[k] = round(v,6)
        else:
            base[k] = round(v,6)
    if sorted_out:
        base["scrap"] = round(base.get("scrap", 0) + max(local[k]/resources.SCRAP[k] for k in sorted_out),6)
    return dict(upstream=result, native_per_min=base, sorted_per_min=sorted_out, imports_per_min=dict(shipments),
                shared_streams=shared)


def issue(code, message, level="error", **values):
    return dict(code=code,level=level,message=message,**values)


def validation(issues):
    return dict(ok=not any(x['level']=='error' for x in issues), issues=issues)
