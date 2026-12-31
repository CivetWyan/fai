"""B1-3 fake completion service, no network or game server."""
import asyncio
import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from faiBrain.agent import Brain, check_spec, manual_violation, progress, shorten, transfers
from faiBrain.model import BadFormat, Model, Park, tokens, unpack
from faiBrain.prompt import CHECK, TOOLS, actions, validate
from faiThink.config import settings
from faiThink.core.blackboard import World


def response(tool=None, **fields):
    if tool:
        args = dict(why="确认所需材料", next="核对库存", **fields)
        message = dict(tool_calls=[dict(id="1", type="function", function=dict(
            name=tool, arguments=json.dumps(args)))])
    else:
        message = dict(content=json.dumps(fields))
    message["reasoning_content"] = "PRIVATE"
    return dict(choices=[dict(message=message)], usage=dict(
        prompt_tokens=100, prompt_cache_hit_tokens=30, completion_tokens=7))


LOCK = response("set_goal", plan=["收集材料"], checks=[dict(kind="has_item", name="wood", count=8)])
ACK = response()
LOOK = response("look")


class TaskTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = SimpleNamespace(folder=Path(self.temp.name))
        self.wm = World(settings())
        self.wm.cfg["llm"]["enabled"] = True
        self.wm.frames = dict(inv=dict(t=10), self=dict(t=10, health=250, surface="nauvis"),
                              view=dict(t=10, surface="nauvis", entities=[]))
        self.wm.changed = dict.fromkeys(self.wm.frames, time.monotonic())
        self.events = []
        self.log = lambda k, d: self.events.append((k, d))
        executor = SimpleNamespace(wm=self.wm, log=self.log)
        with patch("faiThink.llm.client.credential", return_value=None):
            self.brain = Brain(self.wm, self.store, SimpleNamespace(task="准备8木材"), executor)

    def service(self, *responses):
        self.http = Mock(side_effect=responses)
        self.sleep = AsyncMock()
        self.brain.model = Model(self.wm.cfg["llm"], self.wm.mem, self.log,
                                 transport=self.http, sleep=self.sleep)

    async def turn(self):
        await self.brain.next_step()
        await asyncio.wait([self.brain.request])
        await self.brain.next_step()

    async def test_timeout_parks_without_fallback(self):
        self.service(*[TimeoutError("SECRET") for _ in range(6)])
        await self.turn()
        self.assertEqual([c.args[0] for c in self.sleep.await_args_list], [2, 5, 15, 30, 60])
        self.assertTrue(self.brain.stopped)
        self.assertNotIn("SECRET", str(self.events))
        self.assertNotIn("SECRET", (self.store.folder / "trace.md").read_text())
        self.assertFalse(self.wm.mem["goal_complete"])
        self.assertFalse(self.brain.state["history"])

    async def test_park_after_view_compacts_progress(self):
        self.brain.state["checks"] = [dict(kind="hands_off", name="assembling-machine-1",
                                            item="iron-gear-wheel", per_min=60, minutes=10)]
        self.service()
        self.brain.model.rates["daily_yuan"] = 0
        from faiBrain.state import view

        def compact_view(wm, progress):
            return view(wm, [dict(actual=c["actual"], met=c["met"]) for c in progress])

        with patch("faiBrain.agent.view", side_effect=compact_view):
            await self.turn()
        self.assertTrue(self.brain.stopped)
        trace = (self.store.folder / "trace.md").read_text()
        self.assertIn("hands_off assembling-machine-1 0/60", trace)
        self.assertIn("保存退出", trace)

    async def test_malformed_unknown_and_thinking_correction(self):
        self.service(dict(choices=[]), response("run_shell"), LOCK)
        await self.turn()
        requests = [c.args[0] for c in self.http.call_args_list]
        self.assertEqual([r["thinking"]["type"] for r in requests], ["enabled"] * 3)
        self.assertIn("JSON", requests[1]["messages"][-1]["content"])
        self.assertIn("未知工具", requests[2]["messages"][-1]["content"])
        self.assertEqual(requests[-1]["model"], self.wm.cfg["llm"]["fast"])
        self.assertEqual([k for k, _ in self.events].count("bad_format"), 2)
        self.assertEqual(self.brain.state["checks"][0]["count"], 8)
        self.assertNotIn("PRIVATE", str(self.wm.mem))
        self.assertNotIn("PRIVATE", str(requests))

    async def test_hourly_budget_is_ignored(self):
        self.service(LOCK)
        self.brain.model.client.cfg["budget_input"] = 1
        await self.turn()
        self.assertFalse(self.brain.stopped)
        self.http.assert_called_once()

    async def test_cache_cost_and_daily_budget(self):
        self.service(TimeoutError(), LOOK)
        model = self.brain.model
        await model.request([], tools=TOOLS)
        self.assertEqual(self.events[-1][1]["estimated_yuan"], (30*.04 + 70*2 + 7*8) / 1e6)
        self.assertEqual(len(model.costs), 1)
        model.rates["daily_yuan"] = .0001
        with self.assertRaises(Park):
            await model.request([], tools=TOOLS)
        self.assertEqual(self.http.call_count, 2)

    async def test_file_locks_checks_and_skips_proposal(self):
        checks = [dict(kind="has_item", name="wood", count=8)]
        with patch("faiThink.llm.client.credential", return_value=None):
            self.brain = Brain(self.wm, self.store, SimpleNamespace(task="准备8木材", checks=checks),
                               self.brain.runner.executor)
        plan = response("plan", steps=[dict(goal="准备材料", checks=checks)])
        self.service(LOCK, plan, LOOK)
        await self.turn()
        self.assertIn("标准已锁定", str(self.http.call_args))
        self.assertFalse(self.brain.stopped)
        self.assertEqual(self.brain.state["plan"][0]["status"], "待办")
        self.assertEqual([t["function"]["name"] for t in self.http.call_args.args[0]["tools"]], ["plan"])
        await self.turn()
        self.assertEqual(self.brain.state["pending"]["tool"], "look")
        self.assertEqual(self.brain.state["checks"][0]["count"], 8)
        self.assertNotIn("set_goal", [t["function"]["name"] for t in self.http.call_args.args[0]["tools"]])
        self.assertFalse(self.wm.mem["goal_complete"])

    async def test_length_disables_thinking_then_compacts_and_keeps_goal(self):
        length = dict(choices=[dict(finish_reason="length")], usage=LOCK["usage"])
        self.service(LOCK, length, length, length, LOOK)
        await self.turn()
        self.brain.state.update(reason="intent_failed", note="临时笔记")
        await self.turn()
        attempts = [c.args[0] for c in self.http.call_args_list[1:]]
        self.assertEqual([r["thinking"]["type"] for r in attempts], ["enabled"] + ["disabled"]*3)
        self.assertGreater(attempts[0]["max_tokens"], attempts[1]["max_tokens"])
        self.assertIn("临时笔记", str(attempts[1]))
        self.assertNotIn("临时笔记", str(attempts[2]))
        self.assertEqual(json.loads(attempts[2]["messages"][1]["content"])["checks"],
                         self.brain.state["checks"])
        self.assertFalse(self.brain.stopped)

    async def test_manual_limit_based_on_verified_transfers(self):
        limit = dict(kind="max_manual_insert", name="stone-furnace", item="iron-ore", count=0)
        validate(limit, CHECK)
        check_spec([limit])
        with self.assertRaises(BadFormat):
            check_spec([dict(kind="has_item", name="wood", count=0)])
        with self.assertRaises(BadFormat):
            validate(dict(limit, count=-1), CHECK)
        move = dict(name="insert", unit=11, machine="stone-furnace", item="iron-ore", count=1)
        state = self.brain.state
        state.update(checks=[limit, dict(kind="has_item", name="wood", count=8)])
        transfers(state, {"transfers": [dict(move, machine="wooden-chest"), dict(move, item="coal"),
                                         dict(move, name="take", output_count=0)]})
        self.assertEqual(state["taken"]["11"]["iron-ore"], 0)
        self.assertIsNone(manual_violation(state))
        self.assertTrue(progress(self.wm, state)[0]["met"])
        self.assertIn("超过上限 0", manual_violation(state, [move]))
        self.service(response("plan", steps=[dict(goal="收集材料")]),
                     response("get_items", items={"wood": 8}), ACK)
        self.brain.runner.call = AsyncMock(return_value=dict(status="failed", transfers=[move]))
        await self.turn()
        await self.turn()
        self.assertTrue(self.brain.stopped)
        self.assertFalse(self.wm.mem["goal_complete"])
        self.assertEqual(state["reason"], "goal_failed")
        self.assertEqual(progress(self.wm, state)[0]["actual"], 1)
        notice = self.http.call_args.args[0]
        self.assertNotIn("tools", notice)
        self.assertIn("超过上限 0", str(notice))
        with patch("faiThink.llm.client.credential", return_value=None):
            resumed = Brain(self.wm, self.store, self.brain.args, self.brain.runner.executor)
        await resumed.next_step()
        self.assertTrue(resumed.stopped)
        self.assertIsNone(resumed.request)

    async def test_death_interrupts_look_and_discards_stale_reply(self):
        self.service(LOCK, response("look", wait_s=45), LOOK)
        await self.turn()
        await self.turn()
        self.wm.mem["last_death"] = dict(tick=25, cause="small-biter", pos=[1, 3], corpse_pos=[1, 3],
                                         lost={"wood": 5})
        self.wm.me["ticks_to_respawn"] = 100
        await self.brain.next_step()
        self.assertEqual(self.brain.state["history"][-1]["result"]["status"], "died")
        self.assertNotIn("pending", self.brain.state)
        await self.brain.next_step()
        self.assertIsNone(self.brain.request)
        self.wm.me.pop("ticks_to_respawn")
        await self.brain.next_step()
        await self.brain.request
        self.assertIn("small-biter", str(self.http.call_args.args[0]))
        self.wm.mem["last_death"] = dict(self.wm.mem["last_death"], tick=35)
        await self.brain.next_step()
        self.assertNotIn("pending", self.brain.state)
        self.assertEqual(self.brain.state["death_tick"], 35)

    async def test_same_item_two_transfers_each_observed(self):
        for unit in (1, 2):
            e = dict(name="wooden-chest", unit=unit, pos=[unit, 0])
            self.wm.view["entities"].append(e)
            self.wm.registry.installed("nauvis", e, "brain", 10)
        slots = [[1, "wood", 8]]
        self.wm.frames["inv"]["main"] = dict(slots=slots)
        steps = actions(self.wm, [dict(name="insert", entity=i, item="wood", count=3) for i in (1, 2)])
        before = []

        async def execute(step):
            before.append(step.expect["before"])
            slots[0][2] -= 3
            return True

        executor = self.brain.runner.executor
        executor.perception = SimpleNamespace(refresh=AsyncMock())
        executor.interrupted = False
        executor.execute = execute
        with patch("faiBrain.intent.emergency", return_value=None):
            result = await asyncio.wait_for(self.brain.runner.call("actions", steps=steps), 1)
        self.assertEqual(result["status"], "done", result)
        self.assertEqual(before, [8, 5])

    async def test_failure_then_new_action_verified_only_by_world(self):
        self.service(LOCK, response("get_items", items={"wood": 8}),
                     response("get_items", items={"wood": 9}), ACK)
        self.brain.runner.call = AsyncMock(side_effect=[dict(status="failed", cause="没有可见目标"),
                                                        dict(status="done")])
        await self.turn()
        await self.turn()
        self.assertEqual(self.brain.state["reason"], "intent_failed")
        await self.turn()
        self.assertEqual(self.http.call_args.args[0]["thinking"]["type"], "enabled")
        self.assertFalse(self.wm.mem["goal_complete"])
        self.wm.frames["inv"]["main"] = dict(slots=[[1, "wood", 8]])
        await self.brain.next_step()
        self.assertTrue(self.wm.mem["goal_complete"])
        self.assertEqual(self.brain.state["reason"], "goal_checked")
        trace = (self.store.folder / "trace.md").read_text()
        self.assertEqual(len(trace.splitlines()), 4*5)
        self.assertNotIn("PRIVATE", trace)

    def test_production_requires_one_machine_not_starting_stock(self):
        for unit in [1, 2]:
            e = dict(name="stone-furnace", unit=unit, pos=[unit*3, 0], output=[["iron-plate", 12]])
            self.wm.view["entities"].append(e)
            self.wm.registry.installed("nauvis", e, "brain", 10)
        state = dict(checks=[dict(kind="production", name="stone-furnace", item="iron-plate", count=20)],
                     initial={"1": {"iron-plate": 3}})
        self.assertEqual(progress(self.wm, state)[0]["missing"], 8)
        transfers(state, {"transfers": [dict(name="take", unit=1, item="iron-plate", count=12)]})
        self.wm.view["entities"][0]["output"][0][1] = 11
        self.assertTrue(progress(self.wm, state)[0]["met"])

    def test_direct_supply_needs_drop_resource_and_receipt(self):
        source = dict(name="burner-mining-drill", pos=[0, 0], unit=11, status="working", dir=4)
        receiver = dict(name="stone-furnace", pos=[0, -2], unit=12, input=[["iron-ore", 1]])
        self.wm.view.update(entities=[source, receiver], resources=[dict(name="iron-ore", tiles=[[.5, .5, 100]])])
        for row in (source, receiver):
            self.wm.registry.installed("nauvis", row, "brain", 10)
        state = dict(checks=[dict(kind="supplies", name=source["name"], target=receiver["name"], item="iron-ore")])
        self.assertFalse(progress(self.wm, state)[0]["met"])
        source["dir"] = 0
        self.assertTrue(progress(self.wm, state)[0]["met"])
        receiver["input"] = []
        self.assertTrue(progress(self.wm, state)[0]["met"])  # consumed after receipt
        source["status"] = "no_fuel"
        self.assertTrue(progress(self.wm, state)[0]["met"])
        receiver["pos"] = [0, -4]
        self.assertFalse(progress(self.wm, state)[0]["met"])
        receiver["pos"] = [0, -2]
        source["status"] = "working"
        receiver["input"] = [["iron-ore", 1]]
        transfers(state, {"transfers": [dict(name="insert", unit=12, item="iron-ore", count=1)]})
        self.assertFalse(progress(self.wm, state)[0]["met"])

    def test_supply_finished_without_input_and_without_manual_insert(self):
        source = dict(name="burner-mining-drill", pos=[0, 0], unit=11, status="working", dir=0)
        receiver = dict(name="stone-furnace", pos=[0, -2], unit=12, recipe="iron-plate", products_finished=1)
        self.wm.view.update(entities=[source, receiver])
        for row in (source, receiver):
            self.wm.registry.installed("nauvis", row, "brain", 10)
        c = dict(kind="supplies", name=source["name"], target=receiver["name"], item="iron-ore")
        state = dict(checks=[c, dict(c, item="copper-ore")])
        self.assertFalse(progress(self.wm, state)[0]["met"])
        transfers(state, {"transfers": [dict(name="insert", unit=12, item="iron-ore", count=1)]})
        receiver.update(products_finished=2)
        self.assertFalse(progress(self.wm, state)[0]["met"])
        receiver.update(products_finished=3)
        receiver.pop("recipe")
        source["status"] = "no_fuel"
        self.assertEqual([r["met"] for r in progress(self.wm, state)], [True, False])
        self.wm.view["entities"] = []
        self.assertTrue(progress(self.wm, state)[0]["met"])
        with patch.object(self.wm.registry, "local", return_value=[source]):
            self.assertFalse(progress(self.wm, state)[0]["met"])

    async def test_next_is_optional(self):
        lock = response("set_goal", plan=["收集材料"], checks=[dict(kind="has_item", name="wood", count=8)])
        fn = lock["choices"][0]["message"]["tool_calls"][0]["function"]
        args = json.loads(fn["arguments"])
        args.pop("next")
        fn["arguments"] = json.dumps(args)
        self.service(lock)
        await self.turn()
        self.http.assert_called_once()
        self.assertEqual(self.brain.state["history"][0]["next"], "")

    async def test_format_limit(self):
        bad = dict(choices=[], usage=LOCK["usage"])
        self.service(*([bad]*18))
        await self.turn()
        self.assertEqual(self.http.call_count, 18)
        self.assertEqual([c.args for c in self.sleep.await_args_list], [(60,), (60,)])
        self.assertTrue(self.brain.stopped)
        self.assertIn("格式错误", self.wm.mem["blocker"])

    def test_production_working_must_be_the_same_machine(self):
        check = dict(kind="production", name="stone-furnace", item="iron-plate", count=20, working=True)
        check_spec([check])
        with self.assertRaises(BadFormat):
            check_spec([dict(check, working="yes")])
        for unit, count, status in [(1, 30, "no_fuel"), (2, 18, "working")]:
            row = dict(unit=unit, pos=[unit*3, 0], name=check["name"], status=status, output=[[check["item"], count]])
            self.wm.view["entities"].append(row)
            self.wm.registry.installed("nauvis", row, "brain", 10)
        state = dict(checks=[check], initial={})
        self.assertFalse(progress(self.wm, state)[0]["met"])
        row["output"][0][1] = 20
        fact = progress(self.wm, state, details=True)[0]
        self.assertTrue(fact["met"])
        self.assertEqual(fact["evidence"]["unit"], 2)

    def test_player_actions_only(self):
        with self.assertRaises(ValueError):
            actions(self.wm, [dict(name="stop")])
        step, = actions(self.wm, [dict(name="place", x=2, y=2, item="wooden-chest")])
        self.assertEqual(step["expect"], dict(kind="built", name="wooden-chest", pos=[2,2]))

    def test_compaction_keeps_pairs_and_failure(self):
        row = dict(tool="actions", why="测试", next="调整", step=1, args={"value": "a"*1000}, progress=[],
                   result=dict(status="failed", cause="受阻"))
        history = [dict(row, step=i) for i in range(30)]
        self.assertTrue(12000 < tokens(history) < 24000)
        self.assertIsNone(shorten(history))
        history.extend(dict(row, step=i, tool="look") for i in range(30, 60))
        last = history[-6:]
        summary = shorten(history)
        self.assertIn("受阻", summary)
        self.assertLessEqual(len(summary), 400)
        self.assertEqual(history, last)

    async def test_plan_verify_edit_and_preserve_checks(self):
        c = dict(kind="researched", name="steam-power")
        step = dict(goal="触发科技", checks=[c])
        self.service(LOCK, response("plan", steps=[step]*9),
                     response("plan", steps=[dict(step, status="已完成")]),
                     response("plan", steps=[dict(step, checks=[dict(c, name="fake")])]),
                     response("plan", steps=[step]), response("plan", steps=[step]),
                     response("plan", steps=[step, dict(goal="调整", status="受阻")]))
        await self.turn()
        await self.turn()
        s = self.brain.state
        self.assertEqual(self.http.call_count, 5)
        self.assertNotIn("done_tick", s["plan"][0])
        self.wm.frames.update(research=dict(t=11, researched=["steam-power"]))
        self.wm.me["t"] = 12
        await self.turn()
        self.assertEqual(s["plan"][0]["done_tick"], 12)
        self.assertEqual(self.http.call_args.args[0]["thinking"]["type"], "enabled")
        self.assertEqual(self.http.call_args.args[0]["model"], self.wm.cfg["llm"]["fast"])
        self.assertEqual(s["plan"][1]["status"], "受阻")
        self.assertEqual(s["plan_reason"], "确认所需材料")
        self.assertNotIn("done_tick", s["history"][-1]["args"]["steps"][0])
        self.assertEqual(s["checks"][0]["name"], "wood")
        self.assertFalse(s["done"])
        self.assertNotIn("links", s)

    async def test_four_reads_one_step_and_cache_free(self):
        tech = response("know", tech="steam-power")
        batch = response("know", item="lab")
        calls = batch["choices"][0]["message"]["tool_calls"]
        calls.extend(r["choices"][0]["message"]["tool_calls"][0] for r in
                     (tech, response("know", item="copper-cable", per_min=8), LOOK))
        self.service(LOCK, batch, tech, response("query", requests=[
            dict(tool="know", item="lab"), dict(tool="know", tech="steam-power")]))
        self.brain.runner.executor.perception = SimpleNamespace(refresh=AsyncMock())
        await self.turn()
        await self.turn()
        await self.brain.next_step()
        s = self.brain.state
        self.assertEqual(s["step"], 2)
        answers = s["history"][-1]["result"]["changed"]
        self.assertEqual([r["status"] for r in answers], ["done"]*4)
        self.assertIn("iron-plate", s["已查到"])
        self.assertIn("8/分", s["已查到"])
        with patch("faiBrain.intent.know", side_effect=AssertionError("cache miss")):
            await self.turn()
            self.assertIn("已在资料中", str(s["history"][-1]["result"]))
            self.assertIn("iron-plate", str(s["history"][-1]["result"]))
            await self.turn()
            await self.brain.next_step()
        self.assertEqual(s["step"], 2)
        self.assertEqual([k for k, _ in self.events].count("brain_decision"), 2)
        self.assertEqual([k for k, _ in self.events].count("brain_cache"), 2)

    def test_no_mixed_or_oversize_calls(self):
        for extra in ([LOCK], [LOOK]*4):
            batch = response("look")
            calls = batch["choices"][0]["message"]["tool_calls"]
            calls.extend(r["choices"][0]["message"]["tool_calls"][0] for r in extra)
            with self.assertRaises(BadFormat):
                unpack(batch)

    async def test_three_reads_require_conclusion_then_wait_for_unit(self):
        c = dict(kind="production", name="stone-furnace", unit=330, item="iron-plate", count=20)
        row = dict(unit=330, name=c["name"], pos=[1, 0], output=[], status="working")
        self.wm.view["entities"].append(row)
        self.wm.registry.installed("nauvis", row, "brain", 10)
        tech = response("know", tech="steam-power")
        wait = dict(until=[c], max_s=60)
        self.service(LOCK, tech, tech, response("query", requests=[dict(tool="look", what="site", target=330)]),
                     LOOK, response("wait", **wait), response("wait", conclusion="炉子在工作，尚未出够。", **wait))
        self.brain.runner.executor.perception = SimpleNamespace(refresh=AsyncMock())
        await self.turn()
        await self.turn()
        await self.turn()  # cached
        await self.turn()
        await self.brain.next_step()
        row["output"] = [["iron-plate", 15]]
        await self.turn()
        for request in self.http.call_args_list[-3:]:
            tools = request.args[0]["tools"]
            self.assertFalse({"query", "look", "know", "plan", "note"} & {t["function"]["name"] for t in tools})
            for t in tools:
                self.assertIn("conclusion", t["function"]["parameters"]["required"])
        state = self.brain.state
        self.assertEqual(state["pending"]["tool"], "wait")
        row["output"][0][1] = 20
        await self.brain.next_step()
        last = state["history"][-1]
        self.assertEqual(last["result"]["status"], "done")
        self.assertIn("尚未", last["conclusion"])
        self.assertFalse(state["done"])
        self.assertEqual(state["queries"], 0)
        self.assertNotIn("330", state["counters"])

    async def test_wait_counts_observed_output_once_and_drops_stale_stock(self):
        c = dict(kind="has_item", name="iron-plate", count=20)
        row = dict(name="stone-furnace", unit=12, pos=[1, 0], output=[["iron-plate", 11]])
        self.wm.view["entities"].extend([row, dict(row, unit=99, pos=[5, 0])])
        self.wm.registry.installed("nauvis", row, "brain", 10)
        self.wm.frames["inv"]["main"] = dict(slots=[[1, "iron-plate", 8]])
        self.service(LOCK, response("wait", until=[c], max_s=90))
        await self.turn()
        await self.turn()
        self.assertIn("pending", self.brain.state)
        row.update(output=[["iron-plate", 14]], items=[["iron-plate", 14]])
        await self.brain.next_step()
        result = self.brain.state["history"][-1]["result"]
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["checks"][0]["actual"], 22)
        self.wm.registry.local("nauvis")[0].update(output=row["output"])
        self.wm.view["entities"].clear()
        self.assertEqual(progress(self.wm, dict(checks=[c]))[0]["actual"], 8)

    async def test_thinking_can_keep_old_plan_and_act(self):
        self.service(LOCK, response("plan", steps=[dict(goal="先确认附近资源")]), LOOK)
        await self.turn()
        await self.turn()
        review = self.http.call_args.args[0]
        self.assertEqual(review["thinking"]["type"], "enabled")
        self.assertIn("先确认附近资源", review["messages"][-1]["content"])
        self.assertEqual(self.brain.state["plan"][0]["goal"], "收集材料")
        self.assertEqual(self.brain.state["pending"]["tool"], "look")
        self.assertFalse([e for e in self.events if e[0] == "bad_format"])

    async def test_wait_timeout_and_immediate_success(self):
        c = dict(kind="has_item", name="wood", count=3)
        wait = response("wait", until=[c], max_s=1)
        self.service(LOCK, wait, wait)
        await self.turn()
        await self.turn()
        state = self.brain.state
        state["pending"]["deadline"] = time.time() - 1
        await self.brain.next_step()
        self.assertEqual(state["history"][-1]["result"]["status"], "timeout")
        self.wm.frames["inv"]["main"] = dict(slots=[[1, "wood", 4]])
        await self.turn()
        self.assertEqual(state["history"][-1]["result"]["status"], "done")
        self.assertNotIn("pending", state)
        self.assertFalse(state["done"])

    async def test_read_after_action_in_one_decision(self):
        reply = response("know", item="lab")
        calls = reply["choices"][0]["message"]["tool_calls"]
        calls.append(dict(function=dict(name="actions", arguments=json.dumps(dict(
            why="移动后查看", next="  ", steps=[dict(name="look"), dict(name="walk_to", x=2, y=3)])))))
        self.service(LOCK, reply)
        self.brain.runner.call = AsyncMock(side_effect=[dict(status="done", facts=[]),
                                                        dict(status="partial", changed=[1, 2])])
        await self.turn()
        await self.turn()
        action, query = self.brain.runner.call.await_args_list
        self.assertEqual((action.args, query.args), (("actions",), ("query",)))
        self.assertEqual(len(action.kwargs["steps"]), 1)
        self.assertEqual(query.kwargs["requests"], [dict(tool="know", item="lab"), dict(tool="look")])
        last = self.brain.state["history"][-1]
        self.assertEqual(last["next"], "")
        self.assertEqual(last["result"]["status"], "done")
        self.assertEqual(last["result"]["after"]["changed"], [1, 2])
        self.assertEqual(last["step"], 2)

    def test_manual_time_window_and_quantities(self):
        from faiBrain.state import manual_share
        s = self.brain.state
        transfers(s, dict(manual_events=[
            dict(name="fuel", item="wood", tick=700, count=9),
            dict(name="insert", item="iron-ore", count=2, start_tick=900, tick=2000),
            dict(name="insert", item="iron-ore", count=3, start_tick=2000, tick=2600),
            dict(name="craft", item="transport-belt", count=4, start_tick=2600, tick=4600)]))
        text = manual_share(s, 37000)
        for expected in ("10.0%", "连投iron-ore×2次", "投iron-ore×5", "搓transport-belt×8"):
            self.assertIn(expected, text)
        self.assertNotIn("wood", text)
        transfers(s, dict(manual_events=[dict(name="fuel", item=f"fuel-{n}", count=1, tick=37001+n)
                                          for n in range(40)]))
        self.assertLessEqual(tokens({"手工占比": manual_share(s, 37100)}), 80)
        self.assertIn("…", manual_share(s, 37100))

    async def test_nested_query_requests_correction_before_parsing_wait(self):
        self.service(LOCK, response("query", requests=[dict(tool="query")]), LOOK)
        await self.turn()
        await self.turn()
        self.assertIn("只能合并 look、know", self.http.call_args.args[0]["messages"][-1]["content"])
        self.assertEqual(self.brain.state["pending"]["tool"], "look")
        self.assertFalse(self.brain.stopped)

    async def test_query_rejects_actions_and_returns_independent_results(self):
        runner = self.brain.runner
        runner.executor.perception = SimpleNamespace(refresh=AsyncMock())
        bad = await runner.call("query", requests=[dict(tool="look"), dict(tool="research", tech="automation")])
        self.assertEqual(bad["status"], "failed")
        runner.executor.perception.refresh.assert_not_awaited()
        batch = await runner.call("query", requests=[dict(tool="know", tech="steam-power"),
                                                    dict(tool="know", tech="missing-tech")])
        self.assertEqual(batch["status"], "partial")
        self.assertEqual(batch["changed"][0]["changed"]["trigger"]["count"], 50)
        self.assertIn("missing-tech", batch["changed"][1]["cause"])

    async def test_note_can_be_deleted_after_five_writes(self):
        self.service(LOCK, *(response("note", text=str(i)) for i in range(5)), response("note", delete=3))
        for _ in range(7):
            await self.turn()
        self.assertEqual([n["id"] for n in self.brain.state["notes"]], [1, 2, 4, 5])
