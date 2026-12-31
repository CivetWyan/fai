"""Long trips to threatened mines and the powered suit for the launch crew."""
from collections import Counter
import unittest
from unittest.mock import Mock

from faiThink.plan import mobility
from faiThink.plan.scheduler import Scheduler,Job
from faiThink.skills.automation import BATTERY,LEGS,PANEL,PORT,SHIELD,SUIT,allowed_cell,cells,travel_plan
from faiThink.skills.base import Step,part,walk
from faiThink.skills.military import loadout
from faiThink.social.ownership import check
from faiThink.tests.offline.helpers import world
from faiThink.tests.offline.test_automation import unlock
from faiThink.tests.offline.test_defense import base
from faiThink.tests.offline.test_long_run import board,build


def ready():
    w=board()
    w.mem["factory_bus"]["oil_connected"]=True
    unlock(w,"power-armor",BATTERY,LEGS,SHIELD)
    w.mem.update(goal="auto",equipped_by_ai="heavy-armor",issued_suit="heavy-armor")
    w.frames["inv"]["armor"]={"slots":[[1,"heavy-armor",1]]}
    w.frames["inv"]["main"]["slots"]=[[1,"processing-unit",40],[2,"electric-engine-unit",20],[3,"steel-plate",40]]
    return w


class Mobility(unittest.TestCase):
    def test_finish_pickup_just_outside_workshop_radius(self):
        w=ready()
        w.me["pos"]=[83,102]
        w.local["base"]=[0,0]
        w.mem["active_job"]=dict(name="mobility",at=w.tick-400)
        self.assertFalse(mobility.workshop_range(w))
        p=build(w,"engine-bin",[part("iron-chest",85.5,108.5)],transport="belt")
        p.update(status="running",bins={"electric-engine-unit":dict(pos=[85.5,108.5])})
        self.assertTrue(mobility.workshop_range(w))
        w.mem["active_job"]["at"]-=3000
        self.assertFalse(mobility.workshop_range(w))

    def test_real_suit_layout_and_collisions(self):
        w=world("mobility")
        grid=w.frames["inv"]["armor_grid"]
        w.frames["inv"]["armor"]={"slots":[[1,SUIT,1]]}
        grid["equipment"]=[]
        plan=travel_plan(w)
        self.assertEqual(Counter(i for i,_,_ in plan),{PANEL:16,BATTERY:2,LEGS:2,SHIELD:2})
        used=cells(PORT,0,0)
        args=dict(item=LEGS,x=0,y=4)
        self.assertFalse(allowed_cell(w,args))
        w.mem.update(goal="auto",equipped_by_ai=SUIT,issued_suit=SUIT)
        for item,x,y in plan:
            self.assertTrue(allowed_cell(w,dict(item=item,x=x,y=y)))
            self.assertFalse(used & cells(item,x,y))
            used.update(cells(item,x,y))
        self.assertTrue(all(0<=x<6 and 0<=y<8 for x,y in used))
        for other in [[PANEL,1,7,0,"ghost"],[BATTERY,0,3,0],["unknown-device",5,7]]:
            grid["equipment"]=[other]
            self.assertFalse(allowed_cell(w,args))

    def test_do_not_take_silo_parts_or_foreign_armor(self):
        w=ready()
        self.assertIsNone(mobility.job(w))
        build(w,"silo-1",[part("rocket-silo",19.5,19.5)])
        j=mobility.job(w)
        action=j.propose()
        self.assertEqual((action.name,action.args["recipe"]),("craft",SUIT))
        w.frames["inv"]["main"]["slots"]=[[1,SUIT,1]]
        self.assertIsNone(j.propose())
        w.mem.update(action.effects)
        equip=j.propose()
        self.assertIsNone(check(w,equip))
        self.assertEqual(equip.args["item"],SUIT)
        w.mem.update(equip.effects)
        inv=w.frames["inv"]
        inv["armor"]["slots"]=[[1,SUIT,1]]
        inv["armor_grid"]=dict(w=6,h=8,equipment=[])
        inv["main"]["slots"]=[[1,BATTERY,1]]
        install=j.propose()
        self.assertEqual(install.args,dict(item=BATTERY,x=2,y=0))
        self.assertIsNone(check(w,install))
        w.mem["parcel"]={"name":"launch"}
        self.assertIsNone(mobility.job(w))
        w.mem.pop("parcel")
        w.mem.pop("issued_suit")
        self.assertIsNone(j.propose())

    def test_power_armor_reserves_a_starter_until_its_launch(self):
        w=ready()
        p=build(w,"silo-1",[part("rocket-silo",19.5,19.5)],transport="belt")
        slots=w.frames["inv"]["main"]["slots"]
        slots[0][2]=59
        slots[2][2]=60
        self.assertFalse(mobility.funded(w,SUIT,1))
        slots[0][2]=60
        slots[2][2]=59
        self.assertFalse(mobility.funded(w,SUIT,1))
        slots[2][2]=60
        self.assertTrue(mobility.funded(w,SUIT,1))
        self.assertEqual(mobility.prepare(w).args["recipe"],SUIT)
        slots[0][2]=40
        slots[2][2]=40
        p["packing"]=dict(stamp=1)
        self.assertIsNone(mobility.job(w))
        p.pop("packing")
        p["departures"]=[dict(first=True)]
        self.assertTrue(mobility.funded(w,SUIT,1))

    def test_wear_owned_suit_even_after_leaving_town(self):
        w=ready()
        w.me["pos"]=[80,210]
        w.frames["inv"]["main"]["slots"].append([9,SUIT,1])
        w.mem["power_suit_order"]=w.tick
        step=mobility.wear(w)
        self.assertEqual(step.name,"equip_armor")
        self.assertIsNone(check(w,step))
        w.mem["corpse"]={"tick":w.tick}
        self.assertIsNone(mobility.wear(w))
        del w.mem["corpse"]
        w.view["enemies"]=[["medium-biter","unit",80,220]]
        self.assertIsNone(mobility.wear(w))

    def test_replacement_does_not_forget_the_issued_suit_at_the_old_position(self):
        from unittest.mock import patch
        from faiThink.skills.military import replacement,recovered_armor
        w=base()
        death=w.tick-1800
        w.mem.update(issued_suit=SUIT,equipped_by_ai=SUIT,deaths=[death],power_suit_order=death-600,
                     corpse=dict(tick=death),factory_bus=dict(surface=w.surface),goal="auto")
        w.frames["inv"]["armor"]["slots"]=[]
        w.frames["inv"]["main"]["slots"].extend([[6,"steel-plate",120],[7,"copper-plate",100]])
        w.frames["research"]["researched"].append("heavy-armor")
        with patch.object(w,"fresh",return_value=True):
            gear=replacement(w)
            self.assertEqual(gear.args["recipe"],"heavy-armor")
            w.mem.update(gear.effects)
            w.frames["inv"]["main"]["slots"].append([8,"heavy-armor",1])
            wear=replacement(w)
            self.assertEqual(wear.name,"equip_armor")
            w.mem.update(wear.effects)
            w.frames["inv"]["main"]["slots"][-1]=[8,SUIT,1]
            w.frames["inv"]["armor"]["slots"]=[[1,"heavy-armor",1]]
            self.assertFalse(recovered_armor(w))
            w.mem.update(corpse=None,recovered_death=death)
            self.assertTrue(recovered_armor(w))
            step=loadout(w)
            self.assertEqual(step.args["item"],SUIT)
            self.assertIsNone(check(w,step))
            self.assertEqual(step.effects["issued_suit"],SUIT)
            w.mem["deaths"].append(w.tick)
            self.assertFalse(recovered_armor(w))
            w.mem["shared"]=True
            self.assertIsNone(replacement(w))

    def test_recover_only_issued_suit(self):
        w=base()
        w.frames["inv"]["main"]["slots"].append([9,SUIT,1])
        w.mem.update(issued_suit=SUIT,equipped_by_ai=SUIT,deaths=[w.tick-120],recovered_death=w.tick-120)
        self.assertIsNone(loadout(w))
        w.mem["power_suit_order"]=w.tick-180
        step=loadout(w)
        self.assertEqual(step.args["item"],SUIT)
        self.assertIsNone(check(w,step))
        w.mem["shared"]=True
        self.assertIsNotNone(check(w,step))
        w.mem["shared"]=False
        w.mem.pop("recovered_death")
        self.assertIsNotNone(check(w,step))


