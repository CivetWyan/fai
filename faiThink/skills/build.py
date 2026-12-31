"""A build list is its own checkpoint. Compare each part against current evidence."""
import math
from collections import Counter

from faiThink.config import prototypes
from faiThink.core.registry import contents, position, slot_key
from faiThink.skills.base import DELTAS, Step, direction, footprint, part, place, transfer, walk
from faiThink.skills.gather import clear
from faiThink.skills.logistics_self import acquire, supply
from faiThink.social.ownership import own_rebuild

DIRECTIONAL = {"inserter", "transport-belt", "splitter", "underground-belt",
               "mining-drill", "boiler", "pump", "offshore-pump", "pipe-to-ground", "fluid-turret"}


def relocate_bin(wm,p):
    """Move a blocked chest/arm pair around its own machine before first filling."""
    if (p.get("delivered") or p.get("started") or wm.players or wm.mem.get("shared") or not wm.complete):
        return
    from faiThink.planners.site_select import Site
    from faiThink.planners.power_poles import electrify
    from faiThink.skills.electric import nearest_pole
    parts = p["parts"]
    pid = p["id"]
    for i,d in enumerate(parts[:-1]):
        if d["item"] not in ("wooden-chest","steel-chest") or not parts[i+1]["item"].endswith("inserter"):
            continue
        key = place(d,pid,"").key
        if wm.mem["failures"].get(key,{}).get("failure")!="blocked":
            continue
        pos = position(d)
        arm = parts[i+1]
        if not wm.visible(pos) or not wm.visible(position(arm)):
            return walk(wm,pos,"勘察受阻的车间接口",project=pid)
        if wm.at(pos,ghosts=True):
            raise ValueError("原箱位已有其他实体")
        ax,ay = position(arm)
        u,v = DELTAS[arm["direction"]]
        incoming = (ax+u,ay+v)==tuple(pos)
        if not incoming and (ax-u,ay-v)!=tuple(pos):
            continue
        dx,dy = ax-pos[0],ay-pos[1]
        cell = math.floor(ax+dx),math.floor(ay+dy)
        machine = next((r for r in parts if r.get("recipe") and cell in footprint(r)),None)
        if not machine:
            continue
        site = Site(wm)
        options = []
        for x,y in sorted(footprint(machine)):
            for face,(u,v) in DELTAS.items():
                sx,sy = (u,v) if incoming else (-u,-v)
                box = part(d["item"],x+0.5+2*sx,y+0.5+2*sy)
                new_arm = part(arm["item"],x+0.5+sx,y+0.5+sy,face)
                if site.fits([box,new_arm]):
                    options.append((math.dist(pos,position(box)),box,new_arm))
        if not options:
            raise ValueError("没有其他可用的车间接口")
        _,box,new_arm = min(options,key=lambda q:q[0])
        replacement = [box,new_arm]
        source = nearest_pole(wm,position(new_arm))
        if not source or not wm.visible(source):
            raise ValueError("调整接口前需确认供电")
        if max(abs(source[j]-position(new_arm)[j]) for j in range(2))>2:
            electrify(wm,replacement,[new_arm],source)
        old = wm.at(position(arm))
        if old:
            if not wm.registry.owns(wm.surface,old) or old["name"]!=arm["item"]:
                raise ValueError("保留未经确认的机械臂")
            return Step("pickup",dict(entity=old["unit"]),
                        dict(kind="absent",pos=old["pos"],name=old["name"]),pid,"回收受阻箱位的空机械臂")
        p.get("confirmed",{}).pop(slot_key(wm.surface,position(arm)),None)
        parts[i:i+2] = replacement[:2]
        parts.extend(replacement[2:])
        for feed in p.get("inputs",[]):
            if feed["pos"]==pos:
                feed["pos"] = position(box)
        if p.get("outlet")==pos:
            p["outlet"] = position(box)
        p["bbox"] = [[fn(r[k] for r in parts) for k in ("x","y")] for fn in (min,max)]
        p.setdefault("relocations",[]).append(dict(old=pos,new=position(box),tick=wm.tick))
        wm.mem["plan_version"]+=1
        return


