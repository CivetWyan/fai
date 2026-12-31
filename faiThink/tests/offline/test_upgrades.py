from unittest import TestCase
from unittest.mock import patch

from faiThink.core.registry import slot_key
from faiThink.exec.executor import observed
from faiThink.plan.security import repeated_losses
from faiThink.skills.base import part
from faiThink.skills.upgrades import refit,acknowledge
from faiThink.social.ownership import check
from faiThink.tests.offline.test_long_run import board,build,install


class Upgrades(TestCase):
    def setUp(self):
        self.w=board()
        w=self.w
        w.frames["research"]["researched"]=["advanced-material-processing","automation-2"]
        w.me["build_distance"]=10
        w.frames["inv"]["main"].update(free=25,slots=[[1,"steel-furnace",2]])
        w.mem["factory_bus"]["stages"]["blue"]=["bus-chemical-science-pack"]
        self.p=build(w,"bus-steel-plate",[part("stone-furnace",5,4,section="steel-plate")],
                       kind="belt-smelt",transport="belt",product="steel-plate")
        self.row=install(w,self.p["id"],"stone-furnace",[5,4],312,recipe="steel-plate")
        self.fresh=patch.object(w,"fresh",return_value=True)
        self.fresh.start()
        self.addCleanup(self.fresh.stop)

    def test_old_unit_does_not_prove_upgrade(self):
        action=refit(self.w)
        self.assertIsNone(check(self.w,action))
        self.assertEqual(action.args["replace_unit"],312)
        self.assertFalse(observed(self.w,action))
        self.assertEqual(self.p["parts"][0]["item"],"stone-furnace")
        self.row.update(name="steel-furnace",unit=832)
        self.w.registry.refresh(self.w)
        self.assertTrue(observed(self.w,action))
        acknowledge(self.w,action,self.row)
        self.w.registry.installed(self.w.surface,self.row,self.p["id"],self.w.tick)
        self.assertEqual(self.p["parts"][0]["item"],"steel-furnace")
        self.assertEqual(self.p["confirmed"][slot_key(self.w.surface,[5,4])],"steel-furnace")
        self.assertEqual(self.p["upgrades"][0]["old"],312)
        self.assertIsNone(refit(self.w))

    def test_upgrade_rejects_changed_click_other_player_and_stale_unit(self):
        w=self.w
        for field,value in (("replace_unit",92),("x",6),("direction","west"),("item","assembling-machine-2")):
            action=refit(w)
            action.args[field]=value
            self.assertTrue(check(w,action))
        action=refit(w)
        w.mem["shared"]=True
        self.assertTrue(check(w,action))
        self.assertIsNone(refit(w))
        w.mem["shared"]=False
        self.row["unit"]=315
        self.assertTrue(check(w,action))

    def test_new_chemical_district_does_not_need_a_second_raid_to_earn_a_gun(self):
        from faiThink.plan.security import open_front
        w=self.w
        w.local["attacks"]=[dict(pos=[11.5,y],tick=w.tick-700,lost=True,name="transport-belt")
                            for y in (76.5,77.5)]
        self.assertEqual(next(open_front(w))["lost"],2)
        install(w,"guard-sector-12-78","gun-turret",[13,72],910,ammo=[["firearm-magazine",20]])
        w.registry.refresh(w)
        self.assertFalse(list(open_front(w)))

    def test_single_raid_against_second_plant_gets_two_guns_before_relaxing(self):
        from faiThink.plan import security
        from faiThink.planners import defense
        w=board()
        w.frames["research"]["researched"]=["gun-turret","stone-wall"]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",300],[2,"stone-brick",60]]
        build(w,"bus-power",[part("boiler",53,0)])["produced_tick"]=w.tick-6000
        install(w,"bus-station","steam-engine",[38.5,56.5],230)
        install(w,"guard-sector-38-52","gun-turret",[36,54],231,ammo=[["firearm-magazine",20]])
        w.local.update(attacks=[dict(name="steam-engine",lost=True,pos=[38.5,56.5],tick=w.tick-14000)],
                       nests={"east":dict(name="biter-spawner",pos=[147.5,40.5])})
        self.assertFalse(list(security.plant_losses(w)))
        w.local["attacks"].append(dict(name="steam-engine",lost=True,pos=[33.5,56.5],tick=w.tick-13900))
        w.registry.refresh(w)
        with patch.object(defense,"cover",return_value="guard") as fn:
            self.assertEqual(security.hold_sector(w,emergency=True),"guard")
            self.assertEqual(fn.call_args.args[-3:],(1,0,3))
            self.assertTrue(any(j.name=="guard-breach" and j.priority==723 for j in security.jobs(w)))
            install(w,"guard-sector-38-52","gun-turret",[36,58],232,ammo=[["firearm-magazine",20]])
            w.registry.refresh(w)
            self.assertIsNone(security.hold_sector(w,emergency=True))
            self.assertEqual(security.hold_sector(w),"guard")
            w.me.update(pos=[37,52])
            with patch.object(defense,"barricade",return_value="wall") as wall:
                self.assertEqual(security.protect_posts(w),"wall")
                self.assertEqual({x for x,y in wall.call_args.args[2]},{44})
        for hit in w.local["attacks"]:
            hit["tick"]-=60000
        self.assertFalse(list(security.plant_losses(w)))

    def test_repeated_loss_detected_independently_of_sector_boundaries(self):
        w=self.w
        w.local["attacks"]=[
            dict(lost=True,pos=[16.5,-70.5],tick=w.tick-4000,name="transport-belt"),
            dict(lost=True,pos=[38.5,-70.5],tick=w.tick-2000,name="transport-belt"),
            dict(lost=True,pos=[17.5,-70.5],tick=w.tick-800,name="transport-belt")]
        zones=list(repeated_losses(w))
        self.assertEqual(len(zones),1)
        self.assertEqual(zones[0]["waves"],2)
        self.assertEqual(zones[0]["pos"],[17.5,-70.5])
