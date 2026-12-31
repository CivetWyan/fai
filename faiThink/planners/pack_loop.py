"""Match the preplanned pad to the fourth lab input in any rotation."""
from faiThink.core.registry import position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.bus_blocks import BELT, tile, turn
from faiThink.skills.base import DELTAS

PAD="landing-nauvis"
LABS="bus-chemical-labs"
WHITE="space-science-pack"
STAGE="orbital-lab-loop"
PID="bus-"+STAGE


def proposal(wm):
    if wm.surface!="nauvis":
        return
    pad=wm.registry.projects.get(PAD,{})
    lab=wm.registry.projects.get(LABS,{})
    if (not pad or not lab or pad.get("status")=="abandoned" or lab.get("status")=="abandoned"
            or pad.get("surface")!=wm.surface or lab.get("surface")!=wm.surface):
        return
    arm=pad.get("loop_origin") or next((r for r in pad["parts"] if r["item"]=="inserter" and r.get("reserve_pad")),None)
    if not arm:
        return
    heading=turn(arm["direction"],2)
    x,y=tile(position(arm))
    u,v=DELTAS[heading]
    if pad.get("outlet")!=[x+.5-4.5*u+.5*v,y+.5-4.5*v-.5*u]:
        return
    cells={tile(position(r)):r for r in lab["parts"] if r["item"]==BELT and r.get("material")==WHITE}
    length=len(cells)
    if not length or length%3:
        return
    layout=FaiBuild()._call("pack_loop","layout",(x,y),heading,length)
    for i in range(1,length+1):
        q=(x+i*u,y+i*v)
        expected=layout["belt"][q] if pad.get("loop_origin") else heading
        if cells.get(q,{}).get("direction")!=expected:
            return
    return layout


def reserved(wm):
    if plan:=proposal(wm):
        return plan["reserve"]
    return ()


def divider(wm,origin):
    """Turn the adjacent return lane into its final arm, before building a belt in front of it."""
    x,y=tile(position(origin))
    u,v=DELTAS[turn(origin["direction"],2)]
    terminal=(x+u+v,y+v-u)
    end=next((r for r in wm.registry.projects[LABS]["parts"] if r["item"]==BELT
              and tile(position(r))==terminal and r.get("material")=="packs"),None)
    if not end or end["direction"]!=origin["direction"]:
        return
    return end,turn(end["direction"],1)


def expansion(wm):
    """Replace an unbuilt direct pickup with one closed return, leaving the existing lab belt in place."""
    from faiThink.skills.base import part,footprint
    from faiThink.core.registry import slot_key
    bus=wm.mem.get("factory_bus",{})
    pad=wm.registry.projects.get(PAD,{})
    lab=wm.registry.projects.get(LABS,{})
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or wm.me.get("remote_view") or not wm.complete or not wm.fresh("view","world")
            or pad.get("status")!="reserved" or pad.get("confirmed") or PID in wm.registry.projects
            or not {"circuit-network","fast-inserter"}<=wm.done or bus.get("surface")!=wm.surface
            or any(m.get("owner")!="self" or m.get("id") not in bus.get("jobs",()) for m in (pad,lab))):
        return
    plan=proposal(wm)
    if not plan:
        return
    origin=next(r for r in pad["parts"] if r["item"]=="inserter" and r.get("reserve_pad"))
    if not divider(wm,origin):
        return
    tail=next(r for r in lab["parts"] if r["item"]==BELT and tile(position(r))==plan["tail"])
    tile_key=slot_key(wm.surface,position(tail))
    if wm.registry.owned.get(tile_key,{}).get("project")!=LABS:
        return
    # All non-white arms face sideways until a complete delivery has
    # been counted. No pack can be consumed during the unload handshake.
    new=[part(BELT,x+.5,y+.5,d,material=WHITE) for (x,y),d in plan["belt"].items()
         if (x,y) not in plan["existing"]]
    new.extend(part("small-electric-pole",x+.5,y+.5) for x,y in plan["poles"])
    new.extend(part("fast-inserter",x+.5,y+.5,
                    a["direction"] if a["item"]==WHITE else turn(a["direction"],1),
                    accepts=a["item"],reader=[v+.5 for v in a["reader"]])
               for (x,y),a in plan["arms"].items())
    taken=set()
    for p in wm.registry.projects.values():
        if p.get("status")=="abandoned" or p["surface"]!=wm.surface:
            continue
        for r in p["parts"]:
            if r is not origin:
                taken.update(footprint(r))
    cells={tile(position(r)) for r in new}
    if len(cells)!=len(new) or cells & taken:
        return
    # Check the entire committed layout. A free tile may still be the
    # outlet of an adjacent, live lane. Never accept a material leak.
    if bus.get("oil_connected"):
        from faiThink.planners.branches import foundation
        from faiThink.planners.bus_blocks import Block
        from faiThink.planners.bus_audit import audit
        base=foundation(wm)
        end,face=divider(wm,origin)
        rows=[dict(r,direction=face) if r is end else dict(r,direction=plan["belt"][plan["tail"]])
              if r is tail else r for r in base.rows if r is not origin]
        report=audit([Block("existing",rows+new,lanes=base.lanes)],wm.registry.projects.get("steam-1",{}).get("pole"))
        if report["issues"]:
            raise ValueError("接驳站循环带校验失败 "+report["issues"][0])
    return origin,tail,plan["belt"][plan["tail"]],new


def register(wm,store,expansion):
    """Change only the terminal direction and the reserved, still empty pad slot."""
    origin,tail,heading,rows=expansion
    pad=wm.registry.projects[PAD]
    bus=wm.mem["factory_bus"]
    if PID in wm.registry.projects or pad["status"]!="reserved" or origin not in pad["parts"]:
        raise ValueError("接驳站预留位已变动")
    end,face=divider(wm,origin)
    project=wm.registry.register(PID,wm.surface,wm.tick,"district",rows,transport="belt",
                    stage=STAGE,district=STAGE,label="接驳站与实验室科技包循环带",tail=position(tail),
                    gates={},received={})
    end["direction"]=face
    pad["parts"].remove(origin)
    pad["loop_origin"]=origin
    tail["direction"]=heading
    bus["jobs"].append(PID)
    bus["stages"][STAGE]=[PID]
    bus["count"]+=len(rows)-1
    bus.pop("installed",None)
    store.commit(wm.tick,"extension",dict(stage=STAGE,count=len(rows),tail=project["tail"]),wm.mem)
    return project
