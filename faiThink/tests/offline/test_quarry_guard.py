"""Combat and outlet selection on a depleted starter quarry."""
import unittest

from faiThink.core.registry import slot_key
from faiThink.exec.executor import observed
from faiThink.plan.feed_repair import DRILL, deposits
from faiThink.plan.regional import need_remote
from faiThink.planners import quarry_guard as guard, sortie
from faiThink.skills.base import part
from faiThink.social.ownership import check
from faiThink.tests.offline.test_arsenal import equipped
from faiThink.tests.offline.test_long_run import build, install


def scene():
    w=equipped()
    w.mem["factory_bus"]=dict(jobs=[],surface=w.surface,count=0,stages=dict(blue=[],concrete=[]))
    w.view.update(grid=["."*240]*160,origin=[-80,-80],entities=[],entities_total=0)
    w.me.update(pos=[0,0])
    for i in range(2):
        name=("bus-mine-stone","bus-reserve-stone-1")[i]
        rows=[part(DRILL,-50+j*4,8+4*i) for j in range(2)]
        if i==0:
            rows.append(part("transport-belt",-52.5,9.5,section="stone"))
        build(w,name,rows,kind="belt-mine",**(dict(reserve_ore="stone",exhausted=0) if i else {}))
        for j in range(2):
            install(w,name,DRILL,[-50+j*4,8+4*i],110+2*i+j,
                    status="working" if i and j else "no_minable_resources")
    for i,x in enumerate([0,36]):
        name=("defense-1",sortie.FIELD+"22")[i]
        build(w,name,[part("gun-turret",x,0)])
        install(w,name,"gun-turret",[x,0],150+i)
        w.registry.owned[slot_key(w.surface,[x,0])]["ammo"]=[["piercing-rounds-magazine",16]]
    w.local["nests"]={"w":dict(pos=[70,0],tick=w.tick,name=guard.WORM)}
    w.local["resources"]={"stone":{"a":dict(pos=[80,10],amount=50000,count=55)}}
    return w


class Quarry(unittest.TestCase):
    def test_standoff_inside_the_cover_gun_uses_accessible_floor(self):
        from math import dist
        w=scene()
        w.me["pos"]=[34.14,1.01]
        w.me["gun_index"]=3
        w.view["enemies"]=[[guard.WORM,"turret",70,0,200]]
        for j in (79,80):
            w.view["grid"][j]="."*115+"##"+"."*123
        point=guard.firing_tile(w,[36,0],[70,0])
        self.assertIsNotNone(point)
        self.assertEqual(w.tile(point),".")
        self.assertLessEqual(dist(point,[70,0]),33.7)
        mission=dict(target=[70,0],home=[0,0],pid=sortie.FIELD+"22",
                     deadline=w.tick+4200,deaths=0,start=w.tick,scout=False)
        w.local["sortie"]=mission
        step=guard.engage(w,mission)
        self.assertEqual(step.name,"walk_to")
        self.assertEqual(step.expect["pos"],point)
        self.assertEqual(guard.engage(w,mission).project,"withdraw")
        mission.pop("returning")
        w.me["pos"]=point
        self.assertEqual(guard.engage(w,mission).name,"shoot")

    def test_no_motion_outside_walk_tolerance_is_not_a_verified_arrival(self):
        from faiThink.exec.executor import missed_walk
        from faiThink.skills.base import walk
        w=scene()
        w.me["pos"]=[34.14,1.01]
        step=walk(w,[35.58,.23],"射击点",tol=.6)
        self.assertTrue(observed(w,step))
        self.assertTrue(missed_walk(w,step,{"walk_from":list(w.pos)}))
        self.assertFalse(missed_walk(w,step,{"walk_from":[0,0]}))
        self.assertFalse(missed_walk(w,step,{}))
        step.expect.update(interaction=[35,4],radius=6)
        self.assertFalse(missed_walk(w,step,{"walk_from":list(w.pos)}))


    def test_retirement_and_no_pressure_to_attack_if_already_accessible(self):
        w=scene()
        self.assertEqual(need_remote(w,"stone",list(deposits(w,"stone"))),0)
        self.assertEqual(guard.objective(w)["home"],[0,0])
        w.local["resources"]["stone"]["other"]=dict(pos=[-180,40],amount=70000,count=60)
        self.assertIsNone(guard.objective(w))

    def test_cancel_if_cover_lost_spawner_present_or_wrong_worm(self):
        for case in ("post","spawner","worm","rockets"):
            w=scene()
            if case=="post":
                w.registry.owned.pop(slot_key(w.surface,[36,0]))
            if case=="spawner":
                w.local["nests"]["s"]=dict(name="biter-spawner",pos=[76,2])
            if case=="worm":
                w.local["nests"]["w"]["name"]="big-worm-turret"
            if case=="rockets":
                w.frames["inv"]["ammo"]["slots"][-1][2]=6
            self.assertIsNone(guard.objective(w),case)

    def test_only_confirm_target_loss_after_a_direct_sighting(self):
        w=scene()
        w.me["gun_index"]=3
        kit=guard.objective(w)
        w.view["enemies"]=[[guard.WORM,"turret",70,0,200]]
        self.assertEqual(guard.prepare(w,kit,self.fail).name,"walk_to")
        w.me["pos"]=[36,0]
        step=sortie.advance(w)
        self.assertEqual(step.name,"shoot")
        self.assertTrue(step.args["worm_only"] and step.args["hold_position"])
        self.assertNotIn("spawner_only",step.args)
        self.assertIsNone(check(w,step))
        self.assertFalse(observed(w,step))
        w.view["enemies"][0][-1]=60
        self.assertTrue(observed(w,step))
        w.view["enemies"]=[]
        self.assertEqual(sortie.advance(w).project,"withdraw")
        self.assertEqual(w.local["sortie"]["cleared"],w.tick)
        w.me["pos"]=[0,0]
        self.assertIsNone(sortie.advance(w))
        self.assertTrue(w.local["raids"][-1]["worm"])

    def test_abort_instead_of_shooting_on_a_new_unit_or_empty_site(self):
        for enemies in ([],[[guard.WORM,"turret",70,0,200],["small-biter","unit",65,0]]):
            w=scene()
            w.view["enemies"]=enemies
            guard.prepare(w,guard.objective(w),self.fail)
            self.assertNotIn("sortie",w.local)
            self.assertFalse(w.local["raids"][-1]["cleared"])
