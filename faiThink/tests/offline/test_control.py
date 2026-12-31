import asyncio
import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from faiThink.core.session import control_lease
from faiThink.control import read_request, request
from faiThink.core.store import Store, atomic_json, save_base, save_dir
from faiThink.exec.executor import Executor, observed
from faiThink.io.faido import Receipt
from faiThink.plan.scheduler import Job, Scheduler
from faiThink.planners.defense import ready_magazines
from faiThink.reflex.reflex import emergency, recovery
from faiThink.skills.base import Step, place, part
from faiThink.social.ownership import check
from faiThink.tests.offline.helpers import world


class FakePerception:
    def __init__(self, wm):
        self.wm = wm
        self.counter = 0

    async def refresh(self, *args):
        self.counter += 1
        w = self.wm
        t = w.tick + 10
        w.observe({**w.status, "server_tick": t, "mirror_tick": t},
                  {k: dict(v, t=t) for k, v in w.frames.items()})


class Control(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = Store(self.root)
        self.addCleanup(self.store.__exit__)
        self.w = world("red")
        self.w.cfg["executor"]["verify_s"] = 0.001

    def test_single_writer(self):
        with control_lease(2100, self.root):
            with self.assertRaises(RuntimeError):
                with control_lease(2100, self.root):
                    self.fail("second writer")
            with control_lease(2101, self.root):
                pass
        with control_lease(2100, self.root):
            pass

    def test_offline_status_and_controls(self):
        server = dict(host="127.0.0.1", port=34222, name="Local")
        path = save_dir(server, 10, root=self.root)
        def control(command):
            return request(server, None, command, self.root)
        with Store(path) as store:
            store.commit(10, "intent", {"step": {"reason": "尝试采矿"}}, dict(tick=10, paused=False))
            before = control("status")
            self.assertEqual(before["latest_action"], "尝试采矿")
            self.assertIsNone(read_request(path))
            for name in ("pause","resume"):
                self.assertEqual(control(name)["requested"], name)
                self.assertEqual(read_request(path), name)
                self.assertIsNone(read_request(path))
            self.assertEqual(control("stop")["requested"], "stop")
            self.assertTrue((path/"stop.request").is_file())
            self.assertEqual(control("status"), before)
            store.commit(11, "stop", {}, dict(tick=11))
            self.assertNotIn("requested", control("stop"))

    def test_control_cannot_escape_slot(self):
        server = dict(host="127.0.0.1", port=34222, name="Local")
        for slot in ("..", "../a", r"a\b", "."):
            with self.assertRaises(ValueError):
                request(server, slot, "stop", self.root)
        base = save_base(server, root=self.root)
        base.mkdir(parents=True)
        atomic_json(base/"latest.json", {"dir":"../different"})
        with self.assertRaises(ValueError):
            request(server, None, "pause", self.root)
        self.assertFalse(list(self.root.rglob("*.request")))

    def test_recovery_cancellation_yields_and_reprices_after_progress(self):
        from faiThink.reflex.reflex import recovery_failure
        w=world("respawn")
        c=w.mem["corpse"]=dict(surface=w.surface,pos=[-81.56,-31.37],tick=w.tick-500)
        step=recovery(w)
        for seconds in (3,10,30,30):
            recovery_failure(w,step,"interrupted")
            self.assertEqual(c["route"]["retry"],w.tick+seconds*60)
            self.assertIsNone(recovery(w))
            w.frames["self"]["t"]+=seconds*60
        w.me["pos"]=c["pos"]
        recovery_failure(w,step,"blocked")
        self.assertEqual(c["route"]["count"],1)

    def test_one_corpse_only(self):
        w = world("respawn")
        w.mem["corpse"] = dict(surface=w.surface, pos=[-81.56, -31.37], tick=w.tick-500)
        step = recovery(w)
        self.assertEqual(step.name, "pickup")
        self.assertIsNone(check(w, step))
        w.mem["shared"] = True
        self.assertIsNone(recovery(w))
        self.assertIsNotNone(check(w, step))
        w.mem["shared"] = False
        w.view["entities"].append(dict(w.find(step.args["entity"]), pos=[-81.0,-33.0]))
        self.assertIsNone(recovery(w))
        self.assertIsNotNone(check(w, step))

    def test_escape_and_supply(self):
        w = world("defended")
        s = ready_magazines(w, "defense")
        self.assertEqual(s.name, "move_items")
        self.assertEqual(s.args["count"], 20)
        w.view["enemies"] = [["small-biter", "unit", w.pos[0]+3, w.pos[1], 15]]
        a = emergency(w)
        self.assertEqual(a.name, "shoot")
        self.assertIsNone(check(w, a))
        a.args["target"] = w.pos
        self.assertIsNotNone(check(w, a))
        w.me["health"] = 30
        self.assertEqual(emergency(w).name, "walk_to")
        w.status["server_tick"] += 1000
        self.assertIsNone(emergency(w))

    def test_route_to_dense_mall(self):
        from faiThink.skills.base import transfer, approach
        import math
        w = world("green")
        box = w.at([-27.5,21.5])
        take = transfer(w, "take", box, "transport-belt", 300, "green", "collect")
        step = approach(w, take)
        self.assertEqual(step.name,"walk_to")
        self.assertEqual(step.project,"green")
        self.assertEqual(w.tile(step.expect["pos"]), ".")
        self.assertLess(math.dist(step.expect["pos"],box["pos"]), math.dist(w.pos,box["pos"]))
        w.me["pos"] = [-21.68,24.33]
        w.me["reach"] = 10
        self.assertIs(approach(w,take),take)
        w.me.pop("reach")
        step = approach(w,take)
        self.assertEqual(step.name, "walk_to")
        self.assertFalse(observed(w,step))
        self.assertLessEqual(math.dist(step.expect["pos"],box["pos"]),4.5)
        w.me["pos"] = [-26.5,23.5]
        self.assertIs(approach(w,take),take)

    def test_no_zero_progress_on_edge_of_reach(self):
        from faiThink.skills.base import transfer, approach
        w = world("green")
        box = w.at([-27.5,21.5])
        step = transfer(w,"take",box,"transport-belt",50,"green","collect")
        w.me.update(pos=[-23.2,28.8],reach=10)
        st = approach(w,step)
        self.assertFalse(observed(w,st))
        self.assertIn(st.name,("walk_to","take"))

    async def test_scheduler_distance_and_priority(self):
        w = self.w
        scheduler = Scheduler(w, self.store)
        def job(name, priority, point):
            return Job(name, priority, lambda: Step("walk_to", {}, {}, name), point)
        near = job("near", 100, w.pos)
        far = job("far", 100, [95,95])
        important = job("important", 200, [96,96])
        self.assertEqual((await scheduler.choose([far, near])).project, "near")
        self.assertEqual((await scheduler.choose([near, far, important])).project, "important")
        scheduler.defer("important", "test", 500)
        self.assertEqual((await scheduler.choose([important, near])).project, "near")
        w.mem["failures"]["near:walk_to::"] = dict(count=4, tick=w.tick)
        self.assertEqual((await scheduler.choose([near, far])).project, "far")

    async def test_resume_without_resend(self):
        w = self.w
        row = next(e for e in w.view["entities"] if e["type"]=="lab")
        s = place(part(row["name"], *row["pos"]), "lab", "test")
        w.mem["pending"] = dict(tick=w.tick-1, surface=w.surface, step=dataclasses.asdict(s))
        executor = Executor(None, FakePerception(w), self.store)
        self.assertTrue(await executor.recover())
        self.assertTrue(w.registry.owns(w.surface, row))
        self.assertTrue(await executor.execute(s))
        self.assertFalse(self.store.recent("intent", 10))
        self.assertEqual(self.store.recent("result", 1)[0]["recovered"], True)
        self.assertNotIn("pending", self.store.load())

    async def test_late_placement_after_cancel_requires_private_exact_intent(self):
        w = self.w
        row = next(e for e in w.view["entities"] if e["type"]=="lab")
        d = part(row["name"], *row["pos"])
        p = w.registry.register("late", w.surface, w.tick-10, "test", [d])
        s = place(d, p["id"], "test")
        ex = Executor(None, FakePerception(w), self.store)
        ex.log("intent", dict(tick=w.tick-5, surface=w.surface, deaths=len(w.mem["deaths"]),
                              step=dataclasses.asdict(s)))
        ex.log("intent", dict(control=["cancel"]))
        ex.log("result", dict(control="cancel", verified=True))
        ex.log("result", dict(sent_tick=w.tick-5, key=s.key, verified=False,
                              failure="interrupted", receipt={"error":"timeout awaiting daemon"}))
        w.mem["shared"] = True
        ex.reconcile_placement()
        self.assertFalse(w.registry.owns(w.surface, row))
        w.mem["shared"] = False
        d["x"] += 1
        ex.reconcile_placement()
        self.assertFalse(w.registry.owns(w.surface, row))
        d["x"] -= 1
        ex.reconcile_placement()
        self.assertTrue(w.registry.owns(w.surface, row))
        ex.reconcile_placement()
        self.assertEqual(sum(bool(r.get("recovered")) for r in self.store.recent("result", 5)),1)

    async def test_ack_without_change_is_failure(self):
        w = self.w
        store = self.store
        class FakeClient:
            async def send(self, *args):
                self.persisted = bool(store.load()["pending"])
                return Receipt(True, {"taken": {}}, None, None, 0.001)
        client = FakeClient()
        s = Step("mine", {"target": "stone", "count": 1},
                 dict(kind="stock", item="stone", before=w.stock["stone"], delta=1), "test")
        self.assertFalse(await Executor(client, FakePerception(w), store).execute(s))
        self.assertTrue(client.persisted)
        self.assertFalse(store.recent("result", 1)[0]["verified"])

    async def test_transfer_waits_for_view(self):
        w = self.w
        p = FakePerception(w)
        async def lagged(*args):
            view = w.frames["view"]
            await p.refresh()
            if p.counter < 3:
                w.frames["view"] = view
        ex = Executor(None, p, self.store)
        ex.perception = type("Lagged", (), {"refresh": lagged})()
        ex.wm = w
        step = Step("take", {}, dict(kind="stock", item="wood", before=-1, delta=1))
        self.assertTrue(await ex._verify(step, w.tick, float("inf")))
        self.assertGreaterEqual(p.counter, 3)
