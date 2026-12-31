"""Commission a rail bypass before withdrawing any existing long feeder."""
from math import dist
from faiThink.core.registry import slot_key,position
from faiThink.skills.base import DELTAS,Step,direction,walk

BELT="transport-belt"
UNDER="underground-belt"
TUNNELS={UNDER:5,"fast-underground-belt":7}


def span(wm,car,item):
    """Prove it is one uninterrupted, directed single-material belt path.
    Never infer ownership of a rectangle between two station coordinates."""
    link=wm.registry.projects.get(car["link"],{})
    if (link.get("transport")!="belt" or link.get("owner")!="self" or link.get("surface")!=wm.surface
            or link.get("status") in ("abandoned","retired")):
        raise ValueError("矿带身份变化")
    parts=link["parts"]
    ends=[]
    for end in ("load","drop"):
        mark=car[end]
        indices=[i for i,r in enumerate(parts) if position(r)==mark["pos"]]
        if len(indices)!=1:
            raise ValueError("接驳点缺失或不唯一")
        r=parts[indices[0]]
        if r["item"]!=BELT or r.get("direction")!=mark["along"]:
            raise ValueError("接驳带方向变化")
        ends.append(indices[0])
    a,b=ends
    if b<=a+1:
        raise ValueError("接驳方向不一致")
    path=parts[a:b+1]
    for i,r in enumerate(path):
        if (r["item"] not in (BELT,*TUNNELS) or r.get("direction") not in DELTAS
                or r.get("material")!=item and (r.get("material") or car["mine"]!=car["link"])):
            raise ValueError("主干夹有其他物资或设备")
        if i==len(path)-1:
            break
        nxt=path[i+1]
        dx,dy=DELTAS[r["direction"]]
        if r["item"] in TUNNELS and r.get("type")=="input":
            if (nxt["item"]!=r["item"] or nxt.get("type")!="output" or nxt.get("direction")!=r["direction"]
                    or r.get("partner")!=position(nxt) or nxt.get("partner")!=position(r)
                    or not any([r["x"]+j*dx,r["y"]+j*dy]==position(nxt) for j in range(2,1+TUNNELS[r["item"]]))):
                raise ValueError("矿带下穿段未成对")
        elif ([r["x"]+dx,r["y"]+dy]!=position(nxt)
              or nxt["item"] in TUNNELS and nxt.get("type")!="input"):
            raise ValueError("矿带路径不连续")
    return link,a,b


def plans(wm,p):
    manifest=p["service"]["manifest"]
    cars=p["splices"]
    if not cars or len(cars)!=len(manifest) or len({c["link"] for c in cars})!=len(cars):
        raise ValueError("矿场与车厢不一一对应")
    result=[]
    for i,(car,row) in enumerate(zip(cars,manifest),1):
        if car["car"]!=i or row["slot"]!=i or row["wagon"]!="cargo-wagon":
            raise ValueError("矿物车厢顺序变化")
        link=wm.registry.projects[car["link"]]
        if link.get("rail_transfer")==p["id"]:
            continue
        if link.get("rail_transfer"):
            raise ValueError("矿带已绑定其他线路")
        result.append(span(wm,car,row["item"]))
    return result


def detach(wm,bus,p,paths,*,draft=False):
    """Elide unbuilt draft spans. Existing units remain owned and recoverable.
    Every original belt outside the two taps stays in the producing project."""
    for link,a,b in paths:
        middle=link["parts"][a+1:b]
        keys=[slot_key(wm.surface,position(r)) for r in middle]
        if draft and (link.get("installed") or any(k in link.get("confirmed",{}) or k in wm.registry.owned
                            or k in link.get("missing_units",{}) for k in keys)):
            continue
        for key,r in zip(keys,middle):
            old=wm.registry.owned.get(key,{})
            missing=link.get("missing_units",{}).pop(key,None)
            unit=old.get("unit") if old.get("project")==link["id"] else missing
            if unit:
                entry=dict(unit=unit,item=r["item"],direction=r["direction"],pos=position(r),link=link["id"])
                p.setdefault("salvage",{})[key]=entry
                link.setdefault("retired_units",{})[key]=unit
            link.get("confirmed",{}).pop(key,None)
        del link["parts"][a+1:b]
        link.update(rail_transfer=p["id"],shortened=wm.tick)
        link.pop("shopping",None)
        if "count" in bus:
            bus["count"]=max(0,bus["count"]-len(middle))
        key="unbuilt_saved" if draft else "trunk_tiles"
        p[key]=p.get(key,0)+len(middle)


