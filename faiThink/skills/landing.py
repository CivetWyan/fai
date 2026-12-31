"""Receive science from the registered stationary platform. Use a dedicated, owned request slot."""
from faiThink.config import prototypes
from faiThink.core.registry import contents, position
from faiThink.planners.orbit import WHITE
from faiThink.planners.site_select import Site
from faiThink.skills.base import Step, part, walk
from faiThink.skills.build import build_list
from faiThink.skills.launch import opened
from faiThink.skills.orbit import vessel

PAD = "cargo-landing-pad"
RESEARCH = "space-platform-thruster"


def science_platform(wm):
    return next((q for q in wm.registry.projects.values() if q["kind"] == "orbital" and
                 q.get("product") == WHITE and q.get("started") and q["origin"] == wm.surface), None)


def design(wm, near):
    pid = "landing-"+wm.surface
    if pid in wm.registry.projects:
        return wm.registry.projects[pid]
    if not wm.complete or any(e["name"] == PAD for e in wm.view["entities"]):
        raise ValueError("已有接驳站或观察不完整，保留原设施")
    rows = Site(wm).locate([part(PAD,0,0)], [near[0]+14,near[1]+12], radius=45, margin=1, alignment=2)
    if not rows:
        raise ValueError("接驳站需要 8×8 空地")
    return wm.registry.register(pid, wm.surface, wm.tick, "landing", rows,
                                outlet=position(rows[0]), inputs=[], orders={})


def reconcile(wm, store):
    """Recover an old off-grid command only with receipt, item debit and the one adjacent pad."""
    p = wm.registry.projects.get("landing-"+wm.surface)
    if (not p or p.get("confirmed") or p.get("status")!="building" or wm.players or wm.mem.get("shared")
            or not wm.complete or not wm.fresh("world","view","inv") or wm.stock[PAD]):
        return
    pos = p["outlet"]
    actual = [int(x+x%2) for x in pos]
    if pos == actual or wm.at(pos,PAD):
        return
    matches = [e for e in wm.view["entities"] if e["name"] == PAD and not e.get("ghost")]
    if len(matches)!=1 or matches[0]["pos"]!=actual or not matches[0].get("unit"):
        return
    recent = store.recent("result",1)
    if not recent:
        return
    r = recent[0]
    evidence = r.get("receipt",{}).get("data",{}).get("near")
    key = f"{p['id']}:place:{PAD}:{pos}"
    if (r.get("key")!=key or r.get("failure")!="blocked" or
            evidence!=[f"{PAD}@{actual[0]},{actual[1]}"] or r.get("sent_tick",0)<p["created_tick"]):
        return
    if not any(s.get("surface")==wm.surface and s.get("inventory",{}).get(PAD)==1 and
               0 <= r["sent_tick"]-s.get("tick",-10000) <= 1200
               for kind in ("start","snapshot") for s in store.recent(kind,60)):
        return
    p["parts"] = [part(PAD,*actual)]
    p.update(outlet=actual, bbox=[actual,actual],status="installed")
    wm.registry.installed(wm.surface,matches[0],p["id"],wm.view["t"])
    wm.mem["failures"].pop(key,None)
    wm.mem.pop("shortage",None)
    store.commit(wm.tick,"snapped",dict(key=key,pos=actual,unit=matches[0]["unit"]),wm.mem)


def editable(row):
    if (row.get("summary") or row.get("requests_truncated") or
            row.get("requests_enabled") is False):
        return None
    return next((s for s in row.get("request_sections",[]) if s.get("manual") and s.get("active")
                 and not s.get("group") and s.get("multiplier",1)==1),None)


def has_order(row, order):
    s = editable(row)
    if not s or s["index"] != order["section"]:
        return False
    return any(f["slot"] == order["slot"] and f["name"] == order["item"] and
               f.get("min") == order["count"] and f.get("quality","normal") == "normal"
               for f in s["filters"])


def source(wm,p):
    q = wm.registry.projects.get(p.get("source"))
    ship = vessel(wm,q) if q else None
    if (ship and ship.get("location") == wm.surface and not ship.get("thrusters")
            and not ship.get("speed") and not ship.get("connection")
            and not ship.get("schedule",{}).get("records")):
        return ship


