"""Scoped Factorio upgrade-planner selections and post-order verification. No I/O."""
from collections import Counter,defaultdict

import geo
import industry as I
import survey
import terrain
import yard


def _entry(e,new):
    d=e.get('direction',0)
    return dict(position=[e["x"],e["y"]],old=e["item"],new=new,dir=I.DIR.get(d,d),
                recipe=e.get("recipe"),io=e.get("type")if geo.etype(e["item"])=="underground-belt"else None,wired=bool(e.get("wired")or e.get("circuit")))


def _rectangles(rows):
    """Group only adjacent cells. Never drag across an unselected gap."""
    line=defaultdict(list)
    for target in rows:
        x,y=target["position"]
        points=yard.tiles(dict(item=target["old"],x=x,y=y,direction=target["dir"]))
        a,b,c,d=yard.bounds(points)
        if (c-a)*(d-b)!=len(points):raise ValueError("升级选区包含非矩形实体。")
        line[b,d].append((a,c))
    result=[]
    last={}
    for (b,d),spans in sorted(line.items()):
        runs=[]
        for a,c in sorted(spans):
            if runs and runs[-1][1]==a:runs[-1][1]=c
            else:runs.append([a,c])
        for a,c in runs:
            previous=last.get((a,c))
            if previous is not None and previous[3]==b:
                previous[3]=d
            else:
                previous=[a,b,c,d]
                result.append(previous)
                last[a,c]=previous
    # Stay inside the end tiles to avoid selecting adjacent buildings.
    return [dict(x1=a+.25,y1=b+.25,x2=c-.25,y2=d-.25)for a,b,c,d in result]


def batches(targets):
    grouped=defaultdict(list)
    for row in targets:
        grouped[row["old"],row["new"]].append(row)
    ordered=sorted(grouped,key=lambda k:(geo.etype(k[0])!="underground-belt",*k))
    return [dict(mapping=dict(old=k[0],new=k[1],old_quality="normal",new_quality="normal",comparator="="),
                 count=len(grouped[k]),selections=_rectangles(grouped[k]))for k in ordered]


def orders(before,after):
    targets=[_entry(old,new["item"]) for old,new in zip(before,after,strict=True)if old["item"]!=new["item"]]
    if not targets:return {}
    points={tuple(r["position"])for r in targets}
    if len(points)!=len(targets):raise ValueError("同一格包含多条升级指令。")
    return dict(targets=targets,batches=batches(targets),
                steps=["使用空白升级规划器，每批只保留一行普通品质的映射。","按 selections 的世界坐标框选，地下带两端一起核对。",
                       "取得新视野，使用 upgrade_check 核对已标记和已完成的实体。"])


def _inspect(target,raw,cells,area):
    if any(terrain.zone(area,t)in ("?"," ")for t in cells):return "rescan"
    if any(terrain.zone(area,t)=="!"for t in cells):return "hazard"
    if len(raw)!=1:return "overlap"if raw else "missing"
    e=raw[0]
    if e.get("summary"):return "rescan"
    name=e.get("name")
    if e.get("ghost")or e.get("deconstruct")or e.get("force")not in (None,"player"):return "protected"
    if name not in (target["old"],target["new"]):return "replaced"
    if e.get("quality","normal")!="normal"or e.get("upgrade_quality","normal")!="normal":return "quality"
    if geo.etype(name)in {"transport-belt","underground-belt","splitter","inserter"}and e.get("dir")!=target["dir"]:
        return "direction"
    if target.get("recipe")and e.get("recipe")!=target["recipe"]:return "recipe"
    if target.get("io")and (e.get("io")or e.get("belt_to_ground_type"))!=target["io"]:return "underground"
    if e.get("pair")is False and not e.get("upgrade_to"):return "unpaired"
    if target["wired"]and not any(e.get(k)for k in ("circuit_wires","circuit","wires","circuit_networks")):return "wiring"
    if name==target["new"]:return "changed"if e.get("upgrade_to")else"complete"
    if not e.get("upgrade_to"):return "ready"
    return "pending" if e["upgrade_to"]==target["new"] else "changed"


def design(target,observed,*,expect_sha256=None,planet=None):
    import projects
    if not isinstance(target,dict)or target.get("kind")not in ("patch","ring")or "state"in target:
        raise ValueError("请传入冻结的原 patch 或 ring 请求和当前观测。")
    prior=projects.plan(dict(target,output="full"))
    if not prior["validation"]["ok"]or not prior.get("upgrade_orders"):
        raise ValueError("原规划没有可核对的升级任务。")
    if expect_sha256 is not None and expect_sha256!=prior["before_sha256"]:
        raise ValueError("原始改造快照指纹已变化，请重新核对任务。")
    area,view=survey.capture(observed)
    if prior["planet"]!=view.get("surface")or planet and planet!=prior["planet"]:
        raise ValueError("观测地表与原改造工区不匹配。")
    by=defaultdict(list)
    for row in view.get("entities")or []:
        if row.get("pos")and row.get("type") not in ("resource","item-entity","character","tile-ghost"):
            by[tuple(row["pos"])].append(row)
    counts=Counter()
    todo=[]
    failures=[]
    targets=prior["upgrade_orders"]["targets"]
    blind=set()
    for row in targets:
        x,y=row["position"]
        cells=yard.tiles(dict(item=row["old"],x=x,y=y,direction=row["dir"]))
        state="rescan"if area.get("truncated")else _inspect(row,by[x,y],cells,area)
        counts[state]+=1
        if state=="ready":todo.append(row)
        elif state=="rescan":blind.update(cells)
        elif state not in ("pending","complete"):
            failures.append(dict(at=[x,y],reason=state,old=row["old"],new=row["new"]))
    if failures:stage="conflict"
    elif blind:stage="observe"
    elif counts["pending"]:stage="construct"
    elif todo:stage="upgrade"
    else:stage="complete"
    issues=[]
    if failures:issues.append(I.issue("changed","现场有冲突、标记变化或设备缺失，先保留现场。",count=len(failures)))
    if blind:issues.append(I.issue("observe","需要取得完整视野并核对设备设置。","warning"))
    if stage=="construct":issues.append(I.issue("pending","已有升级标记，等待机器人完成，再复查配对和接线。","warning"))
    if stage=="upgrade":issues.append(I.issue("remaining","只框选仍未升级的目标，禁止重复标记。","warning"))
    return dict(kind="upgrade_check",planet=prior["planet"],before_sha256=prior["before_sha256"],
                stage=stage,satisfied=stage=="complete",counts=dict(counts),total=len(targets),
                conflicts=failures[:128],rescan=survey.rescan(blind),observations=area.get("observations"),
                remaining=batches(todo)if stage=="upgrade"else [],validation=I.validation(issues),
                notes=["核对本次清单内的设备。全部到位后仍需复核接线、功耗、库存和产量。"],
                steps=[i["message"]for i in issues]or ["核对回路和总线的稳定期实收。"])
