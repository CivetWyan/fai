"""T2/T3 opening test driven strictly from the regular control client."""
from faiThink.core.registry import position
from faiThink.planners.site_select import Site
from faiThink.skills.base import part
from faiThink.skills.build import build_list, fuel_all
from faiThink.skills.gather import gather
from faiThink.skills.logistics_self import supply


def propose(wm):
    cfg = wm.cfg["factory"]
    n = cfg["furnace_test_count"]
    pid = "trial-furnaces"
    first = wm.mem.setdefault("trial_initial", dict(wm.stock))
    p = wm.registry.projects.get(pid)
    if p is None:
        if not wm.mem.get("trial_stone"):
            left = first.get("stone", 0) + 50 - wm.stock["stone"]
            if left > 0:
                return gather(wm, "stone", left, pid)
            wm.mem["trial_stone"] = wm.stock["stone"]
        ready, step = supply(wm, {"stone-furnace": first.get("stone-furnace", 0) + n}, pid)
        if not ready:
            return step
        template = [part("stone-furnace", 3*i, 0) for i in range(n)]
        parts = Site(wm).locate(template, wm.local["base"], margin=1)
        if not parts:
            raise RuntimeError("找不到炉子试验场地")
        p = wm.registry.register(pid, wm.surface, wm.tick, "trial", parts,
                                 burners=[position(d) for d in parts])
    ready, step = build_list(wm, p)
    if not ready:
        return step
    ready, step = fuel_all(wm, p, cfg["furnace_test_fuel"])
    if ready:
        p["status"] = "running"
        wm.mem["goal_complete"] = True
    return step
