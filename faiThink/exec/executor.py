"""Serialize game writes. A proposed action never counts as evidence of its outcome."""
import asyncio
import logging
import math
import time
from dataclasses import asdict

from faiThink.core.registry import slot_key
from faiThink.exec.classify import classify
from faiThink.io.faido import Receipt
from faiThink.skills.base import Step, gained
from faiThink.social.ownership import check

LOG = logging.getLogger(__name__)


def observed(wm, step):
    e, args = step.expect, step.args
    k = e["kind"]
    if k=="copper_link":
        if e.get("wall_relay"):
            from faiThink.plan.wall_relay import valid
            return valid(wm,step,receipt=True)
        from faiThink.skills.wiring import observed as joined
        return joined(wm,step)
    if k=="pack_gate":
        from faiThink.skills.pack_loop import verified
        return verified(wm,e)
    if k=="steel_gate":
        from faiThink.skills.steel_gate import verified
        return verified(wm,e["units"])
    if k=="module":
        from faiThink.skills.productivity import observed as module_observed
        return module_observed(wm,step)
    if k == "series":
        from faiThink.skills.placement import observed as series_observed
        return series_observed(wm, step)
    if k=="belt_run":
        from faiThink.skills.belt_runs import confirmed
        return len(confirmed(wm,step))==len(e["targets"])
    if k == "floor":
        from faiThink.skills.paving import observed as paved
        return paved(wm,step)
    if k=="parcel_order":
        from faiThink.skills.parcel import observed as parcel_observed
        return parcel_observed(wm,step)
    if k=="unload":
        from faiThink.skills.unload import observed as unload_observed
        return unload_observed(wm,step)
    if k=="passenger":
        from faiThink.skills.passenger import observed as arrived
        return arrived(wm,step)
    if k == "navigation":
        from faiThink.skills.flight import observed as course_confirmed
        return course_confirmed(wm,step)
    if k in ("pad_order","unloading"):
        from faiThink.skills.landing import observed as delivery_observed
        return delivery_observed(wm, step)
    if k=="junction":
        from faiThink.skills.rail_connection import observed as observed_junction
        return observed_junction(wm,wm.registry.projects[step.project],step)
    if k=="retire":
        from faiThink.skills.retire_train import observed as retired
        return retired(wm,wm.registry.projects[step.project],step)
    if k=="station_name":
        stop=wm.at(e["pos"],"train-stop")
        return bool(stop and stop.get("unit")==e["unit"] and stop.get("station")==e["station"]
                    and wm.registry.owns(wm.surface,stop))
    if k in ("track", "car", "rail_schedule"):
        project=wm.registry.projects[step.project]
        if project.get("kind")=="rail-network":
            if k=="track":
                from faiThink.skills.rail_network import laid
                return laid(wm,project,step)
            if k=="rail_schedule":
                from faiThink.skills.train_order import observed as confirmed_order
                return confirmed_order(wm,project,step)
        from faiThink.skills.railway import observed as rail_observed
        return rail_observed(wm, step)
    if k == "built":
        row=wm.at(e["pos"], e["name"])
        if "receipt_unit" in e and (not row or row.get("unit") != e["receipt_unit"]):
            return False
        if e.get("replaces"):
            return bool(row and row.get("unit") and not row.get("force") and not row.get("ghost")
                        and not row.get("deconstruct") and wm.complete and not wm.mem.get("shared")
                        and not wm.players and row.get("quality") in (None,"normal"))
        return row is not None
    if k == "absent":
        return wm.complete and wm.visible(e["pos"]) and wm.at(e["pos"], e["name"]) is None
    if k == "clear":
        if e.get("natural"):
            from faiThink.skills.frontier import samples
            return wm.complete and wm.visible(e["pos"]) and (e["natural"],e["pos"]) not in samples(wm,[e["natural"]])
        points = wm.view.get("trees", []) + [r[1:3] for r in wm.view.get("rocks", [])]
        return wm.visible(e["pos"]) and not any(math.dist(e["pos"], p) < 0.1 for p in points)
    if k == "property":
        row = wm.find(args["entity"])
        return row is not None and row.get(e["field"]) == e["value"]
    if k == "stock":
        if "starter_train" in e:
            from faiThink.core.registry import contents as inventory
            engine=wm.find(args["entity"])
            if (not engine or engine.get("train_id")!=e["starter_train"] or engine.get("name")!="locomotive"
                    or inventory(engine,"fuel")[e["item"]]<args["count"]-1):
                return False
        delta = gained(wm, e)
        return delta >= e["delta"] if e["delta"] > 0 else delta <= e["delta"]
    if k == "craft":
        return (wm.queued[args["recipe"]] > e["queued"]
                or gained(wm, e) >= e["amount"])
    if k == "research":
        r = wm.research
        return (e["tech"] in wm.done or e["tech"] == r.get("current")
                or (not e.get("first") and e["tech"] in (r.get("queue") or [])))
    if k == "near":
        if wm.me.get("walking"):
            return False
        if math.dist(wm.pos, e["pos"]) <= e["tol"]:
            return True
        return bool(e.get("interaction") and wm.visible(e["interaction"])
                    and math.dist(wm.pos,e["interaction"]) <= e["radius"])
    if k == "controller":
        return wm.me.get("controller") == e["value"]
    if k == "chat":
        return any(ev["kind"] == "chat" and ev.get("player") == wm.me.get("name")
                   and ev.get("message") == args["text"] and ev.get("t", 0) >= e["tick"] for ev in wm.events)
    if k == "cursor":
        return (wm.me.get("cursor") or {}).get("name") == e["value"]
    if k == "gui":
        return (wm.frames["inv"].get("opened") or {}).get("unit") == e["unit"]
    if k in ("new_platform", "launched", "silo_auto", "gui_closed"):
        from faiThink.skills.launch import check_event
        return check_event(wm, step)
    if k == "repaired":
        row = wm.find(args["entity"])
        return bool(row and wm.registry.owns(wm.surface, row)
                    and (row.get("health") is None or row["health"] > e["before"]))
    if k == "selected":
        return wm.me.get("gun_index") == args["slot"]
    if k == "loaded":
        return any(r[0]==e["slot"] and r[1]==e["item"] and r[2]>=e["count"]
                   for r in wm.frames["inv"].get("ammo",{}).get("slots", []))
    if k == "equipped":
        return any(row[1] == args["item"] for row in wm.frames["inv"].get(e["slot"], {}).get("slots", []))
    if k == "grid":
        from faiThink.skills.automation import devices
        return devices(wm).get(tuple(e["pos"])) == args["item"]
    if k == "imported":
        held = wm.frames.get("inv", {}).get("cursor_bp") or {}
        return ((held.get("label") or "").startswith(e["label"]) and
                held.get("entity_count") == e["size"])
    if k == "blueprint":
        return any((row := wm.at(pos, ghosts=True)) and (row.get("ghost") or row["name"]) == name
                   for pos, name in e["targets"])
    if k == "orbital_paste":
        from faiThink.skills.orbit import acknowledged
        return acknowledged(wm, wm.registry.projects[step.project])
    if k == "remote":
        return (wm.me.get("remote_view") == e["active"] and wm.surface == e["surface"]
                and wm.view.get("surface") == wm.surface and
                (not e.get("pos") or math.dist(wm.pos,e["pos"]) <= 2))
    if k == "enemy":
        if e.get("stationary"):
            return wm.complete and wm.visible(e["pos"]) and not any(
                (r[1]=="unit-spawner" or (r[1]=="turret" and r[0]==e.get("name")=="small-worm-turret"))
                and math.dist(r[2:4],e["pos"])<1 and
                (not e.get("health") or len(r)<5 or r[4] is None or r[4]>=e["health"]) for r in wm.view.get("enemies",[]))
        targets = [r for r in wm.view.get("enemies", []) if r[0] == e["name"]
                   and math.dist(r[2:4], wm.pos) <= wm.cfg["reflex"]["enemy_radius"]]
        return wm.visible(e["pos"]) and (wm.me.get("in_combat") or
            len(targets) < e["count"] or not any(math.dist(r[2:4], e["pos"]) < 2 for r in targets))
    raise ValueError(f"未知验收条件 {k}")


