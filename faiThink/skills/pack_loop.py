"""Commission the fourth lab intake before asking for orbital or imported packs."""
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.bus_blocks import tile,turn
from faiThink.planners.orbit import decode,digest,pack
from faiThink.planners.pack_loop import LABS,PAD,PID,WHITE,divider,expansion,proposal,register
from faiThink.skills.base import Step,direction,footprint,walk
from faiThink.social.ownership import may_build

LIMIT=24


def unit_at(wm,owner,pos,name):
    row=wm.at(pos,name)
    if (row and row.get("unit") and wm.registry.owns(wm.surface,row)
            and wm.registry.owned[slot_key(wm.surface,pos)]["project"]==owner
            and not row.get("deconstruct") and not row.get("upgrade_to")
            and not any(g.get("ghost") for g in wm.by_pos.get(tuple(pos),()))):
        return row


def gate(wm,plan,arm):
    key=tile(position(arm))
    spec=plan["arms"].get(key)
    if (not spec or spec["item"]!=arm.get("accepts") or tile(arm["reader"])!=spec["reader"]
            or arm["item"]!="fast-inserter"):
        return
    p=wm.registry.projects[PID]
    active=spec["item"]==WHITE or spec["item"] in p["received"]
    facing=spec["direction"] if active else turn(spec["direction"],1)
    belt=next((r for r in p["parts"] if position(r)==arm["reader"]),None)
    if (not belt or belt["item"]!="transport-belt" or belt["direction"]!=plan["belt"][spec["reader"]]
            or arm["direction"]!=facing):
        return
    pair=[unit_at(wm,PID,position(r),r["item"]) for r in (arm,belt)]
    if all(pair) and all(e.get("dir",0)==direction(r["direction"]) for e,r in zip(pair,(arm,belt))):
        return arm,belt,pair


def blueprint(plan,arm,belt):
    key=tile(position(arm))
    spec=dict(plan["arms"][key],direction=arm["direction"])
    fb=FaiBuild()
    raw=fb._call("pack_loop","gates",dict(plan,arms={key:spec}),LIMIT)
    bp=decode(raw)
    bp["label"]="faiBuild · "+digest(raw)[:16]
    x,y=fb._call("foreman","placement",dict(place=[arm,belt]))["click"]
    return bp["label"],pack(bp),dict(x=x,y=y,mode="normal",direction="north")


def configured(pair,item):
    for row,other in (pair,pair[::-1]):
        links=row.get("circuit_wires") or {}
        wires=links.get("red",{}).get("wires") or []
        if set(links)!={"red"} or len(wires)!=1 or wires[0].get("unit")!=other["unit"]:
            return False
    arm,belt=pair
    circuit=arm.get("circuit") or {}
    reader=belt.get("circuit") or {}
    condition=circuit.get("condition") or {}
    return bool(arm.get("use_filters") and arm.get("filter_mode")=="whitelist"
                and arm.get("filters")==[item] and arm.get("stack_override")==1
                and circuit.get("enable_disable") and not circuit.get("logistic")
                and not circuit.get("set_filters") and not circuit.get("set_stack_size")
                and condition.get("first")==["item",item] and not condition.get("second")
                and condition.get("cmp")=="<" and condition.get("constant")==LIMIT
                and reader.get("read_contents") and reader.get("read_contents_mode")==2)


def verified(wm,expect):
    p=wm.registry.projects.get(PID,{})
    plan=proposal(wm)
    item=expect["pack"]
    arm=next((r for r in p.get("parts",()) if r.get("accepts")==item),None)
    pair=arm and plan and gate(wm,plan,arm)
    return bool(pair and [e["unit"] for e in pair[2]]==expect["units"] and configured(pair[2],item))


