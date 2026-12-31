from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from faiThink.core.runtime import Runtime
from faiThink.reflex import rescue
from faiThink.reflex.reflex import recovery
from faiThink.skills.base import walk
from faiThink.social.ownership import check
from faiThink.tests.offline.test_long_run import board


class RepeatedLoss(TestCase):
    def setUp(self):
        w=self.w=board()
        self.enterContext(patch.object(w,"fresh",return_value=True))
        w.me.update(health=250,max_health=250)
        w.mem.update(goal="auto",deaths=[])
        w.frames["research"]["researched"]=[*w.done,"military"]
        w.frames["inv"].update(guns=dict(slots=[]),ammo=dict(slots=[]))
        w.frames["inv"]["main"].update(slots=[[1,"iron-plate",60],[2,"copper-plate",20]],free=28)
        for x,t in ((158,w.tick-3900),(144,w.tick-2100)):
            w.event(dict(kind="died",pos=[x,-42],tick=t))

    def test_retreat_expires_on_death_even_if_next_frame_is_alive(self):
        w=self.w
        runtime=SimpleNamespace(wm=w,executor=SimpleNamespace(interrupted=False))
        w.mem["pending"]=dict(tick=w.tick-4300)
        self.assertTrue(Runtime.expired_walk(runtime))
        w.mem["pending"]["tick"]=w.tick-20
        self.assertFalse(Runtime.expired_walk(runtime))
        w.me["ticks_to_respawn"]=100
        self.assertTrue(Runtime.expired_walk(runtime))

    def test_escort_before_second_remote_visit(self):
        w=self.w
        rescue.original_pack(w)
        self.assertTrue(rescue.unsafe_departure(w,walk(w,[231,-43],"铁路",project="train")))
        self.assertIsNone(recovery(w))
        self.assertEqual(rescue.prepare_trip(w).args["recipe"],"submachine-gun")
        w.frames["inv"].update(guns=dict(slots=[[1,"submachine-gun",1]]),
                               ammo=dict(slots=[[1,"piercing-rounds-magazine",19]]))
        self.assertTrue(rescue.ready(w))
        self.assertFalse(rescue.unsafe_departure(w,walk(w,[231,-43],"铁路",project="train")))
        self.assertEqual(recovery(w).name,"walk_to")

    def test_recovery_picks_the_safe_side_of_a_nearby_swarm(self):
        from math import dist
        w=self.w
        rescue.original_pack(w)
        w.me["pos"]=[130,-44]
        w.view.update(origin=[64,-100],enemies=[["medium-biter","unit",164,-10]],
                      entities=[dict(name="character-corpse",type="character-corpse",pos=[154,-42],unit=158)],
                      entities_total=1)
        w.frames["inv"].update(guns=dict(slots=[[2,"submachine-gun",1]]),
                               ammo=dict(slots=[[2,"firearm-magazine",10]]))
        step=recovery(w)
        self.assertEqual(step.name,"walk_to")
        point=step.expect["pos"]
        self.assertGreater(dist(point,[164,-10]),35.6)
        self.assertLess(dist(point,[154,-42]),5.5)
        w.me["pos"]=point
        self.assertEqual(recovery(w).name,"pickup")
        w.view["enemies"].append(["medium-biter","unit",155,-20])
        self.assertIsNone(recovery(w))

    def test_mid_walk_sighting_survives_loss_of_vision(self):
        w=self.w
        c=w.mem["corpse"]
        c.update(guarded_return=True,pos=[179.94,-33.5])
        w.me["pos"]=[105,-26]
        w.view.update(origin=[32,-96],enemies=[["medium-biter","unit",179+i%4,-28+i] for i in range(12)])
        w.frames["inv"].update(guns=dict(slots=[[2,"submachine-gun",1]]),
                               ammo=dict(slots=[[2,"firearm-magazine",10]]))
        rescue.observe_ambush(w)
        self.assertGreaterEqual(c["safe_after"],w.tick+7200)
        w.view.update(origin=[-32,-96],enemies=[])
        self.assertIsNone(recovery(w))

    def test_repeated_ambush_does_not_interrupt_a_paid_port_or_send_us_blindly(self):
        w=self.w
        c=w.mem["corpse"]
        c.update(guarded_return=True,pos=[179.94,-33.5],approach_failures=2,
                 safe_after=w.tick-60,last_threat=w.tick-12500)
        w.local["dangers"]=[c]
        w.local["nests"]={"east":dict(pos=[182.5,11.5])}
        w.frames["inv"].update(guns=dict(slots=[[2,"submachine-gun",1]]),
                               ammo=dict(slots=[[2,"firearm-magazine",10]]))
        bus=w.mem["factory_bus"]
        bus["port_shift"]=dict(at=w.tick-4200,site="west")
        self.assertIsNone(recovery(w))
        bus.pop("port_shift")
        self.assertEqual(recovery(w).name,"walk_to")
        c.update(approach_failures=4)
        self.assertIsNone(recovery(w))
        c["last_threat"]=w.tick-40000
        self.assertEqual(recovery(w).name,"walk_to")

    def test_unique_earlier_pack_needs_a_clear_site_and_no_other_players(self):
        w=self.w
        w.mem["shared"]=True
        rescue.original_pack(w)
        self.assertEqual(w.mem["corpse"]["pos"],[144,-42])
        w.mem["shared"]=False
        rescue.original_pack(w)
        self.assertEqual(w.mem["corpse"]["pos"],[158,-42])
        w.me["pos"]=[154,-42]
        w.view.update(origin=[70,-110],entities=[dict(name="character-corpse",type="character-corpse",
                      pos=[x,-42],unit=x) for x in (144,158)],entities_total=2)
        w.view["enemies"]=[["medium-biter","unit",168,-45]]
        self.assertIsNone(recovery(w))
        w.view["enemies"]=[]
        self.assertIsNone(recovery(w))
        w.mem["corpse"]["safe_after"]=w.tick
        step=recovery(w)
        self.assertEqual(step.args["entity"],158)
        self.assertIsNone(check(w,step))
        self.assertEqual(step.effects["recovered_death"],w.mem["deaths"][-1])
        w.view["entities"].append(dict(w.view["entities"][-1],unit=159,pos=[159,-41]))
        self.assertIsNone(recovery(w))
