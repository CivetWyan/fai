"""A local receipt for an existing test stand. Restore never creates a surface or a machine."""
import hashlib
import json
import math
import os
import tempfile

import plan

OPTIONS = frozenset(("item", "per_min", "base", "planet", "researched", "layout", "tier",
                     "orient", "existing", "supply", "reserve_pct", "belt", "test_budget"))
RUNTIME = frozenset(("metered", "sink_chests", "fluid_output", "late_seed", "feeds", "sinks",
                     "dx", "dy", "built", "source_note"))


def surface(planet):
    if planet == "space-platform":
        return ("local s for _,p in pairs(game.forces.player.platforms) do "
                "if p.name=='fb-space' then s=p.surface break end end")
    if planet == "nauvis":
        return "local s=game.surfaces[1]"
    if planet in plan.PLANET_BASE:
        return "local s=game.surfaces['fb-%s']" % planet
    raise ValueError("未知的产线地表")


# Hash stationary equipment in deterministic order. Dynamic stocks, characters,
# robots, vehicles, furnace recipes and moving items are intentionally excluded.
STAMP = """
if not s then rcon.print('{}') return end
local rows={}
local a={{%d,%d},{%d,%d}}
for _,e in pairs(s.find_entities_filtered{area=a,force='player',type={
 'assembling-machine','furnace','inserter','transport-belt','underground-belt',
 'splitter','pipe','pipe-to-ground','storage-tank','container','infinity-container',
 'space-platform-hub','electric-pole','decider-combinator','arithmetic-combinator'}}) do
 local r=e.type=='assembling-machine' and e.get_recipe()
 local p=e.position
 rows[#rows+1]=table.concat({e.unit_number or 0,e.name,p.x,p.y,e.direction,r and r.name or ''},',')
end
table.sort(rows)
local x,y=1,1
for _,v in ipairs(rows) do
 for i=1,#v do
  local b=v:byte(i)
  x=(x*257+b)%%2147483647 y=(y*65537+b)%%2147483629
 end
end
rcon.print(helpers.table_to_json({tick=game.tick,surface=s.name,index=s.index,
 seed=game.surfaces[1].map_gen_settings.seed,count=#rows,x=x,y=y}))
"""


def identity(c, cmd):
    code=surface(c["o"]["planet"]) + STAMP % tuple(c["area"])
    live=json.loads(cmd("/sc " + code))
    if not live or live.get("count",0)<1 or not all(type(live.get(k)) is int for k in ("x","y","tick","index","seed")):
        raise ValueError("未找到上次建造的测试地表或设备。")
    return live


def check(c, cmd):
    prior=c.get("stand_identity")
    if not prior:
        return
    live=identity(c,cmd)
    if live["tick"]<prior["tick"] or dict(live,tick=prior["tick"])!=prior:
        raise ValueError("存档、测试区设备或位置已变化，已停止使用旧的测产和传送记录。请核对游戏现场。")


def _digest(obj):
    raw=json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def signature(c):
    return _digest([c["d"]["blueprint"], c["pl"].get("supply_limits"), c["item"],
                    c["per_min"], c["o"]["planet"], c["d"]["ports"], c["exist"]])


def _area(c):
    if c["world"]=="space":
        r=max(abs(v) for t in c["d"]["tiles"] for v in t["position"].values())+30
    else:
        r=max(*c["d"]["size"],60)+60
    return (c["ox"]-r,c["oy"]-r,c["ox"]+r,c["oy"]+r)


def _validate(c,rt):
    # Coordinates in the receipt are later used by existing RCON routines.
    # They must be numbers on this stand, never arbitrary Lua expressions.
    def points(ps):
        if not isinstance(ps,list) or not ps:return False
        for xy in ps:
            if not isinstance(xy,(list,tuple)) or len(xy)!=2:return False
            if not all(type(z) in (float,int) and math.isfinite(z) and z*2==int(z*2)
                       and c["area"][i]<=z<=c["area"][i+2] for i,z in enumerate(xy)):
                return False
        return True
    if set(rt)-RUNTIME or rt["built"]!=len(c["d"]["place"]) or any(rt[k]!=0 for k in ("dx","dy")):
        raise ValueError("上次建成的产线与当前预览不一致。")
    target=c["item"]
    inputs=set(c["pl"]["base_inputs"])
    meters=rt["metered"]
    if set(meters)!=inputs.intersection(c["pl"].get("supply_limits",{})):
        raise ValueError("限供入口发生变化。")
    for name,port in meters.items():
        stations=port.get("stations",[])
        if port["fluid"] is not plan.is_fluid(name) or not points(port["positions"]):
            raise ValueError("入口类型或位置错误。")
        if stations and [p for s in stations for p in s["positions"]]!=port["positions"]:
            raise ValueError("分支入口位置错误。")
        for s in stations:
            share=s.get("share")
            if not points(s["positions"]) or (share is not None and not (type(share) in (int,float) and 0<=share<=1)):
                raise ValueError("入口分配记录无效。")
    outputs={p["item"] for p in c["d"]["ports"] if p["kind"]=="output"}
    for name,ps in rt.get("sink_chests",{}).items():
        if name not in outputs or not points(ps):
            raise ValueError("收货箱记录与当前规划不符。")
    if plan.is_fluid(target):
        outlets=rt.get("fluid_output",[])
        if (not outlets or any(k not in ("pipe","storage-tank") or not points([[x,y]]) for k,x,y in outlets)):
            raise ValueError("流体出口记录无效。")
    elif "fluid_output" in rt or (c["world"]!="space" and target not in rt.get("sink_chests",{})):
        raise ValueError("缺少独立成品出口。")
    seeds=c["fd"].get("seed") or []
    if any(not s.get("after") or s not in seeds for s in rt.get("late_seed",[])):
        raise ValueError("启动物料记录不符。")


def _write(path,row):
    data=json.dumps(row,ensure_ascii=False,allow_nan=False)
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w",dir=path.parent,delete=False,encoding="utf8") as f:
        f.write(data)
    os.replace(f.name,path)


def invalidate(path):
    _write(path,{"version":1,"pending":True})


def save(path,request,c,job,cmd):
    if c.get("blocked") or tuple(c["area"])!=_area(c):
        raise ValueError("非标准测试区，跳过记录。")
    runtime={k:c[k]for k in RUNTIME if k in c}
    _validate(c,runtime)
    live=identity(c,cmd)
    row=dict(version=1,request={k:request[k] for k in OPTIONS if k in request},
             signature=signature(c),runtime=runtime,identity=live,
             job_id=job["id"],started=job["started"])
    _write(path,dict(row,checksum=_digest(row)))
    c["stand_identity"]=live
    c["_receipt_request"]=row["request"]


def restore(path,prepare,cmd):
    if not path.is_file():return None
    if path.stat().st_size>4*1024**2:raise ValueError("测试记录过大。")
    row=json.loads(path.read_text(encoding="utf8"))
    if row.get("pending"):return None
    if row.pop("checksum",None)!=_digest(row) or row["version"]!=1 or set(row["request"])-OPTIONS:
        raise ValueError("测试产线记录无效。")
    c=prepare(row["request"])
    if not c["fd"]["validation"]["ok"] or signature(c)!=row["signature"]:
        raise ValueError("规划结果已变化，无法复原上次测试产线。")
    c["area"]=_area(c)
    _validate(c,row["runtime"])
    c.update(row["runtime"],blocked=[],stand_identity=row["identity"],_receipt_request=row["request"])
    check(c,cmd)
    return c,row["job_id"],row["started"]
