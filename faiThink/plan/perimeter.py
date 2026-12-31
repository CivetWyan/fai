"""Direct main-base defence spending to a common perimeter."""
# Keep point defence against active attacks, emergency grid restoration,
# remote mine protection and existing gun reloads. Do not spend the wall
# and flamethrower budget on disconnected projects inside the works.
LOCAL={"frontline","flank-crew","workshop-flame","extend-flame","flame-wall",
       "flame-defense","shield-posts","fill-flame","robot-wall","robot-gun",
       "front-repair","cover-breach","mine-flame","flame-crossfire"}


def enabled(wm,bus):
    return (wm.mem.get("goal")=="auto" and wm.surface=="nauvis" and not wm.players
            and not wm.mem.get("shared") and bus.get("surface")==wm.surface
            and "stone-wall" in wm.done and bool(bus.get("jobs") or bus.get("oil_connected")))


def assign(wm,bus,jobs,store=None):
    from faiThink.plan import fortification
    if not enabled(wm,bus):
        if (bus and bus.get("surface")==wm.surface and bus.get("jobs") and wm.local.get("base")
                and fortification.resident(wm)):
            fortification.observe(wm,bus)
        return
    # Always finish a transaction with a held blueprint / an open
    # replacement slot before retiring the associated construction job.
    keep=set()
    if wm.mem.get("flame_infill"):
        keep.add("fill-flame")
        if not any(j.name=="fill-flame" for j in jobs):
            from faiThink.plan.scheduler import Job
            from faiThink.planners import flame_infill
            jobs.append(Job("fill-flame",731,lambda:flame_infill.propose(wm)))
    if wm.frames.get("inv",{}).get("cursor_bp"):
        keep.update(("robot-wall","robot-gun"))
    jobs[:]=[j for j in jobs if j.name not in LOCAL or j.name in keep]
    if wm.local.get("sortie"):
        jobs[:]=[j for j in jobs if j.name in ("sortie","restart")]
        return
    from faiThink.plan.scheduler import Job
    from faiThink.plan.missions import close_feed,repair_offer
    if stone:=repair_offer(wm,bus,only="stone"):
        jobs.append(Job("wall-inputs",723,lambda:close_feed(wm,bus,stone.site,only="stone")))
    fortification.assign(wm,bus,jobs,store)
    from faiThink.plan import assault_gear as gear
    if gear.possible(wm) and (not wm.queued or gear.fitting(wm)):
        jobs.append(Job(gear.PID,724,lambda:gear.prepare(wm)))
    if "rocketry" in wm.done:
        from faiThink.planners import counter_siege
        staged=bool(wm.local.get("siege_kit"))
        if staged:
            kit=wm.local["siege_kit"]
            if (not 0<=wm.tick-kit["start"]<16200 or kit["deaths"]!=len(wm.mem["deaths"])
                    or not counter_siege.still_there(wm,kit["target"])
                    or counter_siege.underarmored(wm,kit["target"])
                    or getattr(wm,"supervised",False) and not kit.get("ordered")):
                wm.local.pop("siege_kit")
                staged=False
            elif wm.stock["gun-turret"]>kit.get("carried",0):
                kit.update(carried=wm.stock["gun-turret"],progress=wm.tick)
        if staged and 0<=wm.tick-wm.local["siege_kit"]["progress"]<4500:
            # A full patrol can spend every magazine at guns which are
            # already loaded. Save AP for the advancing party during staging.
            patrol={"ammunition","short-sortie","ordnance","guard-sector","guard-power","passing-ammo",
                    "ammunition-patrol","ammo-stock","guard-breach","field-reload","patrol","prime-post"}
            jobs[:]=[j for j in jobs if j.name not in patrol or j.exclusive or j.priority>=730]
        jobs.append(Job("push-nests",729 if staged else 727,lambda:counter_siege.stage(wm),
                        exclusive=bool(staged and set(wm.queued) & {"gun-turret","rocket-launcher"}
                                       and wm.mode=="normal" and wm.tick-wm.local["siege_kit"]["progress"]<4200)))