class LocalOrder(unittest.IsolatedAsyncioTestCase):
    async def test_protect_only_verified_nearby_craft_without_enemies(self):
        w=board()
        name="mine-flame"
        item="flamethrower-turret"
        pid="remote-turrets"
        build(w,pid,[part(item,2,4.5)],"flame").update(status="building")
        w.mem.update(goal="auto",active_job=dict(name=name,at=w.tick,last=w.tick))
        s=Scheduler(w,Mock())
        w.me["crafting_queue"]=[[item,1]]
        step=Step("craft",dict(recipe=item,count=1),{},pid)
        job=Job(name,727,lambda:None)
        visit=Job("frontline",725,lambda:walk(w,[50,10],"勘察",4,"front"))
        self.assertFalse(s.waiting_here(job))
        s.completed(step)
        self.assertTrue(s.waiting_here(job))
        self.assertIsNone(await s.choose([job,visit]))
        w.me["pos"]=[50,30]
        self.assertFalse(s.waiting_here(job))
        w.me["pos"]=[.5,.5]
        w.view["enemies"]=[["small-biter","unit",25,0]]
        self.assertFalse(s.waiting_here(job))
        w.view["enemies"]=[]
        s.completed(step)
        s.local_order=(*s.local_order[:3],w.tick-1800)
        self.assertFalse(s.waiting_here(job))
        s.completed(step)
        w.me["crafting_queue"]=[]
        self.assertEqual((await s.choose([job,visit])).project,"front")
