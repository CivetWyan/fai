"""Failures observed around a razed fuel stop and a blocked industrial district."""
from math import dist
from unittest import TestCase

from faiThink.plan.brace import brace
from faiThink.plan.field_repair import remember_loss
from faiThink.reflex.reflex import exposed_to_swarm
from faiThink.skills import rail_recovery as recovery
from faiThink.social.ownership import check
from faiThink.tests.offline.test_rail_network import board,network,route


class Recovery(TestCase):
    def setup_route(self):
        w=board()
        p=network(w,route())
        p.update(train_id=9,cars=[48740,48741],names=["Load","Drop","Fuel"],
                 produced_tick=9000,auto_tick=8500,primed=8450,status="running")
        w.frames["world"].update(trains=[],station_names=["Load","Drop","Rebuilt"])
        for i,car in enumerate(p["rolling"]):
            x,y=car["pos"]
            remember_loss(w,dict(pos=[x-1.46,y],name=car["item"],lost=True,tick=w.tick-2200+i*1200))
        return w,p

    def test_queue_protection_only_covers_the_actual_local_rail_order(self):
        from faiThink.plan.rail_network import assembling_here
        w,p=self.setup_route()
        p.pop("cars")
        w.me["pos"]=[22,26]
        w.mem["active_job"]=dict(name="rail-network",last=w.tick-5)
        w.me["crafting_queue"]=[["locomotive",1]]
        self.assertTrue(assembling_here(w,p))
        p["cars"]=[77]
        self.assertFalse(assembling_here(w,p))
        w.me["crafting_queue"]=[["cargo-wagon",1]]
        self.assertTrue(assembling_here(w,p))
        w.me["pos"]=[190,26]
        self.assertFalse(assembling_here(w,p))

    def test_replacement_drag_agrees_with_destroyed_curved_rail(self):
        from faiThink.skills import rail_network
        from faiThink.core.registry import position,slot_key
        w,p=self.setup_route()
        r=p["rails"][0]
        pos=position(r)
        e=dict(name="entity-ghost",unit=909,ghost=r["item"],pos=pos,dir=r["direction"])
        wreck=dict(name=r["item"]+"-remnants",type="rail-remnants",pos=pos,force="neutral")
        w.by_pos[tuple(pos)]=[wreck,e]
        w.view["entities"].extend([wreck,e])
        w.me["cursor"]=dict(name="rail",count=3)
        p["held"]="rail"
        self.assertFalse(rail_network.open_piece(w,p,r))
        p["confirmed"]={slot_key(w.surface,pos):r["item"]}
        self.assertTrue(rail_network.open_piece(w,p,r))
        step=rail_network.ground(w,p)
        self.assertEqual(step.name,"lay_ground_track")
        self.assertIsNone(check(w,step))
        e["dir"]+=8
        self.assertTrue(check(w,step))
        e["dir"]-=8
        e["force"]="enemy"
        self.assertTrue(check(w,step))

    def test_surviving_service_can_only_restore_original_name_on_rebuilt_stop(self):
        from faiThink.exec.executor import observed
        w,p=self.setup_route()
        d=dict(x=23,y=29,direction=4,item="train-stop",role="fuel",track=[23,27])
        p.update(stops=[d],rail_checks=dict(fuel=dict(name="Fuel",unit=31,rails=[32])))
        track=dict(pos=[23,27],unit=32,name="straight-rail")
        station=dict(pos=[23,29],unit=33,name="train-stop",dir=4,rail=32,station="Rebuilt")
        for e in (station,track):
            w.view["entities"].append(e)
            w.by_pos[tuple(e["pos"])]=[e]
            w.registry.installed(w.surface,e,p["id"],w.tick)
        w.me["pos"]=[21,29]
        w.frames["inv"].pop("opened",None)
        self.assertEqual(recovery.restore_stop(w,p,d).name,"open_gui")
        w.frames["inv"]["opened"]=dict(unit=33)
        step=recovery.restore_stop(w,p,d)
        self.assertEqual(step.name,"change_train_stop_station")
        self.assertFalse(check(w,step))
        step.args["name"]="Other"
        self.assertTrue(check(w,step))
        step.args["name"]="Fuel"
        w.frames["inv"]["opened"]["unit"]=88
        self.assertTrue(check(w,step))
        w.frames["inv"]["opened"]["unit"]=33
        station.update(rail=100)
        self.assertTrue(check(w,step))
        station.update(rail=32)
        self.assertFalse(observed(w,step))
        station.update(station="Fuel")
        self.assertTrue(observed(w,step))

    def test_wrecks_and_a_second_train_list_are_required(self):
        w,p=self.setup_route()
        self.assertFalse(recovery.missing(w,p))
        self.assertIsNone(recovery.inspect(w,p))
        self.assertIn("cars",p)
        p["absent_since"]-=420
        self.assertTrue(recovery.missing(w,p))
        w.view["entities"]=[dict(pos=[13,27],name="cargo-wagon",unit=1234)]
        self.assertIsNone(recovery.inspect(w,p))
        self.assertIn("cars",p)
        w.view["entities"].clear()
        self.assertIsNone(recovery.inspect(w,p))
        self.assertNotIn("train_id",p)
        self.assertNotIn("auto_tick",p)
        self.assertNotIn("produced_tick",p)
        self.assertEqual(p["lost_trains"][0]["cars"],[48740,48741])
        old=dict(unit=33,name="Fuel")
        new=dict(unit=34,station="Rebuilt")
        self.assertTrue(recovery.replacement_name(w,p,old,"fuel",new))
        self.assertFalse(recovery.replacement_name(w,p,old,"fuel",dict(new,unit=33)))
        p["extension"]=dict(project="oil")
        self.assertFalse(recovery.replacement_name(w,p,old,"fuel",new))

    def test_station_alone_partial_loss_and_old_reports_cannot_duplicate_a_train(self):
        w,p=self.setup_route()
        p["absent_since"]=12000
        w.frames["world"]["trains"]=[dict(id=9,state="no_path")]
        self.assertFalse(recovery.missing(w,p))
        w.frames["world"]["trains"]=[]
        p["absent_since"]=12000
        self.assertTrue(recovery.missing(w,p))
        w.local["rail_losses"][1]["tick"]=8100
        self.assertFalse(recovery.missing(w,p))
        w.local["rail_losses"][1].update(tick=15000,pos=[199,35])
        self.assertFalse(recovery.missing(w,p))
        w.local["rail_losses"]=[]
        self.assertFalse(recovery.missing(w,p))

    def test_carried_cover_after_fleeing_a_large_wave_does_not_send_worker_back(self):
        w=board()
        w.mem["goal"]="auto"
        w.me.update(pos=[80.5,0.5],reach=10,build_distance=10)
        w.view["origin"]=[0,-64]
        w.frames["inv"]["main"]["slots"]=[[1,"gun-turret",2],[2,"piercing-rounds-magazine",20]]
        w.view["enemies"]=[["small-spitter","unit",102.+i*.15,1.+i%6] for i in range(13)]
        self.assertIsNotNone(exposed_to_swarm(w))
        self.assertIsNone(brace(w))
        w.local["attacks"]=[dict(lost=True,tick=w.tick-500,pos=[105,2])]
        step=brace(w)
        self.assertEqual(step.name,"place")
        self.assertLessEqual(dist(step.expect["pos"],w.pos),8)
        self.assertGreater(step.expect["pos"][0],81)
        self.assertFalse(check(w,step))
        w.local["swarm_front"]["tick"]-=1801
        self.assertIsNone(brace(w))
