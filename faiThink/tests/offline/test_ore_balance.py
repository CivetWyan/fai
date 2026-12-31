"""Relieve an exhausted iron bank without cutting or replacing either old outlet."""
from unittest import TestCase
from unittest.mock import Mock,patch

from faiThink.core.registry import slot_key
from faiThink.plan import ore_balance as ob
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board,build,install


class OreBalance(TestCase):
    def setUp(self):
        w=self.w=board()
        w.mem["goal"]="auto"
        w.mem["factory_bus"]["oil_connected"]=w.tick
        w.frames["research"]["researched"]=["fast-inserter"]
        self.drills=[]
        for i in range(2):
            key=("bus-iron-plate","bus-second-iron-plate")[i]
            row=[part("stone-furnace",2*x,i*8,section="iron-plate") for x in range(12)]
            build(w,key,row)
            for x in range(12):
                install(w,key,"stone-furnace",[2*x,i*8],400+i*20+x,
                        status="no_ingredients" if i==0 and x>=3 else "working")
            mine=("bus-mine-iron-ore","bus-second-iron-ore")[i]
            row=[part("electric-mining-drill",x*3+.5,20.5+i*7) for x in range(15)]
            build(w,mine,row)
            for x in range(15):
                pos=[x*3+.5,20.5+i*7]
                state="working"
                if i and x>=8:
                    state="waiting_for_space_in_destination"
                if not i and x>=2:
                    state="no_minable_resources"
                install(w,mine,"electric-mining-drill",pos,500+i*20+x,status=state)
                self.drills.append(w.registry.owned[slot_key(w.surface,pos)])

    def test_donor_requires_proven_blocked_output_and_a_capacity_margin(self):
        self.assertEqual(ob.deficit(self.w),0)
        for d in self.drills[-7:]:
            d.update(status="working")
        self.assertIsNone(ob.deficit(self.w))
        for d in self.drills[-7:]:
            d.update(status="waiting_for_space_in_destination",last=self.w.tick-3600)
        self.assertIsNone(ob.deficit(self.w))
        for d in self.drills[-7:]:
            d.update(last=self.w.tick)
        for r in self.w.registry.projects["bus-second-iron-plate"]["parts"]:
            r["item"]="steel-furnace"
        self.assertIsNone(ob.deficit(self.w))

    def test_arm_and_bend_are_checked_against_power_and_materials(self):
        w=self.w
        src=part("transport-belt",3.5,-9.5,"east",material=ob.ORE)
        dst=part("transport-belt",6.5,-11.5,"south",material=ob.ORE)
        pole=part(ob.POLE,.5,-9.5)
        build(w,"reserve",[src],reserve_ore=ob.ORE,exhausted=1)
        install(w,"reserve",src["item"],[3.5,-9.5],811,dir=4)
        install(w,"bus-iron-plate",ob.POLE,[.5,-9.5],812)
        w.registry.owned[slot_key(w.surface,[.5,-9.5])]["electric_net"]=5
        report=dict(issues=[],materials=[[ob.ORE],[ob.ORE],[]])
        with patch.object(ob,"foundation",return_value=ob.Block("main",[src,dst,pole])), \
             patch.object(ob,"outlets_to_protect",return_value=set()), \
             patch("faiThink.plan.feed_repair.live_belts",return_value=[dst]), \
             patch.object(ob,"audit",return_value=report) as audit:
            block=ob.crossing(w,0)
            self.assertEqual([r["item"] for r in block.rows],[ob.POLE,"fast-inserter"]+[ob.BELT]*3)
            self.assertEqual(block.rows[1]["direction"],"south")
            self.assertEqual(audit.call_count,2)
            report["materials"][0].append("coal")
            self.assertIsNone(ob.crossing(w,0))

    def test_only_three_distinct_views_can_open_a_single_order(self):
        w=self.w
        store=Mock()
        link=ob.Block("crossfeed-iron-ore",[part("fast-inserter",5.5,4.5)])
        with patch.object(w,"fresh",return_value=True),patch.object(ob,"crossing",return_value=link), \
             patch("faiThink.skills.district.construct",return_value="install"):
            for i in (0,1,1,2):
                w.status.update(server_tick=w.tick+300,mirror_tick=w.tick+300)
                w.view["t"]=i+1
                result=ob.balance(w,store)
                self.assertEqual(result,"install" if i==2 else None)
            ob.balance(w,store)
        self.assertEqual(w.mem["factory_bus"]["jobs"].count(ob.KEY),1)
        self.assertEqual(store.commit.call_count,1)
