"""Defence regressions for the real alert, inventory and chart frame formats."""
import unittest
from unittest.mock import Mock

from faiThink.exec.executor import observed
from faiThink.plan.security import jobs
from faiThink.planners import defense, sortie, threats
from faiThink.reflex.reflex import emergency
from faiThink.skills import military as kit
from faiThink.social.ownership import check
from faiThink.tests.offline.helpers import world


def base():
    w=world("defended")
    w.local["base"]=[0,0]
    w.frames["research"]["researched"]=["automation-science-pack","automation","gun-turret","military","repair-pack"]
    w.frames["inv"]["main"]["slots"]=[[1,"repair-pack",3],[2,"firearm-magazine",60],[3,"raw-fish",5],[4,"gun-turret",3]]
    w.frames["inv"]["armor"]={"slots":[[1,"heavy-armor",1]]}
    w.frames["inv"]["guns"]["slots"]=[[1,"submachine-gun",1]]
    w.frames["inv"]["ammo"]["slots"]=[[1,"firearm-magazine",40]]
    w.me["gun_index"]=1
    w.me["health"]=w.me["max_health"]
    w.view["enemies"]=[]
    w.local["nests"]={}
    w.mem["deaths"]=[]
    w.local["dangers"]=[]
    w.mem["shared"]=False
    w.frames["world"]["players"]=[]
    return w


def tower(w):
    row=next(r for r in w.view["entities"] if r["name"]=="gun-turret")
    w.registry.installed(w.surface,row,"defense-1",w.tick)
    row["ammo"]=[["firearm-magazine",6]]
    w.registry.refresh(w)
    return row


