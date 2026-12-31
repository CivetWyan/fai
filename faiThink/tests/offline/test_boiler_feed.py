from unittest import TestCase

from faiThink.planners.boiler_feed import STAGE,SINK,targets,endpoints,due
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board,build,install


class BoilerFeed(TestCase):
    def setUp(self):
        w=self.w=board()
        w.mem["goal"]="auto"
        self.bus=w.mem["factory_bus"]
        main=[part("transport-belt",.5,y+.5,"north") for y in range(4,-4,-1)]
        build(w,SINK,main,transport="belt")
        build(w,"bus-crossfeed-coal",[part("fast-inserter",-.5,1.5,"east")],transport="belt")
        build(w,"bus-power",[part("boiler",12,12.5),part("boiler",12,17.5)],transport="belt")
        pid="bus-reserve-coal-1"
        self.reserve=build(w,pid,[part("transport-belt",8.5,.5,"south",block="link")],
                           kind="belt-mine",transport="belt",reserve_ore="coal",exhausted=1)
        install(w,pid,"transport-belt",[8.5,.5],211)
        install(w,SINK,"transport-belt",[.5,.5],212)

    def test_power_inlet_must_be_past_existing_crossfeed(self):
        w=self.w
        self.assertTrue(all(r["y"]<1.5 for r in targets(w)))
        self.assertEqual(endpoints(w),[[8.5,.5],[.5,.5]])
        self.assertFalse(due(w,self.bus))
        for i in range(2):
            install(w,"bus-power","boiler",[12,12.5+5*i],240+i,status="no_fuel")
        self.assertTrue(due(w,self.bus))
        self.bus["stages"][STAGE]=["connected"]
        self.assertFalse(due(w,self.bus))

    def test_no_diversion_of_another_ores_or_another_players_belt(self):
        w=self.w
        self.reserve["reserve_ore"]="iron-ore"
        self.assertEqual(endpoints(w),[])
        self.reserve["reserve_ore"]="coal"
        self.reserve["owner"]="foreign"
        self.assertEqual(endpoints(w),[])
        self.reserve["owner"]="self"
        w.registry.projects[SINK]["owner"]="foreign"
        self.assertEqual(endpoints(w),[])
