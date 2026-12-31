import asyncio
import json
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from faiThink.config import settings
from faiThink.llm.client import Client, PROMPT_LIMIT, question, validate
from faiThink.llm.context import summary
from faiThink.tests.offline.helpers import world


def result(choice):
    return {"choices": [{"message": {"content": json.dumps(dict(choose=choice, reason="ok"))}}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 12}}


class Suggestions(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.w = world("gear")
        self.cfg = dict(settings()["llm"], enabled=True)
        self.log = []
        self.options = [{"name": "a"}, {"name": "b"}]

    async def test_offline_and_validation(self):
        with patch.dict("os.environ", {}, clear=True), patch("faiThink.llm.client.KEY_FILE", Path("missing-file-for-test")):
            c = Client(self.cfg, self.log.append, {})
            self.assertFalse(c.enabled)
            self.assertEqual(await c.decide("Q3", {}, self.options, 1, lambda: 1), [0])
        for value in [[0], [3], ["1"], [True], [2, 2], [], [1.0]]:
            with self.assertRaises(ValueError):
                validate("Q3", dict(choose=value, reason="ok"), self.options)
        with self.assertRaises(ValueError):
            validate("Q3", dict(choose=[1], reason="ok", action="place"), self.options)

    async def test_choice_budget_cache(self):
        c = Client(self.cfg, self.log.append, {}, lambda *_: result([2,1]))
        context = summary(self.w)
        self.assertNotIn("ThinkTest", json.dumps(context))
        for _ in range(2):
            self.assertEqual(await c.decide("Q1", context, self.options, 1, lambda: 1), [1,0])
        self.assertEqual(c.budget.usage(), (40,12))
        self.assertEqual(len(self.log), 1)
        self.assertTrue(self.log[0]["adopted"])
        c.cfg["budget_input"] = 50
        self.assertEqual(await c.decide("Q2", {}, self.options, 1, lambda: 1), [0])
        self.assertEqual(await c.suggest("Q2", {}, self.options, 1, lambda: 1), [])
        self.assertEqual(len(self.log), 1)

    def test_compact_messages_only(self):
        self.assertLessEqual(PROMPT_LIMIT, 600)
        messages = question("Q1", summary(self.w), [dict(name="mine", title="a"*900, raw="ignored")])
        self.assertLessEqual(sum(len(m["content"]) for m in messages), PROMPT_LIMIT)
        self.assertNotIn("ignored", str(messages))
        self.assertIsNone(question("Q1", {"x": "a"*601}, self.options))

    async def test_repeat_and_fallback_do_not_generate_votes(self):
        from unittest.mock import Mock
        from faiThink.plan.strategist import Strategist
        self.w.cfg["llm"] = self.cfg
        submit = Mock(return_value=result([1]))
        s = Strategist(self.w, Mock(), Mock(), transport=submit)
        await s.update("Q1", self.options, cooldown=0)
        await s.update("Q1", self.options[::-1], cooldown=0)
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(s.preferred("Q1"), "a")
        self.w.mem["plan_version"] += 1
        s.llm.cooldown = float("inf")
        await s.update("Q1", self.options, cooldown=0)
        self.assertIsNone(s.preferred("Q1"))
        self.assertEqual(s.scheduler.preferences, [])

    async def test_discard_response_after_change(self):
        gate, start = threading.Event(), threading.Event()
        current = [0]
        def transport(*_):
            start.set()
            gate.wait(2)
            return result([2])
        c = Client(self.cfg, self.log.append, {}, transport)
        task = asyncio.create_task(c.decide("Q8", {}, self.options, 0, lambda: current[0]))
        self.assertTrue(await asyncio.to_thread(start.wait, 2))
        current[0] += 1
        gate.set()
        self.assertEqual(await task, [0])
        self.assertEqual(self.log[-1]["error"], "stale")

    async def test_malformed_falls_back(self):
        c = Client(self.cfg, self.log.append, {}, lambda *_: result([99]))
        with patch("faiThink.llm.client.asyncio.sleep") as sleep:
            self.assertEqual(await c.decide("Q1", {}, self.options, 1, lambda: 1), [0])
        self.assertEqual(len(self.log), 2)
        self.assertEqual(self.log[-1]["error"], "invalid")