def missed_walk(wm,step,pre):
    """The tolerance for belt drift is not permission to stand beside the same obstacle."""
    start=pre.get("walk_from")
    if step.name!="walk_to" or not start or step.expect.get("kind")!="near":
        return False
    mark=step.expect["pos"]
    gap=math.dist(wm.pos,mark)
    if gap<=step.args.get("tol",.6):
        return False
    target=step.expect.get("interaction")
    if target and wm.visible(target) and math.dist(wm.pos,target)<=step.expect["radius"]:
        return False
    # A segment that genuinely closed the gap may still have stopped on a belt.
    return math.dist(start,mark)-gap<.15 and math.dist(start,wm.pos)<.6


def satisfied(wm,step):
    """A no-op before dispatch uses stricter tolerances than a receipt."""
    if step.expect["kind"] in ("enemy","chat") or not observed(wm,step):
        return False
    # Post-walk tolerance includes belt drift and one final game tick.
    return step.name!="walk_to" or math.dist(wm.pos,step.expect["pos"])<=step.args.get("tol",.6)


class Executor:
    def __init__(self, client, perception, store):
        self.client, self.perception, self.store = client, perception, store
        self.wm = perception.wm
        self.cfg = self.wm.cfg["executor"]
        self.active = None
        self.walk_trace = []
        self.blocked_walk = None
        self.interrupted = False
        self.lock = asyncio.Lock()
        self.cancel_lock = asyncio.Lock()

    def log(self, kind, obj):
        return self.store.commit(self.wm.tick, kind, obj, self.wm.mem)

    def reconcile_placement(self):
        """Recheck the very last timed-out placement after a delayed daemon reply."""
        wm = self.wm
        if (wm.mem.get("pending") or wm.mem.get("shared") or wm.players or not wm.complete or
                not wm.fresh("self","view","inv") or not wm.alive):
            return
        # Research may continue while an old placement is being checked. It
        # changes neither the inventory nor the building at the click position.
        result = next((r for r in self.store.recent("result",24) if not r.get("control")
                       and not r.get("key","").startswith("research:research:")), {})
        error = result.get("receipt",{}).get("error") or ""
        timeout = result.get("failure")=="interrupted" and error=="timeout awaiting daemon"
        delayed = result.get("failure")=="blocked" and " did not appear at " in error
        if result.get("verified") or not (timeout or delayed):
            return
        pre = next((r for r in self.store.recent("intent",24) if not r.get("control")
                    and r.get("step",{}).get("name")!="research"), {})
        if (pre.get("step",{}).get("name")!="place" or pre.get("tick")!=result.get("sent_tick")
                or pre.get("surface")!=wm.surface or pre.get("deaths")!=len(wm.mem["deaths"])):
            return
        step = Step(**pre["step"])
        p = wm.registry.projects.get(step.project)
        if (step.key!=result.get("key") or not p or p.get("owner")!="self" or
                p["surface"]!=wm.surface or p["created_tick"]>pre["tick"] or
                not observed(wm,step)):
            return
        row = wm.at(step.expect["pos"],step.expect["name"])
        if not row or not row.get("unit") or wm.registry.owns(wm.surface,row):
            return
        if delayed and (p.get("transport")!="belt" or not wm.fresh("world") or
                row.get("force") or row.get("ghost") or row.get("deconstruct") or
                not error.startswith(f"{step.args['item']} did not appear at {step.expect['pos']}") or
                wm.view["t"]<=pre["tick"] or not 0<=wm.tick-pre["tick"]<=21600 or
                ("before_item" in pre and wm.stock[step.args["item"]]>=pre["before_item"])):
            return
        expected=step.expect.get("replaces",step.args["item"])
        if not any([d["x"],d["y"]]==row["pos"] and d["item"]==expected for d in p["parts"]):
            return
        wm.mem["pending"]=pre
        p.pop("conflict",None)
        self._finish(step,Receipt(True,{"entity":row},None,None,0),True,recovered=True)

    async def cancel(self, reason):
        async with self.cancel_lock:
            if self.interrupted and self.active:
                return
            self.interrupted = True
            self.log("intent", dict(control=["cancel", "stop_walk"], reason=reason,
                                    expect="walking=false, mining=false"))
            r = await self.client.cancel()
            for _ in range(10):
                await asyncio.sleep(0.15)
                await self.perception.refresh("self")
                if not self.wm.me.get("walking") and not self.wm.me.get("mining"):
                    break
            self.log("result", dict(control="cancel", receipt=asdict(r),
                                    verified=not self.wm.me.get("walking") and not self.wm.me.get("mining")))

    def _record_failure(self, step, failure, error):
        wm = self.wm
        intent = wm.mem.get("brain_intent")
        if step.project == "brain" and intent and intent.get("resume") == "sent":
            # The reason belongs to this interrupted call only. A retry must
            # not raise the failure count used by subsequent actions.
            intent["resume_failure"] = dict(failure=failure, error=error)
            return
        failures = wm.mem["failures"]
        failures[step.key] = dict(count=failures.get(step.key, {}).get("count", 0) + 1,
                                  tick=wm.tick, failure=failure, error=error, project=step.project)

    def _finish(self, step, receipt, success, failure=None, recovered=False):
        wm = self.wm
        pre = wm.mem.pop("pending")
        if success and missed_walk(wm,step,pre):
            success,failure=False,"unreachable"
        if not success and step.project=="recovery":
            from faiThink.reflex.reflex import recovery_failure
            recovery_failure(wm,step,failure)
        if step.name=="walk_to":
            from faiThink.planners.waypoints import record
            record(wm,step,success,failure)
        if step.name == "place_series":
            from faiThink.skills.placement import acknowledge
            acknowledge(wm, step, success)
        if step.name=="place_belt_run":
            from faiThink.skills.belt_runs import acknowledge
            acknowledge(wm,step,success)
        if success:
            wm.mem["failures"].pop(step.key, None)
            e = step.expect
            from faiThink.skills.freight import project as freight_project
            if e["kind"]=="junction":
                from faiThink.skills.rail_connection import acknowledge as acknowledge_junction
                acknowledge_junction(wm,wm.registry.projects[step.project],step)
            elif e["kind"]=="retire":
                from faiThink.skills.retire_train import acknowledge as acknowledge_retire
                acknowledge_retire(wm,wm.registry.projects[step.project],step)
            elif (wm.registry.projects.get(step.project,{}).get("kind")=="rail-network" and
                    step.name in ("hold","stow_hand","lay_ground_track","build","set_schedule_stopped")):
                from faiThink.skills.rail_network import acknowledge as acknowledge_network
                acknowledge_network(wm,wm.registry.projects[step.project],step)
            elif ((wm.registry.projects.get(step.project, {}).get("kind") == "rail"
                    or freight_project(wm.registry.projects.get(step.project))) and
                    step.name in ("hold", "stow_hand", "lay_straight_track", "build", "set_schedule_stopped")):
                from faiThink.skills.railway import acknowledge as acknowledge_train
                acknowledge_train(wm, step)
            elif step.name == "place":
                row = wm.at(e["pos"], e["name"])
                if e.get("replaces"):
                    from faiThink.skills.upgrades import acknowledge
                    acknowledge(wm,step,row)
                wm.registry.installed(wm.surface, row, step.project, wm.tick)
                if e.get("infill"):
                    from faiThink.planners.flame_infill import acknowledge as seat_gun
                    seat_gun(wm,step)
            elif step.name == "fuel" and e.get("black_start") and wm.mem.get("factory_bus"):
                wm.mem["factory_bus"]["last_prime"] = wm.tick
            elif step.name == "mine" and e.get("item") == "wood" and e.get("pos"):
                from faiThink.skills.gather import harvested
                harvested(wm,step)
            elif step.name == "repair":
                wm.local["repairs"]=wm.local.get("repairs",0)+1
            elif step.name == "pickup" and not (step.project == "brain" and e["kind"] == "stock"):
                wm.registry.owned.pop(slot_key(wm.surface, e["pos"]), None)
                if e.get("wall_relay"):
                    from faiThink.plan.wall_relay import acknowledge as moved_pole
                    moved_pole(wm,step)
                if donor:=e.get("spent_drill"):
                    from faiThink.core.registry import retire_drill
                    retire_drill(wm,wm.registry.projects[donor],e["pos"])
            elif step.name == "take":
                amount = gained(wm, e)
                wm.registry.withdraw(wm.surface, {"pos": e["pos"]}, e["item"], amount,
                                     wm.frames["inv"]["t"])
            elif e["kind"] == "orbital_paste":
                wm.registry.projects[step.project]["pasted"] = dict(at=wm.tick)
            elif e["kind"] == "pack_gate":
                wm.registry.projects[step.project]["gates"][e["pack"]]=e["units"]
            elif e["kind"] == "steel_gate":
                wm.registry.projects[step.project]["steel_gate"].update(verified=e["units"], at=wm.tick)
            elif step.name == "place_blueprint":
                wm.registry.projects[step.project]["pasted"] = dict(at=wm.tick, targets=e["targets"])
            elif step.name in ("create_named_platform", "send_rocket_to_platform", "send_cargo_to_orbit") or e.get("starter"):
                from faiThink.skills.launch import acknowledge
                acknowledge(wm, step)
            elif step.name == "insert" and e.get("construction_material"):
                p = wm.registry.projects[step.project]
                sent = p.setdefault("robot_delivery", {})
                added=max(0,e["before"]-wm.stock[e["item"]])
                sent[e["item"]] = sent.get(e["item"], 0) + added
                if added and e.get("robot_topoff"):
                    p.setdefault("resupplied",{})[e["item"]]=wm.tick
            elif step.name == "insert" and "mall_feed" in e:
                for feed in wm.registry.projects[step.project]["inputs"]:
                    if feed["index"] == e["mall_feed"]:
                        feed.update(filled=True, served=wm.tick, last_batch=wm.tick)
            if step.name=="take" and e.get("parcel"):
                wm.registry.projects[step.project]["parcel"].update(received=wm.tick,pod=step.args["entity"])
            if step.name=="take" and e.get("ice_product"):
                p=wm.registry.projects[step.project]
                p["received"]=p.get("received",0)+min(step.args["count"],max(0,gained(wm,e)))
            if e["kind"]=="passenger":
                key = "boarded" if step.name=="ride_rocket_to_platform" else "landed"
                wm.registry.projects[step.project][key] = wm.me["t"]
            if step.name=="insert" and e.get("planet_feed"):
                sent = wm.registry.projects[step.project].setdefault("delivered",{})
                feed = e.get("feed_key",e["item"])
                sent[feed] = sent.get(feed,0)+min(step.args["count"],max(0,-gained(wm,e)))
                wm.registry.projects[step.project].setdefault("last_received",{})[feed]=wm.tick
            if step.name == "insert" and "delivery_tick" in e:
                cargo = wm.mem.get("cargo")
                if (cargo and cargo["tick"] == e["delivery_tick"] and cargo["project"] == step.project
                        and cargo.get("destination") == e["pos"] and cargo["item"] == e["item"]):
                    wm.mem.pop("cargo")
            if step.effects:
                wm.mem.update(step.effects)
        elif failure == "died" and step.project == "brain" and wm.mem.get("brain_intent"):
            wm.mem["brain_intent"]["died_at"] = receipt.data.get("died_at") or list(wm.pos)
        elif failure not in ("interrupted", "died", "disconnected", "mirror_lag"):
            self._record_failure(step, failure, receipt.error)
        wm.counters["actions"] += 1
        wm.counters[failure or "verified"] += 1
        result = dict(key=step.key, sent_tick=pre["tick"], verified=success, failure=failure,
                      recovered=recovered, receipt=asdict(receipt))
        self.log("result", result)
        if not success:
            LOG.warning("%s %s %s", failure, step.key, (receipt.error or "回读未通过")[:250])
        return success

    async def _verify(self, step, after, deadline):
        wm = self.wm
        target = {"stock": "inv", "craft": "inv", "near": "self", "research": "research",
                  "selected": "self", "loaded": "inv", "equipped": "inv", "grid": "inv", "controller": "self", "gui": "inv", "cursor": "self",
                  "chat": "self", "imported": "inv", "new_platform": "world", "gui_closed": "inv",
                  "silo_auto": "inv", "launched": "view", "unloading":"world",
                  "navigation":"world","passenger":"self","parcel_order":"inv"}.get(step.expect["kind"], "view")
        transfer_tick = None
        while True:
            await self.perception.refresh()
            if (wm.status["mirror_tick"] >= after and wm.frames.get(target, {}).get("t", 0) >= after
                    and observed(wm, step)):
                if step.name not in ("insert", "take", "fuel"):
                    return True
                # Inventory is published twice as often as view. Do not dispatch another
                # trip based on the pre-transfer contents of a chest or furnace.
                transfer_tick = transfer_tick or wm.frames["inv"]["t"]
                if wm.view.get("t", 0) >= transfer_tick:
                    return True
            if (time.monotonic() >= deadline or self.interrupted or
                    (not wm.alive and step.expect["kind"]!="passenger")):
                return transfer_tick is not None
            await asyncio.sleep(0.2)

    async def recover(self):
        pending = self.wm.mem.get("pending")
        if not pending:
            return True
        step = Step(**pending["step"])
        wm = self.wm
        if (pending["surface"] != wm.surface and
                not (step.expect["kind"] in ("remote","passenger") and wm.surface == step.expect["surface"])):
            raise RuntimeError("未核实的动作与当前地表不符")
        if step.expect["kind"] in ("built", "property", "absent", "floor") and not wm.visible(step.expect["pos"]):
            raise RuntimeError("未核实的工地不在视野内，保留检查点")
        self.interrupted = False
        ok = await self._verify(step, pending.get("after", pending["tick"] + 1),
                                time.monotonic() + self.cfg["verify_s"])
        if wm.mode == "blind" or not wm.fresh("view", "self", "inv"):
            return False
        if not ok and step.expect["kind"]=="passenger" and wm.me.get("cargo_pod"):
            # A reconnect can catch a long ascent or descent. Keep the same
            # in-flight receipt until the destination is physically observable.
            return False
        if not ok and (wm.me.get("mining") or wm.me.get("walking")):
            await self.cancel("恢复前停止未结束的动作")
            return False
        if ok and step.name == "place" and wm.mem.get("shared"):
            # A bare position is insufficient to claim a player's construction after a crash.
            ok = wm.at(step.expect["pos"]).get("unit") == pending.get("unit") and pending.get("unit") is not None
        intent = wm.mem.get("brain_intent")
        if not ok and step.project == "brain" and intent:
            # Commit the retry marker with removal of pending, even when the
            # controller calls recover() before IntentRunner.resume().
            intent["resume"] = "unconfirmed" if intent.get("resume") == "sent" else "retry"
            self._finish(step, Receipt(False, {}, None, None, 0), False, "interrupted", recovered=True)
            return True
        self._finish(step, Receipt(ok, {}, None if ok else "readback after restart", None, 0),
                     ok, None if ok else "server_rejected", recovered=True)
        return True

    async def execute(self, step):
        async with self.lock:
            wm = self.wm
            if wm.mem.get("pending"):
                await self.recover()
                return False
            self.interrupted = False
            await self.perception.refresh()
            if not wm.fresh("self", "inv", "view") or wm.mode == "blind":
                return False
            if step.name != "skip_cutscene" and not wm.alive:
                return False
            if wm.mem.get("paused") and step.project not in ("reflex", "chat"):
                return False
            if satisfied(wm,step):
                return True
            err = check(wm, step)
            if err:
                self.log("refused", dict(key=step.key, error=err))
                self._record_failure(step, "refused", err)
                LOG.warning("未执行 %s %s", step.key, err)
                return False
            pre = dict(step=asdict(step), surface=wm.surface, tick=wm.tick,
                       deaths=len(wm.mem["deaths"]))
            if step.name=="walk_to":
                pre["walk_from"]=list(wm.pos)
            if step.name=="place":
                pre["before_item"]=wm.stock[step.args["item"]]
            if step.expect.get("pack_gate"):
                from faiThink.skills.pack_loop import dispatched
                dispatched(wm,step)
            if step.expect.get("steel_gate"):
                from faiThink.skills.steel_gate import dispatched
                dispatched(wm, step)
            self.walk_trace.clear()
            self.blocked_walk = None
            self.active = step
            wm.mem["pending"] = pre
            self.log("intent", pre)
            LOG.info("t%s %s %s %s", wm.tick, step.reason, step.name, str(step.args)[:180])
            try:
                receipt = await self.client.send(step.channel, step.name, step.args, self.cfg["timeout_s"])
                if receipt.error and "timeout awaiting daemon" in receipt.error:
                    await self.cancel("动作超时")
                    # The daemon may still have submitted the action. Allow a
                    # new observation before resolving or retrying it.
                    pre["after"] = max(pre["tick"]+1,wm.status["mirror_tick"]+60)
                    self.log("uncertain",dict(key=step.key,receipt=asdict(receipt)))
                    return False
                if receipt.error and "disconnected" in receipt.error:
                    self.log("uncertain", dict(key=step.key, receipt=asdict(receipt)))
                    return False
                after = receipt.exec_tick or pre["tick"] + 1
                pre["after"] = after
                if step.name == "place" and receipt.ok:
                    entity = receipt.data.get("entity") or {}
                    pre["unit"] = entity.get("unit")
                    if (step.project == "brain" and pre["unit"] and entity.get("pos")
                            and entity.get("name") == step.expect["name"]):
                        # The game snaps clicks to the entity grid. Retain the click in
                        # args, and use the same identity for live and restart readback.
                        step.expect.update(pos=entity["pos"], receipt_unit=pre["unit"])
                        pre["step"]["expect"] = step.expect.copy()
                if step.project == "brain" and receipt.ok and wm.mem.get("brain_intent"):
                    intent = wm.mem["brain_intent"]
                    if step.name in ("insert", "fuel", "take", "pickup", "place", "walk_to"):
                        intent["executed"] = step.name
                        moved = (receipt.data.get("taken", {}).get(step.args["item"], 0)
                                 if step.name == "take" else receipt.data.get("inserted"))
                        if moved is not None:
                            intent["moved"] = moved
                placing=step.name in ("place","place_belt_run","place_series") and not wm.players
                delay = self.cfg["verify_s"] + wm.lag / 60 if receipt.ok or placing else 1.2
                if receipt.ok and step.expect["kind"]=="passenger":
                    delay = max(delay,65)
                verified = await self._verify(step, after, time.monotonic() + delay)
                if not verified and step.expect["kind"]=="passenger" and wm.me.get("cargo_pod"):
                    self.log("uncertain",dict(key=step.key,receipt=asdict(receipt)))
                    return False
                if wm.mode == "blind" or wm.status["mirror_tick"] < after:
                    self.log("uncertain", dict(key=step.key, receipt=asdict(receipt)))
                    return False
                died = len(wm.mem["deaths"]) != pre["deaths"] or receipt.data.get("died")
                if died:
                    verified = False
                if step.name == "place" and wm.mem.get("shared") and verified:
                    verified = bool(pre.get("unit") and pre["unit"] == wm.at(step.expect["pos"]).get("unit"))
                failure = None if verified else classify(
                    receipt.error or "readback mismatch", died=died, interrupted=self.interrupted)
                if self.blocked_walk is step and not verified and not died:
                    failure="unreachable"
                if not verified and not died and wm.mem.get("brain_intent", {}).get("executed") == step.name:
                    failure = "interrupted"  # Accepted by the game, readback differs.
                return self._finish(step, receipt, verified, failure)
            finally:
                self.active = None
