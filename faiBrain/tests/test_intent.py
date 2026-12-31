import asyncio
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from faiBrain.intent import IntentRunner
from faiThink.main import Perception, Store, World, settings
from faiThink.exec.executor import Executor, Receipt, Step
from faiThink.skills.base import craft


def action(step):
    return dict(name=step.name, args=step.args, expect=step.expect)


class IntentTests(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.me = dict(surface="nauvis", controller="character", health=250,
                       max_health=250, connected=True, pos=[0, 0])
        self.slots = [[1, "stone", 50]]
        self.view = dict(surface="nauvis", entities=[dict(name="lab", pos=[4, 3], unit=9)],
                         resources=[dict(name="coal", tiles=[[5, 0, 12]], count=1, amount=12)])
        self.now = 0
        self.restart()
        self.walk = Step("walk_to", dict(x=5, y=0), dict(kind="near", pos=[5, 0], tol=1))
        self.craft = craft(self.wm, "stone-furnace", 5, "brain", "test")

    def restart(self):
        self.store = Store(self.folder)
        self.addCleanup(self.store.db.close)
        self.wm = World(settings(), self.store.load())
        frames = dict(self=self.me, inv=dict(main=dict(size=80, free=78, slots=self.slots)),
                      view=self.view)
        for k, v in frames.items():
            v.update(k=k, t=120)
        self.wm.observe(dict(server_tick=120, mirror_tick=120, lag=0, mirror_alive=True,
                             net_state="InGame"), frames)
        client = AsyncMock()
        client.cancel.return_value = Receipt(True, {}, None, 120, 0)
        perception = Perception(client, self.wm)
        perception.refresh = AsyncMock()
        self.executor = Executor(client, perception, self.store)
        self.executor.execute = AsyncMock(return_value=True)
        self.runner = IntentRunner(self.executor, clock=lambda: self.now)

    async def one(self, tool, status, **params):
        before = self.store.recent("brain_result", 100)
        result = await self.runner.call(tool, **params)
        self.assertEqual(result["status"], status, result)
        self.assertIsNone(await self.runner.resume())
        after = self.store.recent("brain_result", 100)
        self.assertEqual(len(after), len(before) + 1)
        self.assertEqual([r for r in after if r["id"] == result["id"]], [result])
        self.assertNotIn("brain_intent", self.store.load())
        return result

    async def test_look(self):
        data = (await self.one("look", "done"))["changed"]
        self.assertEqual(data["self"]["pos"], [0, 0])
        self.assertEqual(data["inventory"]["stone"], 50)
        self.assertEqual(data["resources"]["coal"]["pos"], [5, 0])
        self.assertEqual(data["buildings"][0]["unit"], 9)
        self.executor.execute.assert_not_called()

    async def test_none_not_done_sync_or_async(self):
        with patch("faiBrain.intent.get_items", return_value=None):
            r = await self.one("get_items", "failed", items={"stone": 60})
            self.assertIn("stone", r["cause"])
        with patch("faiBrain.intent.get_items", AsyncMock(return_value=None)):
            await self.one("get_items", "failed", items={"coal": 10})
        self.executor.execute.assert_not_called()

    async def test_parameters_and_missing_materials(self):
        for steps in ([], [action(self.walk)] * 13, [action(self.walk), {"name": "mine"}]):
            await self.one("actions", "failed", steps=steps)
        for items in ({}, {"stone": -1}, {"stone": True}, {"unknown-item": 1}):
            await self.one("get_items", "failed", items=items)
        self.slots.clear()
        for tool, params in (("actions", dict(steps=[action(self.craft)])),
                             ("get_items", dict(items={"stone-furnace": 5}, allow_gather=False))):
            r = await self.one(tool, "failed", **params)
            self.assertIn("stone", r["cause"])
        self.executor.execute.assert_not_called()

    async def test_permissions(self):
        await self.one("get_items", "failed", items={"stone-furnace": 5}, allow_craft=False)
        await self.one("get_items", "failed", items={"coal": 1}, allow_gather=False)
        self.executor.execute.assert_not_called()

    async def test_observed_items_only(self):
        def execute(step):
            self.assertEqual(step.args["count"], 5)
            self.slots.append([2, "stone-furnace", 5])
            return True
        self.executor.execute.side_effect = execute
        r = await self.one("get_items", "done", items={"stone": 20, "stone-furnace": 5})
        self.assertEqual(r["metric"]["stone-furnace"], [0, 5])
        self.executor.execute.assert_awaited_once()

    async def test_queued_then_delivered(self):
        def refresh():
            if self.wm.queued["stone-furnace"]:
                if self.now:
                    self.me["crafting_queue"] = []
                    self.slots.append([2, "stone-furnace", 5])
                self.now += 100
        def enqueue(step):
            self.me["crafting_queue"] = [["stone-furnace", 5]]
            return True
        self.executor.perception.refresh.side_effect = refresh
        self.executor.execute.side_effect = enqueue
        r = await self.one("actions", "done", steps=[action(self.craft)])
        self.assertEqual(r["metric"]["steps"], [0, 1])
        self.assertEqual(self.wm.stock["stone-furnace"], 5)
        self.executor.execute.assert_awaited_once()

    async def test_no_progress_from_walking_or_receipt(self):
        def walk(step):
            self.me["pos"] = [3, 0]
            self.now += 45
            return True
        self.executor.execute.side_effect = walk
        with patch("faiBrain.intent.get_items", return_value=self.walk):
            r = await self.one("get_items", "failed", items={"coal": 10})
        self.assertIn("90", r["cause"])
        self.assertEqual(self.executor.execute.await_count, 2)

    async def test_timeout_even_while_waiting(self):
        self.me["crafting_queue"] = [["stone-furnace", 5]]
        self.executor.perception.refresh.side_effect = lambda: setattr(self, "now", self.now + 500)
        await self.one("get_items", "timeout", items={"stone-furnace": 5})
        self.executor.execute.assert_not_called()

    async def test_hung_action_and_deadline(self):
        async def hung(step):
            await asyncio.Event().wait()
        self.executor.execute.side_effect = hung
        self.runner.limit_s = 0.03
        await self.one("actions", "timeout", steps=[action(self.walk)])
        self.runner.limit_s = 900
        self.runner.no_progress_s = 0.03
        r = await self.one("actions", "failed", steps=[action(self.walk)])
        self.assertIn("进展", r["cause"])

    async def test_no_concurrent_dispatch(self):
        async def move(step):
            result = await self.runner.call("get_items", items={"wood": 1})
            self.assertEqual(result["status"], "failed")
            self.assertIsNone(await self.runner.resume())
            self.me["pos"] = [5, 0]
            return True
        self.executor.execute.side_effect = move
        result = await self.runner.call("actions", steps=[action(self.walk)])
        self.assertEqual(result["status"], "done")
        rows = self.store.recent("brain_result", 5)
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({r["id"] for r in rows}), 2)
        self.executor.execute.assert_awaited_once()

    async def test_lost_receipt_does_not_repeat_or_skip_a_step(self):
        def execute(step):
            if step.name == "walk_to":
                self.me["pos"] = [5, 0]
                self.wm.mem["pending"] = dict(step=asdict(step), surface="nauvis", deaths=0,
                                              tick=110, after=115)
                return False
            self.slots.append([2, "stone-furnace", 5])
            return True
        self.executor.execute.side_effect = execute
        r = await self.one("actions", "done", steps=[action(self.walk), action(self.craft)])
        self.assertEqual(r["metric"]["steps"], [0, 2])
        self.assertEqual(self.executor.execute.await_count, 2)

    async def test_disconnect_after_dispatch(self):
        def disconnect(step):
            self.wm.mem["pending"] = dict(step=asdict(step), surface="nauvis", deaths=0,
                                          tick=110, after=115)
            self.slots.append([2, "stone-furnace", 5])
            raise ConnectionError("等待游戏连接与镜像")
        self.executor.execute.side_effect = disconnect
        await self.one("get_items", "done", items={"stone-furnace": 5})
        self.assertNotIn("pending", self.store.load())
        self.executor.execute.assert_awaited_once()

    async def test_unreachable_duplicate_failures(self):
        def blocked(step):
            self.wm.mem["failures"][step.key] = dict(failure="unreachable")
            return False
        self.executor.execute.side_effect = blocked
        for items in ({"stone": 70, "wood": 1}, {"wood": 1, "stone": 70}):
            r = await self.one("get_items", "failed", items=items)
            self.assertIn("地形", r["cause"])
        self.restart()
        r = await self.one("get_items", "failed", items={"stone": 70, "wood": 1})
        self.assertIn("两次", r["cause"])
        self.executor.execute.assert_not_called()
        await self.one("get_items", "done", items={"stone": 50})

    async def test_exception_and_cancel(self):
        self.executor.execute.side_effect = RuntimeError("offline")
        r = await self.one("actions", "failed", steps=[action(self.walk)])
        self.assertIn("offline", r["cause"])
        self.executor.execute.side_effect = asyncio.CancelledError
        await self.one("actions", "interrupted", steps=[action(self.walk)])
        self.executor.perception.refresh.side_effect = RuntimeError("read error")
        await self.one("look", "failed")

    async def test_reflex_resumes_with_new_observation(self):
        events = []
        def refresh():
            events.append("read")
        def execute(step):
            events.append(step.name)
            self.executor.interrupted = False
            if len(events) == 2:
                self.me["health"] = 135
                self.slots.append([2, "raw-fish", 1])
                self.executor.interrupted = True
                return False
            if step.project == "reflex":
                self.me["health"] = 215
                self.slots.pop()
            else:
                self.me["pos"] = [5, 0]
            return True
        self.executor.perception.refresh.side_effect = refresh
        self.executor.execute.side_effect = execute
        r = await self.one("actions", "done", steps=[action(self.walk)])
        self.assertEqual(r["reflexes"], 1)
        self.assertEqual(events[:6], ["read", "walk_to", "read", "use_capsule", "read", "walk_to"])

    async def test_crash_with_pending_recover_once(self):
        class ProcessExit(BaseException):
            pass

        def crash(step):
            self.wm.mem["pending"] = dict(step=asdict(step), surface="nauvis", deaths=0,
                                          tick=110, after=115)
            self.executor.log("intent", self.wm.mem["pending"])
            raise ProcessExit

        self.executor.execute.side_effect = crash
        with self.assertRaises(ProcessExit):
            await self.runner.call("actions", steps=[action(self.craft)])
        call_id = self.store.load()["brain_intent"]["id"]
        self.assertEqual(self.store.recent("brain_result", 2), [])
        self.slots.append([2, "stone-furnace", 5])
        self.restart()
        result = await self.runner.resume()
        self.assertEqual((result["id"], result["status"]), (call_id, "done"))
        self.executor.execute.assert_not_called()
        self.assertNotIn("pending", self.store.load())
        self.restart()
        self.assertIsNone(await self.runner.resume())
        self.assertEqual(self.store.recent("brain_result", 2), [result])
