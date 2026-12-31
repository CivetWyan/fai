"""Off-screen group alerts trigger a trip only with corroborating ore starvation."""
from unittest import TestCase
from unittest.mock import patch

from faiThink.core.registry import slot_key
from faiThink.plan.field_repair import inspect_reserve, pending_losses
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board, build, install


class ReserveAlert(TestCase):
    def setUp(self):
        w = self.w = board()
        w.mem["goal"] = "auto"
        self.enterContext(patch.object(w,"fresh",return_value=True))
        self.pos = [245.5,3.5]
        mine = self.mine = build(w,"bus-reserve-iron-ore-2",[part("electric-mining-drill",*self.pos)],
                  kind="belt-mine",reserve_ore="iron-ore",transport="belt",regional_mine=self.pos)
        w.registry.installed(w.surface,dict(name="electric-mining-drill",unit=110,pos=self.pos),mine["id"],w.tick-40)
        w.local["attacks"] = []
        w.local["breaches"] = [dict(pos=[240,5],tick=w.tick-10,lost=25,waves=2,hits=25)]
        self.bank = []
        for i in range(8):
            w.registry.owned[str(i)] = e = dict(surface=w.surface,project="bus-iron-plate",pos=[i*2,12],
                name="stone-furnace",status="no_ingredients" if i<5 else "working",last=w.tick)
            self.bank.append(e)

    def test_copper_train_and_iron_line_have_independent_loss_and_repair_orders(self):
        from faiThink.plan.field_repair import ore_reports
        w=self.w
        pid="bus-reserve-copper"
        rows=[part("electric-mining-drill",-235.5-i*3,10.5) for i in range(6)]
        p=build(w,pid,rows,kind="belt-mine",reserve_ore="copper-ore",transport="belt",
                rail_project="dual-copper",regional_mine=[-248,10])
        reports=[]
        for n,row in enumerate(rows):
            pos=[row["x"],row["y"]]
            e=dict(name=row["item"],unit=50+n,pos=pos)
            w.registry.installed(w.surface,e,pid,w.tick-800)
            reports.append(w.registry.owned[slot_key(w.surface,pos)])
        # Three reports on each site do not make six at the copper mine.
        self.assertFalse(ore_reports(w,reports[:3],{}))
        w.local["loss_checks"]={slot_key(w.surface,e["pos"]):w.tick-40 for e in reports}
        self.assertEqual(inspect_reserve(w).expect["destination"],reports[0]["pos"])
        self.assertEqual(w.local["inspection"],pid)
        w.me.update(pos=[-135,10])
        self.assertEqual(ore_reports(w,reports[:1],dict(name="inspect-reserve",last=w.tick)),reports[:1])
        self.assertEqual(p["status"],"running")

    def test_repeated_hit_on_a_large_mine_feeder_beats_empty_depot_trigger(self):
        from faiThink.plan.field_repair import urgent_inspection
        w=self.w
        w.mem["power"]={"network":5}
        mine=self.mine
        mine["power_restored"]=dict(grid=5,observed=35,working=35)
        rows=[dict(name=name,pos=[self.pos[0]+i*4,4.5],project=mine["id"])
              for i,name in enumerate(["small-electric-pole","electric-mining-drill","electric-mining-drill"])]
        with patch("faiThink.plan.field_repair.pending_losses",return_value=rows):
            rows[2]["pos"]=[350.5,4.5]
            self.assertFalse(urgent_inspection(w))
            rows[2]["pos"]=[254.5,4.5]
            self.assertTrue(urgent_inspection(w))
            from faiThink.plan.field_repair import visit_priority
            self.assertEqual(w.mem["factory_bus"]["iron_visit"]["pid"],mine["id"])
            self.assertEqual(visit_priority(w),726)
            rows.extend(dict(rows[0],name="transport-belt",pos=[245.5+i,7.5]) for i in range(5))
            self.assertEqual(visit_priority(w),729)
            w.mem["factory_bus"]["iron_visit"]["start"]-=7200
            self.assertEqual(visit_priority(w),724)
            ticket=w.mem["factory_bus"]["iron_visit"]
            ticket["depart"]=w.tick-300
            self.assertEqual(visit_priority(w),729)
            ticket["start"]-=6600
            self.assertEqual(visit_priority(w),724)
            self.assertEqual(mine["status"],"running")

    def test_total_iron_outage_and_one_remote_alarm_still_warrant_a_visit(self):
        from faiThink.plan.field_repair import iron_outage,urgent_inspection
        from faiThink.tests.offline.test_science_stall import install
        w=self.w
        box=[11.5,4.5]
        build(w,"bus-materials",[part("iron-chest",*box)],kind="pickup",
              bins={"iron-plate":dict(pos=box)},transport="belt")
        install(w,"bus-materials","iron-chest",box,470,items=[])
        for e in self.bank:
            e["status"]="no_ingredients"
        self.assertIsNone(inspect_reserve(w))
        for i in (8,9,10,11):
            w.registry.owned[str(i)]=dict(self.bank[0],pos=[2*i,12])
        self.assertTrue(iron_outage(w))
        self.assertTrue(urgent_inspection(w))
        self.assertEqual(inspect_reserve(w).expect["destination"],self.pos)
        w.registry.owned[slot_key(w.surface,box)]["items"]=[["iron-plate",100]]
        self.assertFalse(iron_outage(w))
        w.me["pos"]=[130,3.5]
        self.assertTrue(urgent_inspection(w))
        w.registry.owned[slot_key(w.surface,self.pos)]["last"]=w.tick
        self.assertFalse(urgent_inspection(w))
        self.assertNotIn("iron_visit",w.mem["factory_bus"])

    def test_a_severed_iron_feed_reserves_repair_materials_before_leaving(self):
        from faiThink.plan.field_repair import visit_priority
        w=self.w
        box=[4.5,2.5]
        build(w,"bus-materials",[part("iron-chest",*box)],bins={"iron-plate":dict(pos=box)},transport="belt")
        install(w,"bus-materials","iron-chest",box,470,items=[])
        for e in self.bank:
            e["status"]="no_ingredients"
        for i in (8,9,10,11):
            w.registry.owned[str(i)]=dict(self.bank[0],pos=[2*i,12])
        mine=self.mine
        w.mem["factory_bus"]["oil_connected"]=True
        w.frames["inv"]["main"].update(slots=[[1,"iron-gear-wheel",10]],free=15)
        w.frames["research"]["researched"]=["automation","logistics"]
        alerts=[dict(name=name,pos=[242.5+i*3,4.5],project=mine["id"])
                for i,name in enumerate(["small-electric-pole","transport-belt"])]
        key="bus-steel-plate"
        build(w,key,[part("steel-furnace",8,8)],kind="belt-smelt",transport="belt",product="steel-plate")
        install(w,key,"steel-furnace",[8,8],835,status="no_ingredients",input=[["iron-plate",3]])
        with patch("faiThink.plan.field_repair.pending_losses",return_value=alerts):
            self.assertEqual(visit_priority(w),729)
            self.assertEqual(inspect_reserve(w).args,dict(entity=835,item="iron-plate",count=2))
            w.frames["inv"]["main"]["slots"].append([2,"iron-plate",2])
            self.assertEqual(inspect_reserve(w).args["recipe"],"transport-belt")
            w.frames["inv"]["main"]["slots"][-1]=[2,"transport-belt",4]
            self.assertEqual(inspect_reserve(w).name,"walk_to")
            self.assertEqual(w.mem["factory_bus"]["iron_visit"]["depart"],w.tick)
            ticket=w.mem["factory_bus"]["iron_visit"]
            for k in ("start","depart"):
                ticket[k]-=7300
            self.assertEqual(visit_priority(w),729)
            ticket["depart"]-=500
            self.assertEqual(visit_priority(w),724)

    def test_alert_causes_inspection_not_premature_loss(self):
        w = self.w
        self.assertEqual(inspect_reserve(w).expect["destination"],self.pos)
        self.assertEqual(self.mine["status"],"running")
        w.local["breaches"].clear()
        self.assertEqual(len(list(pending_losses(w))),1)
        w.registry.owned[slot_key(w.surface,self.pos)]["last"] = w.tick
        self.assertIsNone(inspect_reserve(w))
        self.assertFalse(w.local["loss_checks"])

    def test_long_trip_can_check_cached_tools_but_never_load_from_memory(self):
        from faiThink.plan.field_repair import stage_inspection
        w=self.w
        w.me.update(pos=[-90,50])
        w.view.update(origin=[-170,-30])
        w.frames["inv"]["main"].update(free=12,slots=[])
        pos=[38.5,-13.5]
        pid="bus-tools"
        build(w,pid,[part("iron-chest",*pos)],kind="pickup",transport="belt",
              bins={k:dict(pos=pos) for k in ("iron-gear-wheel","transport-belt")})
        target=dict(project=self.mine["id"],pos=[-350.5,173.5])
        rows=[dict(target,name="electric-mining-drill" if i<7 else "transport-belt") for i in range(15)]
        box=dict(name="iron-chest",pos=pos,unit=301)
        w.registry.installed(w.surface,box,pid,w.tick-5000)
        saved=w.registry.owned[slot_key(w.surface,pos)]
        saved.update(items=[["transport-belt",200],["iron-gear-wheel",100]])
        self.assertIsNone(stage_inspection(w,target,rows[:6]))
        action=stage_inspection(w,target,rows)
        self.assertEqual(action.name,"walk_to")
        self.assertEqual(action.expect["destination"],pos)
        saved["last"]=w.tick-19000
        self.assertIsNone(stage_inspection(w,target,rows))
        saved["last"]=w.tick-400
        w.local["inspection_load"]["at"]-=2200
        self.assertIsNone(stage_inspection(w,target,rows))

    def test_bring_in_stock_materials_but_never_delay_for_a_supply_shortage(self):
        w = self.w
        pos = [10.5,8.5]
        build(w,"bus-tools",[part("iron-chest",*pos)],kind="pickup",transport="belt",
              bins={"transport-belt":{"pos":pos}})
        box = install(w,"bus-tools","iron-chest",pos,120,type="container",items=[["transport-belt",120]])
        w.frames["inv"]["main"].update(free=12,slots=[])
        self.assertEqual(inspect_reserve(w).args,dict(entity=120,item="transport-belt",count=100))
        box["items"] = []
        self.assertEqual(inspect_reserve(w).name,"walk_to")
        self.bank[0]["status"] = self.bank[1]["status"] = "working"
        self.assertIsNone(inspect_reserve(w))

    def test_exact_damage_survives_attack_ring_overflow_and_session_restart(self):
        from unittest.mock import Mock
        from faiThink.plan.field_repair import recover_losses
        from faiThink.planners.threats import alert
        w=self.w
        w.local["breaches"]=[]
        event=dict(kind="alert",type="entity_destroyed",proto="electric-mining-drill",
                   pos=self.pos,tick=w.tick-5,surface=w.surface)
        log=Mock()
        log.recent.return_value=[dict(event=event),dict(event=dict(event,surface="vulcanus"))]
        recover_losses(w,log)
        self.assertEqual(len(list(pending_losses(w))),1)
        self.assertFalse(w.local["breaches"])
        w.local["loss_checks"].clear()
        alert(w,event)
        w.local["attacks"]=[]
        self.assertEqual(len(list(pending_losses(w))),1)
        w.registry.owned[slot_key(w.surface,self.pos)]["last"]=w.tick
        recover_losses(w,log)
        self.assertFalse(list(pending_losses(w)))

    def test_close_a_paid_ore_cut_while_crossing_the_home_smelter(self):
        from faiThink.plan.district import nearby_feed,supplies_priority
        w=self.w
        w.mem["factory_bus"]["stages"]["blue"]=[]
        p=self.mine
        p["status"]="degraded"
        for i in range(4):
            r=part("transport-belt",-62.5+i,-31.5,"east")
            p["parts"].append(r)
            p["confirmed"][slot_key(w.surface,[r["x"],r["y"]])]=r["item"]
        w.frames["inv"]["main"].update(slots=[[1,"transport-belt",100]])
        w.me["pos"]=[-65,-4]
        self.assertEqual(nearby_feed(w),p["id"])
        self.assertEqual(supplies_priority(w),725)
        w.view["enemies"]=[["medium-biter","unit",-60,-31]]
        self.assertIsNone(nearby_feed(w))
        w.view["enemies"]=[]
        w.frames["inv"]["main"].update(slots=[[1,"transport-belt",3]])
        self.assertIsNone(nearby_feed(w))
        w.frames["inv"]["main"].update(slots=[[1,"transport-belt",20]])
        p["confirmed"].clear()
        self.assertIsNone(nearby_feed(w))

    def test_short_paid_blue_feed_is_not_left_until_after_the_next_workshop(self):
        from faiThink.plan.district import nearby_feed
        w=self.w
        row=part("transport-belt",-62.5,-31.5,"east")
        p=build(w,"bus-blue-link-petrochem-plastic-bar",[row],kind="district",transport="belt")
        p.update(status="building",installed=w.tick-12000)
        p["confirmed"]={slot_key(w.surface,[-62.5,-31.5]):"transport-belt"}
        w.frames["inv"]["main"].update(slots=[[1,"transport-belt",1]])
        w.me["pos"]=[-65,-4]
        stages=w.mem["factory_bus"]["stages"]
        stages["blue"]=[]
        self.assertIsNone(nearby_feed(w))
        stages["blue"]=[p["id"]]
        self.assertEqual(nearby_feed(w),p["id"])
        w.me["pos"]=[-65,16]
        self.assertIsNone(nearby_feed(w))
        w.research_since=w.research["t"]-3600
        self.assertEqual(nearby_feed(w),p["id"])

    def test_only_craft_during_transit_if_the_whole_mine_is_paid_for(self):
        from faiThink.skills.district import travel_parts
        w=self.w
        p=self.mine
        p["status"]="building"
        w.frames["inv"]["main"].update(free=32,slots=[[1,"transport-belt",50],[2,"iron-plate",90],
              [3,"iron-gear-wheel",40],[4,"electronic-circuit",18]])
        w.frames["research"]["researched"]=["automation","electric-mining-drill"]
        rows=[part("electric-mining-drill",246.5+i*4,10.5) for i in range(6)]
        rows.append(part("transport-belt",240.5,11.5))
        for row in rows:
            p["confirmed"][slot_key(w.surface,[row["x"],row["y"]])]=row["item"]
        self.assertEqual(travel_parts(w,p,rows).args,dict(recipe="electric-mining-drill",count=6,wait=False))
        w.me["crafting_queue"]=[["transport-belt",1]]
        self.assertIsNone(travel_parts(w,p,rows))
        w.me["crafting_queue"]=[]
        w.me["pos"]=[221,12]
        self.assertIsNone(travel_parts(w,p,rows))
        w.me["pos"]=[1,1]
        w.frames["inv"]["main"]["slots"].pop()
        self.assertIsNone(travel_parts(w,p,rows))

    def test_paid_platform_at_far_end_finishes_without_a_round_trip_to_the_bus(self):
        from faiThink.skills.district import field_batch
        w=self.w
        w.me["pos"]=[254,7]
        w.frames["inv"]["main"].update(free=23,slots=[[1,"iron-plate",100],[2,"iron-gear-wheel",22]])
        w.frames["research"]["researched"]=["automation","logistics"]
        rows=[part("transport-belt",244.5+i,10.5) for i in range(17)]
        p=build(w,"dual-field",rows,kind="rail-network",transport="belt",laid=w.tick)
        self.assertEqual(field_batch(w,p,rows).args,dict(recipe="transport-belt",count=9,wait=False))
        w.me["pos"]=[4,1]
        self.assertIsNone(field_batch(w,p,rows))
        w.me["pos"]=[254,7]
        w.me["crafting_queue"]=[["transport-belt",1]]
        self.assertIsNone(field_batch(w,p,rows))
        w.me["crafting_queue"]=[]
        w.frames["inv"]["main"]["slots"].clear()
        self.assertIsNone(field_batch(w,p,rows))

    def test_remote_repair_missing_only_wood_gets_one_bounded_search(self):
        from faiThink.plan.field_repair import mine_kit
        w,p=self.w,self.mine
        w.mem["factory_bus"]["oil_connected"]=True
        p["status"]="degraded"
        for i,name in enumerate(["electric-mining-drill"]*3+["small-electric-pole"]):
            pos=[250.5+i*4,10.5]
            p["parts"].append(part(name,*pos))
            p["confirmed"][slot_key(w.surface,pos)]=name
        w.frames["research"]["researched"]=["electronics"]
        w.frames["inv"]["main"].update(free=25,slots=[[1,"electric-mining-drill",3],
                  [2,"copper-cable",10],[3,"copper-plate",100]])
        with patch("faiThink.skills.gather.timber",return_value="wood") as timber:
            self.assertEqual(mine_kit(w),"wood")
            timber.assert_called_once_with(w,p["id"])
            p["timber_start"]-=4800
            self.assertIsNone(mine_kit(w))
            self.assertGreater(p["timber_retry"],w.tick)

    def test_prepare_one_full_mine_kit_across_the_visibility_boundary(self):
        from faiThink.plan.field_repair import mine_kit
        w=self.w
        p=self.mine
        p["status"]="building"
        for i in range(12):
            r=part("electric-mining-drill",246.5+i*4,10.5)
            p["parts"].append(r)
            p["confirmed"][slot_key(w.surface,[r["x"],r["y"]])]=r["item"]
        w.frames["research"]["researched"]=["automation","electric-mining-drill"]
        w.frames["inv"]["main"].update(free=30,slots=[[1,"gun-turret",1],[2,"electronic-circuit",48]])
        pos=[13.5,20.5]
        build(w,"bus-materials",[part("iron-chest",*pos)],transport="belt",bins={"iron-plate":dict(pos=pos)})
        box=install(w,"bus-materials","iron-chest",pos,94,type="container",items=[["iron-plate",300]])
        w.registry.owned[slot_key(w.surface,pos)]["items"]=box["items"]
        w.me["pos"]=[-168,86]
        w.view["origin"]=[-248,6]
        self.assertEqual(mine_kit(w).expect["destination"],pos)
        w.view["trees"]=[[-164,87]]
        self.assertEqual(mine_kit(w).name,"walk_to")
        w.view["origin"]=[-80,-80]
        w.me["pos"]=[10,16]
        self.assertEqual(mine_kit(w).args,dict(item="iron-plate",entity=94,count=300))
        w.mem["shared"]=True
        self.assertIsNone(mine_kit(w))
        w.mem["shared"]=False
        box["items"]=[]
        self.assertIsNone(mine_kit(w))
        box["items"]=[["iron-plate",300]]
        w.view["enemies"]=[["small-biter","unit",12,12]]
        self.assertIsNone(mine_kit(w))
        w.view["enemies"]=[]
        p["confirmed"].clear()
        self.assertIsNone(mine_kit(w))

    def test_paid_disconnected_drill_bank_stays_first_after_a_detour(self):
        from faiThink.plan.district import mine_repair, supplies_priority
        from faiThink.plan.security import overrun_mines
        w=self.w
        p=self.mine
        p.update(status="degraded")
        for i in range(6):
            r=part("electric-mining-drill",246.5+i*4,10.5)
            p["parts"].append(r)
            p["confirmed"][slot_key(w.surface,[r["x"],r["y"]])]=r["item"]
        w.frames["inv"]["main"].update(slots=[[1,"electric-mining-drill",6]])
        self.assertEqual(mine_repair(w),p["id"])
        self.assertEqual(supplies_priority(w),725)
        self.assertFalse(list(overrun_mines(w)))
        w.view["origin"]=[160,-80]
        w.me["pos"]=[246,15]
        self.assertEqual(next(overrun_mines(w))["lost"],6)
        w.frames["inv"]["main"].update(slots=[])
        self.assertIsNone(mine_repair(w))
        from faiThink.plan.progress import waiting_for_order
        w.mem["active_job"]=dict(name="repair-supply",last=w.tick)
        w.mem["factory_bus"]["current"]=p["id"]
        w.me["crafting_queue"]=[["electric-mining-drill",6]]
        self.assertTrue(waiting_for_order(w,"repair-supply"))
        w.me["crafting_queue"]=[["inserter",6]]
        self.assertFalse(waiting_for_order(w,"repair-supply"))
        w.mem["active_job"]["name"]="finish-outpost"
        self.assertFalse(waiting_for_order(w,"finish-outpost"))
        w.me["crafting_queue"]=[["electric-mining-drill",1]]
        self.assertTrue(waiting_for_order(w,"finish-outpost"))
        w.mem["active_job"]["last"]-=1800
        self.assertFalse(waiting_for_order(w,"finish-outpost"))
        w.mem["active_job"]["last"]=w.tick
        w.mem["shared"]=True
        self.assertFalse(waiting_for_order(w,"finish-outpost"))
        self.assertFalse(list(overrun_mines(w)))

    def test_remote_coal_feed_checked_before_boilers_empty(self):
        from faiThink.plan.district import mine_repair
        w=self.w
        station=build(w,"bus-regional-station",[part("boiler",2,135)],kind="belt-power",produced_tick=w.tick-20)
        drills=[part("electric-mining-drill",5.5+i*4,223.5) for i in range(6)]
        mine=build(w,"bus-mine-regional-station-coal",drills,kind="belt-mine",
                   stage="regional-station",transport="belt",resource="coal")
        w.local["loss_checks"]={}
        for i,r in enumerate(drills):
            pos=[r["x"],r["y"]]
            w.registry.installed(w.surface,dict(name=r["item"],unit=500+i,pos=pos),mine["id"],w.tick-40)
            w.local["loss_checks"][slot_key(w.surface,pos)]=w.tick-12
        self.assertEqual(inspect_reserve(w,fuel=True).name,"walk_to")
        station["owner"]="other"
        self.assertIsNone(inspect_reserve(w,fuel=True))
        station["owner"]="self"
        self.assertEqual(mine["status"],"running")
        for key in mine["confirmed"]:
            w.registry.owned.pop(key)
        mine["status"]="degraded"
        w.frames["inv"]["main"].update(slots=[[1,"electric-mining-drill",6]])
        self.assertEqual(mine_repair(w),mine["id"])
        self.assertIsNone(inspect_reserve(w,fuel=True))

    def test_finish_second_field_gun_after_arming_the_first(self):
        from faiThink.plan.security import jobs
        from faiThink.planners.defense import cover
        w=self.w
        w.frames["research"]["researched"]=["gun-turret"]
        w.view["origin"]=[160,-80]
        w.me["pos"]=[243,8]
        q=[246,10]
        pid="guard-sector-246-10"
        post=w.registry.register(pid,w.surface,w.tick,"defense",[part("gun-turret",251,10)],anchor=q)
        post["status"]="building"
        install(w,pid,"gun-turret",[251,10],991,ammo=[["piercing-rounds-magazine",20]])
        w.registry.refresh(w)
        w.local["mine_watch"]=dict(tick=w.tick-1200,pos=q,project=self.mine["id"],lost=36,outpost=True)
        w.mem["active_job"]=dict(name="prime-post",last=w.tick)
        w.me["crafting_queue"]=[["gun-turret",1]]
        self.assertTrue(next(j for j in jobs(w) if j.name=="field-post").exclusive)
        w.me["crafting_queue"]=[]
        w.frames["inv"]["main"]["slots"]=[[1,"gun-turret",1],[2,"piercing-rounds-magazine",75]]
        next_gun=cover(w,pid,q,1,0,2,radius=16)
        self.assertEqual(next_gun.name,"place")
        self.assertEqual(len(post["parts"]),2)
        self.assertNotEqual(next_gun.expect["pos"],[251,10])

    def test_first_real_drill_gets_a_spare_gun_before_damage_or_completion(self):
        from faiThink.plan.security import watch_mine, field_post
        w,p=self.w,self.mine
        w.frames["research"]["researched"]=["gun-turret"]
        w.local["breaches"]=[]
        w.view["origin"]=[160,-80]
        w.me["pos"]=[246,12]
        p.pop("installed")
        p.update(status="building")
        p["parts"].extend(part("electric-mining-drill",x,3.5) for x in (249.5,253.5))
        stock=w.frames["inv"]["main"]["slots"]=[[1,"piercing-rounds-magazine",46]]
        watch_mine(w)
        self.assertNotIn("mine_watch",w.local)
        stock.append([2,"gun-turret",1])
        w.local["nests"]={"known":dict(pos=[260,6])}
        watch_mine(w)
        self.assertNotIn("mine_watch",w.local)
        w.local["nests"].clear()
        watch_mine(w)
        self.assertEqual(w.local["mine_watch"]["lost"],0)
        self.assertEqual(w.local["mine_watch"]["pos"],[249.5,3.5])
        w.view["enemies"]=[["small-biter","unit",247,11]]
        self.assertIsNone(field_post(w))
        w.view["enemies"]=[]
        step=field_post(w)
        self.assertEqual((step.name,step.args["item"]),("place","gun-turret"))
        install(w,step.project,"gun-turret",step.expect["pos"],150)
        self.assertIsNone(field_post(w))
        w.local.pop("mine_watch")
        watch_mine(w)
        self.assertNotIn("mine_watch",w.local)

    def test_guard_budget_survives_last_repair_and_expires_on_departure(self):
        from faiThink.plan.security import watch_mine, field_post, covered_bill
        w=self.w
        w.frames["research"]["researched"]=["gun-turret"]
        p=self.mine
        p["status"]="degraded"
        for i in range(6):
            r=part("electric-mining-drill",246.5+i*4,10.5)
            p["parts"].append(r)
            p["confirmed"][slot_key(w.surface,[r["x"],r["y"]])]=r["item"]
        w.view["origin"]=[160,-80]
        w.me["pos"]=[246,15]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",42],[2,"copper-plate",20],
            [3,"iron-gear-wheel",10],[4,"piercing-rounds-magazine",45]]
        watch_mine(w)
        self.assertFalse(covered_bill(w,w.local["mine_watch"]))
        for i,r in enumerate(p["parts"][1:]):
            install(w,p["id"],r["item"],[r["x"],r["y"]],600+i)
        watch_mine(w)
        self.assertTrue(covered_bill(w,w.local["mine_watch"]))
        w.frames["inv"]["main"]["slots"].append([5,"gun-turret",1])
        placed=field_post(w)
        self.assertEqual(placed.name,"place")
        self.assertEqual(placed.args["item"],"gun-turret")
        w.frames["inv"]["main"]["slots"].pop()
        self.assertEqual(field_post(w).args["recipe"],"gun-turret")
        from faiThink.plan.security import jobs
        w.me["crafting_queue"]=[["gun-turret",1]]
        w.mem["active_job"]=dict(name="field-post",last=w.tick)
        self.assertTrue(next(j for j in jobs(w) if j.name=="field-post").exclusive)
        # A drill repair can consume the gears. Handcrafting them as part
        # of a paid gun order takes longer than crafting the turret alone.
        w.local["sector_order"]["tick"]-=642
        self.assertTrue(next(j for j in jobs(w) if j.name=="field-post").exclusive)
        w.local["sector_order"]["tick"]-=900
        self.assertFalse(next(j for j in jobs(w) if j.name=="field-post").exclusive)
        w.me["pos"]=[0,0]
        watch_mine(w)
        self.assertNotIn("mine_watch",w.local)

    def test_fresh_unguarded_drills_can_recover_a_preempted_post_once(self):
        from faiThink.plan.security import field_post,pending_outpost
        w=self.w
        w.local["breaches"]=[]
        w.mem["factory_bus"]["siege_sites"]=[dict(lost=30,pos=[101,6])]
        w.frames["research"]["researched"]=["gun-turret"]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",90],[2,"copper-plate",20],
            [3,"iron-gear-wheel",10],[4,"piercing-rounds-magazine",55]]
        post=w.registry.register("guard-sector-244-4",w.surface,w.tick-1000,"defense",
                                 [part("gun-turret",244,4)],anchor=[245.5,3.5])
        post["status"]="building"
        self.assertIsNone(pending_outpost(w))
        for i in range(3):
            w.registry.owned["fresh"+str(i)]=dict(name="electric-mining-drill",surface=w.surface,
                pos=[239.5+i*4,11.5],project=self.mine["id"],first=w.tick-1500,status="working")
        self.assertIs(pending_outpost(w),post)
        w.local["nests"]={"near":dict(pos=[244,19])}
        self.assertIsNone(pending_outpost(w))
        w.local["nests"].clear()
        self.assertEqual(field_post(w).args["recipe"],"gun-turret")
        w.me["crafting_queue"]=[["gun-turret",1]]
        self.assertEqual(field_post(w).name,"walk_to")
        self.assertIsNone(pending_outpost(w))

    def test_skip_foreign_or_unconfirmed_drill(self):
        self.mine["owner"]="other"
        self.assertIsNone(inspect_reserve(self.w))
        self.mine.update(owner="self",confirmed={})
        self.assertIsNone(inspect_reserve(self.w))
