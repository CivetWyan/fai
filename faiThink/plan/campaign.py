"""Campaign controller."""
import asyncio
from math import dist
from faiThink.plan.scheduler import Job, Scheduler
from faiThink.plan.milestones import record
from faiThink.plan.energy import expand_power
from faiThink.plan.strategist import Strategist
from faiThink.plan.tactician import Tactician
from faiThink.planners.defense import watch, fortify
from faiThink.skills.logistics_self import continue_delivery
from faiThink.skills.electric import electric_mine, running_mines
from faiThink.skills.fuel import service as fuel_service
from faiThink.skills.mall import operate as operate_mall
from faiThink.skills.mining import maintenance, mining_options, opening, retire_depleted
from faiThink.skills.science import first_science, lab_delivery, recover_red, relieve_output, science_service
from faiThink.skills.storage import manage
from faiThink.skills.restart import needs_restart, restart
from faiThink.social.party import Party


class Campaign:
    def __init__(self, wm, store, args):
        self.wm, self.store, self.args = wm, store, args
        self.tactics = Tactician(wm, store)
        self.scheduler = Scheduler(wm, store)
        self.strategy = Strategist(wm, store, self.scheduler)
        self.director=None
        if args.goal=="auto" and wm.cfg["llm"].get("enabled"):
            from faiThink.plan.director import Director
            self.director=self.scheduler.director=Director(wm,self.strategy.llm,store)
        self.party = Party(wm, self.tactics, self.strategy)

    async def next_step(self):
        wm = self.wm
        if msg := self.party.message():
            return msg
        if wm.mem.get("paused"):
            return None
        if self.args.goal=="auto":
            if wm.surface=="nauvis" and not wm.mem.get("expedition") and not wm.me.get("remote_view"):
                # Recompute on each supply proposal, never show an obsolete starter shortage.
                wm.mem.pop("shortage", None)
            from faiThink.plan import route
            target=route.selected(wm,getattr(self.args,"destination",None))
            if route.in_progress(wm,target):
                return await self.scheduler.choose([Job("passage",720,
                    lambda:route.transfer(wm,self.store,target),exclusive=True)])
        if self.args.goal=="convoy":
            from faiThink.plan.expeditions import advance
            return await self.scheduler.choose([Job("expedition",535,
                    lambda: advance(wm,self.store,destination=self.args.destination))])
        if self.args.goal=="auto" and wm.mem.get("expedition"):
            from faiThink.plan.expeditions import LANDINGS, advance, isolated
            state = wm.mem["expedition"]
            leaving = (state["stage"]=="outpost" and LANDINGS[state["planet"]] in wm.mem["finished"])
            if isolated(wm) or leaving or wm.me.get("remote_view"):
                return await self.scheduler.choose([Job("expedition",535,lambda: advance(wm,self.store))])
        if self.args.goal=="homecoming":
            from faiThink.skills.homecoming import trial
            return await self.scheduler.choose([Job("homecoming",500,lambda: trial(wm))])
        if self.args.goal=="voyage":
            from faiThink.skills.voyage import voyage
            return await self.scheduler.choose([Job("voyage",500,lambda: voyage(wm,getattr(self.args,"destination",None) or "vulcanus"))])
        if self.args.goal=="parcel":
            from faiThink.skills.parcel import trial
            return await self.scheduler.choose([Job("parcel",500,lambda: trial(wm))])
        if self.args.goal=="passenger":
            from faiThink.skills.passenger import trial
            return await self.scheduler.choose([Job("passenger",500,lambda: trial(wm))])
        if self.args.goal == "cold-flight":
            from faiThink.skills.cold_flight import trial
            return await self.scheduler.choose([Job("cold-flight",500,lambda:trial(wm))])
        if self.args.goal == "flight" or (self.args.goal == "auto" and wm.me.get("remote_view") and
                any(p.get("plan",{}).get("stage") == "inner" and p["surface"] == wm.surface
                    for p in wm.registry.projects.values())):
            from faiThink.skills.flight import flight
            return await self.scheduler.choose([Job("flight",500,lambda: flight(wm,self.args.goal=="flight",destination=getattr(self.args,"destination",None) or "vulcanus"))])
        if self.args.goal in ("collector", "platform") or (self.args.goal == "auto" and
                wm.me.get("remote_view") and any(p["kind"] == "orbital" and p["surface"] == wm.surface
                                                for p in wm.registry.projects.values())):
            from faiThink.skills.orbit import orbital
            return await self.scheduler.choose([Job("orbit", 500, lambda: orbital(wm, self.args.goal))])
        if wm.me.get("remote_view"):
            return None
        if self.party.request:
            return await self.scheduler.choose([Job("assist", 800, self.party.assist)])
        if self.args.goal == "survive":
            return None
        if self.args.goal == "district":
            from faiThink.plan.district import trial
            return await self.scheduler.choose([Job("factory",570,lambda:trial(wm,self.store))])
        if self.args.goal in ("survey","outpost","metallurgy","electromagnetics","agriculture","cryogenics") or (self.args.goal=="auto" and
                wm.surface in ("vulcanus","fulgora","gleba","aquilo")):
            from faiThink.plan.planet_phase import jobs as planet_jobs
            return await self.scheduler.choose(planet_jobs(wm,self.store,self.tactics,self.args.goal))
        if self.args.goal in ("silo", "rail", "landing"):
            from faiThink.skills.launch import launch
            from faiThink.skills.railway import railway
            source = next((e["pos"] for e in wm.view["entities"] if e["name"] == "substation"
                           and e.get("electric_net")), None)
            if self.args.goal == "rail":
                return await self.scheduler.choose([Job("rail", 500, lambda: railway(wm, source, trial=True))])
            if self.args.goal == "landing":
                from faiThink.skills.landing import trial
                return await self.scheduler.choose([Job("landing", 500, lambda: trial(wm, source))])
            return await self.scheduler.choose([Job("launch", 500, lambda: launch(wm, source, trial=True))])
        if self.args.goal == "defend":
            if "gear" in wm.registry.projects:
                return fortify(wm, wm.registry.projects["gear"])
            return watch(wm, expand=True)
        if self.args.goal in ("gear", "mall", "robots", "materials", "oil", "blue", "circuits", "advanced", "mobility", "late"):
            source = next((e for e in wm.view.get("entities", []) if e.get("type") == "electric-pole"
                           and e.get("electric_net") and e.get("name") == "substation"), None)
            if not source:
                wm.mem["blocker"] = "试验需要可见的外部电源和变电站"
                return None
            if self.args.goal == "late":
                from faiThink.plan.automation_phase import trial
                return await self.scheduler.choose([
                    Job("delivery", 720, lambda: continue_delivery(wm)),
                    Job("defense", 630, lambda: watch(wm)),
                    Job("late", 500, lambda: trial(wm, self.tactics, source["pos"]))])
            if self.args.goal in ("advanced", "mobility"):
                if self.args.goal == "advanced":
                    from faiThink.skills.chemistry import trial
                else:
                    from faiThink.skills.automation import trial
                return await self.scheduler.choose([
                    Job("delivery", 720, lambda: continue_delivery(wm)),
                    Job("defense", 630, lambda: watch(wm)),
                    Job(self.args.goal, 500, lambda: trial(wm, source["pos"]))])
            if self.args.goal in ("blue", "circuits"):
                from faiThink.plan.chemical_phase import trial_line
                return await self.scheduler.choose([
                    Job("delivery", 720, lambda: continue_delivery(wm)),
                    Job("defense", 630, lambda: watch(wm)),
                    Job(self.args.goal, 500, lambda: trial_line(wm, self.tactics, self.args.goal, source["pos"]))])
            if self.args.goal == "materials":
                from faiThink.skills.batch import building_materials
                return await self.scheduler.choose([
                    Job("delivery", 720, lambda: continue_delivery(wm)),
                    Job("materials", 500, lambda: building_materials(wm, source["pos"], trial=True))])
            if self.args.goal == "oil":
                from faiThink.skills.oil import oil
                return await self.scheduler.choose([
                    Job("delivery", 720, lambda: continue_delivery(wm)),
                    Job("defense", 630, lambda: watch(wm)),
                    Job("oil", 500, lambda: oil(wm, source["pos"], trial=True))])
            if self.args.goal == "robots":
                from faiThink.skills.robots import network
                near = [source["pos"][0]-7, source["pos"][1]-6]
                ready, step = network(wm, source["pos"], near=near)
                if not ready:
                    return step
                pid = "robot-circuits"
                line = wm.registry.projects.get(pid)
                if line and line.get("robot_done") and line.get("started"):
                    from faiThink.core.registry import contents
                    row = wm.at(line["outlet"])
                    if row and contents(row)[line["product"]] > 0:
                        wm.mem["goal_complete"] = True
                        return
                return await self.tactics.line(pid, "electronic-circuit", 30, "iron-plate,copper-plate",
                    source["pos"], anchor=[near[0]-17, near[1]-16], size=(17, 17), robot_port="robot-port-1")
            if self.args.goal == "mall":
                action = continue_delivery(wm) or operate_mall(wm, source["pos"])
                if wm.registry.projects.get("mall-1", {}).get("status") == "running":
                    wm.mem["goal_complete"] = True
                    return None
                return action
            action = await self.tactics.line("gear", "iron-gear-wheel", 60, "iron-plate", source["pos"])
            if wm.registry.projects.get("gear", {}).get("status") == "running":
                wm.mem["goal_complete"] = True
            return action
        if self.args.goal == "companion":
            return watch(wm)
        jobs = [
            Job("storage", 730, lambda: manage(wm),
                ready=wm.frames["inv"]["main"]["free"] < wm.cfg["executor"]["free_slots"]),
            Job("restart", 725, lambda: restart(wm), ready=needs_restart(wm), exclusive=True),
            Job("delivery", 720, lambda: continue_delivery(wm), ready=bool(wm.mem.get("cargo"))),
            Job("depleted", 700, lambda: retire_depleted(wm)),
            Job("fuel", 680, lambda: maintenance(wm)),
        ]
        if self.args.goal=="auto" and wm.surface=="nauvis":
            from faiThink.plan import district, security
            jobs.extend(security.jobs(wm))
            live_start=(getattr(self.args,"until",None)!="M1.6" and set(district.TECH)<=wm.done and
                        "M1.5" in wm.mem["finished"] and wm.registry.projects.get("red",{}).get("started"))
            if wm.mem.get("factory_bus") or (("M1.6" in wm.mem["finished"] or live_start) and
                    "M5.6" not in wm.mem["finished"] and "steam-1" in wm.registry.projects):
                return await self.district_jobs(jobs, district)
        if "M1.6" not in wm.mem["finished"]:
            jobs.append(Job("opening", 510, self.start_factory))
            jobs.append(Job("research-recovery", 505, lambda: recover_red(wm)))
        else:
            urgent = {p["kind"] for p in wm.registry.projects.values() if p["surface"]==wm.surface
                      and p["status"]=="degraded"}
            jobs.extend([
                Job("critical-steam", 694, lambda: maintenance(wm,boilers_only=True)),
                Job("lab-delivery", 670, lambda: lab_delivery(wm)),
                Job("science-storage", 669, lambda: relieve_output(wm)),
                Job("science", 650, lambda: science_service(wm, self.strategy.preferred("Q3"))),
                Job("power", 679 if urgent & {"steam","generator"} else 662,
                    lambda: expand_power(wm, reserve=150)),
                Job("defense", 677 if "defense" in urgent else 630,
                    lambda: watch(wm, expand=self.strategy.preferred("Q5") == "guard")),
                Job("electric", 520, self.electric),
                Job("top-up", 160, lambda: maintenance(wm, urgent=False)),
            ])
            if "M1.7" in wm.mem["finished"]:
                jobs.append(Job("boiler-feed", 675, lambda: fuel_service(wm, urgent=True)))
                if "storage-" + wm.surface not in wm.registry.projects or wm.registry.projects[
                        "storage-" + wm.surface]["status"] != "running":
                    jobs.append(Job("warehouse", 506, lambda: manage(wm, prepare=True)))
                if "electric-coal-2" in wm.registry.projects:
                    building = any(p["kind"]=="steam" and p["status"]=="running"
                                   and p["surface"]==wm.surface and
                                   wm.registry.projects.get("feed-"+p["id"],{}).get("status")!="running"
                                   for p in wm.registry.projects.values())
                    jobs.append(Job("boiler-install", 671 if "boiler-feed" in urgent or building else 512,
                                    lambda: fuel_service(wm)))
                jobs.extend(self.industrial())
                if self.args.goal=="auto" and "M5.6" in wm.mem["finished"]:
                    from faiThink.plan.expeditions import advance
                    jobs.append(Job("expedition",425,lambda: advance(wm,self.store)))
        if self.strategy.preferred("Q2") == "M2.4" and "M2.2" in wm.mem["finished"]:
            for job in jobs:
                if job.name == "protect":
                    job.priority = 492
        from faiThink.plan.scheduler import focus
        focus(wm,jobs)
        action = await self.scheduler.choose(jobs)
        if action and action.name == "research":
            self.strategy.used("Q3", action.args["tech"], wm.mem.get("research_default"))
        return action

    async def district_jobs(self,jobs,district):
        wm=self.wm
        wm.mem.pop("cargo",None)
        # No delivery job may take over a belt branch or replenish a legacy
        # production line once the permanent factory is under construction.
        jobs=[j for j in jobs if j.name not in ("delivery","fuel")]
        from faiThink.plan.feed_repair import restore
        from faiThink.plan.extensions import oil_supply,pipeline_ready
        bus=wm.mem.get("factory_bus") or {}
        # Finishing the last placed piece does not guarantee that the next
        # job will still be "factory". Close interrupted repairs before
        # deciding who needs the next trip, even during a long field turn.
        if bus and not 0<=wm.tick-bus.get("checked_repairs",-600)<600:
            bus["checked_repairs"]=wm.tick
            for pid in bus.get("jobs",()):
                p=wm.registry.projects[pid]
                if district.rebuilding(p):
                    district.close_repair(wm,p)
        ready=pipeline_ready(wm)
        extending=(ready and wm.mem.get("active_job",{}).get("name")=="oil-supply"
                   and 0<=wm.tick-wm.mem["active_job"].get("last",0)<4200)
        # Keep the field crew ahead of top-ups on serviceable guns. Direct
        # attacks, empty batteries and grid losses can still recall the crew.
        equipped=ready and (wm.stock["pump"] or bus.get("pipe_departure") or bus.get("oil_segments"))
        jobs.append(Job("oil-supply",722 if equipped else 720 if ready else 575,lambda:oil_supply(wm),
                        exclusive=bool(extending and any(wm.queued[k] for k in ("pump","pipe","pipe-to-ground")))))
        if self.director:
            from faiThink.plan import front_report
            if getattr(wm,"relief_target",None) or front_report.alarm(wm):
                jobs.append(Job("relief",725,lambda:front_report.respond(wm)))
        from faiThink.plan import trunk
        if bus and trunk.order(wm,bus):
            jobs.append(Job("restore-trunk",729,lambda:trunk.restore(wm,bus)))
        jobs.append(Job("power-recovery",district.power_priority(wm),lambda:district.restore_power(wm),
                        exclusive=bool(wm.queued and district.power_damage(wm))))
        jobs.append(Job("iron-recovery",722,lambda:district.recover_iron(wm)))
        from faiThink.plan.mobility import job as mobility,wear
        jobs.append(Job("wear-suit",730,lambda:wear(wm)))
        if upgrade:=mobility(wm):
            jobs.append(upgrade)
        from faiThink.plan.progress import (construction_priority,inspect_supply,
                                             mine_priority,survey_in_progress,waiting_for_order)
        from faiThink.plan import supply_chain
        # Keep paid drill orders on site while their final batch finishes.
        jobs.append(Job("finish-outpost",supply_chain.outpost_priority(wm,bus),lambda:supply_chain.outpost(wm),
                        exclusive=waiting_for_order(wm,"finish-outpost")))
        if feed:=supply_chain.paid_feed(wm):
            from faiThink.plan.field_repair import iron_outage
            urgent=feed["id"].startswith("bus-regional-iron-plate-") and iron_outage(wm)
            jobs.append(Job("smelter-feed",729 if urgent else 727,lambda:supply_chain.restore_feed(wm,feed)))
        # Finish gathering overlapping views before a remote repair tour
        # invalidates the first one. Immediate rescues can still interrupt.
        from faiThink.skills.grid_repair import local_bridge,restore_relay,restore_span
        jobs.append(Job("connect-workshop",726,lambda:local_bridge(wm)))
        jobs.append(Job("restore-relay",726,lambda:restore_relay(wm),exclusive=bool(
            wm.queued["small-electric-pole"] and wm.mem.get("active_job",{}).get("name")=="restore-relay"
            and wm.tick-wm.mem["active_job"].get("last",0)<240 and not wm.players
            and not any(e[1]=="unit" and dist(e[2:4],wm.pos)<36 for e in wm.view.get("enemies",())))))
        jobs.append(Job("restore-span",728,lambda:restore_span(wm),exclusive=bool(
            wm.mem.get("active_job",{}).get("name")=="restore-span" and wm.queued["small-electric-pole"]
            and 0<=wm.tick-wm.mem["active_job"]["last"]<180 and not wm.players and not wm.mem.get("shared")
            and not any(u[1]=="unit" and dist(wm.pos,u[2:4])<36 for u in wm.view.get("enemies",())))))
        if "robot-port-1" in wm.registry.projects:
            from faiThink.plan import robot_defense,repair_network
            jobs.append(Job("repair-port",729,lambda:repair_network.expand(wm)))
            jobs.append(Job("repair-delivery",728,lambda:repair_network.replenish(wm)))
            jobs.append(Job("robot-gun",731 if robot_defense.gun_plan(wm) else 729,lambda:robot_defense.gun(wm)))
            jobs.append(Job("robot-repair",726,lambda:robot_defense.replenish(wm)))
            jobs.append(Job("robot-rebuild",727,lambda:robot_defense.restore(wm)))
            jobs.append(Job("robot-wall",731 if robot_defense.reserved(wm) else 725,
                            lambda:robot_defense.walls(wm)))
        from faiThink.skills import steel_gate,pack_loop
        if pack_loop.PID in wm.registry.projects and wm.frames.get("inv",{}).get("cursor_bp"):
            jobs.append(Job("pack-gate",727,lambda:pack_loop.inspect(wm)[1]))
        if steel_gate.PID in wm.registry.projects or steel_gate.HULL in wm.registry.projects:
            held=bool(wm.frames.get("inv",{}).get("cursor_bp"))
            priority=730 if held or steel_gate.inspection(wm) else 725
            jobs.append(Job("steel-gate",priority,lambda:steel_gate.propose(wm)))
        from faiThink.skills.blocked_arms import release
        jobs.append(Job("unblock-inserter",725,lambda:release(wm)))
        from faiThink.plan.siege import rush_research
        jobs.append(Job("defence-unlock",725,lambda:rush_research(wm)))
        if (not wm.research.get("current") or len(wm.research.get("queue") or [])<wm.cfg["factory"]["research_queue"]):
            jobs.append(Job("lab-schedule",725 if not wm.research.get("current") else 723,
                            lambda:district.laboratory_order(wm,self.strategy.preferred("Q3"))))
        jobs.append(Job("repair-supply",district.supplies_priority(wm),lambda:district.emergency_supply(wm),
                        exclusive=waiting_for_order(wm,"repair-supply")))
        from faiThink.plan.fluid_repair import propose as isolate
        jobs.append(Job("isolate-fluid",727,lambda:isolate(wm)))
        if bus:
            from faiThink.plan.freight import arrivals,assignment,service as rail_service
            from faiThink.plan.rail_network import jobs as rail_jobs
            from faiThink.plan.rail_conversion import orders as transfer_orders
            jobs.extend(transfer_orders(wm,bus,self.store))
            jobs.extend(rail_jobs(wm,bus,self.store))
            if inspection:=arrivals(wm,bus):
                jobs.append(Job("freight-arrival",725,inspection))
            if duty:=assignment(wm,bus):
                train_order,rail_priority=duty
                jobs.append(Job("freight-build",rail_priority,lambda:rail_service(wm,train_order)))
        if bus and "rocket-silo" in bus.get("stages",{}):
            from faiThink.plan.launch_window import dispatch as launch_dispatch,paid_handover
            jobs.append(Job("launch-window",728 if paid_handover(wm) else 727,lambda:launch_dispatch(wm)))
            if self.director:
                from faiThink.plan import flight_supply
                jobs.append(Job("flight-stores",727,lambda:flight_supply.selected(wm)))
            from faiThink.plan.pad_crew import service as receive_packs
            jobs.append(Job("receive-packs",727,lambda:receive_packs(wm,self.store)))
            from faiThink.plan.silo_stock import buffer,release_chips
            from faiThink.plan.circuit_supply import service as circuit_supply
            jobs.append(Job("circuit-feeds",728,lambda:circuit_supply(wm,self.store)))
            jobs.append(Job("silo-input",728,lambda:release_chips(wm)))
            jobs.append(Job("silo-stock",726,lambda:buffer(wm)))
            from faiThink.skills.productivity import on_route
            has_service=wm.registry.projects.get("silo-1",{}).get("departures")
            jobs.append(Job("silo-modules",728 if has_service else 726,lambda:on_route(wm)))
        from faiThink.plan.ore_balance import balance
        jobs.append(Job("ore-balance",724,lambda:balance(wm,self.store)))
        from faiThink.planners import ordnance
        jobs.append(Job("ordnance",725,lambda:ordnance.supply(wm,self.store)))
        mining=mine_priority(wm,bus)
        jobs.append(Job("ore-supply",mining,lambda:restore(wm,self.store),
                        exclusive=waiting_for_order(wm,"ore-supply")))
        from faiThink.plan.local_repair import patch
        jobs.append(Job("local-repair",726,lambda:patch(wm)))
        from faiThink.plan.field_repair import inspect_reserve,respond,mine_kit,visit_priority
        jobs.append(Job("launch-repair",supply_chain.repair_priority(wm,bus),lambda:supply_chain.restore_inputs(wm),
                        exclusive=waiting_for_order(wm,"launch-repair")))
        jobs.append(Job("mine-kit",725,lambda:mine_kit(wm)))
        jobs.append(Job("inspect-fuel",725,lambda:inspect_reserve(wm,fuel=True)))
        jobs.append(Job("inspect-reserve",visit_priority(wm),lambda:inspect_reserve(wm)))
        staging=wm.mem.get("active_job",{}).get("name")=="field-repair" and bool(wm.queued)
        jobs.append(Job("field-repair",712,lambda:respond(wm),exclusive=staging))
        jobs.append(Job("inspect-supply",690,lambda:inspect_supply(wm)))
        from faiThink.skills.standby import JOB,restock
        jobs.append(Job(JOB,100,lambda:restock(wm)))
        jobs.append(Job("starter-repair",693,lambda:district.starter_service(wm)))
        if wm.mem.get("factory_bus") and "repair-pack" not in wm.done:
            jobs.append(Job("repair-research",692,lambda:district.finish_repairs(wm)))
        if not wm.mem.get("factory_bus") and not set(district.TECH)<=wm.done:
            wm.mem["milestone"]="M1.7"
            jobs.extend([Job("fuel",680,lambda:maintenance(wm)),
                         Job("bootstrap",590,lambda:district.bootstrap(wm,self.strategy.preferred("Q3"))),
                         Job("research-recovery",585,lambda:recover_red(wm))])
        else:
            # Rebuilding a steam plant requires plates. While the burner
            # furnaces are our only source, keep them running before shopping.
            early=not wm.registry.projects.get("bus-power",{}).get("produced_tick")
            # After defending the breach, reconnect broken rows before a
            # base-wide repair tour. Nearby rescues and empty guns keep priority.
            disconnected=any(district.rebuilding(wm.registry.projects[k]) for k in bus.get("jobs",()))
            surveying=survey_in_progress(bus) and not bus.get("mine_crew")
            priority=construction_priority(wm,disconnected=disconnected,surveying=surveying)
            jobs.extend([Job("fuel",724 if early else 680,lambda:district.fuel(wm)),
                         Job("factory",priority,
                             lambda:district.advance(wm,self.store,self.strategy.preferred("Q3")),
                             exclusive=waiting_for_order(wm))])
        from faiThink.plan import perimeter
        perimeter.assign(wm,bus,jobs,self.store)
        board=self.scheduler.missions
        board.prepare(bus,jobs,self.strategy)
        step=await self.scheduler.choose(jobs)
        board.selected_step(step,bus,self.strategy)
        return step

    def electric(self):
        wm = self.wm
        if "M1.7" in wm.mem["finished"]:
            return None
        wm.mem["milestone"] = "M1.7"
        for ore in ("iron-ore", "copper-ore"):
            if not running_mines(wm, ore):
                return electric_mine(wm, ore)
        record(wm, self.store, "M1.7")

    def industrial(self):
        wm = self.wm
        from faiThink.plan.industry_phase import jobs
        return jobs(wm, self.store, self.tactics)

    async def start_factory(self):
        wm = self.wm
        priorities = mining_options(wm)
        ready, action = opening(wm, self.strategy.preferred("Q1"))
        if priorities and action and action.project == wm.mem.get("current_pair"):
            self.strategy.used("Q1", action.project, priorities[0])
        if not ready:
            return action
        ready, action = await first_science(wm, self.store, self.tactics, self.strategy.preferred("Q3"))
        if not ready:
            return action
        return maintenance(wm, urgent=False)

    async def background(self):
        async with asyncio.TaskGroup() as group:
            if not self.director:
                group.create_task(self.strategy.run())
            while True:
                if not self.director:
                    await self.party.language()
                await asyncio.sleep(1)

    def chat(self, event):
        self.party.handle(event)
