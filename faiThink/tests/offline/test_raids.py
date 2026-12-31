import unittest
from faiThink.planners import raids, sortie
from faiThink.tests.offline.test_defense import base, tower


def front():
    w=base()
    a=tower(w)
    a["ammo"]=[["piercing-rounds-magazine",42]]
    w.registry.refresh(w)
    w.mem.update(goal="auto",factory_bus={"surface":"nauvis","jobs":[]})
    w.frames["research"]["researched"]+=["physical-projectile-damage-3","physical-projectile-damage-1","military-2"]
    w.frames["inv"]["main"]["slots"][1]=[2,"piercing-rounds-magazine",100]
    w.local["nests"]={"a":dict(pos=[100.5,3.5],tick=w.tick,name="spitter-spawner")}
    w.local["breaches"]=[dict(pos=[35,1],tick=w.tick-800,hits=22,waves=3,lost=15)]
    w.frames["charted"]=dict(surface="nauvis",t=w.tick,pollution=[[3,0,8]])
    w.me["pos"]=[37,3]
    return w


class Raids(unittest.TestCase):
    def test_repeated_withdrawals_in_one_cluster_wait_for_new_evidence(self):
        w=front()
        pos=w.local["nests"]["a"]["pos"]
        w.local["raids"]=[dict(target=pos,swarm=37,cleared=0,speed=0,end=w.tick-121000,returned=True)]
        self.assertIsNotNone(raids.objective(w))
        w.local["raids"].append(dict(target=[144.5,1.5],swarm=57,cleared=0,speed=0,
                                     end=w.tick-60000,returned=True))
        self.assertIsNone(raids.objective(w))
        self.assertFalse(raids.regroup(w,[230,5]))
        w.local["staging_raid"]=dict(target=pos,home=[35,1],start=w.tick)
        self.assertIsNone(raids.stage(w))
        self.assertNotIn("staging_raid",w.local)
        w.frames["research"]["researched"].append("weapon-shooting-speed-1")
        self.assertIsNotNone(raids.objective(w))

    def test_one_overwhelming_scout_report_survives_until_fresh_evidence(self):
        w=front()
        pos=w.local["nests"]["a"]["pos"]
        w.local["raids"]=[dict(target=pos,swarm=91,cleared=0,speed=0,end=w.tick-64000,returned=True)]
        self.assertIsNone(raids.objective(w))
        self.assertFalse(raids.regroup(w,[190,0]))
        w.view["origin"]=[20,-80]
        w.view["enemies"]=[]
        self.assertFalse(raids.regroup(w,pos))
        w.view["enemies"]=[["medium-biter","unit",108,5] for _ in range(30)]
        self.assertTrue(raids.regroup(w,pos))

    def test_distant_scouts_yield_after_two_heavy_contacts_but_near_nests_remain(self):
        w=front()
        w.mem["factory_bus"]["workshop_clock"]={"site":"bus-space-platform-foundation"}
        w.local["raids"]=[dict(target=[x,-220],home=[x,-130],swarm=95,returned=True,
                               cleared=0,end=w.tick-36000) for x in (100,-80)]
        self.assertIsNotNone(raids.objective(w))
        w.me["pos"]=[-43,3]
        w.view["origin"]=[-120,-80]
        self.assertIsNone(raids.objective(w))
        w.local["raids"][0]["end"]=w.tick-73000
        self.assertIsNotNone(raids.objective(w))

    def test_mass_casualties_cancel_only_the_staging_order(self):
        w=front()
        kit=raids.objective(w)
        self.assertIsNotNone(kit)
        w.local["staging_raid"]=kit
        bus=w.mem["factory_bus"]
        bus["stages"]={"blue":["bus-chemical-science-pack"]}
        bus["jobs"]=["bus-chemical-science-pack"]
        from faiThink.core.registry import position,slot_key
        rows=[dict(item="transport-belt",x=i+.5,y=5.5) for i in range(40)]
        p=w.registry.register(bus["jobs"][0],w.surface,w.tick-6000,"belt-line",rows)
        p.update(confirmed={slot_key(w.surface,position(r)):r["item"] for r in rows},
                 installed=w.tick-1400,status="degraded")
        self.assertIsNone(raids.stage(w))
        self.assertNotIn("staging_raid",w.local)
        self.assertNotIn("sortie",w.local)
        self.assertGreater(w.local["sortie_after"],w.tick)

    def test_small_exposed_nest_can_be_attacked_during_construction(self):
        w=front()
        self.assertEqual(raids.stage(w).name,"walk_to")
        mission=w.local["sortie"]
        self.assertEqual(mission["home"],[37,3])
        self.assertEqual(mission["load"],24)
        self.assertNotIn("staging_raid",w.local)
        w.mem["under_attack"]=w.tick+1
        w.local["attacks"]=[dict(pos=[-150,200],tick=w.tick+1,lost=True)]
        self.assertFalse(sortie.recalled(w,mission))
        w.local["attacks"][0]["pos"]=[37,2]
        self.assertTrue(sortie.recalled(w,mission))

    def test_no_unguided_raid_across_the_map_or_into_a_large_worm(self):
        w=front()
        w.local["nests"]["worm"]=dict(pos=[88,7],name="big-worm-turret")
        self.assertIsNone(raids.objective(w))
        del w.local["nests"]["worm"]
        w.frames["charted"]["pollution"]=[]
        self.assertIsNone(raids.objective(w))
        w.frames["charted"]["pollution"]=[[3,0,8]]
        w.mem["shared"]=True
        self.assertIsNone(raids.stage(w))
        w.mem["shared"]=False
        w.local["breaches"][0]["pos"]=[-90,3]
        self.assertIsNone(raids.objective(w))

    def test_no_dry_fire_or_unbounded_wait_for_materials(self):
        w=front()
        w.local["staging_raid"]=dict(start=w.tick-7200)
        self.assertIsNone(raids.stage(w))
        self.assertNotIn("staging_raid",w.local)
        self.assertGreater(w.local["sortie_after"],w.tick)
        w.local["sortie_after"]=0
        w.frames["inv"]["main"]["slots"][1][2]=20
        self.assertIsNone(raids.stage(w))
        self.assertNotIn("sortie",w.local)

    def test_loss_of_cover_ends_attack_before_walking_back_toward_nest(self):
        w=front()
        start=raids.stage(w)
        target=w.local["sortie"]["target"]
        from math import dist
        self.assertGreaterEqual(dist(target,start.expect["pos"]),46)
        pid=w.local["sortie"]["pid"]
        p=w.registry.register(pid,w.surface,w.tick,"field-guns",[dict(item="gun-turret",x=56,y=3)])
        p["status"]="degraded"
        self.assertIsNone(sortie.advance(w))
        self.assertNotIn("sortie",w.local)
        self.assertEqual(w.local["raids"][-1]["result"],"前沿炮塔损失")

    def test_only_visible_confirmed_disappearance_counts(self):
        for contacted in (False,True):
            w=front()
            raids.stage(w)
            mission=w.local["sortie"]
            mission["target"]=[61.5,4.5]
            if contacted:
                mission["contact"]=w.tick-300
            w.view["enemies"]=[]
            sortie.advance(w)
            self.assertNotIn("sortie",w.local)
            row=w.local["raids"][-1]
            self.assertEqual(bool(row["cleared"]),contacted)
            self.assertTrue(row["returned"])
