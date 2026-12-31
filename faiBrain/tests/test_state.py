import unittest

from faiBrain.model import tokens
from faiBrain.state import UNKNOWN, view
from faiThink.config import settings
from faiThink.core.blackboard import World


class StateTests(unittest.TestCase):
    def setUp(self):
        self.wm = World(settings())

    def observe(self, t, pos, **view_data):
        self.wm.observe(dict(server_tick=t, mirror_tick=t), {
            "self": dict(surface="nauvis", pos=pos, t=t),
            "inv": dict(t=t), "view": dict(t=t, surface="nauvis", **view_data),
            "research": dict(t=t, current="automation", progress=.1)})

    def test_world_history_and_frontier(self):
        self.observe(10, [0, 0], chunks=[[0, 0]], resources=[
            dict(name="coal", amount=120, count=1, tiles=[[2, 3, 120]])])
        self.observe(2000, [40, 2], chunks=[[1, 0]])
        scene = view(self.wm)
        world = scene["known_world"]
        self.assertEqual(world["visited_bounds"], [[0, 0], [40, 2]])
        self.assertEqual(world["first_unseen_chunk_centers"]["W"], [-16, 16])
        self.assertEqual(world["resource_views"], [
            dict(name="coal", pos=[2.5, 3.5], amount=120, age_ticks=1990)])
        self.assertFalse(scene["resources"])
        self.assertEqual(scene["research"]["unchanged_ticks"], 1990)
        self.assertEqual(scene["per_minute"], UNKNOWN)

    def test_clusters_are_computed_before_truncation(self):
        rows = [dict(name="stone-furnace", status="no_ingredients", pos=[i, 1], unit=i)
                for i in range(1, 101)]
        rows.extend([dict(name="assembling-machine-2", pos=[0, 4], electric_net=1,
                          recipe="logistic-science-pack", status="full_output"),
                     dict(name="lab", pos=[0, 7], electric_net=2, status="missing_science_packs")])
        self.observe(1500, [0, 0], entities=rows)
        self.wm.event(dict(kind="production", surface="nauvis", t=1300, coverage=.4,
                           items_per_minute={"copper-plate": dict(produced_1m=5, consumed_1m=17)}))
        scene = view(self.wm)
        self.assertLessEqual(tokens(scene), 1800)
        self.assertEqual(scene["buildings_omitted"] + len(scene["buildings"]), len(rows))
        self.assertEqual(scene["per_minute"]["coverage"], .4)
        self.assertEqual(scene["per_minute"]["age_ticks"], 200)
        for text in ("炉子缺原料 100/100", "瓶机输出满", "实验室缺瓶", "2 个独立电网", "消耗 17/分"):
            self.assertIn(text, str(scene["anomalies"]))

    def test_multi_field_budget(self):
        self.observe(500, [0, 0], entities=[
            dict(name="item-on-ground", type="item-entity", pos=[i, 1], item=dict(name="coal", count=2))
            for i in range(100)])
        self.wm.event(dict(kind="production", surface="nauvis", t=400,
                           items_per_minute={str(i): dict(consumed_1m=i) for i in range(200)}))
        scene = view(self.wm, [dict(kind="production", name="long"*60, met=False, actual=10)] * 8)
        self.assertLessEqual(tokens(scene), 1800)
        self.assertEqual(scene["ground_items_omitted"] + len(scene["ground_items"]), 100)
        self.assertEqual(len(scene["progress"]), 8)