def delivered(wm,p):
    """Require an active train, all original splices and one verified unloading per wagon."""
    if (not p.get("produced_tick") or not p.get("auto_tick") or p.get("interrupted") or p.get("replacing")
            or p.get("missing_units") or p.get("verified_train")!=[p["auto_tick"],p["train_id"],*p["cars"]]
            or len(p["cars"])!=len(p["splices"])+1 or not p.get("splices")
            or wm.players or wm.mem.get("shared") or wm.surface!="nauvis" or wm.me.get("remote_view")
            or not wm.complete or not wm.fresh("view","world","self","inv")):
        return False
    if not any(t.get("id")==p["train_id"] and t.get("surface")==wm.surface and t.get("manual") is False
               and t.get("state") not in ("no_path","no_schedule","no_fuel") for t in wm.frames["world"].get("trains",())):
        return False
    for i,car in enumerate(p["splices"],1):
        row=p.get("unloaded",{}).get(str(i),{})
        outlet=wm.registry.owned.get(slot_key(wm.surface,p["outlets"][i-1]),{})
        if (row.get("wagon")!=p["cars"][i] or row.get("item")!=p["service"]["manifest"][i-1]["item"]
                or not row.get("quantity",0)>0 or not p["auto_tick"]<=row.get("tick",-1)<=wm.tick
                or outlet.get("project")!=p["id"] or not row.get("unit") or outlet.get("unit")!=row["unit"]):
            return False
        for role in ("load","drop"):
            mark=car[role]
            e=wm.registry.owned.get(slot_key(wm.surface,mark["pos"]),{})
            if (e.get("name")!=BELT or e.get("project")!=car["link"]
                    or e.get("dir")!=direction(mark["along"])):
                return False
    return True


def take_back(wm,bus,p):
    if not delivered(wm,p):
        return
    if not p.get("switched"):
        detach(wm,bus,p,plans(wm,p))
        p["switched"]=wm.tick
    if (wm.frames["inv"]["main"].get("free",0)<4 or wm.me.get("health",0)<.9*wm.me.get("max_health",250)
            or any(e[1]=="unit" and dist(e[2:4],wm.pos)<42 for e in wm.view.get("enemies",()))):
        return
    todo=p.get("salvage",{})
    for key in sorted(todo,key=lambda k:dist(todo[k]["pos"],wm.pos)):
        r=todo[key]
        pos=r["pos"]
        if not wm.visible(pos) or dist(wm.pos,pos)>7:
            return walk(wm,pos,"回收已由铁路接替的自有长带",tol=3,project=p["id"])
        e=wm.at(pos,ghosts=True)
        if not e:
            wm.registry.projects[r["link"]].get("retired_units",{}).pop(key,None)
            todo.pop(key)
            continue
        if not valid(wm,p,r,e):
            p.setdefault("salvage_conflicts",{})[key]=todo.pop(key)
            continue
        return Step("pickup",dict(entity=e["unit"]),dict(kind="absent",pos=pos,name=e["name"],
                    trunk=p["id"]),p["id"],"收回已由对应车厢接管的矿带")
    p["retired_trunks"]=wm.tick


def valid(wm,p,r,e):
    if not r or not e or not p.get("switched"):
        return False
    key=slot_key(wm.surface,r["pos"])
    return bool(e["name"]==r["item"] in (BELT,*TUNNELS) and e.get("unit")==r["unit"] and e["pos"]==r["pos"]
                and e.get("dir")==direction(r["direction"]) and not e.get("deconstruct") and not e.get("force")
                and not e.get("upgrade_to") and wm.registry.owns(wm.surface,e)
                and wm.registry.owned[key]["project"]==r["link"]
                and wm.registry.projects[r["link"]].get("retired_units",{}).get(key)==e["unit"])
