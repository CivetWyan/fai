"""Loss of the last iron, waiting and district construction regressions."""
from unittest import TestCase
from unittest.mock import Mock

from faiThink.core.runtime import Runtime
from faiThink.core.registry import position
from faiThink.skills.base import part,transfer
from faiThink.skills.restart import needs_restart,restart
from faiThink.skills.mining import opening
from faiThink.skills.district import survey,order
from faiThink.social.ownership import check
from faiThink.tests.offline.helpers import world


class Recovery(TestCase):
    def setUp(self):
        self.w=w=world()
        w.mem.update(finished=["M1.1","M1.2","M1.3","M1.4","M1.5"],
                     current_pair="starter-coal-3",milestone="M1.2",goal="auto")
        w.frames["inv"]["main"]["slots"]=[[1,"iron-ore",5],[2,"wood",16],[3,"coal",2],[4,"stone",25]]
        w.me["crafting_queue"]=[]
        for item in ("iron-ore","coal"):
            for i in range(1,4):
                p=w.registry.register(f"starter-{item}-{i}",w.surface,w.tick-42,"burner",
                       [part("burner-mining-drill",-34-i*2,-37),part("stone-furnace",-34-i*2,-39)],
                       furnace=[-34-i*2,-39],outlet=None,product="iron-plate",resource=item)
                p.update(status="degraded")

    def furnace(self,**fields):
        w=self.w
        restart(w)
        p=w.registry.projects["restart-iron"]
        row=dict(pos=p["furnace"],name="stone-furnace",type="furnace",unit=112233,**fields)
        w.by_pos[tuple(p["furnace"])]=[row]
        w.view["entities"].append(row)
        w.registry.installed(w.surface,row,p["id"],w.tick)
        return row

    def test_loss_of_all_iron_and_coal_is_not_a_wait_for_iron(self):
        w=self.w
        self.assertTrue(needs_restart(w))
        action=restart(w)
        self.assertEqual((action.name,action.args["recipe"]),("craft","stone-furnace"))
        row=self.furnace(status="no_fuel")
        self.assertEqual(restart(w).name,"fuel")
        row.update(fuel=[["coal",2]],status="no_ingredients")
        mine=restart(w)
        self.assertEqual((mine.name,mine.args["target"],mine.args["count"]),("mine","iron-ore",4))
        w.frames["inv"]["main"]["slots"][0][2]=9
        self.assertEqual(restart(w).name,"insert")
        row.update(input=[["iron-ore",8]],status="working")
        self.assertIsNone(restart(w))
        self.assertIn("复产炉",w.mem["waiting"])
        row.update(input=[],output=[["iron-plate",9]],status="no_ingredients")
        self.assertEqual(restart(w).name,"take")
        w.frames["inv"]["main"]["slots"].append([6,"iron-plate",9])
        row.update(output=[])
        self.assertFalse(needs_restart(w))
        ready,action=opening(w)
        self.assertFalse(ready)
        self.assertEqual(action.project,"starter-iron-ore-1")

    def test_never_repurpose_replaced_furnace_or_build_in_other_world(self):
        w=self.w
        row=self.furnace(status="no_fuel")
        row["unit"]+=1
        self.assertIsNone(restart(w))
        self.assertIn("conflict",w.registry.projects["restart-iron"])
        w.me["surface"]="vulcanus"
        self.assertFalse(needs_restart(w))

    def test_wait_clock_excludes_pauses_and_reports_shortages(self):
        w=self.w
        runtime=Runtime(Mock(wm=w),Mock(),Mock(minutes=None))
        w.mem["shortage"]={"iron-plate":9}
        w.me.update(connected=True,health=250)
        runtime.waiting()
        self.assertIn("iron-plate",w.mem["waiting"])
        w.mem["paused"]=True
        runtime.waiting()
        self.assertIsNone(runtime.idle_since)

    def test_production_is_protected_even_when_another_job_claims_to_be_sender(self):
        w=self.w
        row=self.furnace()
        p=w.registry.projects["restart-iron"]
        p.update(transport="belt")
        action=transfer(w,"insert",row,"iron-ore",4,"unrelated","")
        self.assertIn("belt",check(w,action))
        self.assertIn("belt",check(w,transfer(w,"fuel",row,"coal",1,"other","")))

    def test_iron_pickup_bar_requires_same_project_and_exact_slot_count(self):
        w=self.w
        d=part("iron-chest",2.5,3.5,limit=1)
        row=dict(pos=position(d),name=d["item"],unit=22002,type="container",usable_slots=32)
        p=w.registry.register("mine",w.surface,w.tick,"pickup",[d],transport="belt")
        w.by_pos[tuple(row["pos"])]=[row]
        w.view["entities"].append(row)
        w.registry.installed(w.surface,row,p["id"],w.tick)
        _,fix=survey(w,p)
        self.assertIsNone(check(w,fix))
        old=fix.key
        fix.args["slots"]=2
        self.assertNotEqual(old,fix.key)
        self.assertIsNotNone(check(w,fix))
        fix.args["slots"]=1
        w.registry.installed(w.surface,row,"other",w.tick)
        self.assertIsNotNone(check(w,fix))

    def test_builder_requires_verified_factory_owned_pickup_chest(self):
        w=self.w
        d=part("wooden-chest",2.5,3.5,limit=1)
        row=dict(pos=position(d),name=d["item"],unit=22345,type="container",usable_slots=16)
        p=w.registry.register("tools",w.surface,w.tick,"mall",[d],transport="belt")
        w.by_pos[tuple(row["pos"])]=[row]
        w.view["entities"].append(row)
        w.registry.installed(w.surface,row,p["id"],w.tick)
        _,fix=survey(w,p)
        self.assertEqual(fix.name,"limit_chest")
        self.assertIsNone(check(w,fix))
        fix.args["slots"]=4
        self.assertIsNotNone(check(w,fix))
        row["usable_slots"]=1
        self.assertEqual(survey(w,p),([],None))
        row["unit"]+=1
        with self.assertRaises(ValueError):
            survey(w,p)

    def test_bounded_order_not_whole_factory(self):
        target=order(self.w,[part("transport-belt",x+.5,.5) for x in range(1,1001)])
        self.assertGreater(target["transport-belt"],0)
        self.assertLessEqual(target["transport-belt"],120)
