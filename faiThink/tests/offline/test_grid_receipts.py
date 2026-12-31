from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from faiThink.core.registry import position,slot_key
from faiThink.core.store import Store
from faiThink.planners.branches import foundation
from faiThink.planners.bus_audit import audit
from faiThink.skills.base import part
from faiThink.skills.grid_repair import local_bridge
from faiThink.tests.offline.test_long_run import board,build,install


class WorkshopGrid(TestCase):
    def setUp(self):
        w=self.w=board()
        self.fresh=patch.object(w,"fresh",return_value=True)
        self.fresh.start()
        self.addCleanup(self.fresh.stop)
        w.mem["goal"]="auto"
        w.mem["factory_bus"]["stages"]["blue"]=[]
        w.mem["power"]=dict(network=5,networks=[dict(id=427,generation_kw=0,load_kw=178)])
        w.frames["inv"]["main"].update(free=40,slots=[[1,"small-electric-pole",2]])
        self.live=[1.5,3.5]
        self.cold=[11.5,3.5]
        self.arm=[10.5,3.5]
        for pid,pt,net in (("main",self.live,5),("satellite",self.cold,427)):
            build(w,pid,[part("small-electric-pole",*pt)],transport="belt")
            install(w,pid,"small-electric-pole",pt,71+net,electric_net=net)
        p=build(w,"take",[part("fast-inserter",*self.arm)],transport="belt")
        self.arm_row=install(w,p["id"],"fast-inserter",self.arm,99,status="no_power",electric_net=427)
        w.registry.refresh(w)
        self.key=slot_key(w.surface,self.arm)
        w.registry.owned[self.key]["first"]=w.tick-720

    def test_reconnect_completed_island_while_other_work_is_damaged(self):
        w=self.w
        build(w,"other",[part("transport-belt",1.5,5.5)],transport="belt")["status"]="degraded"
        self.assertIsNotNone(local_bridge(w))
        p=w.registry.projects[w.mem["factory_bus"]["bridging"]]
        self.assertEqual(p["from_grid"],self.cold)
        self.assertEqual(p["to_grid"],self.live)
        self.assertEqual(len(p["parts"]),1)

    def test_started_or_independently_powered_grid_left_alone(self):
        w=self.w
        w.mem["power"]["networks"][0]["generation_kw"]=900
        self.assertIsNone(local_bridge(w))
        w.mem["power"]["networks"][0]["generation_kw"]=0
        w.registry.projects["take"].pop("installed")
        self.assertIsNone(local_bridge(w))
        self.assertNotIn("bridging",w.mem["factory_bus"])

    def test_laser_pole_is_audited_once_without_charge_or_chests(self):
        w=self.w
        site=w.registry.projects["satellite"]
        site["parts"].append(part("storage-chest",15.5,4.5))
        w.mem["factory_bus"]["jobs"].remove("satellite")
        w.mem["factory_bus"]["jobs"].remove("take")
        build(w,"grid",[part("small-electric-pole",6.5,3.5)],district="reconnect",
              from_grid=self.cold,to_grid=self.live)
        base=foundation(w)
        self.assertFalse(audit([base])["issues"])
        self.assertEqual([position(r) for r in base.rows].count(self.cold),1)
        self.assertNotIn("storage-chest",[r["item"] for r in base.rows])
        del w.registry.owned[slot_key(w.surface,self.cold)]
        self.assertNotIn(self.cold,[position(r) for r in foundation(w).rows])

    def test_unseen_unit_can_return_only_with_original_identity(self):
        w=self.w
        row=self.arm_row
        w.by_pos.pop(tuple(self.arm))
        w.registry.refresh(w)
        self.assertNotIn(self.key,w.registry.owned)
        for change in (dict(unit=100),dict(force="enemy"),dict(ghost="fast-inserter")):
            w.by_pos[tuple(self.arm)]=[dict(row,**change)]
            w.registry.refresh(w)
            self.assertNotIn(self.key,w.registry.owned)
        w.by_pos[tuple(self.arm)]=[row]
        w.mem["shared"]=True
        w.registry.refresh(w)
        self.assertNotIn(self.key,w.registry.owned)
        w.mem["shared"]=False
        w.registry.refresh(w)
        self.assertTrue(w.registry.owns(w.surface,row))
        self.assertEqual(w.registry.owned[self.key]["project"],"take")
        self.assertFalse(w.registry.projects["take"]["missing_units"])

    def test_laser_post_outside_bus_keeps_its_original_pole_identity(self):
        w=self.w
        pt=[16.5,5.5]
        p=build(w,"post",[part("small-electric-pole",*pt)],kind="laser-post")
        row=install(w,"post","small-electric-pole",pt,125)
        w.by_pos[tuple(pt)]=[]
        w.registry.refresh(w)
        self.assertFalse(w.registry.owns(w.surface,row))
        self.assertIn(slot_key(w.surface,pt),p["missing_units"])
        w.by_pos[tuple(pt)]=[row]
        w.registry.refresh(w)
        self.assertTrue(w.registry.owns(w.surface,row))

    def test_verified_rows_on_unfinished_feeder(self):
        w=self.w
        p=build(w,"spur",[part("transport-belt",5.5,6.5)],transport="belt")
        p.pop("installed")
        p["status"]="building"
        pt=[5.5,6.5]
        key=slot_key(w.surface,pt)
        row=install(w,"spur","transport-belt",pt,191)
        del w.registry.owned[key]
        with TemporaryDirectory() as d, Store(d) as store:
            store.commit(w.tick,"result",dict(verified=True,key="spur:place_belt_run::[5.5,6.5]",
                    sent_tick=w.tick,receipt=dict(ok=True,data=dict(placed=[dict(pos=pt,unit=191)]))))
            w.registry.recover_units(store,w.tick)
        self.assertEqual(p["missing_units"],{key:191})
        w.registry.refresh(w)
        self.assertTrue(w.registry.owns(w.surface,row))

    def test_old_save_replays_no_future_or_failed_receipt(self):
        w=self.w
        del w.registry.owned[self.key]
        with TemporaryDirectory() as d, Store(d) as store:
            for offset,ok,unit in ((0,True,99),(1,False,101),(3,True,102)):
                store.commit(w.tick+offset,"result",dict(verified=ok,key="take:place:fast-inserter",
                    sent_tick=w.tick+offset,receipt=dict(ok=True,data=dict(entity=dict(self.arm_row,unit=unit)))))
            w.registry.recover_units(store,w.tick+1)
        self.assertEqual(w.registry.projects["take"]["missing_units"],{self.key:99})
        self.assertNotIn(self.key,w.registry.owned)
        w.registry.refresh(w)
        self.assertTrue(w.registry.owns(w.surface,self.arm_row))
