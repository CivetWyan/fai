import unittest

from faiThink.core.registry import slot_key
from faiThink.planners import sortie, raids, ordnance
from faiThink.reflex.reflex import emergency
from faiThink.tests.offline.test_raids import front


def outpost(w,pid,x,ammo):
    pos=[x,3]
    row=dict(name="gun-turret",type="ammo-turret",pos=pos,unit=921500+x,ammo=[])
    if ammo:
        row["ammo"]=[["piercing-rounds-magazine",ammo]]
    w.view["entities"].append(row)
    w.by_pos[tuple(pos)]=[row]
    w.registry.register(pid,w.surface,w.tick,"field-guns",[dict(item="gun-turret",x=x,y=3)])
    w.registry.installed(w.surface,row,pid,w.tick)
    w.registry.refresh(w)
    post=w.registry.owned[slot_key(w.surface,pos)]
    post["ammo"]=row["ammo"]
    return post


class SortieCover(unittest.TestCase):
    def test_preserve_paid_screen_and_only_stage_one_forward_gun(self):
        w=front()
        w.frames["inv"]["main"]["slots"][3][2]=1
        outpost(w,"counterattack-1",56,23)
        outpost(w,"counterattack-2",70,21)
        self.assertTrue(sortie.screen(w,[100.5,3.5],[37,3],0))
        self.assertTrue(sortie.screen(w,[100.5,3.5],[37,3],1))
        self.assertEqual(raids.stage(w).name,"walk_to")
        self.assertIn("sortie",w.local)

    def test_swarm_crossing_the_approach_recalls_party_before_first_gun(self):
        w=front()
        raids.stage(w)
        w.me["pos"]=[52,3]
        w.view["enemies"]=[["small-spitter","unit",78+i%8,5+i//8,10] for i in range(65)]
        m=w.local["sortie"]
        move=emergency(w)
        self.assertEqual(move.name,"walk_to")
        self.assertEqual(move.expect["pos"],m["home"])
        self.assertGreater(m["swarm"],40)
        self.assertEqual(sortie.advance(w).project,"withdraw")
        w.me["pos"]=m["home"]
        self.assertIsNone(sortie.advance(w))
        self.assertTrue(w.local["raids"][-1]["returned"])
        self.assertIsNone(raids.objective(w))

    def test_only_one_more_pass_after_the_guns_clear_the_approach(self):
        w=front()
        raids.stage(w)
        m=w.local["sortie"]
        m.update(swarm=76,returning="活动虫群",ranged=True,reinforced=True)
        end=m["deadline"]
        w.frames["inv"]["guns"]["slots"].append([2,"rocket-launcher",1])
        w.frames["inv"]["ammo"]["slots"].append([2,"rocket",17])
        guns=[]
        for i,x in enumerate((54,57,61)):
            gun=outpost(w,"counterattack-"+str(i),x,11)
            guns.append(gun)
        for gun in guns:
            gun.update(health=336,max_health=400)
        w.view["enemies"]=[["small-biter","unit",61,8,10]]
        self.assertFalse(sortie.counterpush(w,m))
        w.view["enemies"]=[]
        guns[0]["ammo"]=[]
        self.assertFalse(sortie.counterpush(w,m))
        guns[0]["ammo"]=[["piercing-rounds-magazine",9]]
        self.assertTrue(sortie.counterpush(w,m))
        self.assertNotIn("returning",m)
        m.update(returning="第二波")
        self.assertFalse(sortie.counterpush(w,m))
        self.assertEqual(m["deadline"],end)

    def test_small_wave_and_remote_units_do_not_cancel_a_covered_sortie(self):
        w=front()
        raids.stage(w)
        w.me["pos"]=[49,3]
        w.view["enemies"]=([["small-biter","unit",84,5+i,10] for i in range(8)]
                           +[["small-spitter","unit",-28,i,10] for i in range(65)])
        self.assertIsNone(sortie.overwhelmed(w))
        w.view["enemies"]+=[["medium-biter","unit",80,5+i,50] for i in range(6)]
        self.assertTrue(sortie.overwhelmed(w))
        outpost(w,"counterattack-11",56,20)
        self.assertIsNone(sortie.overwhelmed(w))

    def test_reserves_behind_target_even_with_three_paid_guns(self):
        w=front()
        raids.stage(w)
        m=w.local["sortie"]
        w.me["pos"]=[56,3]
        for x in (51,54,57):
            outpost(w,"counterattack-"+str(x),x,16)
        w.view["enemies"]=[["medium-biter","unit",131+i%6,2+i//6,75] for i in range(20)]
        self.assertEqual(sortie.overwhelmed(w),80)
        emergency(w)  # cancels previous action
        self.assertEqual(emergency(w).name,"walk_to")
        self.assertIsNone(raids.objective(w))
        w.view["enemies"]=[]
        w.local["raids"]=[dict(target=m["target"],end=w.tick-55000,returned=False,
                              cleared=0,lost=True,speed=4)]
        self.assertIsNone(raids.objective(w))

    def test_leave_acid_before_repeated_healing(self):
        w=front()
        raids.stage(w)
        w.me.update(pos=[62,3],health=140,max_health=250)
        w.view["enemies"]=[["acid-splash-fire-spitter-medium","fire",61,3,0]]
        self.assertGreater(w.stock["raw-fish"],0)
        self.assertEqual(emergency(w).name,"walk_to")
        w.me["health"]=48
        heal=emergency(w)
        self.assertEqual(heal.name,"use_capsule")
        w.mem.update(heal.effects)
        self.assertEqual(emergency(w).name,"walk_to")

    def test_split_auto_reloaded_smg_stack_once_per_new_position(self):
        w=front()
        raids.stage(w)
        m=w.local["sortie"]
        m["target"]=[90.5,3.5]
        w.me["pos"]=[45,3]
        w.view["enemies"]=[["spitter-spawner","unit-spawner",*m["target"],756]]
        outpost(w,m["pid"],46,14)
        w.frames["inv"]["main"]["slots"][1][2]=4
        w.frames["inv"]["ammo"]["slots"]=[[1,"piercing-rounds-magazine",100]]
        step=sortie.advance(w)
        self.assertEqual((step.name,step.args["src"],step.args["count"]),("move_items","ammo:1",20))
        # An immediate consolidation without any progress must end the attempt.
        self.assertIsNone(sortie.advance(w))
        self.assertNotIn("sortie",w.local)
        self.assertEqual(w.local["sortie_result"],"没有备用炮塔或弹药")

    def test_immediate_loading_requires_cover_clear_range_and_full_health(self):
        w=front()
        raids.stage(w)
        m=w.local["sortie"]
        m["target"]=[80.5,3.5]
        w.me["pos"]=[58,3]
        outpost(w,"counterattack-1",50,23)
        post=outpost(w,m["pid"],64,0)
        w.view["enemies"]=[["small-spitter","unit",72,3,10]]
        step=emergency(w)
        self.assertEqual((step.name,step.args["entity"],step.project),("insert",post["unit"],"reflex"))
        w.me["health"]=175
        self.assertIsNone(sortie.prime(w))
        w.me["health"]=250
        w.view["enemies"][0][2]=61
        self.assertIsNone(sortie.prime(w))
        w.view["enemies"][0][2]=72
        post["ammo"]=[["piercing-rounds-magazine",12]]
        self.assertIsNone(sortie.prime(w))

    def test_dont_send_the_same_kit_after_three_failed_trips(self):
        w=front()
        w.local["raids"]=[dict(target=[100.5,3.5],home=[37,3],cleared=0,
                               returned=True,end=w.tick-3000*i) for i in range(3)]
        self.assertIsNone(raids.objective(w))

    def test_larger_colony_needs_loaded_rockets_and_a_safe_firing_lane(self):
        w=front()
        for i in range(3):
            w.local["nests"][str(i)]=dict(name="biter-spawner",pos=[108.5+i*5,8.5])
        self.assertIsNone(raids.objective(w))
        w.frames["inv"]["guns"]["slots"].append([2,"rocket-launcher",1])
        w.frames["inv"]["ammo"]["slots"].append([2,"rocket",6])
        self.assertIsNone(raids.objective(w))
        w.frames["inv"]["ammo"]["slots"][1][2]=24
        self.assertTrue(raids.objective(w)["ranged"])
        w.local["nests"]["w"]=dict(name="big-worm-turret",pos=[93,10])
        self.assertIsNone(raids.objective(w))
        w.local["nests"]["w"]["pos"]=[54,12]
        self.assertIsNone(raids.objective(w))

    def test_launcher_uses_empty_slot_without_displacing_machine_gun(self):
        w=front()
        w.frames["inv"]["main"]["slots"].extend([[5,"rocket-launcher",1],[6,"rocket",20]])
        self.assertEqual(ordnance.launcher(w).name,"equip")
        w.frames["inv"]["guns"]["slots"].append([2,"rocket-launcher",1])
        self.assertEqual(ordnance.launcher(w).args["dst"],"ammo:2")

    def test_preventive_clearance_needs_real_pollution_and_redundant_cover(self):
        w=front()
        w.mem["factory_bus"]["oil_connected"]=w.tick-600
        w.local["breaches"]=[]
        self.assertIsNone(raids.objective(w))
        other=outpost(w,"guard-screen-2",45,17)
        self.assertFalse(raids.objective(w)["ranged"])
        w.frames["charted"]["pollution"]=[[2,0,11]]
        self.assertIsNone(raids.objective(w))
        w.frames["charted"]["pollution"]+=[[3,1,8],[3,-1,8]]
        self.assertEqual(raids.objective(w)["target"],[100.5,3.5])
        other["ammo"]=[]
        self.assertIsNone(raids.objective(w))

    def test_rockets_spent_on_a_confirmed_target_count_towards_the_battle(self):
        w=front()
        target,home=[100.5,3.5],[37,3]
        for i in range(3):
            w.local["nests"][str(i)]=dict(name="biter-spawner",pos=[108.5+i*5,8.5])
        w.frames["inv"]["guns"]["slots"].append([2,"rocket-launcher",1])
        w.frames["inv"]["ammo"]["slots"].append([2,"rocket",13])
        self.assertIsNone(ordnance.standoff(w,target,home))
        self.assertTrue(ordnance.standoff(w,target,home,engaged=True))
        w.local["nests"]["worm"]=dict(name="big-worm-turret",pos=[67,12])
        self.assertIsNone(ordnance.standoff(w,target,home,engaged=True))

    def test_lost_screen_calls_for_faster_rockets_before_returning_to_cluster(self):
        w=front()
        w.frames["research"]["researched"]+=["rocketry","military-science-pack","weapon-shooting-speed-2"]
        site=sortie.FIELD+str(w.tick-6000)
        outpost(w,site,56,0)
        p=w.registry.projects[site]
        p["confirmed"][slot_key(w.surface,[60,3])]="gun-turret"
        p["status"]="degraded"
        w.local["raids"]=[dict(start=w.tick-6000,end=w.tick-4800,target=[100.5,3.5],home=[37,3],
                               cleared=0,returned=True,speed=2)]
        self.assertEqual(ordnance.speed_upgrade(w),"weapon-shooting-speed-3")
        self.assertIsNone(ordnance.speed_upgrade(w,[5,108]))
        self.assertIsNone(raids.objective(w))
        w.frames["research"]["researched"].append("weapon-shooting-speed-3")
        self.assertIsNone(ordnance.speed_upgrade(w))
        w.frames["inv"]["guns"]["slots"].append([2,"rocket-launcher",1])
        w.frames["inv"]["ammo"]["slots"].append([2,"rocket",20])
        w.frames["inv"]["main"]["slots"][2][2]=12
        self.assertEqual(raids.stage(w).name,"walk_to")
        self.assertTrue(w.local["sortie"]["reinforced"])
        self.assertEqual(w.local["sortie"]["load"],16)

    def test_fish_during_tower_craft_only_on_quiet_shore(self):
        w=front()
        w.local["staging_raid"]=raids.objective(w)
        w.me["crafting_queue"]=[["gun-turret",2]]
        w.frames["inv"]["main"]["slots"][2][2]=2
        w.me["pos"]=[0,3]
        w.view["fish"]=[[3,3]]
        self.assertEqual(raids.stage(w).name,"catch_fish")
        self.assertNotIn("sortie",w.local)
        w.view["enemies"]=[["small-biter","unit",2,5,15]]
        self.assertIsNone(raids.stage(w))

    def test_can_walk_to_rally_while_crafting_but_never_launch_on_credit(self):
        w=front()
        w.local["staging_raid"]=raids.objective(w)
        w.frames["inv"]["main"]["slots"][3][2]=1
        w.me["crafting_queue"]=[["gun-turret",2]]
        w.me["pos"]=[0,3]
        step=raids.stage(w)
        self.assertEqual((step.name,step.project),("walk_to","sortie-kit"))
        self.assertNotIn("sortie",w.local)
        w.me["pos"]=[37,3]
        self.assertIsNone(raids.stage(w))
        self.assertNotIn("sortie",w.local)
        w.me["crafting_queue"]=[]
        w.frames["inv"]["main"]["slots"][3][2]=3
        self.assertEqual(raids.stage(w).name,"walk_to")
        self.assertIn("sortie",w.local)

    def test_rally_can_complete_on_final_step_but_no_extra_time_for_a_stuck_crew(self):
        for elapsed,distance,arrives in ((7229,16,True),(7230,39,False),(9000,16,False)):
            w=front()
            kit=w.local["staging_raid"]=raids.objective(w)
            kit.update(start=w.tick-elapsed,rally=dict(distance=distance,at=w.tick-100))
            if distance==39:
                w.me["pos"]=[0,3]
            raids.stage(w)
            self.assertEqual(bool(w.local.get("sortie")),arrives)
            self.assertNotIn("staging_raid",w.local)
