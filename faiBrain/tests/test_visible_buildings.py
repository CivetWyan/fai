from unittest import TestCase

from faiBrain.intent import look
from faiBrain.model import tokens
from faiBrain.prompt import BadFormat, actions, view
from faiThink.main import World, settings


class VisibleBuildings(TestCase):
    def setUp(self):
        self.wm = World(settings())
        self.entities = [dict(name="stone-furnace", unit=i, pos=[2*i, 0], status="no-fuel")
                         for i in range(1, 21)]
        self.entities.extend([
            dict(name="crash-site-spaceship", type="container", pos=[0, 4], force="neutral",
                 unit=21, items=[["iron-plate", 8]]),
            dict(name="iron-chest", type="container", unit=22, pos=[1, 2], force="other"),
            dict(name="character", type="character", unit=23, pos=[0, 0]),
            dict(name="stone-furnace", unit=24, pos=[2, 2], ghost="stone-furnace"),
        ])
        self.wm.frames.update(self=dict(surface="nauvis", pos=[0, 0]),
                              view=dict(surface="nauvis", entities=self.entities))
        self.wm.registry.installed("nauvis", self.entities[0], "brain", 10)

    def test_same_full_list_in_look_and_decision(self):
        scene = view(self.wm)
        self.assertEqual(look(self.wm)["buildings"], scene["buildings"])
        rows = {e["unit"]: e for e in scene["buildings"]}
        self.assertEqual(set(rows), set(range(1, 22)))
        self.assertTrue(rows[1]["registered"])
        self.assertFalse(rows[20]["registered"])
        self.assertEqual(rows[20]["status"], "no-fuel")
        self.assertFalse(rows[21]["registered"])
        self.assertTrue(rows[21]["take_allowed"])
        self.assertEqual(rows[21]["items"], [["iron-plate", 8]])

    def test_nearby_and_abnormal_with_total_budget(self):
        for e in self.entities[:20]:
            e["status"] = "working"
        self.entities.extend(dict(name="stone-furnace", pos=[i, 0], unit=i, status="working")
                             for i in range(50, 350))
        self.entities[-1]["status"] = "no_fuel"
        for scene in (look(self.wm), view(self.wm, [dict(kind="working", met=False)])):
            self.assertLessEqual(tokens(scene), 1800)
            ids = {row["unit"] for row in scene["buildings"]}
            self.assertIn(1, ids)
            self.assertIn(349, ids)
            self.assertEqual(len(ids) + scene["buildings_omitted"], 321)

    def test_visibility_does_not_grant_ownership(self):
        request = dict(name="take", item="iron-plate", count=2, entity=21)
        self.assertEqual(actions(self.wm, [request])[0]["args"]["entity"], 21)
        for row in (dict(request, entity=2), dict(request, name="insert"), dict(request, name="mine")):
            with self.assertRaises(BadFormat):
                actions(self.wm, [row])
        self.wm.mem["shared"] = True
        with self.assertRaises(BadFormat):
            actions(self.wm, [request])
