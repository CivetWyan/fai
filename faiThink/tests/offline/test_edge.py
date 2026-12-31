"""End-of-game evidence must refer to the active ship in this save."""
import unittest
from unittest.mock import Mock, patch

from faiThink.plan.milestones import EDGE, finish_campaign, winning_arrival
from faiThink.tests.offline.helpers import world


def arrival():
    w = world()
    frame = w.frames["world"]
    frame.update(platforms=[dict(name="Our ship", index=4, surface="platform-4",
                                 hub=dict(unit=184), location=EDGE)],
                 victory=True, finish_tick=frame["t"]-1, players=[])
    w.registry.projects.update({
        "silo": dict(kind="silo", platform=dict(index=4, name="Our ship")),
        "ship": dict(id="ship", owner="self", kind="orbital", plan=dict(legs=[dict(end=EDGE)]),
                     leg=1, silo_id="silo", depart_tick=frame["t"]-20,
                     surface="platform-4", index=4, hub=184),
    })
    return w


class Discovery(unittest.IsolatedAsyncioTestCase):
    async def test_edge_requires_stellar_discovery_before_hull_review(self):
        from faiThink.planners.expedition import assemble
        from faiThink.config import prototypes
        tech="stellar-discovery-"+EDGE
        self.assertIn(tech,prototypes()["technologies"])
        with patch("faiThink.planners.expedition.FaiBuild.plan",return_value={"status":"blocked"}) as plan:
            with self.assertRaisesRegex(ValueError,tech):
                await assemble({"planet-discovery-"+EDGE},{"end":EDGE},"edge",{})
            plan.assert_not_called()
            with self.assertRaisesRegex(ValueError,"未确定飞船"):
                await assemble({tech},{"end":EDGE},"edge",{})
            plan.assert_awaited_once()


class Victory(unittest.TestCase):
    def test_end_screen_and_platform_both_required(self):
        w = arrival()
        frame = w.frames["world"]
        frame["victory"] = False
        self.assertIsNone(winning_arrival(w))
        frame["victory"] = True
        frame["platforms"][0]["location"] = "aquilo"
        self.assertFalse(finish_campaign(w, Mock()))
        self.assertNotIn("M8.4", w.mem["finished"])
        self.assertFalse(w.mem.get("goal_complete"))

    def test_other_hub_or_old_finish_does_not_count(self):
        w = arrival()
        w.registry.projects["ship"]["hub"] = 185
        self.assertIsNone(winning_arrival(w))
        w.registry.projects["ship"]["hub"] = 184
        w.frames["world"]["finish_tick"] -= 100
        self.assertIsNone(winning_arrival(w))

    def test_verified_arrival_ends_auto_and_persists_proof(self):
        w = arrival()
        store = Mock()
        self.assertTrue(finish_campaign(w, store))
        self.assertTrue(w.mem["goal_complete"])
        self.assertIn("M8.4", w.mem["finished"])
        self.assertEqual(w.mem["victory_receipt"]["platform"], 4)
        store.commit.assert_called_with(w.tick, "victory", w.mem["victory_receipt"], w.mem)
