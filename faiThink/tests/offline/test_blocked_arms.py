import unittest
from faiThink.core.registry import slot_key
from faiThink.skills.base import part
from faiThink.skills.blocked_arms import incompatible,release
from faiThink.social.ownership import check
from faiThink.tests.offline.test_long_run import board,build,install


class BlockedArms(unittest.TestCase):
    def setUp(self):
        w=self.w=board()
        w.mem["factory_bus"]["stages"]["blue"]=[]
        w.frames["inv"]["main"].update(free=20,slots=[])
        pid="bus-logistic-science-pack"
        self.p=build(w,pid,[part("assembling-machine-1",4.5,.5,recipe="copper-cable"),
                            part("fast-inserter",3.5,2.5,"south")],transport="belt")
        self.machine=install(w,pid,"assembling-machine-1",[4.5,.5],91,type="assembling-machine",
                             recipe="copper-cable",status="item_ingredient_shortage")
        self.arm=install(w,pid,"fast-inserter",[3.5,2.5],92,type="inserter",dir=8,
                         drop=[3.5,1.5],hand=["iron-gear-wheel",1],status="waiting_for_space_in_destination")

    def test_only_incompatible_items_and_same_units(self):
        w=self.w
        arm=self.arm
        self.assertTrue(incompatible(w,arm))
        arm["hand"]=["copper-plate",1]
        self.assertIsNone(incompatible(w,arm))
        arm["hand"]=["iron-gear-wheel",1]
        self.machine["unit"]=93
        self.assertIsNone(incompatible(w,arm))

    def test_persistent_jam_clears_then_reuses_the_same_slot(self):
        w=self.w
        w.view["t"]-=175
        release(w)
        w.mem["factory_bus"]["blocked_arms"]={"92:91:iron-gear-wheel":w.tick-180}
        w.view["t"]=w.tick
        task=release(w)
        self.assertEqual(task.name,"pickup")
        self.assertIsNone(check(w,task))
        self.arm["hand"]=["copper-plate",1]
        self.assertIsNotNone(check(w,task))
        w.mem.update(task.effects)
        w.registry.owned.pop(slot_key(w.surface,self.arm["pos"]))
        w.by_pos.pop(tuple(self.arm["pos"]))
        w.view["entities"].remove(self.arm)
        w.frames["inv"]["main"]["slots"]=[[1,"fast-inserter",1]]
        action=release(w)
        self.assertEqual(action.name,"place")
        self.assertEqual(action.expect["pos"],self.arm["pos"])
        self.assertEqual(action.args["direction"],"south")
        self.assertIsNone(check(w,action))

    def test_live_alarms_require_two_distinct_observations_and_private_play(self):
        w=self.w
        w.view["t"]=w.tick
        self.assertIsNone(release(w))
        self.assertIsNone(release(w))
        self.assertEqual(len(w.mem["factory_bus"]["blocked_arms"]),1)
        w.mem["shared"]=True
        self.assertIsNone(release(w))