def inspect(wm):
    """Returns (ready, action). Refresh confirmations on either half of a replacement pair."""
    p=wm.registry.projects.get(PID)
    if (not p or p["status"] not in ("installed","running") or p.get("owner")!="self"
            or p.get("surface")!=wm.surface or p.get("transport")!="belt" or wm.players
            or wm.me.get("remote_view") or wm.mem.get("shared") or wm.surface!="nauvis"
            or wm.mem.get("goal")!="auto" or not wm.complete or not wm.fresh("view","world","self","inv")):
        return False,None
    state=p.get("gate_order",{})
    held=wm.frames["inv"].get("cursor_bp")
    if held:
        if not state.get("label") or held.get("label")!=state["label"] or held.get("entity_count")!=2:
            return False,None
        stow=Step("stow_hand",{},dict(kind="cursor",value=None,pack_gate=True),PID,"收起科技包限流蓝图")
    else:
        stow=None
    plan=proposal(wm)
    if (not plan or wm.mode!="normal" or wm.mem.get("cargo") or wm.queued or wm.mem.get("pending")
            or "circuit-network" not in wm.done or any(e[1]=="unit" and dist(wm.pos,e[2:4])<42
                                                      for e in wm.view.get("enemies",()))):
        return False,stow
    # Turn the one existing terminal rather than removing a paid facility.
    tail=wm.registry.owned.get(slot_key(wm.surface,p["tail"]))
    if not tail or tail["project"]!=LABS:
        return False,stow
    target=direction(plan["belt"][plan["tail"]])
    if p.get("turned")!=tail.get("unit"):
        if held:
            return False,stow
        if not wm.visible(p["tail"]):
            return False,walk(wm,p["tail"],"核查科技包回程带",project=PID)
        end=unit_at(wm,LABS,p["tail"],"transport-belt")
        if not end:
            return False,None
        if end.get("dir",0)!=target:
            if (end.get("dir",0)+4)%16!=target:
                raise ValueError("实验室末端传送带朝向已改变")
            return False,Step("rotate",dict(entity=end["unit"]),
                              dict(kind="property",pos=p["tail"],field="dir",value=target),LABS,"转向科技包回程带")
        p["turned"]=end["unit"]
    arms=[r for r in p["parts"] if r.get("accepts")]
    if {r["accepts"] for r in arms}!={r["item"] for r in plan["arms"].values()} or len(arms)!=5:
        return False,stow
    for arm in arms:
        item=arm["accepts"]
        slots=[wm.registry.owned.get(slot_key(wm.surface,q)) for q in (position(arm),arm["reader"])]
        if not all(s and s["project"]==PID and s.get("unit") for s in slots):
            return False,stow
        units=[s["unit"] for s in slots]
        if p["gates"].get(item)==units:
            continue
        if held and (state.get("attempt") or state.get("pack")!=item or state.get("units")!=units):
            return False,stow
        if dist(wm.pos,position(arm))>6:
            return False,stow or walk(wm,position(arm),"核对科技包接线 "+item,tol=3,project=PID)
        rows=gate(wm,plan,arm)
        if not rows:
            return False,stow
        _,belt,pair=rows
        if configured(pair,item):
            p["gates"][item]=units
            continue
        if (not all(e.get("wires_checked") for e in pair) or pair[0].get("use_filters") is not False
                or any(e.get("circuit_wires") or e.get("circuit") for e in pair)
                or not may_build(wm,footprint(arm)|footprint(belt))):
            wm.mem["waiting"]="核实科技包过滤与独立红线 "+item
            return False,stow
        label,code,click=blueprint(plan,arm,belt)
        expect=dict(pack_gate=True,pack=item,units=units)
        if not held:
            if (wm.me.get("cursor") or wm.me.get("cursor_record") or wm.me.get("cursor_ghost")
                    or state.get("pack")==item and wm.tick<state.get("retry",0)):
                return False,None
            return False,Step("import_blueprint",dict(string=code),dict(expect,kind="imported",label=label,size=2),
                              PID,"导入 faiBuild 科技包限流电路 "+item)
        if label!=held["label"]:
            return False,stow
        return False,Step("place_blueprint",click,dict(expect,kind="pack_gate"),PID,"接通独立读带器 "+item)
    if held:
        return False,stow
    p.setdefault("commissioned",wm.tick)
    return True,None


def permission(wm,step):
    _,expected=inspect(wm)
    if (step.project!=PID or step.channel!="do" or not expected or expected.name!=step.name
            or expected.args!=step.args or expected.expect!=step.expect):
        return "requires a verified orbital laboratory loop and original reader pair"