def permission(wm, step):
    p = wm.registry.projects.get(step.project)
    if (not p or p.get("kind") != "landing" or wm.players or wm.mem.get("shared")
            or p["surface"] != wm.surface or wm.me.get("remote_view") or not wm.fresh("world","view")):
        return "private receiving site required"
    ship = source(wm,p)
    row = wm.at(p["outlet"],PAD)
    if not ship or not wm.registry.owns(wm.surface,row):
        return "unverified pad or platform"
    order = p["orders"].get(WHITE)
    if not order or order["entity"] != row.get("unit"):
        return "landing order disappeared"
    if step.name == "set_request" and step.channel == "do":
        sec = editable(row)
        if (step.args != order or not sec or sec["index"] != order["section"]
                or any(f["slot"] == order["slot"] or f["name"] == WHITE for f in sec["filters"])):
            return "would change an existing request"
        return None
    if step.name == "set_schedule_stopped" and step.channel=="act" and has_order(row,order):
        if step.args == dict(kind=1,ident=ship["index"],stopped=False) and ship.get("paused"):
            return None
    return "unrecognized delivery action"


def observed(wm, step):
    p = wm.registry.projects[step.project]
    if step.expect["kind"] == "pad_order":
        row = wm.at(p["outlet"],PAD)
        return wm.registry.owns(wm.surface,row) and row.get("unit") == step.args["entity"] and has_order(row,step.args)
    ship = source(wm,p)
    return bool(ship and ship.get("paused") is False and ship["index"] == step.args["ident"])


def landing(wm, near=None, *, on_first_batch=False):
    """A campaign can request an observed first batch while rate trials remain independent."""
    if wm.players or wm.mem.get("shared") or wm.me.get("remote_view") or not wm.fresh("world"):
        return
    q = science_platform(wm)
    if not q:
        return
    if on_first_batch:
        ship=vessel(wm,q)
        if not ship or not ship.get("hub") or (not wm.registry.projects.get("landing-"+wm.surface,{}).get("orders")
                and not contents(ship["hub"],"contents")[WHITE]):
            wm.mem["waiting"]="等待枢纽收到自产太空科技包"
            return
    elif q.get("status") != "running" or q.get("rates",{}).get("measured",0)<10:
        return
    near = near or wm.local["base"]
    pid = "landing-"+wm.surface
    if pid not in wm.registry.projects and not wm.visible(near):
        return walk(wm,near,"接驳站选址",project=pid)
    p = design(wm,near)
    p.setdefault("source", q["id"])
    ship = source(wm,p)
    if not ship:
        raise ValueError("等待确认本地轨道生产平台")
    ready, action = build_list(wm,p)
    if not ready:
        return action
    row = wm.at(p["outlet"],PAD)
    if not row:
        return walk(wm,p["outlet"],"接收平台货物",project=pid)
    if not wm.registry.owns(wm.surface,row):
        return
    section = editable(row)
    if not section:
        raise ValueError("接驳站缺少可独立编辑的请求分组")
    order = p["orders"].get(WHITE)
    if not order or order["entity"] != row["unit"]:
        used = {f["slot"] for f in section["filters"]}
        slot = next((i for i in range(1,11) if i not in used),None)
        if not slot or any(f["name"]==WHITE for f in section["filters"]):
            raise ValueError("保留现有的接驳站分组")
        order = p["orders"][WHITE] = dict(entity=row["unit"],section=section["index"],
                                         slot=slot,item=WHITE,count=200)
        p["initial"] = contents(row)[WHITE]
    if not has_order(row,order):
        return Step("set_request",order.copy(),dict(kind="pad_order",pos=p["outlet"]),pid,"请求太空科研包")
    if opened(wm).get("unit")==row["unit"]:
        return Step("close_gui",{},dict(kind="gui_closed"),pid,"关闭接驳站界面")
    if contents(row)[WHITE] > p["initial"]:
        p.setdefault("started",wm.view["t"])
        p.update(status="running",product=WHITE,received=contents(row)[WHITE]+p.get("withdrawn",0))
        return
    if ship.get("paused"):
        return Step("set_schedule_stopped",dict(kind=1,ident=ship["index"],stopped=False),
                    dict(kind="unloading"),pid,"允许静止的科研平台卸货",channel="act")


def trial(wm, source_pos):
    from faiThink.plan.research_planner import next_research
    from faiThink.skills.power import lab_array
    from faiThink.skills.science import feeder
    if not source_pos:
        raise ValueError("缺少试验实验室电源")
    if step := landing(wm,source_pos):
        return step
    p = wm.registry.projects.get("landing-"+wm.surface,{})
    if p.get("status") != "running":
        return
    ready, step = lab_array(wm, source_pos)
    if not ready:
        return step
    packs = [k for k,_ in prototypes()["technologies"][RESEARCH]["unit"]["ingredients"]]
    if (RESEARCH in wm.done or (wm.research.get("current")==RESEARCH and wm.research.get("progress",0)>0)):
        if p.get("received") and p.get("withdrawn"):
            wm.mem["goal_complete"] = True
        return
    return next_research(wm,[RESEARCH],packs) or feeder(wm,packs)