class Defense(unittest.TestCase):
    def test_ammo_minimum_and_target_are_different(self):
        w=base()
        row=tower(w)
        s=defense.resupply(w,urgent=True)
        self.assertEqual((s.name,s.args["count"]),("insert",54))
        self.assertIsNone(check(w,s))
        row["ammo"]=[["firearm-magazine",32]]
        w.registry.refresh(w)
        self.assertEqual(defense.resupply(w).args["count"],28)
        row["ammo"]=[["firearm-magazine",60]]
        w.registry.refresh(w)
        self.assertIsNone(defense.resupply(w))

    def test_refill_stays_pinned_past_low_water_mark(self):
        w=base()
        row=tower(w)
        first=defense.resupply(w,urgent=True)
        self.assertEqual(first.args["count"],54)
        row["ammo"]=[[kit.AMMO,25]]
        w.registry.refresh(w)
        self.assertEqual(defense.resupply(w,urgent=True).args["count"],35)
        row["ammo"]=[[kit.AMMO,60]]
        w.registry.refresh(w)
        self.assertIsNone(defense.resupply(w,urgent=True))

    def test_large_base_summary_does_not_rewalk_same_tile(self):
        w=base()
        row=tower(w)
        row.update(summary=True,health=100,max_health=400)
        row.pop("ammo")
        w.registry.refresh(w)
        self.assertIsNone(defense.resupply(w,urgent=True))
        s=kit.repair(w)
        self.assertEqual(s.name,"repair")
        self.assertIsNone(check(w,s))
        self.assertFalse(observed(w,s))
        row["health"]=156
        self.assertTrue(observed(w,s))
        row["unit"]+=1
        self.assertIsNotNone(check(w,s))
        self.assertFalse(observed(w,s))

    def test_reach_smaller_attackers_without_approaching_spawners(self):
        from unittest.mock import patch
        from faiThink.tests.offline.test_long_run import board
        from faiThink.plan.security import intercept
        w=board()
        w.me.update(gun_index=1,health=250,max_health=250)
        w.frames["inv"].update(ammo=dict(slots=[[1,kit.AP,20]]),guns=dict(slots=[[1,kit.GUN,1]]))
        w.view["enemies"]=[["small-biter","unit",40,4,15]]
        w.local["attacks"]=[dict(tick=w.tick-60,pos=[43,6],lost=True)]
        with patch.object(w,"fresh",return_value=True):
            self.assertEqual(intercept(w).name,"walk_to")
            w.local["nests"]={"unsafe":dict(pos=[52,10])}
            self.assertIsNone(intercept(w))
            w.local["nests"]={}
            w.view["enemies"]*=12
            self.assertIsNone(intercept(w))

    def test_remote_intercept_requires_own_drill_damage_and_safe_bounded_group(self):
        from unittest.mock import patch
        from faiThink.tests.offline.test_long_run import board,build,install
        from faiThink.plan.security import intercept,mine_attack
        from faiThink.skills.base import part
        w=board()
        w.mem["goal"]="auto"
        w.view["origin"]=[-400,64]
        w.me.update(gun_index=1,pos=[-325,148],health=250,max_health=250)
        w.frames["inv"].update(ammo=dict(slots=[[1,kit.AP,20]]),guns=dict(slots=[[1,kit.GUN,1]]),
                               armor=dict(slots=[[1,"power-armor",1]]))
        target=[-357,148]
        w.view["enemies"]=[["medium-biter","unit",*target,75]]
        pos=[-356.5,146.5]
        item="electric-mining-drill"
        w.local["attacks"]=[dict(tick=w.tick-60,pos=pos,lost=False,name=item)]
        with patch.object(w,"fresh",return_value=True):
            self.assertIsNone(intercept(w))
            p=build(w,"bus-remote-iron",[part(item,*pos)],kind="belt-mine",transport="belt")
            install(w,p["id"],item,pos,888)
            self.assertTrue(mine_attack(w,target))
            self.assertEqual(intercept(w).name,"walk_to")
            w.view["enemies"]*=3
            self.assertIsNone(intercept(w))
            w.view["enemies"]=w.view["enemies"][:1]
            w.local["nests"]={"danger":dict(pos=[-379.5,143.5])}
            self.assertIsNone(intercept(w))
            w.local["nests"]={}
            w.frames["inv"]["armor"]["slots"]=[]
            self.assertIsNone(intercept(w))
            p["owner"]="foreign"
            self.assertFalse(mine_attack(w,target))

    def test_scout_losses_outside_view_before_committing_to_combat(self):
        from unittest.mock import patch
        from faiThink.tests.offline.test_long_run import board,build,install
        from faiThink.plan.security import intercept
        w=board()
        w.me.update(gun_index=1,health=250,max_health=250)
        w.frames["inv"].update(ammo=dict(slots=[[1,kit.AP,20]]),guns=dict(slots=[[1,kit.GUN,1]]),
                               armor=dict(slots=[[1,"heavy-armor",1]]))
        w.local["attacks"]=[dict(tick=w.tick-75,pos=[110.5,4.5],lost=True)]
        with patch.object(w,"fresh",return_value=True):
            self.assertIsNone(intercept(w))
            build(w,"bus-lab",[dict(item="lab",x=111.5,y=2.5)])
            install(w,"bus-lab","lab",[111.5,2.5],75)
            step=intercept(w)
            self.assertEqual(step.name,"walk_to")
            self.assertLess(step.args["x"],67)
            w.view["enemies"]=[["small-biter","unit",21,0,15]]
            self.assertIsNone(intercept(w))
            w.view["enemies"]=[]
            w.local["attacks"][0]["tick"]=w.tick-500
            self.assertIsNone(intercept(w))

    def test_new_post_collects_ap_on_the_way_not_across_town(self):
        from faiThink.tests.offline.test_long_run import board,build,install
        from faiThink.skills.base import part
        w=board()
        w.frames["inv"]["main"].update(slots=[],free=30)
        w.frames["inv"]["ammo"]["slots"]=[]
        q=[20.5,.5]
        pid="bus-pickup-"+kit.AP
        build(w,pid,[part("iron-chest",*q)],kind="pickup",bins={kit.AP:dict(pos=q)})
        install(w,pid,"iron-chest",q,991,items=[[kit.AP,68]])
        w.registry.refresh(w)
        self.assertIsNone(defense.along_magazines(w,"guard-power",[-50,.5]))
        step=defense.along_magazines(w,"guard-power",[50,.5])
        self.assertEqual((step.name,step.args["item"],step.args["count"]),("take",kit.AP,68))
        w.frames["inv"]["ammo"]["slots"]=[[1,kit.AMMO,31]]
        self.assertIsNone(defense.along_magazines(w,"guard-power",[50,.5]))

    def test_critical_tower_uses_local_materials_without_requisitioning_plates(self):
        from faiThink.plan.security import critical_post
        from faiThink.tests.offline.test_long_run import board,install
        w=board()
        w.frames["research"]["researched"]=["repair-pack","electronics","automation","automation-science-pack"]
        w.frames["inv"]["main"].update(slots=[[1,"iron-plate",12],[2,"copper-plate",12]],free=30)
        gun=install(w,"guard-sector-home",kit.TOWER,[4,2],198,health=22,max_health=400)
        self.assertIsNone(critical_post(w))
        gun["ammo"]=[[kit.AMMO,25]]
        w.registry.refresh(w)
        self.assertEqual(critical_post(w).args["recipe"],"repair-pack")
        w.frames["inv"]["main"]["slots"]=[]
        self.assertIsNone(critical_post(w))

    def test_first_gun_is_loaded_before_departing_for_another_sector(self):
        from faiThink.plan.security import prime_post
        from faiThink.tests.offline.test_long_run import board,install
        w=board()
        w.frames["inv"]["main"].update(slots=[[1,kit.AP,40]],free=30)
        gun=install(w,"guard-sector-test",kit.TOWER,[4,2],198)
        step=prime_post(w)
        self.assertEqual(step.name,"insert")
        self.assertEqual(step.args["item"],kit.AP)
        gun["ammo"]=[[kit.AP,20]]
        w.registry.refresh(w)
        self.assertIsNone(prime_post(w))

    def test_outlying_empty_gun_can_load_without_a_trip_to_the_base(self):
        from faiThink.plan.security import prime_post
        from faiThink.tests.offline.test_long_run import board,install
        w=board()
        w.local["base"]=[0,-200]
        w.frames["inv"]["ammo"]["slots"]=[[1,kit.AMMO,9]]
        w.frames["inv"]["main"].update(slots=[[1,"iron-plate",105]],free=20)
        install(w,"guard-sector-ore",kit.TOWER,[3,2],753)
        step=prime_post(w)
        self.assertEqual(step.args,dict(recipe=kit.AMMO,count=11,wait=False))
        w.me["crafting_queue"]=[[kit.AMMO,11,False]]
        self.assertIsNone(prime_post(w))
        w.me["crafting_queue"]=[]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",98]]
        self.assertIsNone(prime_post(w))
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",140]]
        w.local["base"]=[0,0]
        self.assertIsNone(prime_post(w))

    def test_fetch_before_returning_to_distant_tower(self):
        w=base()
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",100]]
        tower_memory=dict(project="guard",pos=[500,240],ammo=[[kit.AMMO,12]])
        self.assertEqual(kit.reload_tower(w,tower_memory).name,"craft")
        w.frames["inv"]["main"]["slots"]=[[1,kit.AMMO,48]]
        self.assertEqual(kit.reload_tower(w,tower_memory).name,"walk_to")

    def test_new_guard_uses_finished_ap_before_buying_plates(self):
        from unittest.mock import patch
        w=base()
        w.frames["research"]["researched"].append("military-2")
        w.frames["inv"]["main"].update(slots=[],free=40)
        w.frames["inv"]["ammo"]["slots"]=[]
        w.mem["factory_bus"]=dict(surface=w.surface)
        w.registry.projects["bus-pickup-"+kit.AP]=dict(status="installed")
        target=dict(project="guard-power",pos=[500,240],ammo=[])
        reserve=dict(last=w.tick,items=[[kit.AP,100]])
        with (patch.object(w.registry,"sources",return_value=[reserve]),
              patch.object(kit,"fetch",return_value="stock") as pickup):
            self.assertEqual(kit.reload_tower(w,target),"stock")
            self.assertEqual(pickup.call_args.args[1],kit.AP)
            target["ammo"]=[[kit.AMMO,3]]
            kit.reload_tower(w,target)
            self.assertEqual(pickup.call_args.args[1],kit.AMMO)

    def test_repair_crew_rearms_a_nearly_empty_smg_from_the_sidearm(self):
        w=base()
        w.mem["factory_bus"]=dict(surface=w.surface)
        w.frames["inv"]["guns"]["slots"]=[[1,"pistol",1],[3,kit.GUN,1]]
        w.me["gun_index"]=3
        w.frames["inv"]["main"].update(slots=[],free=25)
        w.frames["inv"]["ammo"]["slots"]=[[1,kit.AMMO,11],[3,kit.AP,2]]
        step=kit.field_reload(w)
        self.assertEqual(step.args,dict(src="ammo:1",dst="ammo:3"))
        w.view["enemies"]=[["small-biter","unit",w.pos[0]+5,w.pos[1],15]]
        self.assertIsNone(kit.field_reload(w))
        w.view["enemies"]=[]
        w.frames["inv"]["ammo"]["slots"]=[[3,kit.AP,2]]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",90]]
        self.assertEqual(kit.field_reload(w).args["count"],10)
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",50]]
        self.assertIsNone(kit.field_reload(w))
        w.frames["inv"]["ammo"]["slots"]=[[1,kit.AMMO,11],[3,kit.AP,10]]
        self.assertIsNone(kit.field_reload(w))

    def test_weapon_slot_load_switch_heal(self):
        w=base()
        w.frames["inv"]["guns"]["slots"]=[[1,"pistol",1],[2,kit.GUN,1]]
        step=kit.arm(w)
        self.assertEqual(step.args["dst"],"ammo:2")
        self.assertFalse(observed(w,step))
        w.frames["inv"]["ammo"]["slots"]=[[2,kit.AMMO,40]]
        self.assertTrue(observed(w,step))
        self.assertEqual(kit.arm(w).name,"select_gun")
        w.me.update(gun_index=2,health=round(w.me["max_health"]*.75))
        w.view["enemies"]=[["small-biter","unit",w.pos[0]+5,w.pos[1],15]]
        self.assertEqual(emergency(w).name,"use_capsule")
        w.me["health"]=w.me["max_health"]
        self.assertEqual(emergency(w).name,"shoot")

    def test_alert_types_and_upgrade_migration(self):
        w=base()
        event=dict(kind="alert",pos=[10,12],surface=w.surface,tick=w.tick)
        w.event(dict(event,type="turret_out_of_ammo"))
        self.assertIsNone(threats.incident(w))
        store=Mock()
        store.recent.return_value=[dict(event=dict(event,type="entity_destroyed",proto="transport-belt"))]
        threats.recover_incidents(w,store)
        threats.recover_incidents(w,store)
        self.assertEqual(threats.incident(w)["lost"],1)
        self.assertEqual(store.recent.call_count,1)
        w.event(dict(event,surface="gleba",type="entity_destroyed"))
        self.assertEqual(threats.incident(w)["lost"],1)
        self.assertIn("breach",[j.name for j in jobs(w)])

    def test_pollution_and_radar_negative_coordinates(self):
        w=base()
        w.frames["radar"]=dict(surface="nauvis",t=w.tick+1,chunks=[
            dict(c=[-5,-1],en=[["biter-spawner",-130.5,-1.5]])])
        w.frames["charted"]=dict(t=w.tick,surface="nauvis",pollution=[[-5,-1,12.3]])
        threats.radar_nests(w)
        report=threats.assess(w)
        self.assertEqual(report["source"]["pollution"],12.3)
        self.assertEqual(report["risk"],2)
        w.frames["radar"]["t"]+=1
        w.frames["radar"]["chunks"][0]["en"]=[["...",99]]
        threats.radar_nests(w)
        self.assertTrue(w.local["nests"])
        w.frames["radar"]["chunks"][0]["en"]=[]
        threats.radar_nests(w)
        self.assertFalse(w.local["nests"])

    def test_sortie_refuses_large_worm_and_requires_fish(self):
        w=base()
        row=tower(w)
        row["ammo"]=[[kit.AMMO,60]]
        w.registry.refresh(w)
        w.local["nests"]={"a":dict(pos=[125,8],tick=w.tick,name="biter-spawner"),
                          "b":dict(pos=[131,8],tick=w.tick,name="big-worm-turret")}
        w.frames["charted"]=dict(surface="nauvis",t=w.tick,pollution=[[3,0,15]])
        self.assertIsNone(sortie.depart(w,threats.assess(w)))
        self.assertNotIn("sortie",w.local)
        del w.local["nests"]["b"]
        w.frames["inv"]["main"]["slots"][0][2]=10
        w.frames["inv"]["main"]["slots"][1][2]=260
        w.frames["inv"]["main"]["slots"][2][2]=0
        w.view["fish"]=[[w.pos[0]+2,w.pos[1]+2]]
        self.assertEqual(sortie.depart(w,threats.assess(w)).name,"catch_fish")
        self.assertNotIn("sortie",w.local)
        w.frames["inv"]["main"]["slots"][2][2]=20
        self.assertEqual(sortie.depart(w,threats.assess(w)).name,"walk_to")
        self.assertIn("sortie",w.local)
        w.me["health"]=w.me["max_health"]*.5
        sortie.advance(w)
        self.assertGreater(w.local["sortie_after"],w.tick)

    def test_turret_ammo_reserved_for_player(self):
        w=base()
        s=kit.unload(w,"guard",60)
        self.assertEqual(s.args["count"],15)
        self.assertEqual(s.args["src"],"ammo:1")
