"""Work on the character's physical planet. No implicit access to Nauvis stocks."""
from faiThink.plan.scheduler import Job
from faiThink.plan.milestones import record
from faiThink.skills.frontier import survey


def jobs(wm,store,tactics,goal):
    from faiThink.skills.egress import leave
    if goal!="survey" and (wm.mem.get("construction_exit") or any(p["surface"]==wm.surface
            and p["status"]=="building" for p in wm.registry.projects.values())):
        yield Job("construction-exit",580,lambda:leave(wm))

    def progress():
        if wm.players or wm.mem.get("shared"):
            raise ValueError("外星开局只在独立存档自动执行")
        if not wm.local.get("surveyed"):
            ready,step = survey(wm)
            if not ready:
                return step
            wm.local.pop("returning",None)
        if goal=="survey":
            wm.mem["goal_complete"] = True
            return
        if wm.surface=="aquilo":
            from faiThink.skills.aquilo import opening
            if goal in ("cryogenics","auto"):
                wm.mem["milestone"]="M7.1"
                if record(wm,store,"M7.1"):
                    if goal=="cryogenics":
                        wm.mem["goal_complete"]=True
                    return
            return opening(wm,goal=="outpost")
        if wm.surface=="gleba":
            from faiThink.skills.orchard import opening
            if goal in ("agriculture","auto"):
                wm.mem["milestone"] = "M6.3"
                if record(wm,store,"M6.3"):
                    if goal=="agriculture":
                        wm.mem["goal_complete"] = True
                    if goal=="agriculture" or wm.mem.get("expedition"):
                        return
            return opening(wm,goal=="outpost")
        if wm.surface=="vulcanus":
            from faiThink.skills.vulcanus import bootstrap
            if goal in ("metallurgy","auto"):
                wm.mem["milestone"] = "M6.1"
                if record(wm,store,"M6.1"):
                    if goal=="metallurgy":
                        wm.mem["goal_complete"] = True
                    if goal=="metallurgy" or wm.mem.get("expedition"):
                        return
            return bootstrap(wm,goal=="outpost")
        if wm.surface=="fulgora":
            from faiThink.skills.fulgora import bootstrap
            if goal in ("electromagnetics","auto"):
                wm.mem["milestone"] = "M6.2"
                if record(wm,store,"M6.2"):
                    if goal=="electromagnetics":
                        wm.mem["goal_complete"] = True
                    if goal=="electromagnetics" or wm.mem.get("expedition"):
                        return
            return bootstrap(wm,goal=="outpost")
        return None
    yield Job("planet-"+wm.surface,510,progress)
