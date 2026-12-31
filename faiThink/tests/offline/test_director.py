"""Guardrails for model-led play, independent of a save's coordinates."""
import asyncio
import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

from faiThink.llm.client import Client,question,PROMPT_LIMIT
from faiThink.plan.director import Director,view,TOOLS,COMMANDS
from faiThink.plan.scheduler import Scheduler,Job
from faiThink.planners import counter_siege as attack
from faiThink.skills.base import part,Step
from faiThink.tests.offline.test_long_run import build,install,board
from faiThink.tests.offline.test_advice import result


class Command(IsolatedAsyncioTestCase):
    def setup_board(self):
        w=board()
        w.mem.update(goal="auto",deaths=[])
        w.me.update(health=250,max_health=250)
        return w

    def test_no_logs_in_prompt_even_when_state_is_large(self):
        w=self.setup_board()
        w.mem.update(blocker="HIDDEN"*7000,waiting="HIDDEN",journal=["HIDDEN"]*9000)
        w.local["nests"]={str(i):dict(name="biter-spawner",pos=[100,i%5]) for i in range(800)}
        ctx,opts=view(w,set(TOOLS),["采矿","受阻",10,12,2])
        messages=question("Q10",ctx,opts)
        self.assertLessEqual(sum(len(m["content"]) for m in messages),PROMPT_LIMIT)
        self.assertNotIn("HIDDEN",repr(messages))
        self.assertNotIn(w.me["name"],repr(messages))
        self.assertIsNone(question("Q10",{"z":"x"*600},opts))

    async def test_restart_requires_a_new_order_even_for_a_pending_transfer(self):
        w=self.setup_board()
        w.mem.update(decision_stop=dict(at=11,error="timeout",options=["build","guard"]),
                     pending=dict(name="insert"))
        def answer(*args):
            return result(['产线'])
        d=Director(w,Client(dict(w.cfg["llm"],enabled=True),Mock(),w.mem,answer),Mock())
        w.mem["paused"]=True
        self.assertFalse(await d.resume())
        self.assertIn("decision_stop",w.mem)
        w.mem["paused"]=False
        self.assertTrue(await d.resume())
        self.assertNotIn("decision_stop",w.mem)
        self.assertEqual(d.order["route"],["build"])
        self.assertEqual(w.mem["pending"]["name"],"insert")

    async def test_timeout_and_incorrect_choices_issue_zero_actions(self):
        for failure in (TimeoutError(),OSError(),result([98])):
            w=self.setup_board()
            attempts=[]
            def answer(*args):
                attempts.append(True)
                if isinstance(failure,Exception):
                    raise failure
                return failure
            store=Mock()
            c=Client(dict(w.cfg["llm"],enabled=True),Mock(),w.mem,answer)
            runner=Scheduler(w,store)
            runner.director=Director(w,c,store)
            proposal=Mock()
            for _ in range(2):
                self.assertIsNone(await runner.choose([Job("factory",725,proposal)]))
            self.assertTrue(runner.director.stopped)
            self.assertEqual(len(attempts),1)
            proposal.assert_not_called()
            self.assertIn("decision_stop",w.mem)

    async def test_request_applies_to_fresh_proposals_and_counts_real_work(self):
        w=self.setup_board()
        store=Mock()
        c=Client(dict(w.cfg["llm"],enabled=True),Mock(),w.mem,lambda *_:result(['产线']))
        runner=Scheduler(w,store)
        runner.director=d=Director(w,c,store)
        ignored=Mock()
        step=Step("research",dict(tech="gate"),dict(kind="technology"),"factory")
        def queue():
            return [Job("ore-supply",727,ignored),Job("factory",720,lambda:step)]
        self.assertIsNone(await runner.choose(queue()))
        self.assertEqual(d.order["route"],["build"])
        self.assertIs(await runner.choose(queue()),step)
        ignored.assert_not_called()
        self.assertEqual(d.order["work"],0)
        d.receipt(step,True)
        self.assertEqual(d.order["work"],1)
        d.receipt(Step("walk_to",{},{},"factory"),True)
        self.assertEqual((d.order["work"],d.order["legs"]),(1,1))

    def test_only_damaged_turrets_have_health_fields_in_the_live_view(self):
        w=self.setup_board()
        key=attack.sortie.FIELD+"1000"
        pos=[54,1]
        build(w,key,[part("gun-turret",*pos)])
        e=install(w,key,"gun-turret",pos,400,status="working",ammo=[[attack.AP,14]])
        m=dict(home=[0,0],target=[100.5,.5])
        self.assertEqual(attack.covered(w,m),[e])
        e["summary"]=True
        self.assertFalse(attack.covered(w,m))
        e.update(summary=False,health=150,max_health=400)
        self.assertFalse(attack.covered(w,m))
        e.update(health=380,ammo=[])
        self.assertFalse(attack.covered(w,m))

    def test_reselect_factory_and_covered_approach_on_each_axis(self):
        for dx,dy in ((1,0),(0,1),(-1,0),(0,-1)):
            w=self.setup_board()
            pos=[dx*60,dy*60]
            q=[dx*80+.5,dy*80+.5]
            target=[dx*132+.5,dy*132+.5]
            build(w,"defence",[part("gun-turret",*pos)])
            install(w,"defence","gun-turret",pos,412,ammo=[[attack.AP,20]])
            w.registry.refresh(w)
            build(w,"works",[part("assembling-machine-2",*q)])
            w.local["nests"]={"front":dict(name="spitter-spawner",pos=target,tick=w.tick)}
            kit=attack.objective(w)
            self.assertEqual(kit["target"],target)
            self.assertEqual(kit["home"],pos)
            w.local["raids"]=[dict(push=True,target=target,end=w.tick,lost=False)]
            self.assertIsNone(attack.objective(w))

    def test_short_log_key_is_rejected_at_serialisation_too(self):
        opts=[dict(name="build",command="产线",title="开工")]
        self.assertIsNone(question("Q10",dict(journal="小日志"),opts))
        self.assertIsNone(question("Q10",dict(阶段="第一行\n第二行"),opts))
        self.assertIsNone(question("Q10",dict(阶段="a"*600),opts))
        self.assertIsNone(question("Q10",dict(阶段="施工"),[dict(name="build",command="产线",title="a"*59)]))

    def test_bind_only_visible_unique_names_not_indexes_or_invented_targets(self):
        from faiThink.llm.client import validate
        opts=[dict(command=k,name="field",title="缺墙") for k in ("西铁墙","东南煤墙","西铁墙2")]
        self.assertEqual(validate("Q10",dict(choose=["东南煤墙","西铁墙2"],reason="ok"),opts),[2,3])
        for choice in ([1],["东南煤墙","东南煤墙"],["不存在"],["东南煤墙 "],["西铁墙",{}]):
            with self.assertRaises(ValueError):
                validate("Q10",dict(choose=choice,reason="ok"),opts)
        for cmd in ("西铁墙","\n","build","东巢]","东"*10):
            self.assertIsNone(question("Q10",{},opts+[dict(command=cmd,title="")]))

    async def test_bad_target_diagnostic_never_copies_model_response(self):
        w=self.setup_board()
        audit=Mock()
        invalid="private undecodable text"
        c=Client(dict(w.cfg["llm"],enabled=True),audit,w.mem,lambda *_:result([invalid]))
        opts=[dict(name="mines",command="修矿场",title="缺机")]
        self.assertFalse(await c.suggest("Q10",{},opts,w.tick,lambda:w.tick))
        self.assertEqual(audit.call_args.args[0]["invalid_field"],"unknown_command")
        self.assertNotIn(invalid,repr(audit.call_args))
        self.assertEqual(c.last_error["Q10"],"invalid")

    async def test_late_transport_result_never_releases_the_stop(self):
        from threading import Event
        w=self.setup_board()
        release=Event()
        calls=[]
        def late(*args):
            calls.append(True)
            release.wait(timeout=.5)
            return result(['产线'])
        store=Mock()
        c=Client(dict(w.cfg["llm"],enabled=True,timeout_fast_s=.03),Mock(),w.mem,late)
        runner=Scheduler(w,store)
        runner.director=d=Director(w,c,store)
        proposal=Mock()
        try:
            self.assertIsNone(await runner.choose([Job("factory",721,proposal)]))
        finally:
            release.set()
        await asyncio.sleep(.02)
        self.assertTrue(d.stopped)
        self.assertEqual(w.mem["decision_stop"]["error"],"TimeoutError")
        self.assertFalse(await d.resume())
        self.assertIsNone(await runner.choose([Job("factory",721,proposal)]))
        self.assertIsNone(d.order)
        self.assertEqual(len(calls),1)
        proposal.assert_not_called()

    async def test_model_can_choose_a_specific_outpost_without_sending_local_ids(self):
        from faiThink.plan.fortification import field
        w=self.setup_board()
        bus=w.mem["factory_bus"]
        w.frames["inv"]["main"]["slots"]=[[1,"stone-wall",80]]
        bus["enclosures"]={
            "private-iron":dict(products=["iron-ore"],bounds=[-340,-42,-210,40],gaps={"west":2}),
            "private-oil":dict(products=["crude-oil"],bounds=[320,100,410,180],gaps={"east":18})}
        ctx,opts=view(w,{"field"})
        self.assertEqual(len(opts),2)
        self.assertNotIn("private-",repr(question("Q10",ctx,opts)))
        self.assertEqual(field(w,bus),"private-iron")
        def answer(*args):
            return result([opts[1]['command']])
        d=Director(w,Client(dict(w.cfg["llm"],enabled=True),Mock(),w.mem,answer),Mock())
        await d.request(ctx,opts)
        self.assertEqual(field(w,bus),"private-oil")
        bus["enclosures"]["private-oil"]["blocked"]="invalidated"
        self.assertIsNone(field(w,bus))
        d.finish("受阻")
        self.assertEqual(field(w,bus),"private-iron")

    def test_live_replay_delay_needs_idle_progress_and_a_safe_rejoin(self):
        from types import SimpleNamespace
        from faiThink.core.runtime import Runtime
        w=self.setup_board()
        run=Runtime(Mock(wm=w),Mock(),SimpleNamespace(minutes=None,attach=False))
        d=SimpleNamespace(stopped=False,in_flight=False)
        run.planner=SimpleNamespace(director=d)
        t=w.tick
        def tick(n,lag=163):
            w.status.update(server_tick=t+n*60,mirror_tick=t+n*60-lag,net_state=7)
            return run.replay_blocked(1000+n)
        self.assertFalse(tick(0))
        self.assertFalse(run.replay_blocked(1030))  # a paused game
        self.assertTrue(tick(31))
        for attribute in ("stopped","in_flight"):
            setattr(d,attribute,True)
            self.assertFalse(tick(32))
            setattr(d,attribute,False)
        self.assertFalse(tick(40))
        self.assertFalse(tick(61,lag=30))
        self.assertFalse(tick(90))
        w.mem["last_verified_tick"]=t+94*60
        self.assertFalse(tick(116))
        self.assertTrue(tick(145))
        w.mem["decision_stop"]=dict(at=t)
        self.assertFalse(tick(146))

    async def test_brief_kit_craft_keeps_the_order_without_a_trip_for_fallback(self):
        w=self.setup_board()
        c=Client(dict(w.cfg["llm"],enabled=True),Mock(),w.mem,lambda *_:result(['清巢','供油布喷火塔']))
        d=Director(w,c,Mock())
        opts=[dict(name=k,title=TOOLS[k][0],command=COMMANDS[k]) for k in ("clear","oilwall")]
        await d.request({},opts)
        w.local["siege_kit"]=dict(progress=w.tick)
        w.me["crafting_queue"]=[["repair-pack",1,False]]
        d.order["focus"]="clear"
        jobs=[Job(name,725,lambda:None) for name in ("push-nests","short-sortie","ordnance","ring-fire")]
        self.assertEqual([job.name for job in await d.select(jobs)],["push-nests"])

    async def test_paid_cargo_keeps_primary_across_a_vote_and_uses_only_counts(self):
        from faiThink.plan.director import packing,fabricating
        w=self.setup_board()
        key="fast-transport-belt"
        p=w.registry.projects["silo-1"]=dict(id="silo-1",surface=w.surface,owner="self",installed=10,
                  departures=[dict(tick=10)],packing=dict(stamp=dict(before=1,cargo={key:52}),remaining={key:52}))
        w.me["crafting_queue"]=[[key,14,False]]
        self.assertEqual(packing(w),{key:52})
        self.assertTrue(fabricating(w,"launch"))
        c=Client(dict(w.cfg["llm"],enabled=True),Mock(),w.mem,lambda *_:result(['发射','防线备料']))
        d=Director(w,c,Mock())
        opts=[dict(name=k,title=TOOLS[k][0],command=COMMANDS[k]) for k in ("launch","shops")]
        await d.request({},opts)
        jobs=[Job(name,722,lambda:None) for name in ("launch-window","wall-workshop","restart")]
        self.assertEqual([job.name for job in await d.select(jobs)],["launch-window","restart"])
        w.me["crafting_queue"]=[]
        self.assertIn("wall-workshop",[job.name for job in await d.select(jobs)])
        p["departures"].append(dict(tick=20))
        self.assertFalse(packing(w))

    def test_pending_armour_is_visible_before_craft_finishes(self):
        from faiThink.plan.assault_gear import MODULAR,fitting
        w=self.setup_board()
        w.mem.update(modular_order=w.tick)
        w.me["crafting_queue"]=[[MODULAR,1,False]]
        self.assertEqual(fitting(w),"制甲中")
        ctx,opts=view(w,{"suit"})
        self.assertIn("制甲中",ctx["在途"])
        self.assertIn("制甲中",opts[0]["title"])

    async def test_a_completed_sortie_must_get_a_new_vote_before_another_target(self):
        w=self.setup_board()
        c=Client(dict(w.cfg["llm"],enabled=True),Mock(),w.mem,lambda *_:result(['清东巢']))
        d=Director(w,c,Mock())
        old=[87.5,41.5]
        opts=[dict(name="clear",title="3巢",command="清东巢",target=old)]
        await d.request({},opts)
        self.assertEqual(w.siege_target,old)
        w.local["raids"]=[dict(target=old,push=True,end=w.tick,cleared=w.tick)]
        d.cool=w.tick+200
        jobs=[Job("push-nests",727,lambda:None)]
        await d.select(jobs)
        self.assertIsNone(d.order)
        self.assertIsNone(w.siege_target)
        self.assertEqual(d.previous[1],"确认拆巢")
        from unittest.mock import patch
        with patch.object(attack,"fronts",return_value=[dict(target=[88.5,41.5])]):
            self.assertFalse(attack.objective(w))
            w.siege_target=old
            self.assertFalse(attack.objective(w))

    async def test_drone_station_is_a_bound_model_choice(self):
        w=self.setup_board()
        c=Client(dict(w.cfg["llm"],enabled=True),Mock(),w.mem,lambda *_:result(['西站抢修']))
        d=Director(w,c,Mock())
        opts=[dict(name="drones",title="补料",command=side+"站抢修",target=pid)
              for side,pid in (("东","east"),("西","west"))]
        await d.request({},opts)
        self.assertEqual(w.repair_target,"west")
        jobs=[Job(name,727,lambda:None) for name in ("repair-delivery","repair-port","robot-repair")]
        self.assertEqual([j.name for j in await d.select(jobs)],["repair-delivery"])
        d.finish("已推进")
        self.assertIsNone(w.repair_target)

    def test_local_wall_survives_a_crowded_ballot_and_old_remote_order(self):
        w=self.setup_board()
        w.frames["inv"]["main"]["slots"]=[[1,"stone-wall",350]]
        bus=w.mem["factory_bus"]
        bus.update(field_order="old",enclosures={
            "old":dict(bounds=[330,50,450,110],products=["copper-ore"],gaps={"north":120}),
            "here":dict(bounds=[-93,-60,5,66],products=["iron-ore"],gaps={"south":80})})
        _,opts=view(w,set(TOOLS))
        fields=[o for o in opts if o["name"]=="field"]
        self.assertEqual(fields[0]["target"],"here")
        self.assertIn("铁墙",fields[0]["command"])

    async def test_relief_orders_are_scoped_to_recent_spatial_groups(self):
        from faiThink.plan import front_report as report
        from faiThink.skills.military import GUN,AP
        w=self.setup_board()
        w.local["attacks"]=[dict(pos=[180,20],tick=w.tick-j,lost=False) for j in range(12)]
        w.frames["inv"].update(guns={"slots":[[1,GUN,1]]},ammo={"slots":[[1,AP,20]]})
        w.me["gun_index"]=1
        ctx,opts=view(w,{"relief","mines"})
        self.assertEqual(opts[0]["command"],"回援东")
        self.assertIsNone(report.respond(w))
        d=Director(w,Client(dict(w.cfg["llm"],enabled=True),Mock(),w.mem,lambda *_:result(["回援东"])),Mock())
        self.assertTrue(await d.request(ctx,opts))
        step=report.respond(w)
        self.assertEqual(step.name,"walk_to")
        self.assertTrue(0<step.args["x"]<150)
        w.local["attacks"]=[dict(pos=[-180,20],tick=w.tick,lost=True)]
        self.assertGreater(report.respond(w).args["x"],0)
        w.mem["decision_stop"]=dict(at=w.tick)
        self.assertIsNone(report.respond(w))
        d.finish("已推进")
        self.assertFalse(w.relief_target)
        w.local["attacks"]=[dict(pos=[i*60,10],tick=w.tick,lost=False) for i in range(8)]
        self.assertFalse(report.alarm(w))

    def test_one_alert_per_new_attack_not_one_per_frame(self):
        w=self.setup_board()
        d=Director(w,Mock(),Mock())
        order=dict(at=w.tick-1800,route=["launch"])
        w.local["attacks"]=[dict(pos=[-180,20],tick=w.tick,lost=True)]*4
        self.assertTrue(d.new_alarm({"relief"},order))
        self.assertFalse(d.new_alarm({"relief"},order))

    def test_shielded_relief_can_drive_off_a_melee_group_without_a_surviving_gun(self):
        from faiThink.plan.security import intercept
        from faiThink.skills.military import GUN,AP
        w=self.setup_board()
        w.local["attacks"]=[dict(pos=[52,1],tick=w.tick-j,lost=False) for j in range(12)]
        w.frames["inv"].update(guns={"slots":[[1,GUN,1]]},ammo={"slots":[[1,AP,40]]},
                               armor_grid={"shield":190},armor={"slots":[[1,"modular-armor",1]]})
        w.view["enemies"]=[["medium-biter","unit",52,.5+j,75] for j in range(4)]
        w.me["gun_index"]=1
        self.assertIsNone(intercept(w,incident=[52,1]))
        w.commanded=("relief",)
        self.assertIsNone(intercept(w,incident=[-45,8]))
        self.assertEqual(intercept(w,incident=[52,1]).name,"walk_to")
        w.me["pos"]=[20,.5]
        self.assertEqual(intercept(w,incident=[52,1]).name,"walk_to")
        w.frames["inv"]["armor_grid"]["shield"]=50
        self.assertIsNone(intercept(w,incident=[52,1]))
        w.frames["inv"]["armor_grid"]["shield"]=200
        w.view["enemies"].extend([["big-biter","unit",53,5,375]]*2)
        self.assertIsNone(intercept(w,incident=[52,1]))
