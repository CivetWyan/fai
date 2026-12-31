"""B1-3c: action contracts from model arguments through executor readback.

Only the daemon is simulated. A click's receipt and the subsequent visible
frames are separate inputs, so identity mismatches cannot silently pass.
"""
import asyncio
from itertools import count
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from faiBrain.intent import IntentRunner
from faiBrain.prompt import BadFormat, actions
from faiThink.core.blackboard import World
from faiThink.exec.executor import Executor, Receipt
from faiThink.main import settings


TOOLS = ("place", "mine", "insert", "take", "fuel", "walk_to")
ITEMS = dict(fuel="coal", insert="iron-ore", take="iron-plate")


class ToolContract(IsolatedAsyncioTestCase):
    def scene(self, tool, case):
        wm = self.wm = World(settings())
        empty = case == "short"
        x = 22 if case == "far" else 4
        pos = [x + .5, -1.5]
        self.building = dict(name="stone-furnace", unit=37, type="furnace", pos=pos,
                             output=[] if empty else [["iron-plate", 4]])
        self.slots = [] if empty else [[1, "stone-furnace", 1], [2, "iron-ore", 4], [3, "coal", 4]]
        self.rows = [] if tool == "place" or case == "missing" else [self.building]
        self.position = [0, 0]
        self.frame(10)
        if self.rows:
            wm.registry.installed(wm.surface, self.building, "brain", 10)
        self.client = AsyncMock()
        perception = SimpleNamespace(wm=wm, refresh=AsyncMock())
        self.runner = IntentRunner(Executor(self.client, perception, Mock()))
        if tool == "place":
            return dict(name=tool, x=pos[0], y=pos[1], item="stone-furnace")
        if tool == "walk_to":
            return dict(name=tool, x=pos[0], y=pos[1])
        if tool == "mine":
            return dict(name=tool, entity=37)
        return dict(name=tool, entity=37, item=ITEMS[tool], count=3)

    def frame(self, tick):
        self.wm.observe(dict(server_tick=tick, mirror_tick=tick), {
            "self": dict(t=tick, surface="nauvis", pos=self.position, health=250, reach=7),
            "inv": dict(t=tick, main=dict(slots=self.slots)),
            "view": dict(t=tick, surface="nauvis", origin=[-4, -4], grid=["." * 36] * 10,
                         entities=self.rows)})

    async def run_action(self, req, respond, *suffix):
        self.client.send.side_effect = respond
        steps = actions(self.wm, [req, *suffix])
        with (patch("faiBrain.intent.emergency", return_value=None),
              patch("faiThink.exec.executor.time") as clock):
            clock.monotonic.side_effect = count(0, 30).__next__
            return await asyncio.wait_for(self.runner.call("actions", steps=steps), timeout=2)

    def apply(self, channel, name, args, timeout):
        data = {}
        if name == "place":
            self.building["pos"] = [5, -1]  # snapped by the daemon
            self.rows.append(self.building)
            self.slots.pop(0)
            data["entity"] = self.building.copy()
        elif name == "pickup":
            self.rows.clear()
            self.slots.append([4, "stone-furnace", 1])
        elif name == "walk_to":
            self.position = [args["x"], args["y"]]
        elif name == "take":
            self.slots.append([4, args["item"], 3])
            self.building["output"][0][1] -= 3
            data["taken"] = {args["item"]: 3}
        else:
            slot = next(s for s in self.slots if s[1] == args["item"])
            n = min(slot[2], args["count"])
            slot[2] -= n
            self.building["input" if name == "insert" else "fuel"] = [[args["item"], n]]
            data["inserted"] = n
        self.frame(20)
        return Receipt(True, data, None, 20, 0)

    async def test_ground_pickup_uses_item_identity_and_inventory_delta(self):
        self.scene("mine", "ok")
        pos = [5.2, -1.3]
        ground = dict(name="item-on-ground", pos=pos, type="item-entity", item=dict(name="coal", count=3))
        self.rows.append(ground)
        self.frame(11)

        def pickup(channel, name, args, timeout):
            self.assertEqual((name, args), ("pickup", {"entity": {"name": "item-on-ground", "pos": pos}}))
            self.rows.remove(ground)
            self.slots[2][2] += 3
            self.frame(20)
            return Receipt(True, {}, None, 20, 0)

        request = dict(name="collect", x=5, y=-2)
        result = await self.run_action(request, pickup)
        self.assertEqual(result["status"], "done", result)
        self.assertEqual(result["facts"], [dict(name="collect", pos=pos, item="coal", inventory=7, delta=3)])
        self.assertTrue(self.wm.registry.owns(self.wm.surface, self.building))
        with self.assertRaises(BadFormat):
            actions(self.wm, [dict(request, x=4)])

    async def test_half_grid(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                req = self.scene(tool, "half")
                result = await self.run_action(req, self.apply)
                self.assertEqual(result["status"], "done", result)
                fact, = result["facts"]
                self.assertEqual(fact["name"], tool)
                if tool == "place":
                    self.assertEqual(fact["requested_pos"], [4.5, -1.5])
                    self.assertEqual(fact["pos"], self.building["pos"])
                    self.assertEqual(fact["unit"], self.building["unit"])
                    self.assertTrue(self.wm.registry.owns("nauvis", self.building))
                    self.assertEqual(result["outcome"], "已执行，结果不同")
                    self.assertIn("按网格对齐", result["difference"])
                elif tool == "mine":
                    self.assertIsNone(self.wm.find(37))
                    self.assertFalse(fact["present"])
                elif tool == "walk_to":
                    self.assertEqual(fact["pos"], self.wm.pos)
                else:
                    self.assertEqual(fact["inventory"], self.wm.stock[ITEMS[tool]])
                    self.assertEqual(fact["count"], 3)
                    self.assertEqual(fact["unit"], 37)
                    self.assertEqual(fact["machine"], self.building["name"])

    async def rejected(self, req, error):
        before = self.wm.stock
        result = await self.run_action(req, lambda *_: Receipt(False, {}, error, 10, 0))
        self.assertEqual(result["status"], "failed", result)
        self.assertIn(error, result["cause"])
        self.assertEqual(result["pos"], self.wm.pos)
        self.assertEqual(self.wm.stock, before)
        self.assertNotIn("transfers", result)

    async def test_out_of_reach(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                req = self.scene(tool, "far")
                # A distant walk requires no interaction reach.
                if tool == "walk_to":
                    result = await self.run_action(req, self.apply)
                    self.assertEqual(result["facts"][0]["pos"], [22.5, -1.5])
                else:
                    await self.rejected(req, "outside reach after approach")

    async def test_missing_target(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                req = self.scene(tool, "missing")
                if tool in ("place", "walk_to"):
                    await self.rejected(req, "target tile does not exist")
                else:
                    with self.assertRaisesRegex(BadFormat, "找不到"):
                        actions(self.wm, [req])
                    self.client.send.assert_not_called()

    async def test_short_stock(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                req = self.scene(tool, "short")
                if tool in ("mine", "walk_to"):
                    # Neither needs an item in hand.
                    result = await self.run_action(req, self.apply)
                    self.assertEqual(result["status"], "done", result)
                    if tool == "mine":
                        self.assertEqual(self.wm.stock["stone-furnace"], 1)
                    else:
                        self.assertEqual(result["facts"][0]["pos"], self.wm.pos)
                else:
                    await self.rejected(req, "no items in source inventory")

    async def test_death_during_each_action(self):
        async def die(*args):
            self.wm.event(dict(kind="died", **death))
            await asyncio.Event().wait()  # the action has no receipt yet

        death = dict(tick=17, surface="nauvis", pos=[3.25, 0], cause="small-biter",
                     corpse_pos=[3.25, .5], lost=[["coal", 4], ["iron-ore", 4], ["stone-furnace", 1]])
        for tool in TOOLS:
            with self.subTest(tool=tool):
                req = self.scene(tool, "death")
                result = await self.run_action(req, die, dict(name="walk_to", x=3, y=5))
                self.assertEqual(result["status"], "died", result)
                self.assertEqual(result["pos"], death["pos"])
                self.assertEqual(result["death"], death)
                self.assertNotIn("pending", self.wm.mem)
                self.assertNotIn("brain_intent", self.wm.mem)
                self.assertNotIn("transfers", result)
                self.client.send.assert_awaited_once()

    async def test_same_position_different_unit_never_claimed(self):
        req = self.scene("place", "half")

        def replaced(*args):
            receipt = self.apply(*args)
            self.building["unit"] += 1
            return receipt

        result = await self.run_action(req, replaced)
        self.assertFalse(self.wm.registry.owns("nauvis", self.building))
        self.assertEqual(result["outcome"], "已执行，结果不同")
        self.assertEqual(result["facts"][0]["observed_unit"], self.building["unit"])
        self.assertIn("身份未核实", result["difference"])

    async def test_partial_take_and_walk_explain_the_difference(self):
        req = self.scene("take", "half")
        self.building["output"][0][1] = 3
        result = await self.run_action(dict(req, count=10), self.apply)
        self.assertEqual(result["status"], "done")
        self.assertIn("要求取 iron-plate × 10，实取 3，来源可见库存已空", result["difference"])
        req = self.scene("walk_to", "half")

        def stopped(*args):
            self.position = [2, -1]
            self.frame(20)
            return Receipt(True, {}, None, 20, 0)

        result = await self.run_action(req, stopped)
        self.assertIn("实际[2, -1]", result["difference"])
        self.assertIn("容差1.5", result["difference"])

    async def test_partial_insert_breaks_constraint_before_next_action(self):
        req = self.scene("insert", "half")
        self.slots[1][2] = 1
        self.wm.mem["brain_task"] = dict(checks=[dict(kind="max_manual_insert", count=0,
                                                      name="stone-furnace", item="iron-ore")])
        result = await self.run_action(req, self.apply, dict(name="mine", entity=37))
        self.assertEqual(result["status"], "partial", result)
        self.assertEqual(result["completed"], [1])
        self.assertEqual(result["skipped"], [2])
        self.assertEqual(result["transfers"][0]["count"], 1)
        self.assertIn("手动投入", result["cause"])
        self.assertIn("实投 1，背包中该物品已用完", result["difference"])
        self.assertEqual(result["outcome"], "已执行，结果不同")
        self.client.send.assert_awaited_once()


    async def test_batch_stops_after_actual_result_differs(self):
        req = self.scene("place", "half")

        def replaced(*args):
            receipt = self.apply(*args)
            self.building["unit"] += 1
            return receipt

        result = await self.run_action(req, replaced, dict(name="walk_to", x=3, y=5))
        self.assertEqual(result["status"], "partial", result)
        self.assertEqual((result["completed"], result["skipped"]), ([1], [2]))
        self.client.send.assert_awaited_once()
