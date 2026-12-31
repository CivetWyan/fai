"""A raid cannot force a full remote rebuild before the first oil defences."""
from unittest import TestCase
from unittest.mock import Mock

from faiThink.plan import siege
from faiThink.plan.district import supplies_priority
from faiThink.plan.progress import construction_priority
from faiThink.plan.scheduler import Scheduler
from faiThink.skills.base import part,place
from faiThink.tests.offline.test_long_run import board,build


class DefenceSupply(TestCase):
    def setUp(self):
        self.w=w=board()
        self.bus=b=w.mem["factory_bus"]
        b["stages"].update({siege.AP:[], "blue":["bus-"+siege.BLUE]})
        b["oil_connected"]=w.tick
        w.mem["goal"]="auto"
        w.local["breaches"]=[dict(lost=83,waves=5,pos=[27,9])]
        w.frames["research"]["researched"]=[siege.BLACK]
        w.frames["inv"]["main"].update(slots=[])
        self.blue=build(w,"bus-"+siege.BLUE,[part("lab",2.5,4.5)],produced_tick=w.tick)
        self.copper=build(w,"bus-second-copper-plate",[part("stone-furnace",5,5)])
        self.copper.update(status="degraded")

    def test_broken_steel_line_repairs_its_feed_before_its_expensive_furnace(self):
        from unittest.mock import patch
        from faiThink.skills.district import construct
        w=self.w
        self.bus["siege_sites"]=[dict(pos=[24,0],lost=40,tick=w.tick)]
        w.frames["research"]["researched"].append("flamethrower")
        steel=build(w,"bus-steel-plate",[part("steel-furnace",4,4),part("stone-furnace",6,4)],
                    kind="belt-smelt",transport="belt",product="steel-plate")
        steel.update(status="degraded",shopping={"steel-furnace":1})
        line=build(w,"bus-kiln-link-iron-junction-iron-plate",[part("transport-belt",8.5,4.5)],
                   transport="belt")
        line["status"]="degraded"
        from faiThink.tests.offline.test_long_run import install
        build(w,"bus-metals",[part("wooden-chest",17.5,4.5)],kind="pickup",
              transport="belt",bins={"steel-plate":dict(pos=[17.5,4.5])})
        install(w,"bus-metals","wooden-chest",[17.5,4.5],902)
        self.assertTrue(w.registry.sources(w.surface,"steel-plate",w.pos))
        with patch("faiThink.skills.district.construct",side_effect=lambda w,p:p["id"]):
            self.assertEqual(siege.restore_oil_defence(w),line["id"])
            line.update(status="installed")
            self.assertEqual(siege.restore_oil_defence(w),steel["id"])
        with patch("faiThink.skills.district.procure",return_value=(False,"buy")) as buy:
            self.assertEqual(construct(w,steel),"buy")
            self.assertEqual([r["item"] for r in buy.call_args.args[-1]],["stone-furnace"])
            self.assertNotIn("shopping",steel)
            self.assertEqual(len(steel["parts"]),2)

    def test_restore_only_crude_header_when_the_refinery_itself_needs_steel(self):
        from unittest.mock import patch
        from faiThink.tests.offline.test_long_run import install
        w=self.w
        self.bus["siege_sites"]=[dict(pos=[24,0],lost=40,tick=w.tick)]
        w.frames["research"]["researched"].append("flamethrower")
        chem=build(w,"bus-petrochem",[part("oil-refinery",8.5,8.5),
                   part("pipe",5.5,7.5,fluid="crude-oil"),part("pipe",11.5,7.5,fluid="petroleum-gas")],
                   transport="belt")
        chem.update(status="degraded",shopping={"oil-refinery":1})
        with patch("faiThink.skills.district.procure",return_value=(False,"buy")) as buy:
            self.assertEqual(siege.restore_oil_defence(w),"buy")
            self.assertEqual([r["fluid"] for r in buy.call_args.args[-1]],["crude-oil"])
        install(w,"bus-petrochem","pipe",[5.5,7.5],123)
        self.assertIsNone(siege.restore_oil_defence(w))
        self.assertEqual(chem["status"],"building")
        self.assertEqual(len(chem["parts"]),3)

    def test_first_oil_battery_collects_engines_and_pipe_before_returning_for_steel(self):
        from faiThink.planners.flame import requisition
        from faiThink.tests.offline.test_long_run import install
        w=self.w
        w.frames["research"]["researched"].extend(("flamethrower","steel-processing","engine"))
        w.frames["inv"]["main"].update(slots=[[1,"iron-gear-wheel",20],[2,"pipe",20]],free=30)
        for k,item,n,x in ((10,"steel-plate",1,5.5),(11,"engine-unit",40,9.5),(12,"pipe",200,12.5)):
            name="bus-metals" if k==10 else "defense-engines"
            q=[x,3.5]
            if name not in w.registry.projects:
                build(w,name,[part("wooden-chest",*q)],kind="pickup",transport="belt",bins={})
            w.registry.projects[name]["bins"][item]=dict(pos=q)
            install(w,name,"wooden-chest",q,k,items=[[item,n]])
            w.registry.sources(w.surface,item,w.pos)[0].update(items=[[item,n]])
        self.assertEqual(requisition(w).args,dict(entity=11,item="engine-unit",count=20))
        w.frames["inv"]["main"]["slots"].append([3,"engine-unit",20])
        self.assertEqual(requisition(w).args,dict(entity=12,item="pipe",count=200))
        w.frames["inv"]["main"]["slots"][1][2]=220
        self.assertIsNone(requisition(w))
        w.frames["inv"]["main"]["slots"].append([4,"steel-plate",30])
        self.assertEqual(requisition(w).args["recipe"],"flamethrower-turret")

    def test_flame_pair_can_shift_behind_an_occupied_row_and_keep_crossings_paired(self):
        from faiThink.planners import flame
        from faiThink.skills.base import footprint
        from faiThink.core.registry import position
        w=self.w
        port=[.5,34.5]
        w.mem.pop("factory_bus")
        w.view["grid"][80-13]="."*60+"#"*40+"."*60
        rows=flame.design(w,[0,-20],0,-1,port,"crude-oil",2)
        self.assertEqual(sum(r["item"]==flame.TURRET for r in rows),2)
        self.assertTrue(all(w.tile(cell)=="." for r in rows for cell in footprint(r)))
        self.assertTrue(flame.connected(rows,[part("pipe",*port,fluid="crude-oil")]))
        self.assertTrue(all(position(r)[1]!=-12.5 for r in rows if r["item"]==flame.TURRET))

    def test_make_only_affordable_crossings_before_starting_the_pipe_run(self):
        from unittest.mock import patch
        from faiThink.planners import flame
        w=self.w
        w.frames["research"]["researched"].append("fluid-handling")
        w.frames["inv"]["main"]["slots"]=[[1,"pipe",44],[2,"iron-plate",80],[3,flame.TURRET,1]]
        rows=[part("pipe-to-ground",x+.5,1.5) for x in range(16)]
        rows.extend(part("pipe",x+.5,5.5) for x in range(10))
        rows.extend(part(flame.TURRET,x,-4.5) for x in (2,8))
        p=w.registry.register("front",w.surface,w.tick,"flame",rows,front=True)
        with patch.object(w,"fresh",return_value=True):
            step=flame.prepare_crossings(w,p)
            self.assertEqual(step.args,dict(recipe="pipe-to-ground",count=2,wait=False))
            w.frames["inv"]["main"]["slots"][1][2]=21
            self.assertIsNone(flame.prepare_crossings(w,p))

    def test_engine_feed_is_essential_even_if_builder_has_turret_steel(self):
        from unittest.mock import patch
        w=self.w
        self.bus["siege_sites"]=[dict(pos=[27,9],lost=83,tick=w.tick)]
        w.frames["research"]["researched"].append("flamethrower")
        w.frames["inv"]["main"]["slots"]=[[1,"steel-plate",70]]
        line=build(w,"bus-blue-link-steel-plate-steel-plate",[part("transport-belt",8.5,4.5)],transport="belt")
        line.update(status="degraded")
        with patch.object(w,"fresh",return_value=True), patch(
                "faiThink.skills.district.construct",side_effect=lambda wm,p:p["id"]):
            self.assertEqual(siege.restore_oil_defence(w),line["id"])
            w.frames["inv"]["main"]["slots"].append([2,"engine-unit",5])
            self.assertIsNone(siege.restore_oil_defence(w))

    def test_nearly_destroyed_oil_gun_gets_kit_then_exact_repair_without_shopping(self):
        from unittest.mock import patch
        from faiThink.tests.offline.test_long_run import install
        from faiThink.plan.security import save_battery
        w=self.w
        w.frames["research"]["researched"].extend(["flamethrower","repair-pack","electronics","automation"])
        w.frames["inv"]["main"].update(slots=[[1,"electronic-circuit",10],[2,"iron-gear-wheel",10]],free=12)
        p=build(w,"flame-front-test",[part("flamethrower-turret",37,-20.5)],kind="flame",front=True)
        e=install(w,p["id"],"flamethrower-turret",[37,-20.5],420,health=42,max_health=1400)
        install(w,"guard-home","gun-turret",[2,3],421,health=12,max_health=400)
        w.registry.refresh(w)
        with patch.object(w,"fresh",return_value=True):
            self.assertEqual(save_battery(w).args["recipe"],"repair-pack")
            w.frames["inv"]["main"]["slots"]=[]
            self.assertIsNone(save_battery(w))
            w.frames["inv"]["main"]["slots"]=[[1,"repair-pack",1]]
            self.assertEqual(save_battery(w).args["entity"],420)
            w.view["enemies"]=[["small-spitter","unit",41,-16]]
            self.assertIsNone(save_battery(w))
            w.view["enemies"]=[]
            e.update(health=680)
            w.registry.refresh(w)
            self.assertIsNone(save_battery(w))
            w.me["pos"]=[37,-13]
            self.assertEqual(save_battery(w).args["entity"],420)
            w.mem["shared"]=True
            self.assertIsNone(save_battery(w))

    def test_active_station_does_not_starve_a_second_front_or_a_cut_oil_main(self):
        w=self.w
        w.frames["research"]["researched"].append("flamethrower")
        a=dict(pos=[41,-72],lost=17,waves=4,tick=w.tick)
        self.bus.update(siege_sites=[a])
        w.local["breaches"]=[a]
        self.assertTrue(siege.priority_battery(w))
        build(w,"power-battery",[part("flamethrower-turret",61.5,1)],kind="flame",front=True)
        self.assertTrue(siege.priority_battery(w))
        second=build(w,"north-battery",[part("flamethrower-turret",41,-65.5)],kind="flame",front=True)
        self.assertFalse(siege.priority_battery(w))
        a["tick"]-=18001
        second.update(status="building")
        self.assertTrue(siege.priority_battery(w))
        second.update(status="running")
        main=build(w,"oil-line",[part("pipe",.5,59.5)],transport="belt")
        main.update(status="degraded")
        self.bus["oil_segments"]=[main["id"]]
        self.assertTrue(siege.priority_battery(w))
        w.mem["shared"]=True
        self.assertFalse(siege.priority_battery(w))

    def test_laser_cells_can_be_advanced_only_when_power_and_sulfur_are_available(self):
        from faiThink.plan.space_program import WORKS,work_order
        w=self.w
        self.bus["siege_sites"]=[dict(pos=[40,20],lost=60,tick=w.tick)]
        w.frames["research"]["researched"].extend(["battery","laser"])
        w.mem["power"]=dict(capacity_kw=27000)
        for i in range(2):
            build(w,"front-"+str(i),[part("flamethrower-turret",20*i,-65.5)],kind="flame",front=True)
        self.assertEqual(work_order(w)[0],("battery","battery"))
        self.assertEqual(set(work_order(w)),set(WORKS))
        self.bus["survey"]={"battery":3}
        self.assertEqual(work_order(w),WORKS)

    def test_single_alert_requires_actual_loss_of_confirmed_parts(self):
        from faiThink.core.registry import position, slot_key
        w=self.w
        a=dict(pos=[44.5,123.5],tick=w.tick,waves=1,lost=22)
        self.bus["siege_sites"]=[dict(a)]
        w.local["breaches"]=[a]
        w.local["nests"]={"east":dict(pos=[148,40],name="biter-spawner")}
        w.registry.owned["remaining"]=dict(name="boiler",project="bus-plant",pos=[40,114],surface=w.surface)
        parts=[part("transport-belt",40.5+i%10,120.5+i//10) for i in range(40)]
        line=build(w,"bus-plant",parts,kind="belt-power",transport="belt")
        line.update(status="degraded")
        self.assertIsNone(siege.overrun(w))
        line["confirmed"]={slot_key(w.surface,position(r)):r["item"] for r in parts}
        self.assertEqual(siege.overrun(w),([44.5,135.5],"front-3-8-0-1",[],0,1))
        line["dry_slots"]={next(iter(line["confirmed"])):True}
        self.assertIsNone(siege.overrun(w))
        line.update(owner="other",dry_slots={})
        self.assertIsNone(siege.overrun(w))

    def test_six_running_fronts_do_not_hide_an_exposed_regional_station(self):
        w=self.w
        w.frames["research"]["researched"].append("flamethrower")
        self.bus["siege_sites"]=[dict(pos=[-70,10],lost=60,waves=6,tick=w.tick)]
        w.local["breaches"]=[dict(pos=[8,110],lost=20,waves=3,tick=w.tick)]
        for i in range(6):
            build(w,"front-"+str(i),[part("flamethrower-turret",20*i,-65.5)],kind="flame",front=True)
        build(w,"bus-regional-station",[part("boiler",14.5,121),part("steam-engine",14.5,117.5),
              part("steam-engine",14.5,112.5)],kind="belt-power",transport="belt")
        w.registry.owned["plant"]=dict(name="boiler",project="bus-regional-station",pos=[14.5,121],surface=w.surface)
        self.assertEqual(siege.overrun(w),([8,135],"front-0-7-0-1",[],0,1))
        self.assertTrue(siege.priority_battery(w))
        build(w,"south",[part("flamethrower-turret",8,128.5)],kind="flame",front=True)
        self.assertFalse(siege.priority_battery(w))

    def test_erased_guns_on_one_moving_raid_do_not_hide_the_outer_approach(self):
        from faiThink.planners.defense import primary_fronts
        w=self.w
        w.frames["research"]["researched"].append("flamethrower")
        self.bus["siege_sites"]=[dict(pos=[-70,10],lost=60,waves=6,tick=w.tick)]
        w.local["nests"]={"known":dict(pos=[147,40],name="biter-spawner")}
        w.local["breaches"]=[dict(pos=q,lost=n,waves=2,tick=w.tick) for q,n in (
            ([56,63],16),([50,88],16),([33,70],44))]
        for i in range(3):
            build(w,"front-"+str(i),[part("flamethrower-turret",20*i,-65.5)],kind="flame",front=True)
        self.assertFalse(siege.priority_battery(w))
        w.registry.owned["belt"]=dict(surface=w.surface,pos=[51.5,68.5],project="bus-outer",name="transport-belt")
        self.assertTrue(siege.priority_battery(w))
        self.assertEqual(primary_fronts(w)[0],([68,63],"front-4-4-1-0",[],1,0))
        w.local["breaches"][-1]["tick"]-=6000
        self.assertFalse(siege.priority_battery(w))
        w.local["breaches"][-1]["tick"]=w.tick
        w.frames["view"]["enemies"]=[["small-biter","unit",60,60]]
        self.assertFalse(siege.priority_battery(w))
        w.frames["view"]["enemies"]=[]
        build(w,"screen",[part("flamethrower-turret",62.5,60)],kind="flame",front=True)
        self.assertFalse(siege.priority_battery(w))

    def test_remaining_pipe_and_second_flame_can_finish_on_the_first_site_visit(self):
        from faiThink.core.registry import slot_key
        w=self.w
        gun="flamethrower-turret"
        ps=[part(gun,3,6.5),part("pipe",5.5,5.5),part(gun,9,6.5)]
        p=build(w,"flame-front-pipe",ps,kind="flame",front=True)
        p["status"]="building"
        w.frames["inv"]["main"].update(slots=[[1,"pipe",1],[2,gun,1]])
        self.assertFalse(siege.finishable_front(w,[p]))
        key=slot_key(w.surface,[3,6.5])
        row=w.registry.owned[key]=dict(first=w.tick,project=p["id"],pos=[3,6.5],name=gun)
        self.assertTrue(siege.finishable_front(w,[p]))
        row["first"]-=5400
        self.assertFalse(siege.finishable_front(w,[p]))
        row["first"]=w.tick
        w.frames["inv"]["main"]["slots"].pop()
        self.assertFalse(siege.finishable_front(w,[p]))

    def test_spare_guns_do_not_hide_the_paid_oil_line_after_a_raid(self):
        from unittest.mock import patch
        from faiThink.plan.security import jobs
        w=self.w
        w.frames["research"]["researched"]+=["flamethrower","gun-turret","military"]
        w.frames["inv"]["main"]["slots"]=[[1,"gun-turret",3],[2,"flamethrower-turret",1]]
        self.bus["siege_sites"]=[dict(pos=[32,22],lost=45,waves=6,tick=w.tick)]
        w.local["breaches"]=[dict(pos=[32,22],hits=96,lost=58,waves=5,tick=w.tick)]
        w.registry.owned["belt"]=dict(surface=w.surface,pos=[32,23],project="bus-outer",name="transport-belt")
        def rank():
            return next(j.priority for j in jobs(w) if j.name=="frontline")
        with patch.object(w,"fresh",return_value=True):
            w.status["server_tick"]=w.tick-w.tick%9000+9000
            self.assertEqual(rank(),726)
            w.status["server_tick"]+=5500
            self.assertEqual(rank(),724)
            w.mem["shared"]=True
            self.assertLess(rank(),724)

    def test_first_gun_receives_oil_while_steel_for_the_second_is_still_smelting(self):
        from unittest.mock import patch
        from faiThink.skills.district import construct
        from faiThink.skills.logistics_self import construction_quantity
        w=self.w
        w.frames["research"]["researched"].extend(("steam-power","steel-processing","engine","fluid-handling","flamethrower"))
        w.frames["inv"]["main"].update(slots=[[1,"iron-plate",195]],free=40)
        rows=[part("pipe-to-ground",i+.5,10.5,fluid="crude-oil") for i in range(15)]
        rows.append(part("flamethrower-turret",16,-1.5))
        p=w.registry.register("line",w.surface,w.tick,"flame",rows,front=True)
        p.update(shopping={"pipe-to-ground":15,"flamethrower-turret":1})
        with patch.object(w,"fresh",return_value=True):
            step=construct(w,p)
        self.assertEqual(step.args["recipe"],"pipe-to-ground")
        self.assertNotIn("flamethrower-turret",p["shopping"])
        self.assertEqual(len(p["parts"]),16)
        source=dict(project="defense-engines")
        self.assertEqual(construction_quantity(w,"line",source,"pipe",5),90)
        w.mem["shared"]=True
        self.assertEqual(construction_quantity(w,"line",source,"pipe",5),5)

    def test_broken_oil_connection_uses_carried_plates_before_a_distant_pipe_trip(self):
        from unittest.mock import patch
        from faiThink.skills.district import construct
        from faiThink.core.registry import slot_key
        w=self.w
        w.frames["research"]["researched"].extend(("steam-power","fluid-handling","flamethrower"))
        w.frames["inv"]["main"].update(slots=[[1,"iron-plate",65]],free=40)
        p=w.registry.register("front",w.surface,w.tick,"flame",[part("pipe",2.5,4.5)],front=True)
        p.update(status="degraded",installed=w.tick-500,confirmed={slot_key(w.surface,[2.5,4.5]):"pipe"})
        with patch.object(w,"fresh",return_value=True):
            step=construct(w,p)
        self.assertEqual(step.name,"craft")
        self.assertEqual(step.args["recipe"],"pipe")
        self.assertEqual(step.args["count"],8)

    def test_military_science_before_secondary_repairs(self):
        w=self.w
        self.assertTrue(siege.needed(w))
        self.assertGreater(construction_priority(w),supplies_priority(w))
        self.assertEqual(siege.priority_work(w,[self.copper]),(None,siege.BLACK))
        line=build(w,"bus-"+siege.BLACK,[part("transport-belt",1.5,1.5)])
        self.bus["stages"][siege.BLACK]=[line["id"]]
        line.update(status="building")
        green=build(w,"bus-logistic-science-pack",[part("inserter",4.5,1.5)])
        green.update(status="degraded")
        self.assertEqual(siege.priority_work(w,[self.copper,green,line]),(green,None))
        green.update(status="running")
        self.assertEqual(siege.priority_work(w,[self.copper,green,line]),(line,None))
        line.update(status="running")
        self.assertFalse(siege.needed(w))

    def test_construction_remembers_a_breach_after_combat_warning_expires(self):
        w=self.w
        w.local["breaches"][0]["tick"]=w.tick
        siege.remember(w,self.bus)
        w.local["breaches"].clear()
        self.assertTrue(siege.needed(w))
        self.assertEqual(len(self.bus["siege_sites"]),1)
        w.local["breaches"]=[dict(lost=85,waves=6,pos=[29,9],tick=w.tick)]
        siege.remember(w,self.bus)
        self.assertEqual([b["lost"] for b in self.bus["siege_sites"]],[85])
        self.assertNotIn("attacks",self.bus)

    def test_power_combat_and_private_boundaries(self):
        w=self.w
        w.mem["shared"]=True
        self.assertFalse(siege.needed(w))
        w.mem.pop("shared")
        w.view["enemies"]=[["small-biter","unit",3,4]]
        self.assertFalse(siege.needed(w))
        w.view["enemies"].clear()
        grid=build(w,"bus-grid",[part("small-electric-pole",4.5,4.5)])
        grid.update(status="degraded")
        self.assertFalse(siege.needed(w))
        grid.update(status="running")
        self.assertTrue(siege.needed(w))
        w.research["researched"].append("flamethrower")
        self.assertFalse(siege.needed(w))

    def test_nearest_ore_must_not_redirect_miner_to_a_nest(self):
        from faiThink.skills.gather import gather
        from faiThink.social.ownership import check
        w=self.w
        w.view["resources"]=[dict(name="stone",tiles=[[3,0,120],[-14,0,115]])]
        w.local["nests"]={"1":dict(pos=[39,0])}
        task=gather(w,"stone",8,"bus-second-iron-plate")
        self.assertEqual(task.args["resource_pos"],[-13.5,.5])
        self.assertIsNone(check(w,task))
        w.view["enemies"]=[["medium-biter","unit",-27,5,75]]
        self.assertIsNotNone(check(w,task))
        w.view["enemies"]=[]
        w.local["harvest_threats"]={}
        w.view["rocks"]=[["huge-rock",-9,4]]
        self.assertEqual(gather(w,"stone",8,"bus-second-iron-plate").args["target"],[-9,4])

    def test_survey_keeps_privacy_evidence_without_exporting_players(self):
        from faiThink.planners.survey_worker import snapshot
        from faiThink.core.blackboard import World
        from faiThink.core.registry import slot_key
        from faiThink.social.ownership import foreign
        w=self.w
        pos=[5,5]
        self.copper["confirmed"]={slot_key(w.surface,pos):"stone-furnace"}
        w.view.update(entities=[dict(name="entity-ghost",type="entity-ghost",ghost="stone-furnace",pos=pos)],
                      entities_total=1)
        w.frames["world"]["players"]=[dict(name="private",connected=False)]
        def preview():
            bundle=snapshot(w)
            self.assertNotIn("players",bundle["frames"].get("world",{}))
            trial=World(w.cfg,bundle["memory"])
            trial.observe(bundle["status"],bundle["frames"])
            return list(foreign(trial))
        self.assertFalse(preview())
        w.frames["world"]["players"][0]["connected"]=True
        self.assertTrue(preview())
        w.frames["world"]["players"]=[]
        w.mem["shared"]=True
        self.assertTrue(preview())
        w.mem["shared"]=False
        w.frames["world"]["t"]-=3600
        self.assertTrue(preview())

    def test_war_supplies_use_only_existing_private_pickups(self):
        w=self.w
        q=w.registry.register("defense-engines",w.surface,w.tick,"pickup",[part("iron-chest",5.5,5.5)],
                              transport="belt",installed=w.tick)
        self.assertIsNone(siege.depot(w,nearby=True))
        self.assertIs(siege.depot(w),q)
        w.frames["inv"]["main"].update(slots=[[1,"iron-chest",1]])
        self.assertIs(siege.depot(w,nearby=True),q)
        self.assertIs(siege.priority_work(w,[])[0],q)
        q["owner"]="other"
        self.assertIsNone(siege.depot(w))
        q.update(owner="self",status="installed")
        self.assertIsNone(siege.depot(w))

    def test_laboratory_feed_reopens_before_replacing_labs(self):
        from faiThink.skills.district import construct
        w=self.w
        lab=build(w,"bus-laboratory",[part("lab",3.5,5.5),part("transport-belt",4.5,1.5,"east",material="packs")],
                  transport="belt")
        lab.update(status="degraded",shopping={"lab":1})
        w.frames["inv"]["main"].update(slots=[[1,"transport-belt",1],[2,"lab",1]])
        self.assertEqual(siege.priority_work(w,[lab]),(lab,None))
        step=construct(w,lab)
        self.assertEqual(step.args["item"],"transport-belt")
        self.assertEqual(lab["status"],"building")

    def test_defence_queue_requires_lab_input_and_verifies_current_research(self):
        from faiThink.exec.executor import observed
        from faiThink.social.ownership import check
        w=self.w
        w.frames["research"].update(current="logistic-robotics",queue=["logistic-robotics","automation-2"])
        w.frames["research"]["researched"].append("flammables")
        build(w,"bus-"+siege.BLACK,[part("assembling-machine-2",6.5,8.5)],produced_tick=w.tick)
        self.assertIsNone(siege.rush_research(w))
        w.registry.owned["lab"]=dict(name="lab",surface=w.surface,pos=[2.5,6.5],project="bus-chemical-labs",
                                     input=[[siege.BLACK,1]],last=w.tick)
        step=siege.rush_research(w)
        self.assertEqual(step.name,"research")
        w.frames["research"]["queue"].append("flamethrower")
        step=siege.rush_research(w)
        self.assertEqual(step.name,"prioritize_research")
        self.assertIsNone(check(w,step))
        self.assertFalse(observed(w,step))
        w.mem["shared"]=True
        self.assertIsNotNone(check(w,step))
        w.mem.pop("shared")
        w.frames["research"]["current"]="flamethrower"
        self.assertTrue(observed(w,step))
        self.assertIsNone(siege.rush_research(w))

    def test_stocked_labs_upgrade_existing_guns_without_blocking_on_future_laser_supply(self):
        w=self.w
        w.frames["research"].update(current="rocket-silo",queue=["rocket-silo","advanced-combinators"])
        done=w.frames["research"]["researched"]
        done.extend(("flammables","flamethrower","laser","physical-projectile-damage-2"))
        build(w,"bus-"+siege.BLACK,[part("assembling-machine-2",6.5,8.5)],produced_tick=w.tick)
        w.registry.owned["lab"]=dict(name="lab",surface=w.surface,pos=[2.5,6.5],project="bus-chemical-labs",
                                     input=[[siege.BLACK,1]],last=w.tick)
        self.assertIsNone(siege.rush_research(w))
        for i in range(2):
            build(w,"front-"+str(i),[part("flamethrower-turret",30+i*8,8.5)],kind="flame",front="front")
        self.assertEqual(siege.rush_research(w).args["tech"],"refined-flammables-1")
        done.append("refined-flammables-1")
        self.assertIsNone(siege.rush_research(w))
        for i in range(3):
            w.registry.owned["gun"+str(i)]=dict(name="gun-turret",surface=w.surface,pos=[20+i*3,5],
                                                  project="guard-"+str(i))
        self.assertEqual(siege.rush_research(w).args["tech"],"physical-projectile-damage-3")
        done.append("physical-projectile-damage-3")
        w.mem["power"]=dict(capacity_kw=30000)
        build(w,"bus-battery",[part("chemical-plant",15.5,9.5)],produced_tick=w.tick)
        self.assertIsNone(siege.rush_research(w))
        w.registry.owned["lab"]["input"].append([siege.BLUE,1])
        self.assertEqual(siege.rush_research(w).args["tech"],"laser-turret")
        w.mem["launched"]=1
        self.assertIsNone(siege.rush_research(w))
        self.assertEqual(w.research["queue"][0],"rocket-silo")

    def test_reconsider_only_local_refusals_after_a_site_clears(self):
        w=self.w
        task=place(self.copper["parts"][0],self.copper["id"],"repair")
        scheduler=Scheduler(w,Mock())
        failure=w.mem["failures"][task.key]=dict(tick=w.tick,count=10,failure="refused",error="blocked or protected site")
        w.mem["forbidden"]=[dict(surface=w.surface,pos=[5,5],radius=2)]
        self.assertTrue(scheduler.blocked(task))
        w.mem["forbidden"].clear()
        self.assertFalse(scheduler.blocked(task))
        failure["failure"]="invalid"
        self.assertTrue(scheduler.blocked(task))
