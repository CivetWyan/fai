import unittest

from faiThink.planners import copper_support as feed
from faiThink.tests.offline.test_long_run import board,build
from faiThink.skills.base import part


def line():
    w=board()
    w.mem["goal"]="auto"
    b=w.mem["factory_bus"]
    b["stages"]["rocket-silo"]=["silo-1"]
    for pid in (feed.TAKE,feed.INLET,feed.SOURCE,feed.BANK):
        build(w,pid,[part("transport-belt",4.5,2.5)])
    build(w,feed.SHOP,[part("assembling-machine-2",4.5,6.5,recipe="copper-cable")])
    for i in range(3):
        w.registry.owned["f"+str(i)]=dict(name="steel-furnace",surface=w.surface,project=feed.BANK,
            status="full_output",output=[["copper-plate",100]],unit=i+1)
    w.registry.owned["c"]=dict(name="assembling-machine-2",surface=w.surface,project=feed.SHOP,
        status="item_ingredient_shortage",products_finished=12,recipe="copper-cable",unit=10)
    return w,b


def seen(w,t):
    w.status["server_tick"]=t
    for frame in w.frames.values():
        if isinstance(frame,dict):
            frame["t"]=t
    for e in w.registry.owned.values():
        e["last"]=t
    feed.observe(w,w.mem["factory_bus"])


class CopperSupport(unittest.TestCase):
    def test_starvation_is_a_sustained_observation(self):
        w,b=line()
        for t in (6000,6000,7800,9500):
            seen(w,t)
            self.assertFalse(feed.due(w,b))
        seen(w,9900)
        self.assertTrue(feed.due(w,b))
        b["survey"]={feed.STAGE:3}
        self.assertFalse(feed.due(w,b))
        b["survey"].clear()
        w.mem["shared"]=True
        self.assertFalse(feed.due(w,b))
        w.mem["shared"]=False
        b["stages"][feed.STAGE]=["link"]
        self.assertFalse(feed.due(w,b))

    def test_new_pole_bridge_allows_one_fresh_survey_budget(self):
        w,b=line()
        b["survey"]={feed.STAGE:3}
        build(w,"grid",[part("small-electric-pole",2.5,2.5)],district="reconnect")
        for t in (6000,7800,9900):
            seen(w,t)
        self.assertTrue(feed.due(w,b))
        b["survey"][feed.STAGE]=3
        seen(w,10400)
        self.assertFalse(feed.due(w,b))
        build(w,"next",[part("small-electric-pole",3.5,2.5)],district="reconnect")
        seen(w,10900)
        self.assertTrue(feed.due(w,b))

    def test_stepping_out_of_view_does_not_erase_or_forge_observations(self):
        w,b=line()
        seen(w,6000)
        for tick in (6600,7200,7800):
            w.status["server_tick"]=tick
            for frame in w.frames.values():
                if isinstance(frame,dict):
                    frame["t"]=tick
            feed.observe(w,b)
        self.assertEqual(b["circuit_copper"]["samples"],1)
        self.assertEqual(b["circuit_copper"]["at"],6000)
        seen(w,9600)
        self.assertFalse(feed.due(w,b))
        seen(w,10000)
        self.assertTrue(feed.due(w,b))

    def test_second_takeoff_requires_red_surplus_and_green_starvation(self):
        w,b=line()
        b["stages"][feed.STAGE]=[feed.LINK]
        green,take,inlet,link,_=feed.feeds(feed.SECOND)
        for pid in (take,inlet,link):
            build(w,pid,[part("transport-belt",4.5,2.5)])
        build(w,green,[part("assembling-machine-2",4.5,6.5,recipe="copper-cable")])
        own=w.registry.owned
        own["g"]=dict(own["c"],unit=20,project=green)
        for t in (6000,7800,9800):
            seen(w,t)
        self.assertFalse(feed.due(w,b))
        own["c"].update(status="full_output",output=[["copper-cable",8]])
        for t in (10200,12000,14100):
            seen(w,t)
        self.assertTrue(feed.due(w,b))
        self.assertEqual(feed.next_stage(b),feed.SECOND)
        w.status["server_tick"]=18100
        for frame in w.frames.values():
            if isinstance(frame,dict):
                frame["t"]=18100
        feed.observe(w,b)
        self.assertFalse(feed.due(w,b))
        self.assertEqual(b["green_copper"]["samples"],3)
        seen(w,18500)
        self.assertTrue(feed.due(w,b))
        own["c"].update(status="working")
        seen(w,19000)
        self.assertFalse(feed.due(w,b))
        b["stages"][feed.SECOND]=["second"]
        own["c"].update(status="full_output")
        for t in (20000,22000,24000):
            seen(w,t)
        self.assertFalse(feed.due(w,b))

    def test_occasional_plates_do_not_mask_a_large_deficit_on_the_second_line(self):
        for cycles,expected in ((23,True),(110,False)):
            w,b=line()
            b["stages"][feed.STAGE]=[feed.LINK]
            green,take,inlet,link,_=feed.feeds(feed.SECOND)
            for pid in (take,inlet,link):
                build(w,pid,[part("transport-belt",4.5,2.5)])
            rows=[part("assembling-machine-2",4.5+i*3,6.5,recipe="copper-cable") for i in range(4)]
            build(w,green,rows,forecast_rate=150)
            own=w.registry.owned
            for i in range(4):
                own[str(i)]=dict(own["c"],unit=20+i,project=green)
            own["c"].update(status="full_output",output=[["copper-cable",8]])
            own["0"]["status"]="working"
            for t in (6000,7800,9900):
                own["0"]["products_finished"]=12+int(cycles*(t-6000)/3900)
                seen(w,t)
            self.assertEqual(feed.due(w,b),expected)
            own["2"]["status"]="no_power"
            seen(w,10400)
            self.assertFalse(feed.due(w,b))

    def test_slow_progress_power_cuts_and_only_two_full_furnaces_do_not_divert_plates(self):
        for key,change in (("c",dict(products_finished=13)),("c",dict(status="no_power")),
                           ("f0",dict(output=[["copper-plate",3]])),("c",dict(input=[["copper-plate",1]]))):
            w,b=line()
            for t in (6000,7800):seen(w,t)
            w.registry.owned[key].update(change)
            seen(w,9900)
            self.assertFalse(feed.due(w,b))
