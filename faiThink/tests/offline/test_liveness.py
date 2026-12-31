import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from faiThink.core.runtime import Runtime
from faiThink.plan.scheduler import Scheduler, Job
from faiThink.skills.base import Step
from faiThink.skills.gather import scout, frontier
from faiThink.plan.extensions import field_supplies
from faiThink.plan.progress import pending_construction
from faiThink.tests.offline.test_long_run import board


class Liveness(unittest.IsolatedAsyncioTestCase):
    def test_long_unfinished_return_gets_one_chance_to_complete_without_excluding_fallback(self):
        from faiThink.core.continuity import Continuity
        w=board()
        w.mem.update(goal="auto",under_attack=0)
        s=Scheduler(w,Mock())
        c=Continuity()
        for name,pid,goal,points in (("factory","copper",[362,0],range(0,260,35)),
                                     ("repair-supply","iron",[-40,0],range(210,0,-35))):
            for x in points:
                w.status["server_tick"]+=250
                w.status["mirror_tick"]=w.tick
                for frame in w.frames.values():
                    frame["t"]=w.tick
                w.mem["active_job"]=dict(name=name,last=w.tick)
                pos=[x,.5]
                e=dict(pos=pos,destination=goal)
                s.completed(Step("walk_to",{},e,pid,"沿途施工"))
                c.add(w.tick,"intent",dict(step=dict(name="walk_to",project=pid,expect=e)))
                c.add(w.tick,"result",dict(verified=True))
        notes=c.result()["long_returns"]
        self.assertEqual(len(notes),1)
        self.assertEqual(notes[0]["projects"],["copper","iron"])
        self.assertGreater(notes[0]["tiles"],400)
        f=Job("factory",725,lambda:None)
        m=Job("repair-supply",724,lambda:None)
        self.assertEqual(s.rank([f,m]),[m,f])
        safety=Job("evacuate",750,lambda:None)
        self.assertEqual(s.rank([safety,f,m]),[safety,m,f])
        s.completed(Step("place",{},{},"iron","已到达"))
        self.assertEqual(s.rank([f,m]),[f,m])

    async def test_fault_in_an_optional_supply_trip_keeps_other_work_running(self):
        w=board()
        w.mem.update(goal="auto")
        s=Scheduler(w,Mock())
        async def fail():
            raise NameError("test-only missing reference")
        called=Mock(return_value=None)
        with self.assertLogs("faiThink.plan.scheduler",level="ERROR"):
            await s.choose([Job("mine-kit",725,fail),Job("other",715,called)])
        called.assert_called_once()
        self.assertEqual(w.mem["proposal_faults"]["mine-kit"]["kind"],"NameError")
        self.assertEqual(w.mem["deferred"]["mine-kit"],w.tick+900)
        for name,exclusive in (("safety",False),("inspect-fuel",True)):
            with self.assertRaises(NameError):
                await s.choose([Job(name,727,fail,exclusive=exclusive)])
        w.mem["pending"]={"id":"in-flight"}
        with self.assertRaises(NameError):
            await s.choose([Job("rail-delivery",725,fail)])

    def test_avoided_return_walk_is_not_a_completed_loop_or_a_duplicate_event(self):
        from faiThink.core.continuity import Continuity
        c=Continuity()
        c.add(300,"repeated_walk",dict(project="mine",start=[186,-79],end=[152,-56],until=2100))
        c.add(300,"defer",dict(job="freight-build",reason="同一任务重复往返，重新选择路线或取料点"))
        c.add(600,"defer",dict(job="flame-wall",reason="两项任务连续往返，先完成另一处工地的操作"))
        c.add(720,"defer",dict(job="mine-kit",reason="暂缺材料"))
        r=c.result()
        self.assertEqual([e["tick"] for e in r["redirected_walks"]],[300,600])
        self.assertFalse(r["alternating_walks"])

    def test_drifting_waypoints_still_return_to_same_two_distant_jobs(self):
        from faiThink.core.continuity import Continuity
        w=board()
        w.mem.update(goal="auto",under_attack=0,active_job={"name":"guard-sector"})
        schedule=Scheduler(w,Mock())
        job=Job("guard-sector",720,lambda:None)
        sample=Continuity()
        points=[[-215,86],[-173,74],[-211,91],[-168,78],[-207,94]]
        for i,pt in enumerate(points):
            key="guard-sector" if i%2 else "guard-sector-west"
            dest=[13.5,20.5] if i%2 else [-346.5,148.5]
            step=Step("walk_to",{},dict(pos=pt,destination=dest),key,"")
            sample.add(i*300,"intent",dict(step=dict(name=step.name,expect=step.expect,project=key)))
            sample.add(i*300+280,"result",dict(verified=True))
            if i<4:
                schedule.completed(step)
        self.assertTrue(schedule.reversing(job,step))
        self.assertEqual(len(sample.result()["alternating_walks"]),1)
        step.expect["destination"]=[-140,200]
        self.assertFalse(schedule.reversing(job,step))
        step.expect["destination"]=dest
        w.mem["under_attack"]=w.tick
        self.assertFalse(schedule.reversing(job,step))

    def test_alternating_pickup_with_drifting_interaction_points(self):
        from faiThink.core.continuity import alternating_errands,Continuity
        points=[[82.5,102.5],[96.57,64.36],[94.5,104.5],[102.92,61.61],[101.5,103]]
        goals=[points[0],[110.5,29],points[2],[110.5,29],[101.5,103.5]]
        w=board()
        w.mem["goal"]="auto"
        schedule=Scheduler(w,Mock())
        log=Continuity()
        legs=[]
        for i,pt in enumerate(points):
            job="workshop-flame" if i%2 else "mobility"
            legs.append((pt,goals[i],job))
            w.mem["active_job"]=dict(name=job,last=w.tick)
            step=Step("walk_to",{},dict(pos=pt,destination=goals[i]),job)
            if i<4:
                schedule.completed(step)
            log.add(300*i,"intent",dict(step=dict(name=step.name,expect=step.expect,project=job)))
            log.add(300*i+280,"result",dict(verified=True))
        self.assertTrue(schedule.reversing(Job(job,726,lambda:None),step))
        self.assertEqual(len(log.result()["alternating_walks"]),1)
        self.assertFalse(alternating_errands(legs[:-1]+[(points[-1],goals[-1],"third")]))
        self.assertFalse(alternating_errands(legs[:-1]+[([51,67],goals[-1],job)]))

    def test_distant_mine_damage_cannot_hide_a_local_repair_turret_reversal(self):
        from faiThink.skills.base import part
        from faiThink.skills.district import approach_order
        w=board()
        w.mem.update(goal="auto",under_attack=w.tick)
        sched=Scheduler(w,Mock())
        w.local["attacks"]=[dict(pos=[-351.5,148.5],tick=w.tick)]
        w.me["crafting_queue"]=[["flamethrower-turret",1]]
        first=[16.5,9.5]
        second=[10.5,23.5]
        from faiThink.core.continuity import alternating_route
        self.assertTrue(alternating_route([(v,v) for v in (first,second,first,second,first)]))
        self.assertFalse(alternating_route([(v,v) for v in (first,second,first,second,[21,10])]))
        for pos in (first,second,first,second):
            w.mem["active_job"]=dict(name="repair-near" if pos==first else "frontline",last=w.tick)
            sched.completed(Step("walk_to",{},dict(pos=pos),"repair" if pos==first else "front"))
        job=Job("repair-near",723,lambda:None)
        trip=Step("walk_to",{},dict(pos=first),"repair")
        self.assertTrue(sched.reversing(job,trip))
        w.local["attacks"].append(dict(pos=[2,1],tick=w.tick))
        self.assertFalse(sched.reversing(job,trip))
        w.mem["active_job"]=dict(name="repair-near",last=w.tick)
        row=part("flamethrower-turret",6,28.5)
        line=dict(id="front",shopping={row["item"]:1})
        self.assertIsNone(approach_order(w,line,[row]))
        w.mem["active_job"]["name"]="frontline"
        self.assertIsNotNone(approach_order(w,line,[row]))

    def test_three_diversions_defer_only_the_interrupting_routine_walk(self):
        w=board()
        w.mem.update(goal="auto",under_attack=w.tick-4000)
        w.fresh=Mock(return_value=True)
        sched=Scheduler(w,Mock())
        for name,x,dest in (("mine-kit",60,300),("launch-window",32,-300),
                            ("mine-flame",64,360),("mine-flame",89,360)):
            w.mem["active_job"]=dict(name=name,last=w.tick)
            sched.completed(Step("walk_to",{},dict(pos=[x,0],destination=[dest,0]),name))
        step=Step("walk_to",{},dict(pos=[58,0],destination=[-300,0]),"launch-window")
        job=Job("launch-window",727,lambda:None)
        self.assertFalse(sched.diverting(Job("escape",980,lambda:None),step))
        self.assertFalse(sched.diverting(Job("launch-window",728,lambda:None),step))
        w.view["enemies"]=[["small-biter","unit",3,5]]
        self.assertFalse(sched.diverting(job,step))
        w.view["enemies"]=[]
        self.assertTrue(sched.diverting(job,step))
        self.assertEqual(sched.finish_trip,("mine-flame",w.tick))
        self.assertEqual(w.mem["deferred"]["launch-window"],w.tick+1200)
        self.assertFalse(sched.diverting(job,step))

    def test_freight_survey_interrupted_by_two_different_patrols(self):
        from faiThink.core.continuity import Continuity
        w=board()
        w.mem.update(goal="auto",under_attack=w.tick-5000)
        sched=Scheduler(w,Mock())
        sample=Continuity()
        points=[[35.5,26.5],[67.19,-3.5],[43.5,5.5],[33.5,33.5],
                [61.71,2.29],[43.5,5.5],[33.5,35.5]]
        for i,pt in enumerate(points):
            task,project=(("industry-screen","guard-screen"),("freight-survey","factory"),
                          ("inspect-reserve","inspect-damage"))[i%3]
            w.mem["active_job"]=dict(name=task)
            step=Step("walk_to",{},dict(pos=pt,destination=[336,-144] if i%3==1 else pt),project)
            sample.add(i*300,"intent",dict(step=dict(name=step.name,expect=step.expect,project=project)))
            sample.add(i*300+270,"result",dict(verified=True))
            if i<6:
                sched.completed(step)
        self.assertEqual(len(sample.result()["rotating_walks"]),1)
        job=Job(task,724,lambda:None)
        w.view["enemies"]=[["medium-biter","unit",10,0]]
        self.assertFalse(sched.rotating(job,step))
        w.view["enemies"]=[]
        self.assertTrue(sched.rotating(job,step))
        self.assertIn("industry-screen",w.mem["deferred"])
        self.assertNotIn("freight-survey",w.mem["deferred"])
        sched.completed(Step("place",{},dict(pos=points[0]),"guard-screen"))
        self.assertEqual(sched.errands,[])

    def test_empty_lua_legend_is_safe_on_a_dry_industrial_site(self):
        from faiThink.planners.bus_layout import ground
        w=board()
        view=dict(w.view,t=w.tick+1,fluid_legend=[],ground_legend=[])
        w.observe(dict(server_tick=w.tick+1),dict(view=view))
        self.assertEqual(w.view["ground_legend"],{})
        self.assertEqual(ground(w)[1],set())

    async def test_two_jobs_cannot_keep_undoing_a_confirmed_builder_pickup(self):
        from faiThink.skills.logistics_self import fetch
        from faiThink.skills.base import part
        from faiThink.core.registry import slot_key
        from faiThink.tests.offline.test_long_run import build,install
        w=board()
        pos=[13.5,20.5]
        name="iron-plate"
        build(w,"bus-materials",[part("iron-chest",*pos)],transport="belt",bins={name:dict(pos=pos)})
        box=install(w,"bus-materials","iron-chest",pos,21,type="container",items=[[name,300]])
        receipt=w.registry.owned[slot_key(w.surface,pos)]
        receipt["items"]=box["items"]
        w.mem.update(goal="auto",active_job=dict(name="guard-breach"))
        w.frames["inv"]["main"].update(free=35,slots=[[1,name,29]])
        self.enterContext(unittest.mock.patch.object(w,"fresh",return_value=True))
        w.me["pos"]=[-207,94]
        w.view["origin"]=[-285,10]
        sched=Scheduler(w,Mock())
        def pickup():
            return fetch(w,name,"guard-sector",count=100,minimum=60)
        def reverse():
            return Step("walk_to",{},dict(pos=[-205,93]),"bus-reserve-iron-ore-2")
        jobs=[Job("guard-breach",723,reverse),Job("repair-supply",722,reverse)]
        sched.completed(pickup())
        w.mem["active_job"]["name"]="repair-supply"
        sched.completed(reverse())
        w.mem["active_job"]["name"]="guard-breach"
        sched.completed(pickup())
        self.assertTrue(sched.depot)
        step=await sched.choose(jobs)
        self.assertEqual(step.expect["pickup_item"],name)
        self.assertEqual(step.expect["destination"],pos)
        sched.completed(step)
        saved=sched.depot
        receipt["unit"]=77
        self.assertIsNone(sched.resume_pickup())
        receipt["unit"]=21
        sched.depot=saved
        w.mem["under_attack"]=w.tick
        self.assertIsNone(sched.resume_pickup())
        self.assertIsNone(sched.depot)
        w.mem.pop("under_attack")
        sched.depot=saved
        w.view["origin"]=[-80,-80]
        w.me["pos"]=[12,20]
        final=await sched.choose(jobs)
        self.assertEqual(final.name,"take")
        self.assertEqual(final.args["entity"],21)
        sched.completed(final)
        self.assertIsNone(sched.depot)

    async def test_crossing_home_radius_never_restarts_same_pickup_loop(self):
        from faiThink.skills.logistics_self import fetch
        from unittest.mock import patch
        w=board()
        project="oil-trunk"
        w.mem.update(goal="auto",active_job=dict(name="oil-supply"))
        sched=Scheduler(w,Mock())
        def leg(x,y,stock=False):
            step=Step("walk_to",{},dict(pos=[x,y],kind="near"),project)
            if stock:
                step.expect["pickup_item"]="iron-plate"
            return step
        for step in (leg(37.42,120.6),leg(13.5,99.5,True),leg(32.45,136.68),leg(24.59,93.65,True)):
            sched.completed(step)
        # On this first pair the route still varies substantially.
        job=Job("oil-supply",720,lambda:leg(35.29,133.76))
        for step in (leg(35.29,133.76),leg(26.03,91.38,True)):
            sched.completed(step)
        step=await sched.choose([job])
        self.assertEqual(step.project,project)
        self.assertEqual(w.mem["pickup_detour"]["item"],"iron-plate")
        self.assertNotIn("oil-supply",w.mem.get("deferred",{}))
        src=dict(name="iron-chest",pos=[120,10],project="tools",last=w.tick,items=[["iron-plate",100]])
        with patch.object(w.registry,"sources",return_value=[src]):
            self.assertIsNone(fetch(w,"iron-plate",project))
            self.assertEqual(fetch(w,"iron-plate","bus-power").name,"walk_to")
            w.mem["pickup_detour"]["until"]=w.tick
            self.assertEqual(fetch(w,"iron-plate",project).name,"walk_to")

    async def test_same_project_loop_blocks_the_actual_tree_not_its_waypoint(self):
        from faiThink.skills.gather import timber
        w=board()
        w.mem.update(goal="auto",active_job=dict(name="repair-supply"))
        sched=Scheduler(w,Mock())
        name="bus-pickup-piercing-rounds-magazine"
        for x in (72,40,71,41):
            sched.completed(Step("walk_to",{},dict(pos=[x,8]),name))
        goal=Step("walk_to",{},dict(pos=[72,8],gather="wood",destination=[127.19,83.5]),name)
        fallback=Step("research",dict(tech="automation"),{},"research")
        jobs=[Job("repair-supply",722,lambda:goal),Job("tech",610,lambda:fallback)]
        self.assertIs(await sched.choose(jobs),fallback)
        self.assertEqual(w.mem["blocked_leg"]["region"],"3,2")
        w.me["pos"]=[41,8]
        w.view["trees"]=[[127.19,83.5],[10,75]]
        self.assertLess(timber(w,name).args["x"],41)
        self.assertNotIn("2,0",w.local["scouting"][name+":wood"]["blocked"])
        self.assertEqual(len(sched.visits),0)

    async def test_same_site_alternation_changes_waypoint_and_honours_combat(self):
        from faiThink.skills.base import walk
        w=board()
        w.mem.update(goal="auto",active_job=dict(name="factory"))
        sched=Scheduler(w,Mock())
        goal=[72.5,.5]
        for x in (40.5,.5,40.5,.5):
            sched.completed(Step("walk_to",{},dict(pos=[x,.5]),"site"))
        step=walk(w,goal,"go",project="site")
        job=Job("factory",719,lambda:step)
        w.mem["under_attack"]=w.tick
        self.assertFalse(sched.repeated_leg(job,step))
        w.mem["under_attack"]-=2000
        self.assertIsNone(await sched.choose([job]))
        revised=walk(w,goal,"go",project="site")
        self.assertEqual(revised.expect["destination"],goal)
        self.assertLess(revised.args["x"],step.args["x"])
        self.assertEqual(walk(w,goal,"go",project="elsewhere").args,step.args)

    def test_material_trips_before_the_first_rocket_shop_keep_a_build_clock(self):
        from faiThink.plan.progress import construction_clock,launch_work
        w=board()
        b=w.mem["factory_bus"]
        w.mem.update(goal="auto")
        w.frames["research"]["researched"]=["automation-2"]
        b.update(installed=w.tick,stages={"blue":[],"second":[]},oil_connected=w.tick,expansion_check=w.tick)
        self.assertFalse(launch_work(w,b))
        w.registry.projects["bus-chemical-science-pack"]={"produced_tick":w.tick}
        self.assertTrue(launch_work(w,b))
        construction_clock(w,dict(placed=20))
        start=b["build_since"]
        w.status["server_tick"]+=2800
        b["expansion_check"]=w.tick
        construction_clock(w,dict(placed=20))
        self.assertEqual(b["build_since"],start)
        b["stages"]["electronic-circuit"]=["shop"]
        self.assertFalse(launch_work(w,b))
        w.frames["research"]["researched"]+=["plastics"]
        self.assertTrue(launch_work(w,b))
        w.mem["expedition"]={"stage":"prepare"}
        self.assertFalse(launch_work(w,b))

    def test_working_factory_reserves_a_shift_then_releases_it(self):
        from faiThink.plan.progress import priority_window
        w=board()
        b=w.mem["factory_bus"]
        w.mem.update(goal="auto")
        w.frames["research"]["researched"]=["automation-2"]
        w.frames["inv"]["main"]["slots"]=[]
        b.update(stages={"blue":[]},oil_connected=w.tick)
        w.registry.projects["bus-chemical-science-pack"]={"produced_tick":w.tick}
        self.assertFalse(priority_window(w,b))
        w.registry.projects["front"]={"kind":"flame","owner":"self","status":"running","surface":w.surface}
        self.assertTrue(priority_window(w,b))
        w.mem["under_attack"]=w.tick
        self.assertFalse(priority_window(w,b))
        w.mem.pop("under_attack")
        with unittest.mock.patch.object(w.registry,"local",return_value=[dict(pos=[1,1],health=200,ammo=[])]):
            self.assertFalse(priority_window(w,b))
        w.status["server_tick"]+=5400
        w.status["mirror_tick"]=w.tick
        for frame in w.frames.values():
            frame["t"]=w.tick
        self.assertFalse(priority_window(w,b))
        w.registry.projects["bus-chemical-science-pack"]["produced_tick"]=w.tick
        self.assertTrue(priority_window(w,b))
        w.mem["shared"]=True
        self.assertFalse(priority_window(w,b))

    def test_resume_only_after_verified_refuelled_defence_survived_the_hit(self):
        from faiThink.plan.progress import priority_window
        from faiThink.core.registry import slot_key
        w=board()
        b=w.mem["factory_bus"]
        w.mem.update(goal="auto",under_attack=w.tick-12)
        b.update(stages={"blue":[]},oil_connected=w.tick)
        w.frames["research"]["researched"]=["automation-2"]
        w.frames["inv"]["main"]["slots"]=[]
        w.registry.projects["bus-chemical-science-pack"]={"produced_tick":w.tick-3000}
        w.registry.projects["front"]=dict(kind="flame",owner="self",status="running",surface=w.surface)
        hit=dict(name="flamethrower-turret",pos=[-25,-28.5],tick=w.tick-12,lost=False)
        w.local["attacks"]=[hit]
        w.registry.owned[slot_key(w.surface,hit["pos"])]=gun=dict(hit,project="front",surface=w.surface,
              health=1370,max_health=1400,fluid=[["crude-oil",200]],last=w.tick-30)
        self.assertFalse(priority_window(w,b))
        gun["last"]=w.tick
        self.assertTrue(priority_window(w,b))
        w.view["enemies"]=[["small-biter","unit",-34,-42]]
        self.assertFalse(priority_window(w,b))
        w.view["enemies"]=[]
        gun["health"]=340
        self.assertFalse(priority_window(w,b))
        gun["health"]=1300
        gun["fluid"]=[]
        self.assertFalse(priority_window(w,b))
        gun["fluid"]=[["crude-oil",160]]
        w.local["attacks"].append(dict(hit,name="pipe",lost=True))
        self.assertFalse(priority_window(w,b))

    def test_remote_belt_keeps_its_paid_trip_for_a_distant_nonlethal_hit(self):
        from faiThink.plan.progress import construction_priority
        from faiThink.skills.base import part
        from faiThink.tests.offline.test_long_run import build
        w=board()
        b=w.mem["factory_bus"]
        w.mem.update(goal="auto",under_attack=w.tick)
        w.frames["research"]["researched"]=["automation-2"]
        w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",80]]
        b.update(stages={"blue":[]},oil_connected=w.tick)
        w.registry.projects["bus-chemical-science-pack"]={"produced_tick":w.tick}
        p=build(w,"bus-regional-test-link",[part("transport-belt",i+.5,5.5) for i in range(100)],
                stage="regional-test",transport="belt",field_departure=w.tick-1500)
        p.pop("installed")
        p["status"]="building"
        b["current"]=p["id"]
        w.registry.installed(w.surface,dict(name="transport-belt",unit=100,pos=[.5,5.5]),p["id"],w.tick-50)
        w.local["attacks"]=[dict(pos=[-90,-85],tick=w.tick,lost=False,name="gun-turret")]
        self.assertEqual(construction_priority(w),724)
        w.local["attacks"][0]["lost"]=True
        self.assertLess(construction_priority(w),724)
        w.local["attacks"][0].update(lost=False,pos=[20,0])
        self.assertLess(construction_priority(w),724)
        w.local["attacks"][0].update(pos=[-90,-85])
        w.frames["inv"]["main"]["slots"]=[]
        self.assertLess(construction_priority(w),724)

    def test_resume_from_flame_shelter_takes_a_clear_waypoint(self):
        from faiThink.planners.fire_path import clearance,reroute
        from faiThink.skills.base import walk
        w=board()
        w.me["pos"]=[-26,-30.5]
        c=[-26,-42]
        w.local["hot_arc"]=dict(tick=w.tick-30,pos=c)
        original=walk(w,[-26,-68],"布防",project="guard-test")
        move=reroute(w,original)
        self.assertEqual(move.expect["destination"],original.expect["pos"])
        self.assertGreaterEqual(clearance(w.pos,move.expect["pos"],c),9)
        self.assertGreaterEqual(clearance(move.expect["pos"],original.expect["pos"],c),9)
        self.assertIsNone(reroute(w,walk(w,c,"临时施工",project="factory")))
        pickup=walk(w,[-26,-68],"取物",project="recovery")
        self.assertNotEqual(reroute(w,pickup),pickup)
        reflex=walk(w,c,"逃生",project="reflex")
        self.assertIs(reroute(w,reflex),reflex)
        w.local["hot_arc"]["tick"]=w.tick-750
        self.assertIs(reroute(w,original),original)
        w.view["entities"]=[dict(type="fire",pos=c)]
        w.view["entities_total"]=1
        self.assertNotEqual(reroute(w,original),original)
        w.local["hot_arc"]["tick"]=w.tick-3000
        self.assertIs(reroute(w,original),original)

    def test_dispatch_gap_does_not_wait_for_science_to_stop(self):
        from faiThink.plan.progress import construction_priority,pending_construction
        w=board()
        w.mem.update(goal="auto",industrial={"since":w.tick})
        bus=w.mem["factory_bus"]
        bus.update(installed=w.tick-2750,stages={"blue":[],"second":[]})
        self.assertTrue(pending_construction(w,bus))
        self.assertEqual(construction_priority(w),722)
        bus["expansion_check"]=w.tick
        self.assertFalse(pending_construction(w,bus))
        self.assertEqual(construction_priority(w),570)
        bus["expansion_check"]-=2900
        w.mem["expedition"]={"stage":"return"}
        self.assertFalse(pending_construction(w,bus))

    def test_builder_window_survives_distant_nonurgent_repairs(self):
        from faiThink.plan.progress import construction_priority
        w=board()
        bus=w.mem["factory_bus"]
        bus["stages"]["blue"]=["bus-chemical-labs"]
        bus["build_until"]=w.tick+1800
        self.assertEqual(construction_priority(w),721)
        w.mem["industrial"]={"alert":"no building progress"}
        self.assertEqual(construction_priority(w),722)
        self.assertEqual(construction_priority(w,disconnected=True),722)
        bus["build_until"]=w.tick-1
        self.assertEqual(construction_priority(w,disconnected=True),721)
        self.assertEqual(construction_priority(w),570)
        bus["current"]="bus-chemical-labs"
        w.registry.projects[bus["current"]]=dict(surface=w.surface,status="building")
        w.mem["active_job"]=dict(name="factory",last=w.tick)
        self.assertEqual(construction_priority(w),721)
        w.registry.projects[bus["current"]]["status"]="installed"
        self.assertEqual(construction_priority(w),570)

    def test_research_progress_does_not_hide_two_missed_build_windows(self):
        from faiThink.plan.progress import construction_priority,construction_clock,AFTER
        w=board()
        bus=w.mem["factory_bus"]
        bus["stages"]["blue"]=["bus-chemical-labs"]
        bus["jobs"]=["bus-chemical-labs"]
        w.registry.projects["bus-chemical-labs"]=dict(surface=w.surface,status="building")
        mark=dict(placed=10)
        construction_clock(w,mark)
        for priority in (721,722):
            w.status["server_tick"]=w.tick+AFTER+1
            construction_clock(w,mark)
            self.assertEqual(construction_priority(w),priority)
        construction_clock(w,dict(placed=11))
        self.assertEqual(construction_priority(w),721)

    def test_multiple_missed_windows_allow_construction_between_not_during_raids(self):
        from faiThink.plan.progress import construction_priority,construction_clock,AFTER
        w=board()
        bus=w.mem["factory_bus"]
        bus["stages"]["blue"]=["bus-chemical-labs"]
        bus["jobs"]=["bus-chemical-labs"]
        w.registry.projects["bus-chemical-labs"]=dict(surface=w.surface,status="building")
        w.frames["inv"]["main"]["slots"]=[]
        construction_clock(w,dict(placed=10))
        for _ in range(4):
            w.status["server_tick"]=w.tick+AFTER+1
            construction_clock(w,dict(placed=10))
        w.status["mirror_tick"]=w.tick
        for frame in w.frames.values():
            frame["t"]=w.tick
        self.assertEqual(construction_priority(w),724)
        w.local["attacks"]=[dict(tick=w.tick,pos=[1,2])]
        self.assertEqual(construction_priority(w),722)
        w.local["attacks"].clear()
        w.view["enemies"]=[["small-biter","unit",4,5]]
        self.assertEqual(construction_priority(w),722)
        w.view["enemies"].clear()
        w.status["server_tick"]=w.tick+3700
        self.assertNotEqual(construction_priority(w),724)

    def test_prolonged_repairs_keep_a_shift_even_in_an_odd_cycle(self):
        from faiThink.plan.progress import construction_priority,construction_clock,AFTER
        w=board()
        bus=w.mem["factory_bus"]
        bus["stages"]["blue"]=["bus-chemical-labs"]
        bus["jobs"]=["bus-chemical-labs"]
        w.registry.projects["bus-chemical-labs"]=dict(surface=w.surface,status="building")
        w.frames["inv"]["main"]["slots"]=[]
        construction_clock(w,dict(placed=10))
        for _ in range(7):
            w.status["server_tick"]=w.tick+AFTER+1
            construction_clock(w,dict(placed=10))
        w.status["mirror_tick"]=w.tick
        for frame in w.frames.values():
            frame["t"]=w.tick
        self.assertEqual(construction_priority(w,disconnected=True),724)
        w.me["crafting_queue"]=[["gun-turret",1,False]]
        self.assertEqual(construction_priority(w,disconnected=True),722)

    def test_stale_view_with_healthy_mirror_requires_live_clock(self):
        w = board()
        now = time.monotonic()
        run = Runtime(Mock(wm=w), Mock(), SimpleNamespace(minutes=None, attach=False))
        w.status["net_state"] = 7
        w.changed["view"] = now-60
        self.assertFalse(run.stalled_streams(now))
        w.view["t"] = w.tick-3600
        self.assertEqual(run.stalled_streams(now), ("view",))
        w.mem["paused"] = True
        self.assertFalse(run.stalled_streams(now))
        w.mem["paused"] = False
        run.args.attach = True
        self.assertFalse(run.stalled_streams(now))
        run.args.attach = False
        w.changed["view"] = now-5
        self.assertFalse(run.stalled_streams(now))

    async def test_alternating_inspection_within_factory_only_yields_inspection(self):
        w = board()
        w.mem.update(goal="auto", active_job=dict(name="factory"))
        w.registry.projects["pit"] = dict(status="installed")
        scheduler = Scheduler(w,Mock())
        for pid,x in [("pit",1),("pickup",40),("pit",2),("pickup",42)]:
            scheduler.completed(Step("walk_to", {}, dict(pos=[x,.5]), pid))
        step = Step("walk_to", {}, dict(pos=[1,.5],inspection=True), "pit")
        self.assertIsNone(await scheduler.choose([Job("factory",719,lambda:step)]))
        self.assertGreater(w.registry.projects["pit"]["inspect_after"],w.tick)
        self.assertNotIn("factory",w.mem.get("deferred",{}))
        self.assertNotIn("failures",w.registry.projects["pit"])

    async def test_detect_loop_while_returning_from_an_inspection(self):
        w = board()
        w.mem.update(goal="auto", active_job=dict(name="factory"))
        w.registry.projects["pit"] = dict(status="installed")
        scheduler = Scheduler(w,Mock())
        for pid,x in [("pickup",40),("pit",1),("pickup",41),("pit",2)]:
            scheduler.completed(Step("walk_to", {}, dict(pos=[x,.5],inspection=pid=="pit"), pid))
        step = Step("walk_to", {}, dict(pos=[40,.5]), "pickup")
        self.assertIs(await scheduler.choose([Job("factory",719,lambda:step)]),step)
        self.assertGreater(w.registry.projects["pit"]["inspect_after"],w.tick)
        self.assertNotIn("factory",w.mem.get("deferred",{}))

    async def test_repair_and_timber_trip_use_real_clipped_waypoints(self):
        w=board()
        w.mem["goal"]="auto"
        scheduler=Scheduler(w,Mock())
        for job,pid,pos in [("magazines","shop",[-18.9,94.76]),
                            ("repair-base","repair",[-5.58,53.25]),
                            ("magazines","shop",[-25.5,79.5])]:
            w.mem["active_job"]=dict(name=job)
            scheduler.completed(Step("walk_to",{},dict(pos=pos),pid))
        w.me["pos"]=[-25,79]
        step=Step("walk_to",dict(x=-9.35,y=39.21,tol=5),dict(pos=[-9.35,39.21]),"repair")
        self.assertIs(await scheduler.choose([Job("repair-base",720,lambda:step)]),step)
        self.assertGreater(w.mem["deferred"]["magazines"],w.tick)
        self.assertNotIn("repair-base",w.mem["deferred"])

    def test_pickup_substitution_keeps_verified_chests_and_limits(self):
        from faiThink.skills.district import builder_chest
        from faiThink.skills.base import part
        from faiThink.core.registry import slot_key
        w=board()
        rows=[part("wooden-chest",x,.5,limit=1) for x in (.5,1.5)]
        p=w.registry.register("shop",w.surface,w.tick,"pickup",rows,shopping={"wooden-chest":2})
        p["confirmed"]={slot_key(w.surface,[.5,.5]):"wooden-chest"}
        w.frames["inv"]["main"]["slots"]=[[1,"iron-chest",2]]
        builder_chest(w,p)
        self.assertEqual([r["item"] for r in rows],["wooden-chest","iron-chest"])
        self.assertEqual(rows[1]["limit"],1)
        self.assertNotIn("shopping",p)

    def test_remote_pickup_only_substitutes_the_chests_it_can_pay_for(self):
        from faiThink.skills.district import builder_chest
        from faiThink.skills.base import part
        w=board()
        w.mem["factory_bus"]["stages"]["blue"]=[]
        w.frames["research"]["researched"]=["automation","logistics","electronics"]
        rows=[part("wooden-chest",x,.5,limit=2) for x in (5.5,6.5)]
        p=w.registry.register("pickup",w.surface,w.tick,"pickup",rows,transport="belt")
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",24]]
        builder_chest(w,p)
        builder_chest(w,p)
        self.assertEqual([(r["item"],r["limit"]) for r in rows],[("iron-chest",2),("wooden-chest",2)])

    def test_return_trip_bends_around_discovered_nests(self):
        from faiThink.planners.field_path import corridor,clearance
        from faiThink.skills.base import walk
        from math import dist
        w=board()
        w.local["explored"]=[[x,y] for x in range(-1,10) for y in range(-4,5)]
        w.local["nests"]={"east":dict(pos=[140,12])}
        w.me["pos"]=[271.,0.]
        w.view["origin"]=[192,-96]
        target=[0,0]
        self.assertIsNotNone(corridor(w,w.pos,target,42))
        next_step=walk(w,target,"返程",project="well-1")
        self.assertGreater(abs(next_step.args["y"]),5)
        for _ in range(14):
            pos=w.pos
            step=corridor(w,pos,target,42) or target
            self.assertGreaterEqual(clearance(pos,step,[140,12]),57)
            scale=min(1,42/dist(step,pos))
            w.me["pos"]=[x+(y-x)*scale for x,y in zip(pos,step)]
            if dist(w.pos,target)<.1:
                break
        self.assertLess(dist(w.pos,target),.1)

    def test_temporary_swarm_does_not_reverse_the_route_at_a_chunk_boundary(self):
        from faiThink.planners.field_path import corridor,clearance
        from math import dist
        w=board()
        w.local["explored"]=[[x,y] for x in range(-7,13) for y in range(-8,7)]
        nests=[[106.63,-111.62],[148.19,34.19],[153.5,35.5],[176.5,12.5]]
        w.local["nests"]={str(i):dict(pos=p) for i,p in enumerate(nests)}
        mobs=[[171,8],[182,10],[171,27],[179,22],[151,29]]
        pack=[["medium-biter","unit",*q] for q in mobs for _ in range(6)]
        target=[47,-71]
        for start in ([154,-57],[184,-72],[152,-56]):
            for units in ([],pack):
                w.view["enemies"]=units
                mark=corridor(w,start,target,40) or target
                self.assertLess(dist(mark,target),dist(start,target)-8)
                for q in nests+(mobs if units else []):
                    self.assertGreaterEqual(clearance(start,mark,q),57.9)

    def test_water_is_remembered_beyond_view_and_a_new_land_bridge_can_reopen(self):
        from faiThink.planners.field_path import observe_shore,corridor,crosses_water
        w=board()
        w.local["explored"]=[[x,y] for x in range(-2,10) for y in range(-4,5)]
        strip=dict(origin=[96,-32],chunks=[[3,-1],[3,0],[3,1]],grid=["w"*32]*96)
        observe_shore(w.local,strip)
        start,end=(260,8),(8,8)
        lakes=set(map(tuple,w.local["lake_cells"]))
        self.assertTrue(crosses_water(start,end,lakes))
        via=corridor(w,start,end,40)
        self.assertIsNotNone(via)
        self.assertFalse(crosses_water(start,via,lakes))
        observe_shore(w.local,dict(strip,grid=["."*32]*96))
        self.assertIsNone(corridor(w,start,end,40))

    def test_dead_end_on_the_near_bank_does_not_spend_another_tick_on_a_no_op(self):
        from unittest.mock import patch
        from faiThink.skills.base import walk
        from math import dist
        w=board()
        state=dict(pos=[112,16],progress=w.tick,distance=112,frontier=True,sent=w.tick)
        w.local["scouting"]={"well-1:crude-oil":state}
        w.local["explored"]=[[x,y] for x in range(-2,3) for y in range(-2,3)]
        def shore(w,target,*args,**kw):
            return walk(w,[3.5,.5] if target==[112,16] else target,*args,**kw)
        with patch("faiThink.skills.gather.walk",side_effect=shore):
            action=scout(w,"crude-oil","well-1")
        self.assertGreater(dist(w.pos,action.expect["pos"]),action.args["tol"])
        self.assertGreater(state["blocked"]["3,0"],w.tick)
        self.assertNotEqual(state["pos"],[112,16])

    def test_endless_coast_walk_does_not_count_as_discovery(self):
        from math import dist
        w=board()
        w.me.update(pos=[450,30])
        w.view["origin"]=[384,-64]
        w.local["explored"]=[[x,y] for x in range(-5,17) for y in range(-3,4)]
        count=len(w.local["explored"])
        state=dict(pos=[560,16],frontier=True,progress=w.tick,distance=110,sent=w.tick,
                   coverage=dict(origin=[455,32],count=count,since=w.tick-2900))
        w.local["scouting"]={"well-1:crude-oil":state}
        action=scout(w,"crude-oil","well-1")
        self.assertNotIn("pos",state)
        self.assertTrue(state["retreat"])
        self.assertLess(action.expect["pos"][0],w.pos[0])
        self.assertTrue(state["slow_sectors"])
        self.assertGreater(dist(w.pos,action.expect["pos"]),10)
        w.local["explored"].append([17,0])
        scout(w,"crude-oil","well-1")
        self.assertEqual(state["coverage"]["count"],count+1)

    def test_long_range_scout_compares_the_nearest_unseen_sector(self):
        from math import dist
        w=board()
        w.me["pos"]=[450,30]
        w.view["origin"]=[384,-64]
        w.local["explored"]=[[x,y] for x in range(12,17) for y in range(-2,3)]
        action=scout(w,"crude-oil","well")
        state=w.local["scouting"]["well:crude-oil"]
        self.assertEqual(action.name,"walk_to")
        self.assertLess(dist(w.pos,state["pos"]),165)

    def test_scout_persists_discovery_and_avoids_a_failed_route(self):
        w = board()
        w.local["resources"]["crude-oil"] = {"first":dict(pos=[120,0]),"alt":dict(pos=[0,140])}
        action = scout(w,"crude-oil","well")
        self.assertGreater(action.args["x"],30)
        w.me["pos"] = [0,32]
        action = scout(w,"crude-oil","well")
        self.assertGreater(action.args["x"],30)
        w.mem["failures"][action.key] = dict(tick=w.tick, count=1)
        alternate = scout(w,"crude-oil","well")
        self.assertGreater(alternate.args["y"],60)
        self.assertAlmostEqual(alternate.args["x"],0)
        w.me["pos"] = [32,0]
        self.assertLess(scout(w,"crude-oil","well").args["x"],32)

    def test_scouter_avoids_repeating_a_narrow_approach_to_two_nests(self):
        from faiThink.skills.gather import survey_cost
        w=board()
        w.me["pos"]=[28,-25]
        w.local["nests"]={"east":dict(pos=[147,40]),"northeast":dict(pos=[102,-112])}
        east=survey_cost(w,[176,-48],"crude-oil",True,{})
        west=survey_cost(w,[-272,-16],"crude-oil",True,{})
        self.assertLess(west,east)
        self.assertLess(survey_cost(w,[176,-48],"crude-oil",False,{}),west)

    def test_searches_beyond_the_first_unsafe_ring(self):
        w = board()
        points = frontier(w, {}, lambda p:p[0] > 180)
        self.assertEqual(len(points),48)
        self.assertTrue(all(x>180 for x,y in points))

    def test_oil_survey_can_finish_with_minor_remote_damage(self):
        from faiThink.skills.military import repair, PACK
        from faiThink.planners.defense import barricade
        from faiThink.plan.progress import inspect_supply
        w=board()
        w.mem["goal"]="auto"
        w.frames["research"]["researched"]=["repair-pack","oil-gathering"]
        w.frames["inv"]["main"]["slots"]=[[1,PACK,3]]
        bus=w.mem["factory_bus"]
        bus.update(oil_departure=w.tick-4800,installed=w.tick-9600)
        row=dict(name="gun-turret",pos=[.5,88.5],unit=73,health=351,max_health=400)
        w.registry.installed(w.surface,row,"guard-power",w.tick)
        gun=w.registry.local(w.surface)[0]
        gun.update(row)
        self.assertIsNone(repair(w))
        self.assertIsNone(barricade(w,"wall-new",[[.5,101.5]]))
        gun["health"]=260
        self.assertEqual(repair(w).name,"walk_to")
        w.mem["industrial"]=dict(alert="building",since=w.tick-4800,
                                 visit=dict(pos=[90.5,80.5],why="supply",at=w.tick-200))
        w.local["scouting"]={"well-1:crude-oil":dict(progress=w.tick-10)}
        self.assertIsNone(inspect_supply(w))
        w.local["scouting"].clear()
        self.assertEqual(inspect_supply(w).project,"inspect-supply")

    def test_retreat_keeps_gun_cover_and_only_fires_a_loaded_smg(self):
        import math
        from faiThink.reflex.reflex import emergency
        from faiThink.social.ownership import check
        w=board()
        w.me.update(gun_index=1,health=35,max_health=250)
        w.frames["inv"].update(guns={"slots":[[1,"submachine-gun",1]]},
                               ammo={"slots":[[1,"piercing-rounds-magazine",25]]})
        w.frames["inv"]["main"]["slots"]=[]
        w.view["enemies"]=[["small-biter","unit",.5,5.,15]]
        pos=[.5,11.5]
        w.registry.installed(w.surface,dict(name="gun-turret",pos=pos,unit=333),"guard",w.tick)
        w.registry.local(w.surface,"gun-turret")[0]["ammo"]=[["firearm-magazine",17]]
        step=emergency(w)
        self.assertEqual(step.name,"walk_to")
        self.assertLess(math.dist(pos,step.expect["pos"]),17)
        self.assertEqual(step.args["fire_at"],[.5,5.])
        self.assertIsNone(check(w,step))
        w.frames["inv"]["guns"]["slots"][0][1]="rocket-launcher"
        self.assertIsNotNone(check(w,step))
        self.assertNotIn("fire_at",emergency(w).args)

    def test_distant_gun_uses_sidearm_ammo_instead_of_recrafting_reserve(self):
        from faiThink.skills.military import reload_tower, AMMO, AP, GUN
        from faiThink.tests.offline.test_defense import base
        w=base()
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",120]]
        w.frames["inv"]["guns"]["slots"]=[[1,"pistol",1],[3,GUN,1]]
        w.frames["inv"]["ammo"]["slots"]=[[1,AMMO,20],[3,AP,15]]
        step=reload_tower(w,dict(pos=[300,240],project="post",ammo=[[AMMO,10]]),target=20)
        self.assertEqual((step.name,step.args["src"],step.args["count"]),("move_items","ammo:1",10))

    def test_pre_survey_power_is_bounded_and_never_recalls_the_scout(self):
        from faiThink.plan.extensions import reserve_power
        w=board()
        w.mem["power"]=dict(capacity_kw=9000,load_kw=8800)
        self.assertTrue(reserve_power(w))
        w.me["pos"]=[210,211]
        self.assertFalse(reserve_power(w))
        w.me["pos"]=w.local["base"]
        w.mem["factory_bus"]["survey"]={"station":2}
        self.assertFalse(reserve_power(w))
        w.mem["factory_bus"]["survey"]={}
        w.mem["power"]["capacity_kw"]=18000
        self.assertFalse(reserve_power(w))

    def test_factory_keeps_its_order_only_for_fresh_site_work(self):
        from faiThink.plan.progress import active_order, waiting_for_order
        w=board()
        w.mem["factory_bus"]["current"]="tap"
        w.registry.projects["tap"]=dict(surface=w.surface,status="building",shopping={"fast-inserter":1})
        w.mem["active_job"]=dict(name="factory",last=w.tick)
        w.me["crafting_queue"]=[["fast-inserter",1,False]]
        self.assertTrue(waiting_for_order(w))
        w.me["crafting_queue"]=[["repair-pack",1,False]]
        self.assertTrue(active_order(w))
        self.assertFalse(waiting_for_order(w))
        w.registry.projects["tap"]["status"]="installed"
        self.assertFalse(active_order(w))
        w.registry.projects["tap"]["status"]="building"
        w.mem["active_job"]["last"]-=1800
        self.assertFalse(active_order(w))

    def test_field_order_keeps_wood_trip_and_closes_short_mine_orders(self):
        from faiThink.plan.progress import inspect_supply, waiting_for_order
        w=board()
        w.mem["factory_bus"].update(oil_departure=1,relay_order=dict(pumps=3),current="mine")
        w.mem["industrial"]=dict(since=w.tick-5000,alert="wood",missing=["wood"])
        self.assertIsNone(inspect_supply(w))
        self.assertNotIn("next",w.mem["industrial"])
        w.registry.projects["mine"]=dict(surface=w.surface,status="building",shopping={"electric-mining-drill":1})
        w.mem["active_job"]=dict(name="ore-supply",last=w.tick)
        w.me["crafting_queue"]=[["electric-mining-drill",1,False]]
        self.assertTrue(waiting_for_order(w,"ore-supply"))
        self.assertFalse(waiting_for_order(w))

    def test_personal_trip_collects_spares_only_from_working_magazine_bin(self):
        from faiThink.skills.military import ammunition, AP
        from unittest.mock import patch
        w=board()
        w.frames["research"]["researched"]=["military-2"]
        w.frames["inv"]["main"]["slots"]=[]
        w.frames["inv"]["main"]["free"]=12
        w.frames["inv"]["ammo"]["slots"]=[]
        w.registry.projects["bus-pickup-"+AP]=dict(status="running")
        with patch("faiThink.skills.military.fetch") as fetch:
            ammunition(w,15,"personal-defense")
            self.assertEqual(fetch.call_args.kwargs["count"],15+w.cfg["reflex"]["defense_ammo"])
            ammunition(w,15,"sortie-kit")
            self.assertEqual(fetch.call_args.kwargs["count"],15)

    def test_station_prioritizes_produced_ap_and_recovers_sidearm_components(self):
        from faiThink.skills.military import prepare, AMMO, AP, GUN
        from unittest.mock import patch
        w=board()
        for k in (AMMO,AP):
            w.registry.projects["bus-pickup-"+k]=dict(status="installed")
        w.frames["inv"]["guns"]["slots"]=[[1,"pistol",1],[3,GUN,1]]
        w.frames["inv"]["ammo"]["slots"]=[[1,AMMO,20],[3,AP,15]]
        w.frames["inv"]["main"]["slots"]=[]
        with patch("faiThink.skills.military.fetch",return_value="ready") as fetch:
            self.assertEqual(prepare(w,AP,9,"guard-power","reload"),"ready")
            fetch.assert_called_once_with(w,AP,"guard-power",count=60,minimum=9)
        with patch("faiThink.skills.military.fetch",return_value=None):
            step=prepare(w,AP,9,"guard-power","reload")
            self.assertEqual((step.name,step.args["src"],step.args["count"]),("move_items","ammo:1",10))

    def test_first_station_gun_with_half_load_leaves_time_to_place_second(self):
        from faiThink.planners.defense import service
        from faiThink.tests.offline.test_long_run import install
        from faiThink.skills.base import part
        from faiThink.skills.military import AP, TOWER
        w=board()
        w.frames["inv"]["main"]["slots"]=[[1,TOWER,1]]
        first=install(w,"guard-power",TOWER,[3,1],942,ammo=[[AP,10]])
        w.registry.refresh(w)
        p=dict(id="guard-power",parts=[part(TOWER,3,1),part(TOWER,6,1)],status="building")
        step=service(w,p)
        self.assertEqual((step.name,step.args["item"],step.args["x"]),("place",TOWER,6))

    def test_oil_construction_stays_pending_and_stages_kit_just_once(self):
        w = board()
        w.mem["goal"] = "auto"
        bus = w.mem["factory_bus"]
        w.frames["research"]["researched"] = ["oil-gathering"]
        self.assertTrue(pending_construction(w,bus))
        w.frames["inv"]["main"]["slots"] = [[1,"pumpjack",1],[2,"pipe",1],[3,"small-electric-pole",40]]
        self.assertEqual(field_supplies(w),(True,None))
        self.assertEqual(bus["oil_departure"],w.tick)
        w.frames["inv"]["main"]["slots"].pop()  # poles used for repairs
        self.assertEqual(field_supplies(w),(True,None))
        w.frames["inv"]["main"]["slots"].clear()
        self.assertFalse(field_supplies(w)[0])  # kit lost in the field
        w.registry.projects["well-1"] = {"status":"running"}
        self.assertFalse(pending_construction(w,bus))
        w.registry.projects["bus-pickup-test"] = dict(surface=w.surface,status="building")
        self.assertTrue(pending_construction(w,bus))

    def test_field_cluster_counts_paid_queue_but_waits_for_the_real_machines(self):
        from unittest.mock import patch
        w=board()
        w.frames["research"]["researched"]=["oil-gathering"]
        w.me.update(pos=[-117,60],crafting_queue=[["pumpjack",2,False]])
        w.frames["inv"]["main"]["slots"]=[[1,"pumpjack",1],[2,"pipe",30],[3,"small-electric-pole",100]]
        w.local["targets"]={"well-1":[-550,150]}
        w.local["resources"]["crude-oil"]={"field":dict(pos=[-555,150],count=10)}
        with patch("faiThink.skills.electric.nearest_pole",return_value=[-82,54]):
            ready,step=field_supplies(w)
            self.assertFalse(ready)
            self.assertFalse(w.mem.get("shortage"))
            self.assertEqual(step.name,"walk_to")
            self.assertEqual(w.mem["factory_bus"]["relay_order"]["pumps"],3)
            w.me["crafting_queue"]=[]
            w.frames["inv"]["main"]["slots"][0][-1]=3
            self.assertEqual(field_supplies(w),(True,None))

    def test_returning_scout_restocks_but_preserves_a_loaded_relay_trip(self):
        from unittest.mock import patch
        w=board()
        bus=w.mem["factory_bus"]
        bus["oil_departure"]=w.tick-5700
        w.frames["research"]["researched"]=["oil-gathering"]
        w.frames["inv"]["main"]["slots"]=[[1,"pumpjack",1],[2,"pipe",1],[3,"small-electric-pole",5]]
        w.me.update(pos=[233,0])
        self.assertEqual(field_supplies(w),(True,None))
        with patch("faiThink.skills.logistics_self.supply",return_value=(False,None)) as order:
            w.me.update(pos=[50,0])
            self.assertFalse(field_supplies(w)[0])
            self.assertEqual(order.call_args.args[1]["small-electric-pole"],40)
            w.me.update(pos=[105,0])
            self.assertFalse(field_supplies(w)[0])
            w.local["targets"]={"well-1":[830,0]}
            self.assertEqual(field_supplies(w),(True,None))
            w.me.update(pos=[40,0])
            order.return_value=(True,None)
            with patch("faiThink.skills.electric.nearest_pole",return_value=[60,0]):
                self.assertTrue(field_supplies(w)[0])
                self.assertEqual(order.call_args.args[1]["small-electric-pole"],100)
                order.reset_mock()
                w.frames["inv"]["main"]["slots"][-1][-1]=93
                self.assertTrue(field_supplies(w)[0])
                order.assert_not_called()

    def test_death_record_after_cancelling_an_interrupted_action(self):
        from faiThink.core.runtime import restore_death_record
        store = Mock()
        store.recent.return_value = [dict(control="cancel"),
                                     dict(key="recovery:pickup::[2, 3]", verified=True, sent_tick=15)]
        mem = dict(deaths=[12, 19])
        restore_death_record(mem, store)
        self.assertNotIn("recovered_death", mem)
        mem["deaths"].pop()
        restore_death_record(mem, store)
        self.assertEqual(mem["recovered_death"], 12)

    def test_stowed_smgs_and_issued_suits_precede_the_next_field_trip(self):
        from faiThink.plan.security import jobs
        from faiThink.tests.offline.test_defense import base
        w=base()
        w.frames["inv"]["guns"]["slots"]=[[1,"pistol",1],[2,"pistol",1],[3,"rocket-launcher",1]]
        w.frames["inv"]["main"]["slots"].append([7,"submachine-gun",1])
        w.mem.update(deaths=[w.tick-500],recovered_death=w.tick-500)
        def rank():
            return next(j.priority for j in jobs(w) if j.name=="personal-defense")
        self.assertGreater(rank(),725)
        w.frames["inv"]["guns"]["slots"][0][1]="submachine-gun"
        self.assertLess(rank(),725)
        w.frames["inv"]["main"]["slots"].append([8,"heavy-armor",1])
        w.frames["inv"]["armor"]["slots"]=[[1,"light-armor",1]]
        w.mem.update(issued_suit="heavy-armor",equipped_by_ai="heavy-armor")
        self.assertGreater(rank(),725)
        w.mem["shared"]=True
        self.assertLess(rank(),725)

    def test_only_own_recovered_armor_may_be_restored(self):
        from faiThink.skills.military import loadout
        from faiThink.social.ownership import check
        from faiThink.tests.offline.test_defense import base
        w=base()
        w.frames["inv"]["armor"]["slots"]=[[1,"light-armor",1]]
        w.frames["inv"]["main"]["slots"].append([7,"heavy-armor",1])
        w.mem.update(issued_suit="heavy-armor",equipped_by_ai="heavy-armor",
                     deaths=[w.tick-335],recovered_death=w.tick-335)
        step=loadout(w)
        self.assertEqual(step.args["item"],"heavy-armor")
        self.assertIsNone(check(w,step))
        w.mem["shared"]=True
        self.assertIsNotNone(check(w,step))
        w.mem["shared"]=False
        w.mem["recovered_death"]=None
        self.assertIsNotNone(check(w,step))
        self.assertIsNone(loadout(w))
