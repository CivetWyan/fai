"""Independent perception, event, watchdog and decision loops."""
import asyncio
import logging
import time

from faiThink.control import read_request
from faiThink.core.store import atomic_json
from faiThink.exec.executor import Executor
from faiThink.io.perception import FULL
from faiThink.reflex.reflex import emergency, recovery
from faiThink.reflex.escape import passage
from faiThink.skills.base import Step

LOG = logging.getLogger(__name__)


def restore_death_record(mem, store):
    """Old saves did not persist the pickup tick. Ignore control receipts."""
    if mem.get("deaths") and "recovered_death" not in mem and not mem.get("corpse"):
        death = mem["deaths"][-1]
        for result in store.recent("result", 600):
            if "sent_tick" not in result:
                continue
            if result["sent_tick"] < death:
                break
            if result.get("verified") and result.get("key", "").startswith("recovery:pickup:"):
                mem["recovered_death"] = death
                break


class Runtime:
    def __init__(self, perception, store, args):
        self.perception, self.store, self.args = perception, store, args
        self.client, self.wm = perception.client, perception.wm
        self.executor = Executor(self.client, perception, store)
        self.cancel = asyncio.Event()
        self.wake = asyncio.Event()
        self.loops = self.wm.cfg["loops"]
        self.started = time.monotonic()
        self.last_summary = 0
        self.recovering = False
        self.last_seq = None
        self.ready = True
        self.planner = None
        self.idle_since = None
        self.sample_tick = None
        self.behind = None
        self.lag_resets = 0
        self.until = self.started + args.minutes*60 if args.minutes else None

    def checkpoint(self, kind):
        state = self.wm.summary()
        self.store.commit(self.wm.tick, kind, state, self.wm.mem)
        atomic_json(self.store.folder / "status.json", state)
        self.last_summary = time.monotonic()

    async def events(self):
        while True:
            async for e in self.client.subscribe(since=self.last_seq):
                self.last_seq = e.get("seq", self.last_seq)
                if e["kind"] in ("defines", "keepalive"):
                    continue
                if e["kind"] == "died" and e.get("player") != self.wm.me.get("name"):
                    continue
                self.wm.event(e)
                if e["kind"] in ("died", "research_finished", "chat", "self_damaged", "alert", "ingame", "scenario_finished"):
                    self.store.commit(self.wm.tick, "event", dict(event=e))
                if self.planner and e["kind"] == "chat":
                    self.planner.chat(e)
                self.wake.set()
            self.last_seq = None
            await asyncio.sleep(1)

    def sample_activity(self,action):
        """A long skill can outlive several decision ticks. Record observations independently."""
        wm=self.wm
        if wm.mem.get("goal")!="auto" or not wm.me.get("pos") or not wm.fresh("self"):
            return
        if self.sample_tick is not None and 0<=wm.tick-self.sample_tick<300:
            return
        data=dict(surface=wm.surface,pos=wm.pos,mode=wm.mode,hp=wm.me.get("health"),
                  paused=bool(wm.mem.get("paused")),queue=dict(wm.queued))
        if action:
            data["doing"]=action.name
            if action.name=="mine" and (item:=action.expect.get("item")) and wm.fresh("inv"):
                data["mining"]=[item,wm.stock[item]]
        self.store.commit(wm.tick,"activity",data)
        self.sample_tick=wm.tick

    async def reflex(self):
        slow = radar = 0
        while True:
            self.wake.clear()
            if command := read_request(self.store.folder):
                self.wm.mem["paused"] = command == "pause"
                self.checkpoint("local_"+command)
            now = time.monotonic()
            try:
                if now >= slow:
                    if now >= radar:
                        await self.perception.refresh(*FULL)
                        radar = now + self.loops["radar_s"]
                    else:
                        await self.perception.refresh()
                    if self.wm.mem.get("corpse"):
                        from faiThink.reflex.rescue import observe_ambush
                        observe_ambush(self.wm)
                    slow = now + self.loops["view_s"]
                else:
                    await self.perception.refresh("self", "inv")
                if self.wm.players:
                    self.wm.mem["shared"] = True
                if not self.ready:
                    await self.perception.start()
                    self.ready = True
                action = self.executor.active
                self.sample_activity(action)
                if (action and action.name=="walk_to" and self.expired_walk()):
                    await self.executor.cancel("死亡后停止上一条步行指令")
                    continue
                if (action and action.name == "shoot" and
                        self.wm.me.get("health", 0) < self.wm.cfg["reflex"]["caution_hp"]
                        * self.wm.me.get("max_health", 1)):
                    await self.executor.cancel("生命值过低")
                if action and action.project not in ("reflex", "start") and (not self.wm.alive or
                       (self.wm.mem.get("paused") and action.project != "chat") or emergency(self.wm)):
                    # Stopping on a bend can leave the character within
                    # the train envelope for the entire command round trip.
                    from faiThink.skills.rail_safety import crossing_exit
                    if self.wm.mem.get("paused") or not crossing_exit(self.wm,action):
                        await self.executor.cancel("危险或暂停")
                elif action and action.name=="walk_to" and not self.executor.interrupted:
                    from faiThink.planners.waypoints import confined
                    if confined(self.wm,action,self.executor.walk_trace):
                        self.executor.blocked_walk=action
                        await self.executor.cancel("步行局限在同一小片区域且持续无法接近目标，改选落脚点")
            except (OSError, TimeoutError):
                self.ready = False
            try:
                await asyncio.wait_for(self.wake.wait(), self.loops["self_s"])
            except TimeoutError:
                pass

    def expired_walk(self):
        """Even a reflex retreat belongs only to the life that requested it."""
        wm=self.wm
        sent=(wm.mem.get("pending") or {}).get("tick")
        deaths=wm.mem.get("deaths",())
        return not self.executor.interrupted and (not wm.alive or
                bool(deaths and sent is not None and deaths[-1]>=sent))

    def stalled_streams(self, now):
        """A live position stream can mask a stopped inventory or terrain exporter."""
        wm = self.wm
        if (not self.ready or self.args.attach or wm.mem.get("paused") or not wm.alive
                or wm.mode == "blind" or wm.status.get("net_state") != 7):
            return ()
        # Require both server progress and a long wall-clock gap. No reconnect
        # while the map is paused or the local replay has just caught up.
        return tuple(k for k in ("view", "inv", "self", "world", "research")
                     if wm.tick - wm.frames.get(k, {}).get("t", wm.tick) >= 1800
                     and now - wm.changed.get(k, now) >= 30)

    def replay_blocked(self,now):
        """Fresh but consistently late replay frames cannot authorize work.
        Rejoin only if the live map advanced and the player is doing nothing."""
        wm=self.wm
        director=getattr(self.planner,"director",None)
        if (not director or director.stopped or director.in_flight or self.args.attach or not self.ready
                or wm.mem.get("goal")!="auto" or wm.mem.get("shared") or wm.players or wm.mem.get("paused")
                or not wm.alive or wm.mem.get("decision_stop") or wm.status.get("net_state")!=7
                or self.executor.active or wm.mem.get("pending") or wm.queued or wm.me.get("cursor")
                or wm.me.get("walking") or wm.me.get("driving") or wm.local.get("sortie")
                or wm.me.get("remote_view") or wm.lag<2*wm.cfg["reflex"]["lag_caution_ticks"]):
            self.behind=None
            return False
        if self.behind is None or wm.tick<self.behind[0]:
            self.behind=(wm.tick,now,wm.lag)
            return False
        tick,since,lag=self.behind
        if wm.mem.get("last_verified_tick",-1)>tick or lag-wm.lag>60:
            self.behind=(wm.tick,now,wm.lag)
            return False
        return wm.tick-tick>=1200 and now-since>=20

    async def watchdog(self):
        blind_since = None
        retry_at = 0
        while True:
            await asyncio.sleep(self.loops["watchdog_s"])
            if not self.ready and not self.args.attach:
                if not await asyncio.to_thread(self.client.watchdog.ok):
                    self.last_seq = None
            cfg = self.wm.cfg["reflex"]
            now = time.monotonic()
            if self.wm.mem.get("decision_stop"):
                continue
            if self.replay_blocked(now) and now>=retry_at:
                self.behind=None
                if self.lag_resets>=2:
                    LOG.warning("重新同步后仍无法取得及时画面，保存退出")
                    self.cancel.set()
                    return
                self.lag_resets+=1
                self.checkpoint("idle_lag_resync")
                self.ready=False
                await self.client.send("resync","resync",{},10)
                retry_at=now+40
                blind_since=None
                continue
            if (now >= retry_at and not self.executor.active and (stale := self.stalled_streams(now))):
                self.store.commit(self.wm.tick, "stream_stalled", dict(kinds=stale), self.wm.mem)
                self.ready = False
                await self.client.send("resync", "resync", {}, 10)
                retry_at = now + cfg["resync_s"]
                continue
            # A steady lag between the blind and hard-resync thresholds also
            # blocks all work. Give a transient delay time to drain first.
            if self.wm.mode=="blind":
                blind_since = blind_since or time.monotonic()
                delay = cfg["resync_s"] if self.wm.lag<cfg["lag_resync_ticks"] else self.loops["watchdog_s"]
                if time.monotonic()-blind_since >= delay and not self.executor.active:
                    self.checkpoint("resync_requested")
                    await self.client.send("resync", "resync", {}, 10)
                    self.ready = False
                    blind_since = None
            else:
                blind_since = None

    async def next_step(self):
        wm = self.wm
        if self.args.goal in ("auto", "brain"):
            from faiThink.plan.milestones import finish_campaign
            from faiThink.plan.progress import monitor
            if finish_campaign(wm, self.store):
                return
            monitor(wm, self.store)
        if wm.me.get("controller") == "cutscene":
            return Step("skip_cutscene", {}, dict(kind="controller", value="character"), "start", "跳过开场")
        if "spawn_tick" not in wm.mem and wm.alive:
            wm.mem["spawn_tick"] = wm.me["t"]
            if not wm.registry.projects:
                wm.local["base"] = wm.pos
        if wm.frames.get("inv", {}).get("t", 0) < wm.mem.get("spawn_tick", 0):
            return None
        if not wm.alive or wm.mode == "blind":
            return None
        wm.registry.measure_visible(wm)
        if step := emergency(wm):
            return step
        if self.args.goal == "brain":
            return await self.planner.next_step()
        if not wm.mem.get("paused") and wm.mem.get("corpse"):
            from faiThink.reflex.rescue import original_pack,prepare_trip
            original_pack(wm)
            if step:=prepare_trip(wm):
                return step
        if not wm.mem.get("paused") and (step := recovery(wm)):
            return step
        if not wm.mem.get("paused") and (step := passage(wm)):
            return step
        if self.args.goal == "furnaces":
            from faiThink.tests.ingame.furnaces import propose
            return propose(wm)
        return await self.planner.next_step()

    def record_action(self, step, verified):
        if self.planner and (director:=getattr(self.planner,"director",None)):
            director.receipt(step,verified)
        if verified and self.planner and self.args.goal=="auto":
            self.planner.scheduler.completed(step)
            self.wm.mem["last_verified_tick"]=self.wm.tick
            self.lag_resets=0
            self.behind=None
        # Refuelling may include a long walk and several withdrawals. None of these
        # advances the blocked project. Failed attempts are not progress either.
        if (not verified or step.name in ("fuel", "walk_to", "chat")
                or (step.name in ("take", "mine") and step.args.get("item")=="coal")
                or self.wm.mem.get("active_job",{}).get("name") in ("fuel","top-up","critical-steam")):
            return
        self.idle_since = None

    def waiting(self):
        wm = self.wm
        if wm.mem.get("paused") or not wm.alive or wm.mode=="blind":
            self.idle_since = None
            return
        if self.idle_since is None:
            self.idle_since = wm.tick
        if wm.research_since is not None:
            self.idle_since = max(self.idle_since, wm.research_since)
        if wm.queued:
            item,n = next(iter(wm.queued.items()))
            wm.mem["waiting"] = f"手工制作 {item} × {n}"
            return
        elapsed = max(0,(wm.tick-self.idle_since)//60)
        if not wm.mem.get("waiting"):
            if missing := wm.mem.get("shortage"):
                item,n = next(iter(missing.items()))
                wm.mem["waiting"] = f"等待 {item} × {n}，检查供料"
            elif wm.mem.get("blocker"):
                wm.mem["waiting"] = "工位受阻 · " + str(wm.mem["blocker"])[:90]
            elif wm.research_stalled:
                wm.mem["waiting"] = "科研进度停滞，检查实验室供电和科技包"
            elif wm.research.get("current"):
                lab = wm.registry.projects.get("lab-1", {})
                machine = wm.at(lab["lab"], "lab") if lab.get("lab") and not wm.mem.get("factory_bus") else None
                if (machine and machine.get("status") == "missing_science_packs"
                        and "M1.6" not in wm.mem["finished"]):
                    wm.mem["waiting"] = "实验室缺红瓶，等待供瓶"
                else:
                    progress = round(100 * (wm.research.get("progress") or 0))
                    wm.mem["waiting"] = f"科研 {wm.research['current']} · {progress}%"
            else:
                wm.mem["waiting"] = "检查生产和下一项任务"
        if elapsed>=30:
            wm.mem["waiting"] += f" · {elapsed} 秒"
            last = wm.mem.get("idle_check", -3600)
            if wm.tick-last>=3600:
                wm.mem["idle_check"]=wm.tick
                self.store.commit(wm.tick,"idle",dict(job=wm.mem.get("active_job",{}).get("name"),
                    reason=wm.mem["waiting"],since=self.idle_since,shortage=wm.mem.get("shortage")))
                self.wake.set()

    async def work(self):
        wm = self.wm
        while not self.cancel.is_set() and not wm.mem.get("goal_complete"):
            if self.args.until in wm.mem["finished"]:
                break
            stop = self.store.folder / "stop.request"
            if stop.is_file():
                # On Windows an external control process can still hold the
                # request open for a few milliseconds after its creation.
                for attempt in range(10):
                    try:
                        stop.unlink(missing_ok=True)
                        break
                    except PermissionError:
                        await asyncio.sleep(.1)
                else:
                    LOG.warning("停止请求仍被其他进程占用，检查点已保留")
                break
            if self.until and time.monotonic() >= self.until:
                break
            if self.args.max_actions and wm.counters["actions"] >= self.args.max_actions:
                break
            if time.monotonic() - self.last_summary > 15:
                self.checkpoint("snapshot")
            if not self.ready:
                await asyncio.sleep(1)
                continue
            try:
                await self.perception.refresh()
                if wm.mem.get("decision_stop"):
                    director=getattr(self.planner,"director",None)
                    if not director or not await director.resume():
                        LOG.warning("DeepSeek 尚未重新下达任务，保持停服")
                        break
                    continue
                if wm.mem.get("pending"):
                    if not await self.executor.recover():
                        await asyncio.sleep(1)
                    continue
                if wm.mem.get("blocker") and "工位被占用" in wm.mem["blocker"]:
                    self.executor.reconcile_placement()
                try:
                    wm.mem.pop("waiting", None)
                    step = await self.next_step()
                except InterruptedError:
                    # A survey yielded for a live threat, pause, or disconnect.
                    # No plan was installed. Take a new observation immediately.
                    continue
                except ValueError as exc:
                    # Some one-shot scenarios do not have multiple jobs to defer.
                    # Leave the watchdog, perception and emergency actions alive.
                    if wm.mem.get("blocker") != str(exc):
                        self.store.commit(wm.tick, "blocked", dict(reason=str(exc)))
                        LOG.warning("规划暂停 %s", exc)
                    wm.mem["blocker"] = str(exc)
                    await asyncio.sleep(self.loops["idle_s"])
                    continue
                if self.planner and (director:=getattr(self.planner,"director",None)) and director.stopped:
                    break
                if self.args.goal == "brain" and self.planner.stopped:
                    break
                if wm.mem.get("goal_complete") or self.args.until in wm.mem["finished"]:
                    break
                if not step:
                    self.waiting()
                    await asyncio.sleep(self.loops["idle_s"])
                    continue
                before = wm.counters["actions"]
                wm.mem.pop("waiting",None)
                ok = await self.executor.execute(step)
                if wm.counters["actions"]>before:
                    self.record_action(step, ok)
                if not ok:
                    await asyncio.sleep(wm.cfg["executor"]["retry_delay_s"])
                elif wm.counters["actions"]==before:
                    if self.planner and self.args.goal=="auto":
                        self.planner.scheduler.skipped(step)
                    self.waiting()
                    # An already-observed proposal performs no I/O in the game.
                    # Wait for new frames instead of spinning on loopback sockets.
                    await asyncio.sleep(self.loops["idle_s"])
            except (OSError, TimeoutError) as exc:
                LOG.warning("连接中断 %s", exc)
                self.ready = False

    async def session(self):
        self.wm.registry.import_confirmations(self.store)
        if self.args.goal=="auto" and not self.wm.mem.get("shared"):
            self.wm.registry.recover_units(self.store,self.wm.tick)
        # Older snapshots persisted this transient foreman response indefinitely.
        if self.wm.mem.get("blocker") == "请复查列出的未覆盖地块和观测冲突点。":
            self.wm.mem.pop("blocker")
        if self.args.goal=="auto":
            from faiThink.planners.threats import recover_incidents
            recover_incidents(self.wm,self.store)
            from faiThink.plan.field_repair import recover_losses
            recover_losses(self.wm,self.store)
            restore_death_record(self.wm.mem, self.store)
        self.executor.reconcile_placement()
        from faiThink.skills.landing import reconcile
        reconcile(self.wm,self.store)
        from faiThink.skills.launch import reconcile_starter
        for project in self.wm.registry.projects.values():
            reconcile_starter(self.wm, project, self.store)
        if self.args.goal == "brain":
            from faiBrain.agent import Brain
            self.planner = Brain(self.wm, self.store, self.args, self.executor)
        elif self.args.goal != "furnaces":
            from faiThink.plan.campaign import Campaign
            self.planner = Campaign(self.wm, self.store, self.args)
        self.wm.mem["shared"] = self.wm.mem.get("shared") or bool(self.wm.players)
        if self.wm.mem.get("goal") != self.args.goal:
            self.wm.mem.update(goal=self.args.goal, goal_complete=False)
            self.wm.mem.pop("blocker", None)
            self.wm.mem.pop("blocked_job", None)
        self.checkpoint("start")
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(fn()) for fn in (self.events, self.reflex, self.watchdog)]
            if self.planner:
                tasks.append(group.create_task(self.planner.background()))
            await self.work()
            for task in tasks:
                task.cancel()

    async def restore_checkpoint(self):
        """Reload the last atomic commit. Reconcile any pending action before proposing another."""
        from faiThink.core.blackboard import World
        previous = await self.client.ensure_running(self.args.attach)
        state = self.store.load()
        if self.wm.mem.get("paused"):
            state["paused"] = True
        if state.get("pending"):
            await self.client.cancel()
        wm = World(self.wm.cfg, state)
        wm.counters = self.wm.counters
        self.perception.wm = wm
        try:
            await self.perception.start(timeout=20)
        except TimeoutError:
            # During checkpoint recovery the normal watchdog is not running.
            # Distinguish a frozen reader from a slow but advancing catch-up.
            current = await self.client.status()
            if (previous.get("mirror_tick") and current.get("net_state") == 7
                    and previous["mirror_tick"] == current.get("mirror_tick")
                    and (current.get("server_tick") or 0) > (previous.get("server_tick") or 0)):
                await self.client.send("resync", "resync", {}, 10)
            raise
        self.wm = wm
        self.executor = Executor(self.client, self.perception, self.store)
        self.ready = True
        self.idle_since = None
        self.store.commit(wm.tick, "memory_recovered", dict(pending=bool(state.get("pending"))))

    async def run(self):
        # A transient allocation failure may surface in any member of the
        # TaskGroup. Never write partially updated memory over the last intent.
        import gc
        delay = 2
        try:
            while not self.cancel.is_set():
                try:
                    if self.recovering:
                        if self.until and time.monotonic() >= self.until:
                            return
                        if (self.store.folder / "stop.request").is_file():
                            (self.store.folder / "stop.request").unlink(missing_ok=True)
                            return
                        try:
                            await self.restore_checkpoint()
                        except (OSError, TimeoutError):
                            await asyncio.sleep(delay)
                            continue
                        self.recovering = False
                    await self.session()
                    return
                except (MemoryError, ExceptionGroup) as exc:
                    if isinstance(exc, ExceptionGroup) and exc.split(MemoryError)[1] is not None:
                        raise
                    self.recovering = True
                    self.ready = False
                    self.planner = None
                gc.collect()
                LOG.warning("内存分配失败，%s 秒后从已提交的检查点恢复", delay)
                await asyncio.sleep(delay)
                delay = min(20, delay * 2)
        finally:
            if not self.recovering:
                await self.finish()

    async def finish(self):
        if self.executor.active or self.wm.mem.get("pending"):
            try:
                await self.executor.cancel("退出")
            except OSError:
                pass
        self.checkpoint("stop")
        LOG.info("停止 %s", self.wm.counters)
