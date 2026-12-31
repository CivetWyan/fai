from unittest import TestCase
from unittest.mock import patch

from faiThink.planners.green_support import DONOR, GREEN, SHOP, STAGE, due, observe
from faiThink.tests.offline.test_long_run import board, build, install


class GreenSupport(TestCase):
    def setUp(self):
        w=self.w=board()
        w.frames["research"]["researched"]=["fast-inserter"]
        self.bus=w.mem["factory_bus"]
        self.bus["stages"]["blue"]=[]
        for i,key in enumerate((DONOR,SHOP,"bus-second-iron-plate","bus-chemical-labs")):
            build(w,key,[dict(item="transport-belt",x=i+.5,y=25.5)])
        self.gear=install(w,SHOP,"assembling-machine-2",[3.5,3.5],45,recipe="iron-gear-wheel",
                          status="item_ingredient_shortage",input=[["iron-plate",1]])
        self.labs=[install(w,"bus-chemical-labs","lab",[10.5,i*4+.5],50+i,status="missing_science_packs",
                           input=[["automation-science-pack",2],["chemical-science-pack",2]]) for i in range(5)]

    def sample(self,elapsed=300):
        w=self.w
        w.status["server_tick"]=w.tick+elapsed
        w.view["t"]=w.tick
        w.registry.refresh(w)
        with patch.object(w,"fresh",return_value=True):
            observe(w,self.bus)

    def test_gear_shortages_reinforce_only_after_three_readings(self):
        self.sample()
        self.sample(0)
        self.sample()
        self.assertFalse(due(self.w))
        self.sample()
        self.assertTrue(due(self.w))
        self.bus["survey"]={STAGE:3}
        self.assertFalse(due(self.w))
        self.bus["survey"].clear()
        self.bus["stages"][STAGE]=["bridge"]
        self.assertFalse(due(self.w))

    def test_second_line_requires_both_intermediates_and_a_working_gear_feed(self):
        from faiThink.planners.green_support import ARMS
        w=self.w
        support=build(w,"bridge",[dict(item="transport-belt",x=2.5,y=12.5)])
        self.bus["stages"][STAGE]=["bridge"]
        support["status"]="building"
        machine=install(w,SHOP,"assembling-machine-2",[16.5,3.5],71,recipe="inserter",
                        status="item_ingredient_shortage",input=[["iron-gear-wheel",2]])
        for _ in range(3):
            self.sample()
        self.assertFalse(due(w,ARMS))
        support["status"]="installed"
        for _ in range(3):
            self.sample()
        self.assertFalse(due(w,ARMS))
        machine["input"].append(["electronic-circuit",2])
        self.sample()
        self.sample()
        self.assertFalse(due(w,ARMS))
        self.sample()
        self.assertTrue(due(w,ARMS))
        self.assertFalse(due(w))
        self.bus["stages"][ARMS]=["extra"]
        self.assertFalse(due(w,ARMS))

    def test_circuit_iron_uses_only_a_backed_up_inserter_belt(self):
        from faiThink.planners.green_support import ARMS,CIRCUITS
        w=self.w
        bridge=build(w,"arm-feed",[dict(item="fast-inserter",x=.5,y=15.5)])
        self.bus["stages"].update({STAGE:[DONOR],ARMS:[bridge["id"]]})
        arm=install(w,"arm-feed","fast-inserter",[.5,15.5],70,status="waiting_for_source_items")
        maker=install(w,SHOP,"assembling-machine-2",[16.5,3.5],71,recipe="electronic-circuit",
                      status="item_ingredient_shortage",input=[["copper-cable",6]])
        for _ in range(4):
            self.sample()
        self.assertFalse(due(w,CIRCUITS))
        arm["status"]="waiting_for_space_in_destination"
        maker["input"]=[]
        for _ in range(4):
            self.sample()
        self.assertFalse(due(w,CIRCUITS))
        maker["input"]=[["copper-cable",9]]
        for _ in range(3):
            self.sample()
        self.assertTrue(due(w,CIRCUITS))
        bridge["status"]="degraded"
        self.assertFalse(due(w,CIRCUITS))

    def test_belt_iron_requires_gears_and_surplus_at_the_previous_takeoff(self):
        from faiThink.planners.green_support import ARMS,CIRCUITS,BELTS
        w=self.w
        bridge=build(w,"circuit-feed",[dict(item="fast-inserter",x=.5,y=15.5)])
        self.bus["stages"].update({STAGE:[DONOR],ARMS:[DONOR],CIRCUITS:[bridge["id"]]})
        arm=install(w,"circuit-feed","fast-inserter",[.5,15.5],70,status="waiting_for_source_items")
        maker=install(w,SHOP,"assembling-machine-2",[16.5,3.5],71,recipe="transport-belt",
                      status="item_ingredient_shortage",input=[["iron-gear-wheel",2]])
        for _ in range(3):
            self.sample()
        self.assertFalse(due(w,BELTS))
        arm["status"]="waiting_for_space_in_destination"
        maker["input"]=[]
        for _ in range(3):
            self.sample()
        self.assertFalse(due(w,BELTS))
        maker["input"]=[["iron-gear-wheel",2]]
        for _ in range(3):
            self.sample()
        self.assertTrue(due(w,BELTS))
        bridge["status"]="degraded"
        self.assertFalse(due(w,BELTS))

    def test_long_arm_uses_verified_donor_and_own_power_no_replacement(self):
        from faiThink.planners.green_support import direct_intake,BELTS
        from faiThink.planners.bus_blocks import Block
        from faiThink.skills.base import part
        w=self.w
        w.frames["research"]["researched"].append("automation")
        m=part("assembling-machine-2",21.5,21.5,recipe="transport-belt")
        current=install(w,SHOP,m["item"],[21.5,21.5],311,recipe="transport-belt")
        pole=part("small-electric-pole",22.5,24.5)
        install(w,SHOP,pole["item"],[22.5,24.5],312)
        source=part("transport-belt",21.5,26.5,"east",material="iron-plate")
        def plan(land):
            return direct_intake(w,[m],[(21,26)],land,Block("base",[m,pole,source]),[22.5,24.5],BELTS)
        with patch("faiThink.planners.green_support.audit",return_value={"issues":[]}):
            blocks,edges=plan({(21,24)})
            self.assertEqual(edges,[])
            self.assertEqual(blocks[0].rows,[part("long-handed-inserter",21.5,24.5,"south")])
            with self.assertRaises(ValueError):
                plan(set())
            current["unit"]=555
            with self.assertRaises(ValueError):
                plan({(21,24)})

    def test_short_paid_bridge_can_finish_during_unrelated_rebuilds(self):
        from faiThink.planners.green_support import paid_link
        w=self.w
        self.bus.update(green_feed=dict(due=w.tick))
        self.bus["stages"][STAGE]=["bridge"]
        p=build(w,"bridge",[dict(item="transport-belt",x=2.5,y=12.5)],transport="belt")
        p.update(status="building")
        w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",1]]
        with patch.object(w,"fresh",return_value=True):
            self.assertEqual(paid_link(w),["bridge"])
            w.mem["shared"]=True
            self.assertEqual(paid_link(w),[])
            w.mem.pop("shared")
            w.frames["inv"]["main"]["slots"]=[]
            self.assertEqual(paid_link(w),[])

    def test_bridge_does_not_wait_for_distinct_copper_branch(self):
        from faiThink.planners.green_support import local_repair
        delayed=[dict(id="bus-second-link-second-copper-plate-copper-plate"),
                 dict(id="bus-regional-station")]
        self.assertTrue(local_repair(self.w,delayed))
        self.assertFalse(local_repair(self.w,delayed+[dict(id="bus-iron-plate")]))
        self.w.me["pos"]=[180,.5]
        self.assertFalse(local_repair(self.w,delayed))

    def test_gear_or_other_pack_shortages_alone_do_not_divert_iron(self):
        self.gear["status"]="full_output"
        for i in range(4):
            self.sample()
        self.assertFalse(due(self.w))
        self.gear["status"]="item_ingredient_shortage"
        for e in self.labs:
            e["input"]=[[GREEN,1]]
        for i in range(4):
            self.sample()
        self.assertFalse(due(self.w))
