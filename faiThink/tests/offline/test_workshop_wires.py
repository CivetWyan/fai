from unittest import TestCase
from unittest.mock import patch
from collections import Counter

from faiThink.core.registry import position
from faiThink.exec.executor import observed
from faiThink.planners.pole_wires import wires
from faiThink.skills.base import part
from faiThink.skills.wiring import repair
from faiThink.social.ownership import check
from faiThink.tests.offline.test_long_run import board,build,install


class WorkshopWires(TestCase):
    def setUp(self):
        w=self.w=board()
        w.mem["goal"]="auto"
        w.me["reach"]=10
        self.patch=patch.object(w,"fresh",return_value=True)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.rows=[part("small-electric-pole",.5,2.5),part("small-electric-pole",4.5,3.5)]
        self.p=build(w,"test",self.rows,transport="belt",robot_done=101,use_robots="port")
        w.mem["power"]=dict(network=5,networks=[dict(id=435,generation_kw=0,load_kw=155)])
        self.a,self.b=[install(w,"test",r["item"],position(r),unit,electric_net=grid,
                            wire_reach=7.5,wires=[]) for unit,grid,r in zip((11,12),(5,435),self.rows)]

    def test_pickup_motor_requires_its_own_island(self):
        from faiThink.plan.launch_window import reconnect_pickup
        w=self.w
        pickup=build(w,"product-bin",[part("inserter",4.5,4.5)],kind="pickup",transport="belt")
        install(w,pickup["id"],"inserter",[4.5,4.5],75,electric_net=435,status="no_power")
        w.registry.refresh(w)
        self.assertEqual(reconnect_pickup(w,pickup).args,dict(source=11,target=12))
        with patch.dict(pickup,owner="other"):
            self.assertIsNone(reconnect_pickup(w,pickup))
        w.mem["power"]["networks"][0]["generation_kw"]=60
        self.assertIsNone(reconnect_pickup(w,pickup))

    def test_click_between_different_grids_and_read_back_both_poles(self):
        w=self.w
        step=repair(w,{435})
        self.assertEqual(step.args,dict(source=11,target=12))
        self.assertIsNone(check(w,step))
        self.assertFalse(observed(w,step))
        self.b["electric_net"]=5
        self.assertFalse(observed(w,step))
        self.a["wires"].append(dict(unit=12))
        self.assertTrue(observed(w,step))
        self.assertTrue(check(w,step))
        self.assertIsNone(repair(w,{435}))

    def test_do_not_toggle_existing_wires_or_join_live_grids(self):
        w=self.w
        step=repair(w,{435})
        for change in (dict(wires=[dict(unit=12)]),dict(wires=[{}]*5),dict(unit=13),dict(force="enemy"),
                       dict(wire_reach=2),dict(electric_net=435)):
            with patch.dict(self.a,change):
                self.assertTrue(check(w,step))
        with patch.dict(w.mem,shared=True):
            self.assertTrue(check(w,step))
        with patch.dict(w.mem["power"]["networks"][0],generation_kw=900):
            self.assertTrue(check(w,step))
        self.assertIsNone(check(w,step))
        w.me["pos"]=[-23.5,.5]
        self.assertEqual(repair(w,{435}).name,"walk_to")
        self.assertTrue(check(w,step))

    def test_blueprint_connects_a_forest_without_exceeding_reach_or_terminals(self):
        rows=[part("small-electric-pole",i,j) for i in (0,3,6,9) for j in (0,4,6,10)]
        edges=wires(rows+[part("small-electric-pole",25,0)])
        self.assertEqual(len(edges),15)
        degree=Counter(i for e in edges for i in e[::2])
        self.assertEqual(set(degree),set(range(1,17)))
        self.assertLessEqual(max(degree.values()),5)
        self.assertTrue(all(e[1::2]==[5,5] for e in edges))
