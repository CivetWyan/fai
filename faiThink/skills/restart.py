"""Recover the first iron after loss of the drills, using normal player actions."""
from faiThink.core.registry import contents, position, slot_key
from faiThink.planners.site_select import Site
from faiThink.skills.base import part, transfer, walk
from faiThink.skills.gather import gather


def needs_restart(wm):
    if wm.surface != "nauvis" or wm.stock["burner-mining-drill"] or wm.stock["iron-plate"] >= 9:
        return False
    if any(p["kind"]=="belt-smelt" and p.get("product")=="iron-plate" and p["status"]=="running"
           for p in wm.registry.projects.values()):
        return False
    mines = [p for p in wm.registry.projects.values() if p["surface"] == wm.surface
             and p.get("resource") == "iron-ore" and p["kind"] in ("burner", "electric")]
    return bool(mines or wm.mem.get("retired") or "M1.2" in wm.mem["finished"]) and not any(
        p["status"] in ("running", "installed", "commissioning") or
        any(r["item"].endswith("mining-drill") and slot_key(wm.surface,position(r)) in wm.registry.owned
            for r in p["parts"]) for p in mines)


def restart(wm):
    """Make only the iron for a replacement drill. Never withdraw another player's stock."""
    from faiThink.skills.build import build_list
    from faiThink.skills.logistics_self import fetch

    pid = "restart-iron"
    wm.mem["waiting"] = "铁矿停产，先恢复一台采矿机"
    if wm.queued:
        return
    if step := fetch(wm, "iron-plate", pid, count=9-wm.stock["iron-plate"]):
        return step
    p = wm.registry.projects.get(pid)
    if not p:
        rows = Site(wm).locate([part("stone-furnace",0,0)], [wm.pos[0]+3, wm.pos[1]], radius=14)
        if not rows:
            return walk(wm,wm.local["base"],"寻找复产炉位",project=pid)
        p = wm.registry.register(pid,wm.surface,wm.tick,"recovery",rows,furnace=position(rows[0]))
    ready, step = build_list(wm,p)
    if not ready:
        return step
    pos = p["furnace"]
    if not wm.visible(pos):
        return walk(wm,pos,"返回临时复产炉",project=pid)
    row = wm.at(pos,"stone-furnace")
    if not wm.registry.owns(wm.surface,row) or row.get("summary"):
        return walk(wm,pos,"核对临时复产炉",project=pid)
    need = 9-wm.stock["iron-plate"]
    have = contents(row,"output")["iron-plate"]
    ore = contents(row,"input")["iron-ore"]
    if have >= need or (have and not ore and row.get("status") != "working"):
        return transfer(wm,"take",row,"iron-plate",min(have,need),pid,"取回重建矿机所需的铁板")
    if not contents(row,"fuel") and (row.get("status")=="no_fuel" or not (ore or have)):
        for item in ("coal","wood"):
            if wm.stock[item]:
                return transfer(wm,"fuel",row,item,min(2,wm.stock[item]),pid,"点燃临时复产炉")
        return gather(wm,"coal",6,pid)
    n = max(0, need-have-ore-int(row.get("status")=="working"))
    if n:
        if wm.stock["iron-ore"] < n:
            return gather(wm,"iron-ore",n-wm.stock["iron-ore"],pid)
        return transfer(wm,"insert",row,"iron-ore",n,pid,"熔炼重建所需的铁矿")
    wm.mem["waiting"] = f"复产炉冶炼铁板，已备 {wm.stock['iron-plate']+have}/9"