def dispatched(wm,step):
    p=wm.registry.projects[PID]
    if step.name=="import_blueprint":
        p["gate_order"]=dict(label=step.expect["label"],pack=step.expect["pack"],
                             units=step.expect["units"],retry=wm.tick+1800)
    elif step.name=="place_blueprint":
        p["gate_order"].update(attempt=wm.tick,retry=wm.tick+3600)


def prepare(wm,store):
    if PID not in wm.registry.projects:
        pad=wm.registry.projects[PAD]
        if pad.get("status")!="reserved":
            return True,None
        draft=expansion(wm)
        if not draft:
            return True,None
        end,face=divider(wm,draft[0])
        q=position(end)
        if not wm.visible(q):
            return False,walk(wm,q,"核对相邻科技包末端与接驳站间距",project=LABS)
        row=unit_at(wm,LABS,q,end["item"])
        if not row:
            return False,None
        if row.get("dir",0)!=direction(face):
            if row.get("dir",0)!=direction(end["direction"]):
                raise ValueError("相邻科技包传送带方向未知")
            return False,Step("rotate",dict(entity=row["unit"]),
                    dict(kind="property",pos=q,field="dir",value=direction(face)),LABS,"分隔内侧科技包带和回程带")
        register(wm,store,draft)
        return False,None
    return inspect(wm)


def retained(wm,m,pad_unit):
    """Only accept residual packs from a previous, counted delivery to this exact pad."""
    if m.get("kind")!="export" or m.get("planet")!="nauvis" or wm.surface!="nauvis":
        return {}
    p=wm.registry.projects.get(PID,{})
    if p.get("owner")!="self" or p.get("surface")!=wm.surface or not p.get("commissioned"):
        return {}
    return {name:r["count"] for name,r in p.get("received",{}).items() if name not in m["kit"]
            and r["pad_unit"]==pad_unit and name in p["gates"]}


def release(wm,m):
    """Face the pad only after the ship has stopped and the exact shipment has been counted."""
    p=wm.registry.projects.get(PID)
    if not p:
        return True,None
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or not wm.complete
            or wm.me.get("remote_view") or not wm.fresh("view","world","inv","self")
            or not p.get("commissioned") or p["owner"]!="self" or p["surface"]!=wm.surface
            or m.get("kind")!="export" or m.get("planet")!="nauvis" or not m.get("received")
            or len(m.get("kit",{}))!=1 or m.get("receipt")!=m["kit"]):
        return False,None
    item,n=next(iter(m["kit"].items()))
    arm=next((r for r in p["parts"] if r.get("accepts")==item),None)
    pad=wm.registry.projects[PAD]
    if not arm or item==WHITE or not isinstance(n,int) or n<=0:
        raise ValueError("新地星实验室缺少对应的收货工位")
    if dist(wm.pos,position(arm))>6:
        return False,walk(wm,position(arm),"接通已核收的科技包 "+item,tol=3,project=PID)
    depot=unit_at(wm,PAD,pad["outlet"],"cargo-landing-pad")
    pair=[unit_at(wm,PID,position(arm),arm["item"]),unit_at(wm,PID,arm["reader"],"transport-belt")]
    plan=proposal(wm)
    if (not depot or depot["unit"]!=m.get("pad_unit") or not plan or not all(pair)
            or p["gates"].get(item)!=[e["unit"] for e in pair] or not configured(pair,item)):
        raise ValueError("核查科技包收货臂的过滤、接线与设备编号")
    spec=plan["arms"][tile(position(arm))]
    heading=spec["direction"]
    face=pair[0].get("dir",0)
    if face==direction(turn(heading,1)):
        return False,Step("rotate",dict(entity=pair[0]["unit"],reverse=True),
                    dict(kind="property",pos=position(arm),field="dir",value=direction(heading)),
                    PID,"打开科技包进料臂 "+item)
    if face!=direction(heading):
        raise ValueError("接驳站过滤臂方向与蓝图不一致")
    p["received"][item]=dict(pad_unit=m["pad_unit"],tick=m["received"],count=n)
    arm["direction"]=heading
    return True,None
