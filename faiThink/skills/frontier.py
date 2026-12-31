"""Explore only through the player's map and mine local technology triggers."""
import math
from collections import deque

from faiThink.config import prototypes
from faiThink.skills.base import DELTAS, Step, cliff_tiles, walk
from faiThink.social.ownership import protected_chunks

FIRST = {"vulcanus": ("tungsten-carbide","calcite-processing"),
         "fulgora": ("recycling",), "gleba": ("agriculture","yumako","jellynut","heating-tower"),
         "aquilo": ("lithium-processing",)}
NATURAL = {"yumako-tree","jellystem","fulgoran-ruin-vault","iron-stromatolite","copper-stromatolite",
           "lithium-iceberg-big","lithium-iceberg-huge"}


def samples(wm,names):
    for name,x,y,*_ in wm.view.get("rocks",[]):
        if name in names:
            yield name,[x,y]
    for name,x,y in wm.view.get("named_trees",[]):
        if name in names:
            yield name,[x,y]
    for e in wm.view.get("entities",[]):
        if (e["name"] in names and e["name"] in NATURAL and e.get("force") in (None,"neutral")
                and not e.get("ghost") and not e.get("grown_in")):
            yield e["name"],e["pos"]


def reachable(wm, *, transit=False):
    """Shortest walk lengths over observed ground. Only escape routes cross marked chunks."""
    red = protected_chunks(wm)
    if red is None:
        raise ValueError("等待祝融星领地边界")
    start = tuple(map(math.floor,wm.pos))
    d = {start:0}
    queue = deque([start])
    ox,oy = wm.view["origin"]
    rows = wm.view["grid"]
    cliffs = set(cliff_tiles(wm.view))
    while queue:
        x,y = queue.popleft()
        for a,b in DELTAS.values():
            i,j = x+a,y+b
            if (i,j) in d or (i,j) in cliffs or (not transit and (i//32,j//32) in red):
                continue
            if 0<=j-oy<len(rows) and 0<=i-ox<len(rows[j-oy]) and rows[j-oy][i-ox]==".":
                d[i,j] = d[x,y]+1
                queue.append((i,j))
    return d


def leave_pocket(wm,distances,pid):
    """Detour along a known route back to the landing area. Never build during transit."""
    red = protected_chunks(wm)
    if not red:
        return
    base = wm.local["base"]
    current = tuple(int(c//32) for c in wm.pos)
    if (not wm.local.get("returning") and len(distances)>=240 and current not in red):
        return
    if math.dist(wm.pos,base)<35 and current not in red:
        wm.local.pop("returning",None)
        return
    steps = reachable(wm,transit=True)
    targets = [(x,y) for x,y in steps if (x//32,y//32) not in red]
    if not targets:
        return
    goal = min(targets,key=lambda a:math.dist(a,base)+steps[a]*0.03)
    if steps[goal]<7:
        wm.local.pop("returning",None)
        return
    wm.local["returning"] = True
    limit = wm.cfg["executor"]["walk_segment"]-2
    while steps[goal] > limit:
        x,y = goal
        goal = next((x+a,y+b) for a,b in DELTAS.values() if steps.get((x+a,y+b))==steps[goal]-1)
    return walk(wm,[q+0.5 for q in goal],"绕过熔岩返回登陆区",1.5,pid)


def explore(wm, names, pid):
    """Prefer reachable edges near the landing point. Don't choose an unknown lava tile."""
    seen = set(map(tuple,wm.local["explored"]))
    base = wm.local["base"]
    hints = [v["pos"] for k in names for v in wm.local["resources"].get(k,{}).values()
             if not wm.visible(v["pos"])]
    radar = wm.frames.get("radar",{})
    if radar.get("surface")==wm.surface:
        hints += [[a*32+16 for a in c["c"]] for c in radar.get("chunks",[])
                  if tuple(c["c"]) not in seen and any(r[0] in names for r in c.get("r",[]))]
    distances = reachable(wm)
    if step := leave_pocket(wm,distances,pid):
        return step
    edge = {c for x,y in seen for a,b in DELTAS.values() if (c:=(x+a,y+b)) not in seen}
    goals = hints or [[a*32+16,b*32+16] for a,b in edge]
    if not goals:
        raise ValueError("缺少可靠的星球边界观测")
    failed = wm.mem["failures"]
    candidates = []
    spacing = wm.cfg["executor"]["walk_segment"]
    points = [(x+0.5,y+0.5,d) for (x,y),d in distances.items()
              if 13<d<=spacing and x%2==0 and y%2==0]
    for goal in sorted(goals,key=lambda p: math.dist(p,base)*0.6+math.dist(p,wm.pos))[:12]:
        if not points:
            break
        best = min(points,key=lambda a: math.hypot(a[0]-goal[0],a[1]-goal[1])+0.12*a[2])
        dest = list(best[:2])
        step = walk(wm,dest,"在已探明地面寻找 " + names[0],2,pid)
        if wm.tick-failed.get(step.key,{}).get("tick",-100000)<18000:
            continue
        visits = wm.local.setdefault("search",{})
        k = f"{int(dest[0]//12)},{int(dest[1]//12)}"
        cost = (math.dist(goal,dest)+0.6*math.dist(goal,base)+0.12*best[2]
                +max(0,1-(wm.tick-visits.get(k,-100000))/14400)*80)
        candidates.append((cost,k,step))
    if not candidates:
        raise ValueError("暂时没有安全可达的勘探路径")
    _,k,step = min(candidates,key=lambda q:q[0])
    wm.local["search"][k] = wm.tick
    return step


def harvest(wm, names, pid, why):
    red = protected_chunks(wm)
    if red is None:
        raise ValueError("等待领地观测")
    failures = wm.mem["failures"]
    last = wm.local.pop("harvest_target",None)
    blocked = wm.local["harvest_blocked"] = [a for a in wm.local.get("harvest_blocked",[])
                                               if wm.tick-a["tick"]<54000]
    if last and failures.get(last["key"],{}).get("tick",-1)>=last["tick"]:
        blocked.append(last)
    recent = [q for q in failures.values() if q.get("project")==pid and 0<=wm.tick-q["tick"]<7200]
    if len(recent)>=3 and wm.tick-wm.local.get("retreated",-100000)>7200:
        blocked.append(dict(pos=wm.pos,tick=wm.tick,radius=28))
        wm.local["retreated"] = wm.tick
        # A bad rock rules out nearby targets. It must not prevent walking
        # through the area to a different rock after a successful detour.
        base = wm.local["base"]
        if math.dist(wm.pos,base)>40:
            return walk(wm,base,"绕出受阻的采集区",project=pid)
    paths = None
    choices = []
    for name,pos in sorted(samples(wm,names),key=lambda r:math.dist(r[1],wm.pos)):
        if (pos[0]//32,pos[1]//32) in red or any(
                math.dist(pos,q["pos"])<q.get("radius",10) for q in blocked):
            continue
        step = Step("mine",dict(target=pos,count=1,timeout=60,exact_natural=name),
                    dict(kind="clear",pos=pos,natural=name),pid,why)
        if wm.tick-wm.mem["failures"].get(step.key,{}).get("tick",-100000)<10800:
            continue
        # The vault is 14 by 8 tiles. An adjacent character cannot stand
        # within three tiles of its centre, even with a clear path.
        large = name in ("fulgoran-ruin-vault","lithium-iceberg-huge") or name.endswith("-stomper-shell")
        reach = 5.95 if large else 3.4
        if math.dist(wm.pos,pos)<=reach:
            wm.local["harvest_target"] = dict(key=step.key,pos=pos,tick=wm.tick)
            return step
        if paths is None:
            paths = reachable(wm)
        if len(choices)>=10:
            break
        x,y = map(math.floor,pos)
        # Stand on a reachable tile on this side of the rock. Walking onto
        # its centre can trap the character behind lava or a rotated cliff.
        # Vault centres have fractional offsets. The first clear tile on
        # either side can be just over five tiles from the centre.
        margin = .55 if large else 1
        edges = [(paths[i,j],i,j) for i in range(x-6,x+7) for j in range(y-6,y+7)
                 if (i,j) in paths and math.dist((i+0.5,j+0.5),pos)<reach-margin]
        if not edges:
            continue
        length,a,b = min(edges)
        while paths[a,b]>wm.cfg["executor"]["walk_segment"]-2:
            a,b = next((a+i,b+j) for i,j in DELTAS.values() if paths.get((a+i,b+j))==paths[a,b]-1)
        action = walk(wm,[a+0.5,b+0.5],why,min(.65,margin-.2),pid)
        action.args["timeout"] = 10
        # Leave enough room for the final movement tick.
        action.expect["tol"] = 0.95
        if wm.tick-wm.mem["failures"].get(action.key,{}).get("tick",-100000)>=10800:
            choices.append((length+0.2*math.dist(wm.local["base"],pos),action))
    if choices:
        action = min(choices,key=lambda r:r[0])[1]
        wm.local["harvest_target"] = dict(key=action.key,pos=action.expect["pos"],tick=wm.tick)
        return action
    return explore(wm,names,pid)


def survey(wm):
    if wm.surface not in FIRST:
        raise ValueError("请先登陆一颗外星球")
    pid = "survey-"+wm.surface
    if not wm.complete or not wm.fresh("view","research","inv"):
        return False,None
    if wm.local.get("returning"):
        if step := leave_pocket(wm,reachable(wm),pid):
            return False,step
    for tech in FIRST[wm.surface]:
        if tech in wm.done:
            continue
        trigger = prototypes()["technologies"][tech]["trigger"]
        names = trigger["entities"]
        if tech=="calcite-processing":
            if any(r["name"]=="calcite" for r in wm.view.get("resources",[])):
                return False,Step("mine",dict(target="calcite",count=1,timeout=60),
                                  dict(kind="stock",item="calcite",before=wm.stock["calcite"],delta=1),
                                  pid,"采集方解石")
            return False,explore(wm,names,pid)
        return False,harvest(wm,names,pid,"采集 " + names[0])
    if wm.surface=="vulcanus" and not wm.local["resources"].get("sulfuric-acid-geyser"):
        return False,explore(wm,["sulfuric-acid-geyser"],pid)
    wm.local.setdefault("surveyed",wm.tick)
    return True,None
