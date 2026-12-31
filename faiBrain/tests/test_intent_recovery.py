"""Regression tests for B1-3b using the executor's durable recovery path."""
import unittest
from collections import Counter
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from faiBrain.intent import IntentRunner
from faiThink.exec.executor import Executor


def walk(x):
    return dict(name="walk_to", args=dict(x=x, y=0, tol=1),
                expect=dict(kind="near", pos=[x, 0], tol=1.5))


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        wm = self.wm = SimpleNamespace(
            pos=[0, 0], me={}, mode="normal", surface="nauvis", tick=100,
            mem=dict(failures={}), counters=Counter(), registry=SimpleNamespace(projects={}),
            fresh=lambda *args: True, alive=True, cfg=dict(executor=dict(verify_s=0)),
            frames=dict(self=dict(t=100)), status=dict(mirror_tick=100))
        perception = SimpleNamespace(wm=wm, refresh=AsyncMock())
        self.executor = Executor(None, perception, Mock())
        self.runner = IntentRunner(self.executor)
        reflex = patch("faiBrain.intent.emergency", return_value=None)
        reflex.start()
        self.addCleanup(reflex.stop)
        record = patch("faiThink.planners.waypoints.record")
        record.start()
        self.addCleanup(record.stop)

    def lose_receipt(self, step):
        self.wm.mem["pending"] = dict(step=asdict(step), tick=90, surface="nauvis")
        return False

    async def test_retry_only_missing_step_after_fresh_readback(self):
        calls = []

        async def send(step):
            calls.append(step.args["x"])
            if len(calls) == 1:
                return self.lose_receipt(step)
            self.assertTrue(self.executor.perception.refresh.await_count >= 3)
            self.wm.pos = step.expect["pos"]
            if len(calls) == 3:  # The action did take effect. Do not repeat it.
                return self.lose_receipt(step)
            return True

        self.executor.execute = send
        result = await self.runner.call("actions", steps=[walk(10), walk(20)])
        self.assertEqual((result["status"], calls), ("done", [10, 10, 20]))
        self.assertFalse(self.wm.mem["failures"])

    async def test_interrupted_is_not_a_repeated_failure(self):
        async def send(step):
            if "resume" not in self.wm.mem["brain_intent"]:
                self.wm.pos = [4, 0]
                return self.lose_receipt(step)
            self.executor._record_failure(step, "unreachable", None)
            return False

        self.executor.execute = send
        for _ in range(3):
            result = await self.runner.call("actions", steps=[walk(10)])
            self.assertEqual(result["status"], "interrupted")
            self.assertIn("[4, 0]", result["cause"])
            self.assertIn("无法走到", result["cause"])
            self.assertNotIn("readback", result["cause"])
        self.assertNotIn("brain_last_failure", self.wm.mem)
        self.assertFalse(self.wm.mem["brain_failures"])
        self.assertFalse(self.wm.mem["failures"])

    async def test_lost_retry_is_bounded(self):
        self.executor.execute = AsyncMock(side_effect=self.lose_receipt)
        result = await self.runner.call("actions", steps=[walk(10)])
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(self.executor.execute.await_count, 2)

    async def test_reason_streak_ignores_parameters_but_resets_on_success(self):
        async def reject(step):
            self.wm.mem["failures"][step.key] = dict(failure="unreachable")
            return False

        self.executor.execute = reject
        for n in range(1, 4):
            result = await self.runner.call("actions", steps=[walk(10 * n)])
            if n > 1:
                self.assertIn(f"该原因已连续出现 {n} 次", result["cause"])
        await self.runner.call("actions", steps=[walk(0)])
        result = await self.runner.call("actions", steps=[walk(-7)])
        self.assertNotIn("连续", result["cause"])
