"""The supervisor can request one permitted outcome. Results come from the registry."""
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock,Mock,patch

from faiThink.core.registry import slot_key
from faiThink.llm.client import question
from faiThink.plan.missions import DRILL,TOWER,field_options
from faiThink.plan.scheduler import Job,Scheduler
from faiThink.plan.strategist import Strategist
from faiThink.skills.base import part,Step
from faiThink.tests.offline.test_long_run import board,build,install


class MissionTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.w=w=board()
        self.enterContext(patch.object(w,"fresh",return_value=True))
        w.mem.update(goal="auto",under_attack=w.tick-2000)
        w.me.update(health=250,max_health=250)
        w.frames["research"]["researched"]=[*w.done,"electric-mining-drill","automation","electronics"]
        w.frames["inv"]["main"].update(free=36,slots=[[1,"iron-plate",82],[2,"iron-gear-wheel",55],
                                                [3,"electronic-circuit",48],[4,TOWER,1]])
        self.bus=b=w.mem["factory_bus"]
        b["oil_connected"]=True
        self.scheduler=Scheduler(w,Mock())
        self.agent=self.scheduler.missions
        self.strategy=Strategist(w,self.scheduler.store,self.scheduler)
        self.rows=rows=[part(DRILL,i*3+.5,220.5) for i in range(10)]
        self.site=p=build(w,"bus-reserve-coal-1",rows+[part("transport-belt",1.5,222.5)],kind="belt-mine",
                          transport="belt",reserve_ore="coal",regional_mine=[12,220],field_departure=w.tick-36000)
        p.pop("installed")
        p.update(status="building")
        install(w,p["id"],"transport-belt",[1.5,222.5],999)
        for i in range(2):
            install(w,"bus-power","boiler",[40+i*4,12],720+i,status="no_fuel")
        self.line=build(w,"flame-test",[part(TOWER,15,20.5)],kind="flame")
        self.line["status"]="building"
        b["turret_delivery"]=dict(job="workshop-flame",site=self.line["id"],at=w.tick)

    def plan(self):
        jobs=[Job("workshop-flame",727,lambda:None),Job("escape",910,lambda:None)]
        self.agent.prepare(self.bus,jobs,self.strategy)
        return self.scheduler.rank(jobs)

    def begin(self):
        self.plan()
        self.w.mem["active_job"]=dict(name="start-coal")
        step=Step("walk_to",{},dict(pos=[10,26]),self.site["id"])
        self.agent.selected_step(step,self.bus,self.strategy)
        return step

    def test_start_partial_order_without_borrowing_the_last_repairs(self):
        ranked=self.plan()
        self.assertEqual([job.name for job in ranked],["escape","start-coal","workshop-flame"])
        step=ranked[1].propose()
        self.assertEqual(step.args,dict(recipe=DRILL,count=5,wait=False))
        self.assertNotIn("mission",self.bus)
        self.assertEqual(len(self.site["parts"]),11)

    def test_unused_side_bank_is_not_a_completed_coal_supply(self):
        for i in range(6):
            self.rows[i]["ore_outlet"]="mine#ore-2"
            install(self.w,self.site["id"],DRILL,[i*3+.5,220.5],1800+i)
        self.plan()
        self.assertEqual(self.agent.selected.job,"start-coal")
        self.assertEqual(self.agent.selected.remaining,4)

    def test_recover_only_confirmed_dry_machine_and_recheck_after_walk(self):
        from faiThink.social.ownership import check
        from faiThink.skills.reuse_drills import reclaim
        w=self.w
        self.w.frames["inv"]["main"]["slots"][0][2]=10
        source=build(w,"bus-old-iron",[part(DRILL,5.5,7.5)],kind="belt-mine",transport="belt")
        row=install(w,source["id"],DRILL,[5.5,7.5],881,status="working")
        self.assertIsNone(reclaim(w,self.site["id"]))
        k=slot_key(w.surface,row["pos"])
        row["status"]=w.registry.owned[k]["status"]="no_minable_resources"
        step=self.plan()[1].propose()
        self.assertEqual(step.name,"pickup")
        self.assertIsNone(check(w,step))
        row["status"]="working"
        self.assertIsNotNone(check(w,step))
        row["status"]="no_minable_resources"
        row["modules"]={"slots":[[1,"speed-module",1]]}
        self.assertIsNone(reclaim(w,self.site["id"]))
        row.pop("modules")
        w.by_pos.pop(tuple(row["pos"]))
        w.view["entities"].remove(row)
        w.registry.refresh(w)
        self.assertIn(k,source["dry_slots"])
        self.assertEqual(source["status"],"running")

    def test_recovery_counts_backpack_drills_without_completing_remote_build(self):
        from faiThink.plan.missions import replacement_load
        w=self.w
        self.site.update(resource="iron-ore",reserve_ore="iron-ore",status="degraded",installed=w.tick-6000)
        for row in self.rows:
            self.site["confirmed"][slot_key(w.surface,[row["x"],row["y"]])]=DRILL
        p=build(w,"bus-mine-stone",[part(DRILL,5.5,7.5)],kind="belt-mine",transport="belt")
        install(w,p["id"],DRILL,[5.5,7.5],890,status="no_minable_resources")
        self.assertEqual(replacement_load(w,self.bus).target,10)
        job=self.plan()[1]
        self.assertEqual(job.name,"reuse-drills")
        w.mem["active_job"]=dict(name=job.name)
        self.agent.selected_step(job.propose(),self.bus,self.strategy)
        w.frames["inv"]["main"]["slots"].append([8,DRILL,1])
        self.plan()
        self.assertEqual(self.bus["mission"]["best"],-1)
        w.frames["inv"]["main"]["slots"][-1][2]=10
        self.plan()
        self.assertNotIn("mission",self.bus)
        self.assertEqual(self.site["status"],"degraded")

    def test_replacement_load_travels_only_to_confirmed_paid_breach(self):
        w=self.w
        self.site.update(resource="iron-ore",reserve_ore="iron-ore",status="degraded",installed=w.tick-6000)
        for r in self.rows:
            self.site["confirmed"][slot_key(w.surface,[r["x"],r["y"]])]=DRILL
        self.assertFalse(list(field_options(w,self.bus)))
        w.frames["inv"]["main"]["slots"].append([8,DRILL,7])
        job=self.plan()[1]
        self.assertEqual(job.name,"repair-field")
        self.assertEqual(self.agent.selected.target,7)
        step=job.propose()
        self.assertEqual(step.name,"walk_to")
        self.assertEqual(step.project,self.site["id"])
        self.assertEqual(step.expect["destination"][1],220.5)
        w.local["attacks"]=[dict(tick=w.tick,pos=[10,220])]
        self.assertFalse(list(field_options(w,self.bus)))
        w.local.pop("attacks")
        self.site["freight"]="train"
        self.assertFalse(list(field_options(w,self.bus)))

    def test_forgotten_trees_do_not_trigger_a_steel_round_trip_at_edge_of_view(self):
        w=self.w
        key=self.site["id"]
        self.site.update(resource="iron-ore",reserve_ore="iron-ore",status="degraded",installed=w.tick-6000)
        w.frames["research"]["researched"]=[*w.done,"electricity"]
        w.frames["inv"]["main"]["slots"].extend([[8,DRILL,10],[9,"copper-plate",10]])
        for r in self.rows:
            self.site["confirmed"][slot_key(w.surface,[r["x"],r["y"]])]=DRILL
        self.plan()
        w.mem["active_job"]=dict(name="repair-field")
        self.agent.selected_step(Step("walk_to",{},dict(pos=[1,20]),key),self.bus,self.strategy)
        w.me["pos"]=[1,177]
        w.view["origin"]=[-80,90]
        self.site["parts"].append(part("small-electric-pole",2.5,226.5))
        self.site["confirmed"][slot_key(w.surface,[2.5,226.5])]="small-electric-pole"
        self.assertFalse(list(field_options(w,self.bus)))
        w.local["wood_trip"]=dict(tick=w.tick-3600,origin=[.5,289],cut=[[.5,289]])
        job=self.plan()[1]
        self.assertEqual(job.name,"repair-field")
        self.assertEqual(self.bus["mission"]["best"],11)
        action=job.propose()
        self.assertEqual(action.name,"walk_to")
        self.assertEqual(action.expect["destination"],[.5,289])
        w.view["origin"]=[-80,159]
        self.assertFalse(list(field_options(w,self.bus)))

    def test_accepted_remote_tree_is_cut_before_returning_to_the_mine(self):
        from faiThink.plan.missions import repair_field
        w=self.w
        site=self.site
        site.update(status="degraded",installed=w.tick-9000)
        w.frames["research"]["researched"]=[*w.done,"electricity"]
        bag=w.frames["inv"]["main"]["slots"]
        bag.extend([[8,DRILL,3],[9,"copper-plate",10]])
        site["parts"].append(part("small-electric-pole",.5,220.5))
        site["confirmed"][slot_key(w.surface,[.5,220.5])]="small-electric-pole"
        w.me["pos"]=[1,302]
        w.view["origin"]=[-80,220]
        w.view["trees"]=[[1,305],[3,306]]
        def repair():
            return repair_field(w,site["id"],[.5,220.5])
        self.assertEqual(repair().name,"mine")
        w.local["wood_trip"]=dict(tick=w.tick,since=w.tick,origin=[1,305],cut=[[1,305]],project=site["id"])
        bag.append([10,"wood",4])
        self.assertEqual(repair().args["target"],[3,306])
        bag[-1][2]=12
        self.assertEqual(repair().expect["destination"],[.5,220.5])

    def test_burnt_out_mine_defence_needs_a_real_order_and_fuel_readback(self):
        from faiThink.planners.mine_flame import rearm,resupply,servicing_mine
        w=self.w
        w.frames["research"]["researched"]=[*w.done,"flamethrower","steel-processing"]
        bag=w.frames["inv"]["main"]
        bag["slots"]=[[1,"engine-unit",10],[2,"pipe",60],[3,"piercing-rounds-magazine",20],
                      [4,DRILL,3],[6,"iron-gear-wheel",30]]
        self.site.update(status="building",installed=w.tick-9000)
        self.site["confirmed"][slot_key(w.surface,[.5,220.5])]=DRILL
        rows=[part(TOWER,0,199.5),part(TOWER,4,199.5)]
        line=build(w,"flame-"+self.site["id"],rows,kind="flame",transport="pipe",source=[.5,202.5],
                   front=True,oil="crude-oil",oil_span="pump-a")
        line.update(status="degraded",confirmed={})
        for x in (0,4):
            line["confirmed"][slot_key(w.surface,[x,199.5])]=TOWER
        self.assertIsNone(rearm(w,line,preview=True))
        pos=[4.5,5.5]
        depot=build(w,"bus-metals",[part("iron-chest",*pos)],kind="pickup",transport="belt",
                    bins={"steel-plate":dict(pos=pos,limit=2)})
        install(w,depot["id"],"iron-chest",pos,800,type="container",items=[["steel-plate",100]])
        self.assertEqual(rearm(w,line).name,"take")
        pickup=resupply(w,self.site,[0,220])
        self.assertEqual(pickup.project,self.site["id"])
        self.assertEqual(pickup.args["item"],"steel-plate")
        self.assertEqual(rearm(w,line,preview=True)[0],2)
        bag["slots"].append([5,"steel-plate",100])
        self.assertEqual(rearm(w,line).args,dict(recipe=TOWER,count=2,wait=False))
        w.me["pos"]=[1,205]
        self.assertTrue(servicing_mine(w,line))
        w.view["origin"]=[-80,120]
        w.view["enemies"]=[["small-biter","unit",1,200]]
        self.assertIsNone(rearm(w,line))
        w.view["enemies"]=[]
        self.bus["mission"]=dict(job="rearm-field",site=line["id"],start=w.tick-300,best=2,
                                 progress=w.tick-300,last=w.tick,until=0)
        for i,x in enumerate((0,4)):
            row=install(w,line["id"],TOWER,[x,199.5],802+i,dir=0,fluid=[["crude-oil",198]] if not i else [])
        self.assertEqual(self.agent.review(self.bus),"rearm-field")
        row["fluid"]=[["crude-oil",185]]
        self.agent.review(self.bus)
        self.assertNotIn("mission",self.bus)

    def test_last_six_belts_are_a_job_even_after_all_drills_have_been_placed(self):
        w=self.w
        key=self.site["id"]
        self.site.update(resource="iron-ore",reserve_ore="iron-ore",status="building",installed=w.tick-6000)
        for i in range(6):
            r=part("transport-belt",i+3.5,224.5,"east")
            self.site["parts"].append(r)
            self.site["confirmed"][slot_key(w.surface,[i+3.5,224.5])]=r["item"]
        self.assertFalse(list(field_options(w,self.bus)))
        for i,r in enumerate(self.rows):
            install(w,key,DRILL,[r["x"],r["y"]],1600+i,status="waiting_for_space_in_destination")
        job=self.plan()[1]
        self.assertEqual(job.name,"repair-field")
        self.assertEqual(self.agent.selected.target,6)
        self.assertEqual(job.propose().name,"walk_to")
        w.me["pos"]=[3.5,213]
        job=self.plan()[1]
        step=job.propose()
        self.assertEqual(step.args,dict(recipe="transport-belt",count=3,wait=False))
        self.site["freight"]="express"
        self.assertFalse(list(field_options(w,self.bus)))

    async def test_pending_mine_gun_keeps_crew_close_while_other_work_continues(self):
        w=self.w
        self.line["oil_span"]="booster-a"
        w.me.update(pos=[10,18],crafting_queue=[[TOWER,1]])
        w.frames["inv"]["main"]["slots"].pop()
        self.bus["mission"]=dict(job="rearm-field",site=self.line["id"],last=w.tick)
        walk=Step("walk_to",dict(x=50,y=32),dict(pos=[50,32]),"factory")
        local=Step("walk_to",dict(x=9,y=10),dict(pos=[9,10]),"nearby")
        depot=Job("factory",725,lambda:walk)
        near=Job("repair-near",721,lambda:local)
        self.assertIs(await self.scheduler.choose([depot,near]),local)
        self.assertFalse(self.scheduler.leaves_active_craft(Job("escape",940,lambda:walk),walk))
        w.view["enemies"]=[["small-biter","unit",14,25]]
        self.assertFalse(self.scheduler.leaves_active_craft(depot,walk))
        w.view["enemies"]=[]
        self.bus["mission"]["last"]-=1800
        self.assertFalse(self.scheduler.leaves_active_craft(depot,walk))

    def test_closer_parked_lane_does_not_take_first_drill(self):
        from faiThink.skills.district import construct
        w=self.w
        self.rows[0]["ore_outlet"]="reserve#ore-2"
        w.frames["inv"]["main"]["slots"].append([5,DRILL,1])
        with patch("faiThink.skills.district.walk",side_effect=lambda w,pos,*args,**kw:pos):
            step=construct(w,self.site)
        self.assertNotEqual(step,[.5,220.5])
        self.assertEqual(step,[3.5,220.5])

    def test_no_confirmed_trunk_no_mission(self):
        self.w.registry.owned.pop(slot_key(self.w.surface,[1.5,222.5]))
        self.assertNotIn("start-coal",[j.name for j in self.plan()])
        self.w.view["enemies"]=[["medium-biter","unit",1,5]]
        self.plan()
        self.assertFalse(self.agent.options)

    def test_walks_do_not_extend_progress_budget(self):
        step=self.begin()
        task=self.bus["mission"]
        task["start"]-=5400
        task["progress"]-=5400
        self.agent.selected_step(step,self.bus,self.strategy)
        self.plan()
        self.assertNotIn("mission",self.bus)
        self.assertEqual(self.agent.selected.job,"workshop-flame")
        self.assertEqual(self.scheduler.store.commit.call_args.args[2]["state"],"replan")

    def test_verified_placements_release_mission(self):
        self.begin()
        for i in range(6):
            install(self.w,self.site["id"],DRILL,[i*3+.5,220.5],1550+i)
        self.plan()
        self.assertNotIn("mission",self.bus)
        self.assertEqual(self.scheduler.store.commit.call_args.args[2]["state"],"confirmed")
        self.assertEqual(self.agent.selected.job,"workshop-flame")
        self.assertEqual(len(self.site["parts"]),11)

    def test_field_worker_can_start_without_paying_for_the_entire_bank(self):
        self.w.me["pos"]=[12,194]
        self.site.update(status="degraded",installed=self.w.tick-8000)
        for r in self.rows:
            self.site["confirmed"][slot_key(self.w.surface,[r["x"],r["y"]])]=DRILL
        self.assertTrue(list(field_options(self.w,self.bus)))
        ranked=self.plan()
        self.assertEqual(ranked[1].name,"repair-field")
        self.assertEqual(ranked[1].propose().args["count"],8)
        self.site["owner"]="foreign"
        self.assertFalse(list(field_options(self.w,self.bus)))

    async def test_mock_advice_can_select_funded_delivery_and_cannot_override_danger(self):
        self.plan()
        options=[g.choice() for g in self.agent.options]
        self.assertIsNotNone(question("Q9",{"目标":"复通产线"},options))
        self.strategy.llm=Mock(enabled=True,suggest=AsyncMock(return_value=[1]))
        self.strategy.llm.budget.level.return_value=0
        await self.strategy.update("Q9",options)
        self.assertEqual([j.name for j in self.plan()][:2],["escape","workshop-flame"])
        self.assertEqual(self.agent.source,"model")
        self.w.mem["plan_version"]+=1
        self.plan()
        self.assertEqual(self.agent.source,"local")
        self.w.mem["shared"]=True
        self.plan()
        self.assertFalse(self.agent.options)

    async def test_late_model_can_redirect_one_stalled_walk_but_never_a_paid_install(self):
        from faiThink.llm.context import summary
        self.begin()
        task=self.bus["mission"]
        self.strategy.llm=Mock(enabled=True,suggest=AsyncMock(return_value=[1]))
        self.strategy.llm.budget.level.return_value=0
        await self.strategy.update("Q9",[g.choice() for g in self.agent.options])
        self.plan()
        self.assertIs(self.bus["mission"],task)
        task.update(start=self.w.tick-1300,progress=self.w.tick-1300)
        task["distance"]+=60
        self.plan()
        self.assertIs(self.bus["mission"],task)
        task["distance"]-=60
        task["walking_only"]=False
        self.plan()
        self.assertIs(self.bus["mission"],task)
        task["walking_only"]=True
        self.plan()
        self.assertNotIn("mission",self.bus)
        self.assertEqual(self.agent.selected.job,"workshop-flame")
        self.assertEqual(self.agent.source,"model")
        self.assertEqual(summary(self.w,"Q9")["上次工单及耗时秒"],["start-coal","redirected",21])

    async def test_expire_advice_and_discard_overdue_reply(self):
        self.plan()
        options=[g.choice() for g in self.agent.options]
        self.strategy.llm=Mock(enabled=True,suggest=AsyncMock(return_value=[1]))
        self.strategy.llm.budget.level.return_value=0
        await self.strategy.update("Q9",options)
        self.assertEqual(self.strategy.preferred("Q9"),"workshop-flame")
        self.w.status["server_tick"]+=2400
        self.assertIsNone(self.strategy.preferred("Q9"))
        self.strategy.last.clear()
        async def delayed(*args):
            self.w.status["server_tick"]+=2400
            return [1]
        self.strategy.llm.suggest.side_effect=delayed
        await self.strategy.update("Q9",options)
        self.assertIsNone(self.strategy.preferred("Q9"))

    async def test_ignored_model_completion_after_candidates_change(self):
        self.plan()
        async def late(*args):
            self.bus.pop("turret_delivery")
            self.plan()
            return [1]
        self.strategy.llm=Mock(enabled=True,suggest=late)
        self.strategy.llm.budget.level.return_value=0
        await self.strategy.update("Q9",[g.choice() for g in self.agent.options])
        self.assertIsNone(self.strategy.preferred("Q9"))
        self.assertEqual(self.agent.selected.job,"start-coal")