def build_list(wm, project):
    """Return (all installed, next proposed step). Never claim a coincident foreign part."""
    pid = project["id"]
    if wm.surface != project["surface"]:
        return False, None
    missing, configure = [], []
    for part in project["parts"]:
        pos = position(part)
        old = wm.registry.owned.get(slot_key(wm.surface, pos))
        if not wm.visible(pos):
            if old and old.get("project") == pid and (not part.get("recipe") or old.get("recipe") == part["recipe"]):
                continue
            if not old:
                missing.append(part)
                continue
            return False, walk(wm, pos, "复核工地", project=pid)
        row = wm.at(pos, ghosts=True)
        entity_name = prototypes()["items"].get(part["item"], {}).get("place_result") or part["item"]
        if not row or own_rebuild(wm, pid, row, entity_name):
            missing.append(part)
            continue
        if row["name"] != entity_name or not wm.registry.owns(wm.surface, row):
            project["conflict"] = dict(pos=pos, name=row["name"], tick=wm.tick)
            return False, None
        args = dict(entity=row.get("unit") or dict(pos=pos, name=row["name"]))
        recipe = prototypes()["recipes"].get(part.get("recipe"), {})
        fluid = any(i["type"] == "fluid" for field in ("ingredients", "results") for i in recipe.get(field, []))
        directional = row.get("type") in DIRECTIONAL or (fluid and row.get("recipe") == part.get("recipe"))
        if directional and "dir" in row and row["dir"] != direction(part.get("direction")):
            expected = (row["dir"] + 4) % 16
            configure.append(Step("rotate", args, dict(kind="property", field="dir", value=expected, pos=pos),
                                  pid, "校正方向"))
        elif part.get("recipe") and row.get("recipe") != part["recipe"]:
            args["recipe"] = part["recipe"]
            configure.append(Step("set_recipe", args,
                                  dict(kind="property", field="recipe", value=part["recipe"], pos=pos),
                                  pid, "设定配方"))
    if configure:
        return False, min(configure, key=lambda a: math.dist(wm.pos, a.expect["pos"]))
    if not missing:
        project.pop("conflict", None)
        if project["status"] in ("building", "degraded"):
            project["status"] = "installed"
        return True, None
    bill = Counter(r["item"] for r in missing)
    ready, action = supply(wm, bill, pid)
    if not ready:
        return False, action
    row = min(missing, key=lambda r: (-len(footprint(r)), math.dist(wm.pos, position(r))))
    if not all(wm.visible(t) for t in footprint(row)):
        return False, walk(wm, position(row), "到施工位置", project=pid)
    if any(wm.tile(t) != "." for t in footprint(row)):
        if step := clear(wm, footprint(row), pid):
            return False, step
    if project.get("kind")=="relay" and len(missing)>1:
        from faiThink.skills.placement import relay_pair
        if action:=relay_pair(wm,project,missing,row):
            return False,action
    return False, place(row, pid, f"建设 {pid}")


def fuel_all(wm, project, each, minimum=None):
    fuel = "coal"
    pid = project["id"]
    for pos in sorted(project.get("burners", []), key=lambda p: math.dist(p, wm.pos)):
        if not wm.visible(pos):
            return False, walk(wm, pos, "检查燃料", project=pid)
        row = wm.at(pos)
        if not wm.registry.owns(wm.surface, row):
            return False, None
        have = sum(contents(row, "fuel").values())
        if have >= (each if minimum is None else minimum):
            continue
        n = min(each-have, wm.stock[fuel])
        if n <= 0:
            return False, acquire(wm, fuel, wm.cfg["factory"]["coal_reserve"], pid)
        return False, transfer(wm, "fuel", row, fuel, n, pid, "补给燃料")
    return True, None
