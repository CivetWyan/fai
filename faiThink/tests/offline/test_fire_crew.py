from unittest import TestCase
from math import dist

from faiThink.core.registry import position,slot_key
from faiThink.plan import fire_crew
from faiThink.planners import flame,firewall
from faiThink.skills.base import part
from faiThink.tests.offline.test_firewall import front


class FireCrew(TestCase):
    def scene(self,u,v):
        w,p=front(u,v)
        w.frames["research"]["researched"].extend(("gun-turret","fluid-handling"))
        w.frames["inv"]["main"]["slots"]=[[1,"gun-turret",2],[2,"piercing-rounds-magazine",84]]
        p["installed"]=w.tick
        center,_=firewall.axis(p)
        w.local["breaches"]=[dict(pos=center,lost=10,tick=w.tick-1800,waves=4)]
        return w,p,center

    def test_diagonal_nest_does_not_turn_the_western_battery_into_the_factory(self):
        from faiThink.plan import siege
        w,p,c=self.scene(1,0)
        bus=w.mem["factory_bus"]
        a=dict(pos=[-98.5,61.5],tick=w.tick-2000,waves=7,lost=49)
        b=dict(pos=[-89.5,38.5],tick=w.tick-2035,waves=8,lost=55)
        bus.update(siege_sites=[a,b])
        w.local.update(breaches=[a,b],nests={"nw":dict(pos=[-190.5,-80.5],name="biter-spawner")})
        w.registry.owned["workshop"]=dict(name="transport-belt",pos=[-91.5,60.5],surface=w.surface,
                                          project="bus-belt")
        self.assertEqual(siege.overrun(w),([-110.5,61.5],"front--6-4--1-0",[],-1,0))
        w.registry.owned["oil"]=dict(name="pipe",pos=[-120.5,61.5],surface=w.surface,project="bus-oil-15",
                                     fluid=[["crude-oil",100]])
        w.frames["inv"]["main"]["slots"]=[[1,"pipe",100],[2,"iron-plate",200],
                [3,"steel-plate",120],[4,"engine-unit",20]]
        step=fire_crew.reinforce(w,[p])
        self.assertEqual(step.args,dict(recipe=flame.TURRET,count=2,wait=False))
        bus["flank_crew"]["start"]-=9601
        self.assertIsNone(fire_crew.reinforce(w,[p]))
        self.assertNotIn("flank_crew",bus)

    def test_quiet_front_still_repairs_after_alarm_and_keeps_both_repair_calls(self):
        from faiThink.plan import security
        from unittest.mock import patch
        w,p,c=self.scene(1,0)
        w.mem["factory_bus"]["oil_connected"]=True
        w.local["breaches"][0].update(hits=20,tick=w.tick-8200)
        w.frames["research"]["researched"].append("flamethrower")
        p["status"]="degraded"
        for d in p["parts"]:
            if d["item"]==flame.TURRET:
                w.registry.owned.pop(slot_key(w.surface,position(d)))
        with patch.object(security,"repair",return_value=None) as repair:
            tasks={j.name:j for j in security.jobs(w)}
            self.assertEqual(tasks["front-repair"].priority,729)
            tasks["repair-base"].propose()
            tasks["repair-near"].propose()
            self.assertEqual(repair.call_count,2)

    def test_short_range_cover_stays_behind_every_orientation(self):
        for u,v in ((0,-1),(-1,0),(1,0),(0,1)):
            w,p,c=self.scene(u,v)
            step=fire_crew.crossfire(w,[p])
            self.assertEqual(step.name,"place")
            q=step.expect["pos"]
            self.assertLessEqual(dist(q,c),12)
            self.assertLess(sum((a-b)*k for a,b,k in zip(q,c,(u,v))),0)
            w.view["enemies"]=[["biter","unit",1,3]]
            self.assertIsNone(fire_crew.crossfire(w,[p]))

    def test_after_sheltering_another_task_cannot_enter_the_same_active_cone(self):
        from faiThink.planners.fire_path import reroute
        from faiThink.skills.base import walk
        w,p,c=self.scene(1,0)
        for gun in w.registry.local(w.surface,flame.TURRET):
            gun.update(w.at(gun["pos"]))
        w.me["pos"]=[c[0]-3,c[1]]
        w.local["hot_arc"]=dict(tick=w.tick-60,pos=[c[0]+9,c[1]+13])
        w.view["enemies"]=[["medium-spitter","unit",c[0]+32,c[1]]]
        target=[c[0]+16,c[1]-5]
        for project in ("factory","recovery","robot-rebuild"):
            self.assertIsNone(reroute(w,walk(w,target,"施工",project=project)))
        safe=walk(w,[c[0]-10,c[1]],"补货",project="factory")
        self.assertIs(reroute(w,safe),safe)
        w.view["enemies"]=[]
        self.assertIsNotNone(reroute(w,walk(w,target,"施工",project="factory")))

    def test_restoring_a_lost_pair_at_a_repeated_breach_precedes_the_factory(self):
        w,p,c=self.scene(0,-1)
        w.frames["inv"]["main"]["slots"]=[[1,"pipe",100],[2,"iron-plate",200],
                [3,"steel-plate",120],[4,"engine-unit",20]]
        p["status"]="degraded"
        for d in p["parts"]:
            if d["item"]==flame.TURRET:
                w.registry.owned.pop(slot_key(w.surface,position(d)))
        self.assertTrue(fire_crew.urgent(w,[p]))
        w.local["breaches"][0]["waves"]=1
        self.assertFalse(fire_crew.urgent(w,[p]))
        w.local["breaches"][0]["waves"]=2
        self.assertEqual(fire_crew.propose(w,[p]).args["recipe"],flame.TURRET)
        self.assertTrue(w.mem["factory_bus"]["front_repair"]["breached"])
        w.mem["factory_bus"]["front_break"]=w.tick+4200
        self.assertFalse(fire_crew.urgent(w,[p]))

    def test_dont_leave_an_unfuelled_first_gun_or_send_parts_to_a_second_front(self):
        w,p,c=self.scene(0,1)
        w.frames["inv"]["main"]["slots"]=[[1,"pipe",100],[2,"iron-plate",200],
                [3,"steel-plate",120],[4,"engine-unit",20]]
        p["status"]="degraded"
        for d in p["parts"]:
            if d["item"]==flame.TURRET:
                w.registry.owned.pop(slot_key(w.surface,position(d)))
        p["parts"].append(part("pipe-to-ground",6.5,8.5))
        self.assertEqual(fire_crew.propose(w,[p]).args["recipe"],"pipe-to-ground")
        w.frames["inv"]["main"]["slots"].append([5,"pipe-to-ground",2])
        self.assertEqual(fire_crew.propose(w,[p]).args["count"],2)
        w.me.update(crafting_queue=[[flame.TURRET,1,False]])
        self.assertTrue(fire_crew.finishing(w))
        w.mem["factory_bus"]["front_repair"]["start"]-=8400
        self.assertFalse(fire_crew.finishing(w))
        self.assertIsNone(fire_crew.propose(w,[p]))

    def test_queued_gun_and_finished_gun_belong_to_the_same_crew_until_expiry(self):
        from unittest.mock import Mock,patch
        from faiThink.plan.scheduler import Scheduler
        from faiThink.skills.base import craft
        w,p,c=self.scene(0,1)
        self.enterContext(patch.object(w,"fresh",return_value=True))
        p.update(status="building",workshop_spur="bus-space-platform-foundation")
        for row in p["parts"]:
            if row["item"]==flame.TURRET:
                del w.registry.owned[slot_key(w.surface,position(row))]
                del w.by_pos[tuple(position(row))]
        w.view["entities"]=[e for e in w.view["entities"] if e["name"]!=flame.TURRET]
        w.mem["active_job"]=dict(name="workshop-flame")
        scheduler=Scheduler(w,Mock())
        scheduler.completed(craft(w,flame.TURRET,1,p["id"],"test"))
        w.me["crafting_queue"]=[[flame.TURRET,1,False]]
        self.assertEqual(fire_crew.delivery(w),"workshop-flame")
        w.me["crafting_queue"]=[]
        w.frames["inv"]["main"]["slots"].append([3,flame.TURRET,1])
        self.assertEqual(fire_crew.delivery(w),"workshop-flame")
        from faiThink.plan import workshop_flame
        w.mem["factory_bus"]["stages"]["space-platform-foundation"]=[]
        with patch("faiThink.plan.fire_crew.stock",side_effect=AssertionError("resupply before cover")):
            self.assertEqual(workshop_flame.propose(w).args["item"],flame.TURRET)
        w.view["enemies"]=[["small-biter","unit",1,0]]
        self.assertIsNone(fire_crew.delivery(w))
        w.view["enemies"]=[]
        w.mem["factory_bus"]["turret_delivery"]["at"]-=4200
        self.assertIsNone(fire_crew.delivery(w))

    def test_bring_one_paid_gun_before_shopping_for_second(self):
        from unittest.mock import patch
        w,p,center=self.scene(0,-1)
        p["status"]="degraded"
        w.frames["inv"]["main"]["slots"].append([3,flame.TURRET,1])
        for d in p["parts"]:
            if d["item"]==flame.TURRET:
                w.registry.owned.pop(slot_key(w.surface,position(d)))
        with patch.object(fire_crew,"service",return_value="install"):
            self.assertEqual(fire_crew.first_gun(w,[p]),"install")
            p["cover_visit"]-=3000
            self.assertIsNone(fire_crew.first_gun(w,[p]))
            p["cover_visit"]-=6000
            w.view["enemies"]=[["medium-biter","unit",*center]]
            self.assertIsNone(fire_crew.first_gun(w,[p]))
            w.view["enemies"]=[]
            p["owner"]="foreign"
            self.assertIsNone(fire_crew.first_gun(w,[p]))
