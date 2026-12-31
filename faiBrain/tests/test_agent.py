import asyncio
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

from faiBrain.agent import Brain
from faiThink.main import Perception, Runtime, Store, World, options


class BrainTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        args, cfg = options(["--goal", "brain", "--until", "M1.1"])
        self.wm = World(cfg)
        self.slots = [(1, "stone", 49), (2, "wood", 20), (3, "stone-furnace", 5)]
        self.wm.frames.update(
            self=dict(t=1, health=250, controller="character", surface="nauvis"),
            inv=dict(t=1, main=dict(slots=self.slots)),
        )
        folder = Path(self.enterContext(TemporaryDirectory()))
        store = self.enterContext(Store(folder))
        self.runtime = Runtime(Perception(Mock(), self.wm), store, args)
        self.runtime.planner = Brain(self.wm, store, args)

    async def test_until_requires_measured_milestone_and_saves_it(self):
        rt = self.runtime
        self.assertIsNone(await rt.next_step())
        self.assertNotIn("M1.1", self.wm.mem["finished"])
        self.slots[0] = (1, "stone", 50)
        rt.perception.refresh = AsyncMock()
        rt.executor.execute = AsyncMock()
        await asyncio.wait_for(rt.work(), timeout=2)
        rt.perception.refresh.assert_awaited_once()
        rt.executor.execute.assert_not_awaited()
        self.assertIn("M1.1", rt.store.load()["finished"])

    async def test_victory_precedes_observation(self):
        rt = self.runtime
        rt.planner.next_step = AsyncMock()
        with patch("faiThink.plan.milestones.finish_campaign", return_value=True) as finish:
            self.assertIsNone(await rt.next_step())
        finish.assert_called_once_with(self.wm, rt.store)
        rt.planner.next_step.assert_not_awaited()

    def test_until_validation(self):
        self.assertEqual(options(["--until", "M1.1"])[0].goal, "auto")
        for goal, milestone in (("brain", "unknown"), ("observe", "M1.1")):
            with self.subTest(goal=goal), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                options(["--goal", goal, "--until", milestone])
