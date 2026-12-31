from unittest import TestCase
from unittest.mock import patch

from faiThink.core.registry import slot_key
from faiThink.plan.mine_screen import armed,exposed,restore
from faiThink.plan.rail_network import feed_priority
from faiThink.skills.base import part
from faiThink.skills.military import TOWER,AP
from faiThink.tests.offline.test_long_run import board,build,install


class Field(TestCase):
    def setUp(self):
        self.w=w=board()
        self.enterContext(patch.object(w,"fresh",return_value=True))
        w.mem["goal"]="auto"
        w.me.update(health=250,max_health=250)
        w.frames["research"]["researched"]=[*w.done,TOWER,"automation","electronics"]
        w.frames["inv"]["main"].update(free=28,slots=[[1,AP,75],[2,"iron-plate",140],
                           [3,"copper-plate",20],[4,"electric-mining-drill",3]])

    def test_protect_actual_losses_until_magazines_seen(self):
        w=self.w
        bus=w.mem["factory_bus"]
        w.me["pos"]=[201,5]
        w.view["origin"]=[120,-80]
        build(w,"mine",[part("electric-mining-drill",218.5,18.5)],kind="belt-mine",
              capacity=dict(center=[221,19]))
        pid="guard-sector-222-24"
        g=build(w,pid,[part(TOWER,226,25)],kind="defense")
        g.update(status="degraded",confirmed={slot_key(w.surface,[226,25]):TOWER})
        w.local["breaches"]=[dict(pos=[222.5,23.5],tick=w.tick-2800,lost=14,waves=1)]
        self.assertIsNone(exposed(w,bus))
        w.local["breaches"][0]["waves"]=3
        self.assertEqual(exposed(w,bus)[0],pid)
        self.assertEqual(restore(w,g).name,"craft")
        w.view["enemies"]=[["medium-biter","unit",237,27]]
        self.assertIsNone(exposed(w,bus))
        w.view["enemies"]=[]
        w.frames["inv"]["main"]["slots"].append([5,TOWER,1])
        self.assertEqual(restore(w,g).name,"place")
        row=install(w,pid,TOWER,[226,25],997,ammo=[])
        self.assertFalse(armed(w,g))
        self.assertEqual(restore(w,g).name,"insert")
        row["ammo"]=[[AP,16]]
        w.registry.refresh(w)
        self.assertTrue(armed(w,g))
        self.assertIsNone(exposed(w,bus))

    def test_paid_rolling_stock_has_its_own_bounded_commissioning_trip(self):
        from faiThink.plan.rail_network import paid_trip,assembling_here
        w=self.w
        train=dict(id="branch",owner="self",traffic="right",kind="rail-network",status="installed",
                   shared_with="main",surface="nauvis",connected=10,installed=20,initial_coal=20,parts=[],
                   rolling=[dict(item="locomotive",pos=[242,-41]),dict(item="cargo-wagon",pos=[235,-41])])
        slots=w.frames["inv"]["main"]["slots"]
        slots.extend([[5,"locomotive",1],[6,"coal",20]])
        self.assertFalse(paid_trip(w,train))
        slots.append([7,"cargo-wagon",1])
        self.assertTrue(paid_trip(w,train))
        train["commission_visit"]["tick"]-=7200
        self.assertFalse(paid_trip(w,train))
        slots.pop(4)
        train["cars"]=[8011]
        self.assertTrue(paid_trip(w,train))
        train["switch_hold"]=True
        self.assertFalse(paid_trip(w,train))
        train.pop("switch_hold")
        w.mem["active_job"]=dict(name="rail-network",last=w.tick)
        with patch.object(type(w),"queued",{"cargo-wagon":1}):
            self.assertTrue(assembling_here(w,train))
            train["auto_tick"]=w.tick
            self.assertFalse(assembling_here(w,train))

    def test_locomotive_only_takes_stalled_surplus_if_construction_bin_is_empty(self):
        from faiThink.skills.train_order import spare_engines
        w=self.w
        w.frames["research"]["researched"]=[*w.done,"railway","engine","steel-processing"]
        rail=dict(id="branch",connected=10,shared_with="main")
        engine="engine-unit"
        depot=build(w,"defense-engines",[part("iron-chest",3.5,3.5)],kind="pickup",
                    bins={engine:dict(pos=[3.5,3.5])},transport="belt")
        install(w,depot["id"],"iron-chest",[3.5,3.5],205,items=[])
        line=build(w,"bus-electric-engine-unit",[part("assembling-machine-2",6.5,6.5)],kind="belt-line",
                   transport="belt",produced_tick=10)
        row=install(w,line["id"],"assembling-machine-2",[6.5,6.5],207,recipe=engine,
                    status="full_output",output=[[engine,4]])
        w.registry.refresh(w)
        def choose():
            return spare_engines(w,rail,{"locomotive":1})
        self.assertEqual(choose().args,dict(entity=207,item=engine,count=4))
        row["status"]="working"
        self.assertIsNone(choose())
        row["status"]="full_output"
        w.registry.owned[slot_key(w.surface,[3.5,3.5])]["items"]=[[engine,2]]
        self.assertIsNone(choose())
        rail["switch_hold"]=dict(train=4)
        self.assertIsNone(choose())

    def test_mine_repair_yields_only_to_proven_furnace_outage(self):
        w=self.w
        build(w,"silo-1",[part("rocket-silo",9.5,7.5)],departures=[dict(first=True)])
        old=build(w,"bus-second-copper-ore",[part("electric-mining-drill",2.5,8.5)])
        kiln=build(w,"bus-second-copper-plate",[part("stone-furnace",x,2) for x in (2,4,6)])
        feeder=build(w,"spur",[part("transport-belt",.5,6.5)],reserve_ore="copper-ore",
                     rail_project="branch",exhausted=1)
        rail=build(w,"branch",[part("rail-signal",7.5,8.5)],kind="rail-network",mine="spur",
                   traffic="right",shared_with="main",product="copper-ore")
        for x in (2,4,6):
            install(w,kiln["id"],"stone-furnace",[x,2],990+x,status="no_ingredients")
        self.assertFalse(feed_priority(w,feeder,rail))
        old["dry_slots"]={slot_key(w.surface,[2.5,8.5]):w.tick}
        self.assertTrue(feed_priority(w,feeder,rail))
        rail["restock_since"]-=10800
        self.assertFalse(feed_priority(w,feeder,rail))
        rail["restock_since"]-=3600
        self.assertTrue(feed_priority(w,feeder,rail))
        w.registry.owned[slot_key(w.surface,[4,2])]["status"]="working"
        self.assertFalse(feed_priority(w,feeder,rail))
