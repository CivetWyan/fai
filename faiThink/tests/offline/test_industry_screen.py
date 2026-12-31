"""A cluster of lost or replaced parts inside a firing sector is observable without enemy alerts."""
from unittest import TestCase
from unittest.mock import patch
from math import dist

from faiThink.plan.industry_screen import notice,reinforce,FLAME
from faiThink.skills.base import part
from faiThink.core.registry import position,slot_key
from faiThink.tests.offline.test_long_run import board,build,install


class IndustryScreen(TestCase):
    def setUp(self):
        w=self.w=board()
        self.enterContext(patch.object(w,"fresh",return_value=True))
        w.mem["goal"]="auto"
        w.mem["factory_bus"]["oil_connected"]=w.tick
        w.local["attacks"]=[]
        w.frames["research"]["researched"]=["gun-turret"]
        w.frames["inv"]["main"].update(free=24,slots=[[1,"gun-turret",1],[2,"piercing-rounds-magazine",40]])
        build(w,"flame-front",[part(FLAME,1.5,0,"east")],kind="flame",front=True)
        self.origin=[1.5,0]
        install(w,"flame-front",FLAME,self.origin,20)
        self.flame=w.registry.owned[slot_key(w.surface,self.origin)]
        self.flame["dir"]=4
        self.rows=[part("transport-belt",12.5+i,-3.5,"north") for i in range(10)]
        self.shop=build(w,"bus-chemicals",self.rows,kind="belt-science",transport="belt",produced_tick=10)
        self.shop.update(status="building",confirmed={
             slot_key(w.surface,position(r)):r["item"] for r in self.rows})

    def test_confirmed_losses_before_repair_and_unreported_rebuild_afterwards(self):
        w=self.w
        notice(w)
        order=w.local["industry_screens"]["guard-screen-flame-front"]
        self.assertGreaterEqual(order["loss"],8)
        self.assertIsNone(reinforce(w))
        for i,r in enumerate(self.rows):
            install(w,self.shop["id"],r["item"],position(r),30+i)
        self.shop.update(status="commissioning",installed=w.tick)
        w.local.pop("industry_screens")
        w.local.pop("screen_check")
        notice(w)
        action=reinforce(w)
        self.assertEqual(action.name,"place")
        self.assertGreaterEqual(dist(action.expect["pos"],self.origin),31)
        self.assertLess(dist(action.expect["pos"],order["anchor"]),4)
        self.assertEqual(reinforce(w).expect["pos"],action.expect["pos"])
        w.mem["shared"]=True
        self.assertIsNone(reinforce(w))

    def test_outer_line_requires_severe_damage_and_no_existing_forward_battery(self):
        from faiThink.plan.industry_screen import outer
        w=self.w
        notice(w)
        self.assertIsNone(outer(w))
        for i in range(10):
            r=part("pipe",12.5+i,-4.5)
            self.shop["parts"].append(r)
            self.shop["confirmed"][slot_key(w.surface,position(r))]="pipe"
        w.local.pop("screen_check")
        notice(w)
        point,tag,_,u,v=outer(w)
        self.assertEqual((u,v),(1,0))
        self.assertGreater(point[0]-7-self.origin[0],34)
        w.view["enemies"]=[["small-biter","unit",*point]]
        self.assertIsNone(outer(w))
        w.view["enemies"].clear()
        build(w,"front-other",[part(FLAME,point[0]-7,0,"east")],kind="flame",front=True)
        self.assertIsNone(outer(w))

    def test_unconfirmed_rows_and_lateral_damage_are_ineligible(self):
        w=self.w
        self.flame["dir"]=0
        notice(w)
        self.assertFalse(w.local.get("industry_screens"))
        w.local.pop("screen_check")
        self.flame["dir"]=4
        self.shop["confirmed"].clear()
        notice(w)
        self.assertFalse(w.local.get("industry_screens"))
