from unittest.mock import Mock,patch
from unittest import IsolatedAsyncioTestCase

from faiThink.plan.scheduler import Job,Scheduler
from faiThink.skills.base import Step,part
from faiThink.skills.standby import restock
from faiThink.tests.offline.test_long_run import board,build,install


class Standby(IsolatedAsyncioTestCase):
    def setUp(self):
        self.w=w=board()
        w.mem.update(goal="auto",last_verified_tick=w.tick-600)
        self.bus=w.mem["factory_bus"]
        self.bus["stages"]["blue"]=[]
        w.frames["inv"]["main"].update(free=30,slots=[])
        self.p=build(w,"bus-tools",[part("wooden-chest",5.5,4.5)],kind="pickup",
                     transport="belt",bins={"transport-belt":dict(pos=[5.5,4.5],limit=2)})
        self.box=install(w,"bus-tools","wooden-chest",[5.5,4.5],188,items=[["transport-belt",161]])
        w.registry.refresh(w)
        fresh=patch.object(w,"fresh",return_value=True)
        fresh.start()
        self.addCleanup(fresh.stop)

    def test_reserves_bounded_to_owned_bins_after_an_actual_idle_gap(self):
        w=self.w
        w.mem["last_verified_tick"]=w.tick-599
        self.assertIsNone(restock(w))
        w.mem["last_verified_tick"]-=1
        step=restock(w)
        self.assertEqual((step.name,step.args["item"],step.args["count"]),("take","transport-belt",100))
        w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",32]]
        self.assertIsNone(restock(w))
        w.frames["inv"]["main"]["slots"].clear()
        w.mem["shared"]=True
        self.assertIsNone(restock(w))
        w.mem["shared"]=False
        self.bus["metal_crew"]={"started":w.tick}
        self.assertIsNone(restock(w))
        self.bus.pop("metal_crew")
        w.view["enemies"]=[["small-biter","unit",9,9]]
        self.assertIsNone(restock(w))
        w.view["enemies"].clear()
        self.box["unit"]=455
        self.assertIsNone(restock(w))

    def test_poles_from_on_hand_ingredients_then_stop(self):
        w=self.w
        w.frames["research"]["researched"]=["automation","steam-power","electronics"]
        w.frames["inv"]["main"]["slots"]=[[1,"wood",8],[2,"copper-plate",10]]
        self.assertEqual(restock(w).args["recipe"],"small-electric-pole")
        w.frames["inv"]["main"]["slots"].append([3,"small-electric-pole",4])
        self.assertEqual(restock(w).name,"take")

    async def test_repeated_no_op_yields_only_while_the_same_target_is_still_satisfied(self):
        w=self.w
        sched=Scheduler(w,Mock())
        def goal(x):
            return Step("walk_to",dict(x=x,y=.5,tol=.6),dict(kind="near",pos=[x,.5],tol=1.1),"shop")
        jobs=[Job("factory",724,lambda:goal(.5)),Job("reserve-tools",100,lambda:restock(w))]
        first=await sched.choose(jobs)
        self.assertEqual(first.name,"walk_to")
        sched.skipped(first)
        second=await sched.choose(jobs)
        self.assertEqual(second.name,"take")
        self.assertNotIn("factory",w.mem.get("deferred",{}))
        # Inside receipt tolerance but still too far for an initial click.
        w.me["pos"]=[1.3,.5]
        self.assertEqual((await sched.choose(jobs)).name,"walk_to")

    def test_stale_supplies_can_be_inspected_in_a_later_sweep(self):
        from faiThink.plan.progress import inspect_supply
        w=self.w
        build(w,"bus-mine-coal",[part("electric-mining-drill",105.5,.5)],kind="belt-mine",resource="coal")
        row=dict(name="electric-mining-drill",unit=653,pos=[105.5,.5],status="working")
        w.registry.installed(w.surface,row,"bus-mine-coal",w.tick-11200)
        w.mem["industrial"]=dict(alert="slow",since=w.tick-20000,sweep=w.tick-10800,checked=["bus-mine-coal"],
                                 missing=["coal"])
        self.assertEqual(inspect_supply(w).project,"inspect-supply")
        self.assertEqual(w.mem["industrial"]["checked"],["bus-mine-coal"])
