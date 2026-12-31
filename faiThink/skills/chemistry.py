"""Build a fluid block once and service depleted material buffers."""
from faiThink.core.registry import position
from faiThink.planners.chemistry import locate
from faiThink.skills.base import walk
from faiThink.skills.batch import refill
from faiThink.skills.build import build_list
from faiThink.skills.oil import observe_products


def production(wm, kind, near=None, source=None, pid=None):
    pid = pid or "chemical-" + kind
    p = wm.registry.projects.get(pid)
    if not p:
        tap = wm.registry.projects.get("well-1", {}).get("tap") if kind == "advanced" else None
        point = near or tap or source or wm.local["base"]
        if not wm.visible(point):
            return walk(wm, point, "前往化工建设区", project=pid)
        if tap and not wm.visible(tap):
            return walk(wm, tap, "勘察原油管口", project=pid)
        proposal = locate(wm, kind, point, source, tap)
        if not proposal:
            return None
        rows, inputs, bins = proposal
        p = wm.registry.register(pid, wm.surface, wm.tick, "chemistry", rows, inputs=inputs,
                                 bins=bins, product=next(iter(bins)), process=kind)
    if p["status"] not in ("commissioning", "running"):
        ready, action = build_list(wm, p)
        if not ready:
            return action
        p.update(status="commissioning", started=wm.tick)
    observe_products(wm, p)
    if not wm.visible(position(p["parts"][0])):
        return walk(wm, position(p["parts"][0]), "核对化工生产", project=pid)
    return refill(wm, p, manufacture=False)


def trial(wm, source):
    for kind in ("acid", "concrete", "advanced"):
        p = wm.registry.projects.get("chemical-" + kind, {})
        if p.get("status") != "running":
            return production(wm, kind, source=source)
    wm.mem["goal_complete"] = True
