from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from faiBrain.intent import IntentRunner, _action, _action_fact
from faiBrain.prompt import BadFormat, actions
from faiThink.social.ownership import check


class ActionFacts(IsolatedAsyncioTestCase):
    def test_mine_dispatches_pickup_and_rechecks_ownership(self):
        registry = SimpleNamespace(owns=Mock(return_value=True), projects={})
        for name in ("burner-mining-drill", "stone-furnace"):
            row = dict(name=name, unit=23, pos=[2, -3], fuel=[["coal", 4]])
            wm = SimpleNamespace(surface="nauvis", registry=registry, find=lambda _: row, mem={})
            request = [dict(name="mine", entity=23)]
            registry.owns.return_value = True
            step = _action(actions(wm, request)[0])
            self.assertEqual((step.name, step.args), ("pickup", {"entity": 23}))
            self.assertEqual(step.expect, dict(kind="absent", pos=row["pos"], name=name))
            self.assertIsNone(check(wm, step))
            registry.owns.return_value = False
            self.assertIn("permission", check(wm, step))
            with self.assertRaises(BadFormat):
                actions(wm, request)

    async def test_batch_reads_actual_position_unit_ore_and_receiver(self):
        entities = []
        resources = [dict(name="iron-ore", tiles=[[-2, -3, 23], [-1, -2, 14], [0, -2, 85]]),
                     dict(name="coal", tiles=[[-2, -2, 9]])]
        wm = SimpleNamespace(mem={}, mode="normal", fresh=lambda *args: True, alive=True,
                             me={}, pos=[8, 0], view=dict(entities=entities, resources=resources),
                             at=lambda p, n: next((e for e in entities if e["pos"] == p and e["name"] == n), None))

        async def execute(step):
            if step.name == "walk_to":
                wm.pos = [2.25, -2]
            else:
                entities.append(dict(name=step.expect["name"], pos=step.expect["pos"],
                                     dir=4, unit=len(entities) + 10))
            return True

        executor = SimpleNamespace(wm=wm, log=Mock(), interrupted=False, execute=execute,
                                   perception=SimpleNamespace(refresh=AsyncMock()))
        steps = actions(wm, [dict(name="walk_to", x=2, y=-2),
                             dict(name="place", item="stone-furnace", x=1, y=-2),
                             dict(name="place", item="burner-mining-drill", x=-1, y=-2, direction="east")])
        with patch("faiBrain.intent.emergency", return_value=None):
            result = await IntentRunner(executor).call("actions", steps=steps)
        self.assertEqual(result["status"], "done", result)
        walk, furnace, drill = result["facts"]
        self.assertEqual(walk["pos"], [2.25, -2])
        self.assertEqual((furnace["unit"], drill["unit"]), (10, 11))
        self.assertEqual(drill["covered_resources"], {"iron-ore": 37, "coal": 9})
        self.assertEqual(drill["drop_tile"], [0, -3])
        self.assertEqual(drill["drop_at"], dict(name="stone-furnace", unit=10, pos=[1, -2]))

    def test_drop_uses_observed_direction_and_floor_on_negative_tiles(self):
        row = dict(name="burner-mining-drill", pos=[-4, -3], unit=7)
        wm = SimpleNamespace(view=dict(entities=[row]), tile=lambda tile: ".", at=lambda *a: row)
        step = _action(actions(wm, [dict(name="place", item=row["name"], x=-4, y=-3)])[0])
        for direction, tile in [(0, [-5, -5]), (4, [-3, -4]), (8, [-4, -2]), (12, [-6, -3])]:
            row["dir"] = direction
            fact = _action_fact(wm, step)
            self.assertEqual(fact["drop_tile"], tile)
            self.assertEqual(fact["drop_at"], "空地")
