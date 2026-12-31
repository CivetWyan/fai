import unittest
from unittest.mock import patch

from faiThink.core.blackboard import World


def sample(surface, tick, rate):
    return dict(kind="production", surface=surface, t=tick,
                items_per_minute={"iron-plate": {"produced_1m": rate}},
                networks=[{"electric_net": 1, "generated_w_1m": 800000}])


class ProductionTests(unittest.TestCase):
    def test_surface_switch_and_out_of_order_events(self):
        world = World({})
        world.observe({"server_tick": 1240}, {"self": {"surface": "nauvis", "t": 1200}})
        self.assertEqual(world.production(), {})
        world.event(sample("nauvis", 600, 10))
        world.event(sample("nauvis", 1200, 20))
        world.event(sample("nauvis", 600, 30))
        world.event(sample("vulcanus", 600, 40))
        frame = world.production()
        self.assertEqual(frame["items_per_minute"]["iron-plate"]["produced_1m"], 20)
        self.assertEqual(frame["networks"][0]["generated_w_1m"], 800000)
        self.assertEqual(frame["age_ticks"], 40)
        self.assertTrue(frame["fresh"])
        self.assertFalse(world.production(max_age_ticks=39)["fresh"])
        world.observe({"server_tick": 1801}, {"self": {"surface": "vulcanus", "t": 1800}})
        self.assertEqual(world.production()["items_per_minute"]["iron-plate"]["produced_1m"], 40)
        self.assertFalse(world.production()["fresh"])
        self.assertTrue(world.production("nauvis")["fresh"])

    @patch("faiThink.core.blackboard.time.monotonic")
    def test_duplicate_does_not_refresh_frozen_sample(self, now):
        world = World({})
        world.observe({"server_tick": 600}, {})
        now.return_value = 10
        world.event(sample("nauvis", 600, 12))
        now.return_value = 31
        world.event(sample("nauvis", 600, 42))
        self.assertFalse(world.production("nauvis")["fresh"])

    def test_empty_sample_replaces_values_without_displacing_events(self):
        world = World({})
        events = [dict(kind="chat", tick=i) for i in range(40)]
        for event in events:
            world.event(event)
        world.event(sample("nauvis", 600, 10))
        world.event(dict(kind="production", surface="nauvis", tick=1200,
                         items_per_minute=[], networks=[]))
        self.assertEqual(world.events, events)
        self.assertEqual(world.production("nauvis")["items_per_minute"], {})
        self.assertEqual(world.production("nauvis")["networks"], [])
