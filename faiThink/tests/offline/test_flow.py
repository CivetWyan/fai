from unittest import TestCase

from faiThink.core.registry import position
from faiThink.planners import flow
from faiThink.skills.base import direction,part
from faiThink.tests.offline.test_long_run import board,build,install


class Supply(TestCase):
    def test_only_take_downstream_of_own_live_furnaces(self):
        w=board()
        key=flow.BANKS[0]
        rows=[part(flow.BELT,i+.5,.5,"east") for i in range(-2,7)]
        for i in (0,2,4):
            rows.extend([part("stone-furnace",i,3),part("inserter",i+.5,1.5,"south")])
        build(w,key,rows)
        for i,r in enumerate(rows):
            install(w,key,r["item"],position(r),100+i,dir=direction(r["direction"]),
                    recipe=flow.IRON,status="working" if r["x"]>0 else "no_fuel")
        fed=flow.downstream(w,key,flow.IRON)
        self.assertEqual([fed[(x,0)] for x in (0,1,2,4,6)],[0,0,1,2,2])
        w.at([3.5,.5])["unit"]+=1000
        self.assertEqual(flow.downstream(w,key,flow.IRON)[(6,0)],1)
        w.at([4.5,1.5])["dir"]=direction("north")
        self.assertEqual(flow.downstream(w,key,flow.IRON)[(6,0)],0)

    def test_repeated_starvation_resets_after_real_progress(self):
        w=board()
        b=w.mem["factory_bus"]
        b["stages"][flow.BLACK]=[flow.SHOP]
        build(w,flow.SHOP,[part("assembling-machine-2",1.5,1.5)])
        install(w,flow.SHOP,"assembling-machine-2",[1.5,1.5],1)
        e=w.registry.local(w.surface)[0]
        e.update(recipe="grenade",status="item_ingredient_shortage",input=[["coal",20]])
        def check(t):
            w.status["server_tick"]=t
            w.frames["view"]["t"]=w.frames["world"]["t"]=e["last"]=t
            flow.observe(w,b)
            return bool(flow.due(w))
        for t in (1000,1000,1000,1200,1400):
            self.assertFalse(check(t))
        e["products_finished"]=1
        self.assertFalse(check(1600))
        self.assertFalse(check(1900))
        self.assertTrue(check(2200))
        e["input"].append([flow.IRON,5])
        self.assertFalse(check(2400))
