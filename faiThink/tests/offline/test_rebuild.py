from unittest import TestCase
from unittest.mock import patch

from faiThink.core.registry import position,slot_key
from faiThink.plan.district import power_priority
from faiThink.skills.base import part
from faiThink.skills.rebuild import collect,losses,quarry_order
from faiThink.tests.offline.test_long_run import board,build,install


class Rebuild(TestCase):
    def setUp(self):
        self.w=w=board()
        self.bus=w.mem["factory_bus"]
        self.bus["stages"]["blue"]=[]
        w.frames["inv"]["main"].update(free=45,slots=[])
        w.frames["research"]["researched"]=["automation","logistics","steam-power","electric-mining-drill"]
        rows=[part("transport-belt",i+.5,1.5) for i in range(41)]+[part("boiler",4,8.5)]
        self.power=build(w,"bus-power",rows,kind="belt-power",transport="belt")
        self.power["status"]="degraded"
        self.power["confirmed"]={slot_key(w.surface,position(r)):r["item"] for r in rows}
        mine=build(w,"bus-second-iron-plate",[part("stone-furnace",10,20)],kind="belt-smelt",transport="belt")
        mine.update(status="building",confirmed={slot_key(w.surface,[10,20]):"stone-furnace"})
        build(w,"bus-tools",[part("iron-chest",3.5,5.5)],kind="pickup",transport="belt",
              bins={"transport-belt":dict(pos=[3.5,5.5],limit=1)})
        self.chest=install(w,"bus-tools","iron-chest",[3.5,5.5],71,items=[["transport-belt",77]])
        w.registry.refresh(w)

    def test_first_available_stack_is_shared_across_damaged_sites(self):
        with patch.object(self.w,"fresh",return_value=True):
            step=collect(self.w,self.power)
        self.assertEqual(step.args,dict(item="transport-belt",entity=71,count=77))
        self.assertEqual(quarry_order(self.w,"bus-power",5),10)
        self.power["confirmed"].clear()
        self.assertEqual(losses(self.w),{"stone-furnace":1})
        self.assertIsNone(collect(self.w,self.power))

    def test_multiple_repairs_can_use_the_last_full_stack_in_a_funded_kit(self):
        w=self.w
        pos=[-3.5,-5.5]
        build(w,"bus-metals",[part("iron-chest",*pos)],kind="pickup",transport="belt",
              bins={"steel-plate":dict(pos=pos,limit=2)})
        install(w,"bus-metals","iron-chest",pos,77,items=[["steel-plate",200]])
        w.registry.refresh(w)
        with patch.object(w,"fresh",return_value=True),patch("faiThink.skills.rebuild.requirements",
                return_value={"steel-plate":134}):
            step=collect(w,self.power)
            self.assertEqual(step.args,dict(entity=77,item="steel-plate",count=200))

    def test_no_foreign_or_distant_chest_and_no_endless_shopping(self):
        w=self.w
        with patch.object(w,"fresh",return_value=True):
            w.mem["shared"]=True
            self.assertIsNone(collect(w,self.power))
            w.mem["shared"]=False
            self.chest["unit"]=99
            self.assertIsNone(collect(w,self.power))
            self.chest["unit"]=71
            self.assertIsNone(collect(w,self.power))
            w.status["server_tick"]=w.tick+300
            self.assertEqual(collect(w,self.power).args["count"],77)
            w.status["server_tick"]=w.tick+3601
            self.assertIsNone(collect(w,self.power))

    def test_independent_research_order_keeps_idle_labs_working(self):
        from faiThink.plan.district import laboratory_order
        from faiThink.plan.research_planner import order_for
        w=self.w
        for k in ("logistic-science-pack","chemical-science-pack"):
            p=build(w,"bus-"+k,[part("transport-belt",2.5,len(w.registry.projects)+.5)])
            p["produced_tick"]=w.tick-15
        tech=order_for(["research-speed-2","chemical-science-pack"],set())
        w.frames["research"].update(researched=tech,queue=[],current=None)
        with patch.object(w,"fresh",return_value=True):
            self.assertEqual(laboratory_order(w).args["tech"],"research-speed-3")
            w.mem["cargo"]={"item":"iron-plate"}
            self.assertIsNone(laboratory_order(w))
            w.mem.pop("cargo")
            w.frames["research"]["queue"]=["research-speed-3","robotics"]
            self.assertIsNone(laboratory_order(w))

    def test_passage_supplies_nearly_empty_post_without_searching_for_material(self):
        from faiThink.plan.security import jobs,passing_ammo
        w=self.w
        w.frames["research"]["researched"].append("gun-turret")
        w.local["breaches"]=[dict(pos=[16,3],lost=24,waves=2,hits=30,tick=w.tick-8300)]
        install(w,"guard-north","gun-turret",[14,4],985,ammo=[["firearm-magazine",1]])
        w.registry.refresh(w)
        w.frames["inv"]["ammo"]={"slots":[]}
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",210]]
        with patch.object(w,"fresh",return_value=True):
            self.assertEqual(passing_ammo(w).args["recipe"],"firearm-magazine")
            self.assertGreater(next(j.priority for j in jobs(w) if j.name=="passing-ammo"),724)
            w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",125]]
            self.assertIsNone(passing_ammo(w))
            w.frames["inv"]["main"]["slots"]=[[1,"firearm-magazine",20]]
            self.assertEqual(passing_ammo(w).args["entity"],985)
            w.view["enemies"]=[["small-biter","unit",4.5,3.5]]
            self.assertIsNone(passing_ammo(w))

    def test_quiet_one_magazine_guard_does_not_reverse_a_survey(self):
        from faiThink.plan.security import passing_ammo
        from faiThink.plan.progress import safe_shift
        w=self.w
        self.bus["oil_connected"]=True
        self.power["status"]="running"
        w.local["breaches"]=[]
        install(w,"guard-power","gun-turret",[20,1],977,ammo=[["piercing-rounds-magazine",1]])
        w.registry.refresh(w)
        w.frames["inv"]["guns"]={"slots":[[2,"submachine-gun",1]]}
        w.frames["inv"]["ammo"]={"slots":[[2,"piercing-rounds-magazine",32]]}
        with patch.object(w,"fresh",return_value=True):
            self.assertFalse(safe_shift(w,self.bus))
            self.assertTrue(safe_shift(w,self.bus,transit=True))
            step=passing_ammo(w)
            self.assertEqual((step.name,step.args["count"]),("move_items",19))
            w.frames["inv"]["main"]["slots"]=[[1,"piercing-rounds-magazine",19]]
            w.frames["inv"]["ammo"]["slots"]=[[2,"piercing-rounds-magazine",13]]
            self.assertEqual(passing_ammo(w).args["entity"],977)
            w.view["enemies"]=[["small-biter","unit",5,3]]
            self.assertFalse(safe_shift(w,self.bus,transit=True))

    def test_builder_posts_a_gun_at_a_local_mass_loss_not_during_a_supply_trip(self):
        from faiThink.plan.security import field_post
        w=self.w
        w.frames["research"]["researched"].append("gun-turret")
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",180],[2,"copper-plate",20],
            [3,"iron-gear-wheel",20],[4,"piercing-rounds-magazine",45]]
        a=dict(pos=[4.5,7.5],tick=w.tick-3600,lost=45,hits=70,waves=2)
        self.bus["siege_sites"]=[a]
        w.local["breaches"]=[a]
        build(w,"bus-line",[part("transport-belt",4.5,7.5)])
        install(w,"bus-line","transport-belt",[4.5,7.5],43)
        w.me["pos"]=[40,40]
        self.assertIsNone(field_post(w))
        w.me["pos"]=[.5,.5]
        result=field_post(w)
        self.assertEqual(result.args["recipe"],"gun-turret")
        self.assertEqual(result.args["count"],1)
        self.assertIn("sector_order",w.local)
        install(w,"guard-old","gun-turret",[6,7],95)
        self.assertIsNone(field_post(w))

    def test_northern_battery_uses_one_actual_chunk_window(self):
        from faiThink.planners.flame import survey_center
        self.assertEqual(survey_center([-37.5,76.5],[-.5,-59.5]),[-16,16])
        self.assertIsNone(survey_center([0,150],[0,-48]))

    def test_a_lab_shopping_trip_waits_for_paid_belt_repairs(self):
        from faiThink.plan.district import lab_repair,emergency_supply,supplies_priority
        w=self.w
        w.mem.update(goal="auto")
        self.power.update(status="running",produced_tick=w.tick-3000)
        pid="bus-chemical-labs"
        x,y=w.pos
        from math import floor
        q=[floor(x)+4.5,floor(y)+1.5]
        p=build(w,pid,[part("transport-belt",*q),part("lab",q[0]+5,q[1])],
                kind="district",transport="belt",label="实验室")
        p.update(status="degraded",shopping={"lab":1})
        p["confirmed"]={slot_key(w.surface,q):"transport-belt"}
        w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",18]]
        w.view["enemies"]=[]
        with patch.object(w,"fresh",return_value=True),patch.object(w,"tile",return_value="."):
            self.assertEqual(lab_repair(w),pid)
            self.assertEqual(supplies_priority(w),725)
            action=emergency_supply(w)
            self.assertEqual((action.name,action.args["item"]),("place","transport-belt"))
            w.frames["inv"]["main"]["slots"]=[]
            self.assertIsNone(lab_repair(w))

    def test_take_prefers_exact_stacks_without_changing_item_or_quantity(self):
        from faiThink.config import CLIENT
        import sys
        with patch.object(sys,"path",[str(CLIENT),*sys.path]):
            import skills
        rows=[[1,"iron-plate",90],[2,"iron-plate",100],[3,"iron-plate",35],[4,"coal",10]]
        box={"slots":rows}
        with patch.object(skills,"gd",return_value={"items":{"iron-plate":{"type":"item"}}}):
            self.assertEqual(skills._take_order(box,"iron-plate",100)[0][0],2)
            self.assertEqual({q[0] for q in skills._take_order(box,"iron-plate",125)[:2]},{1,3})
            self.assertEqual(skills._take_order(box,"iron-plate",20)[0][0],3)
            self.assertIs(skills._take_order(dict(box,spoil=[[1,1]]),"iron-plate",50),rows)
            self.assertEqual([r[0] for r in rows],[1,2,3,4])
            self.assertIs(skills._take_order(box,None,12),rows)

    def test_stack_pick_retry_rereads_slot_and_checks_cursor(self):
        from faiThink.config import CLIENT
        from unittest.mock import Mock
        import sys
        with patch.object(sys,"path",[str(CLIENT),*sys.path]):
            import skills
        hp=Mock(perc={"self":{},"inv":{"main":{"slots":[[4,"pipe",1]]}}})
        def click(hp,*args,**kw):
            slots=hp.perc["inv"]["main"]["slots"]
            if slots[0][0]==4:
                slots[0][0]=6
            else:
                hp.perc["self"]["cursor"]=dict(name="pipe",count=1)
        with (patch.object(skills,"do",side_effect=click),patch.object(skills,"sigkw",return_value={"item_id":12}),
              patch.object(skills,"log"),patch.object(skills,"cursor",side_effect=lambda hp:hp.perc["self"].get("cursor")),
              patch.object(skills.time,"time",side_effect=range(0,100,3)),
              patch.object(skills.A,"cursor_transfer",wraps=skills.A.cursor_transfer) as transfer):
            self.assertEqual(skills.pick_to_cursor(hp,"pipe")["count"],1)
            transfer.assert_called_with(skills.A.player_slot(5),0,item_number=skills.A.NO_SIGNATURE)

    def test_defensive_smg_uses_enemy_only_fire_and_releases_trigger(self):
        from faiThink.config import CLIENT
        from unittest.mock import Mock
        import sys
        with patch.object(sys,"path",[str(CLIENT),*sys.path]):
            import skills
        hp=Mock(perc={"self":{"gun_index":3},"inv":{"ammo":{"slots":[[3,"firearm-magazine",20]]},
                 "guns":{"slots":[[3,"submachine-gun",1]]}}})
        views=[dict(enemies=[["small-biter","unit",8,2]]),dict(enemies=[])]
        with (patch.object(skills,"view",side_effect=views),patch.object(skills,"me",return_value=[0,0]),
              patch.object(skills,"check_cancel"),patch.object(skills.time,"sleep"),patch.object(skills,"send") as send):
            skills.shoot.__wrapped__([8,2],hold_position=True,hp=hp)
        self.assertEqual(send.call_args_list[0].args[1:],(skills.A.change_shooting_state(skills.A.SHOOT_ENEMIES,8,2),))
        self.assertEqual(send.call_args_list[-1].args[1],skills.A.change_shooting_state(skills.A.SHOOT_NONE,0,0))

    def test_cold_bank_with_a_destroyed_coal_and_water_feed_precedes_bot_refills(self):
        w=self.w
        self.power["status"]="running"
        w.mem["power"]=dict(network=5,load_kw=24200,capacity_kw=9000)
        rows=[part("pipe",x+.5,18.5) for x in range(6)]
        p=build(w,"bus-regional-station",rows+[part("steam-engine",21.5,17.5)],
                kind="belt-power",transport="belt")
        p.update(status="degraded",confirmed={slot_key(w.surface,position(r)):r["item"] for r in rows},
                 missing_units={slot_key(w.surface,position(r)):210+i for i,r in enumerate(rows)})
        install(w,p["id"],"steam-engine",[21.5,17.5],120)
        e=w.registry.owned[slot_key(w.surface,[21.5,17.5])]
        e.update(status="no_input_fluid",electric_net=5)
        with patch.object(w,"fresh",return_value=True):
            self.assertEqual(power_priority(w),730)
            w.view["enemies"]=[["medium-biter","unit",4,4]]
            self.assertLess(power_priority(w),725)

    def test_cold_steam_bank_needs_a_real_breach_and_unsatisfied_peak_load(self):
        from faiThink.plan.district import cold_stations
        w=self.w
        self.power["status"]="running"
        w.mem["power"]=dict(network=5,load_kw=24200,capacity_kw=9000)
        pos=[17.5,18.5]
        p=build(w,"bus-regional-station",[part("pipe",*pos),part("steam-engine",21.5,17.5)],
                kind="belt-power",transport="belt")
        p.update(status="degraded")
        install(w,p["id"],"steam-engine",[21.5,17.5],120)
        e=w.registry.owned[slot_key(w.surface,[21.5,17.5])]
        e.update(status="no_input_fluid",electric_net=5)
        self.assertFalse(list(cold_stations(w)))
        p["confirmed"][slot_key(w.surface,pos)]="pipe"
        self.assertEqual(list(cold_stations(w)),[p["id"]])
        with patch.object(w,"fresh",return_value=True):
            self.assertEqual(power_priority(w),725)
        e.update(status="working")
        self.assertFalse(list(cold_stations(w)))
        for i in range(3):
            other=[25.5+4*i,17.5]
            install(w,p["id"],"steam-engine",other,121+i)
            w.registry.owned[slot_key(w.surface,other)].update(status="no_input_fluid",electric_net=5)
            self.assertEqual(list(cold_stations(w)),[p["id"]] if i==2 else [])
        for i in range(4,20):
            other=[25.5+4*i,17.5]
            install(w,p["id"],"steam-engine",other,121+i)
            state="no_input_fluid" if i<9 else "working"
            w.registry.owned[slot_key(w.surface,other)].update(status=state,electric_net=5)
        self.assertFalse(list(cold_stations(w)))
        p["parts"].append(part("offshore-pump",21.5,1.5))
        p["confirmed"][slot_key(w.surface,[21.5,1.5])]="offshore-pump"
        self.assertEqual(list(cold_stations(w)),[p["id"]])
        e.update(status="no_input_fluid")
        w.mem["power"]["capacity_kw"]=30000
        self.assertFalse(list(cold_stations(w)))

    def test_two_lost_poles_between_live_generator_islands_preempt_routine_repairs(self):
        from faiThink.plan.district import power_damage,split_feeders,restore_power
        w=self.w
        self.power["status"]="running"
        w.mem["power"]=dict(network=294,networks=[dict(id=294,generation_kw=17100,load_kw=0),
                                                 dict(id=5,generation_kw=11700,load_kw=23301)])
        rows=[part("small-electric-pole",.5,y) for y in (7.5,14.5)]
        p=build(w,"bus-regional-station-grid",rows,transport="belt")
        p.update(status="building",confirmed={slot_key(w.surface,position(r)):r["item"] for r in rows})
        with patch.object(w,"fresh",return_value=True):
            self.assertIs(power_damage(w),p)
            self.assertEqual(power_priority(w),725)
            with patch("faiThink.plan.district.construct",return_value="bridge") as repair:
                self.assertEqual(restore_power(w),"bridge")
                repair.assert_called_once_with(w,p)
            w.view["enemies"]=[["small-biter","unit",2,2]]
            self.assertLess(power_priority(w),725)
            w.view["enemies"].clear()
            w.mem["shared"]=True
            self.assertFalse(list(split_feeders(w)))
            w.mem["shared"]=False
            w.mem["power"]["networks"][1]["id"]=294
            self.assertFalse(list(split_feeders(w)))
            w.mem["power"]["networks"][1]["id"]=5
            p["confirmed"].clear()
            self.assertFalse(list(split_feeders(w)))

    def test_oil_relay_outside_bus_remains_repairable_after_commissioning(self):
        from faiThink.skills.grid_repair import restore_relay
        w=self.w
        w.mem["goal"]="auto"
        self.bus["oil_connected"]=w.tick-100
        pid="well-1-relay-1"
        pole="small-electric-pole"
        pos=[4.5,-6.5]
        row=part(pole,*pos)
        p=w.registry.register(pid,w.surface,w.tick-100,"relay",[row])
        p.update(status="degraded",confirmed={})
        w.frames["inv"]["main"]["slots"]=[[1,pole,2]]
        with patch.object(w,"fresh",return_value=True):
            self.assertIsNone(restore_relay(w))
            p["confirmed"][slot_key(w.surface,pos)]=pole
            w.mem["shared"]=True
            self.assertIsNone(restore_relay(w))
            w.mem["shared"]=False
            step=restore_relay(w)
            self.assertEqual((step.name,step.project),("place",pid))
            install(w,pid,pole,pos,991,electric_net=5)
            w.registry.refresh(w)
            self.assertIsNone(restore_relay(w))
            self.assertEqual(p["status"],"running")

    def test_priority_span_requires_receipt_and_current_matching_networks(self):
        from faiThink.skills.grid_repair import restore_span
        w=self.w
        w.mem["power"]=dict(network=5)
        pole="small-electric-pole"
        w.frames["inv"]["main"]["slots"]=[[1,pole,2]]
        p=build(w,"bus-kiln-grid",[part(pole,4.5,-6.5)],transport="belt")
        p.update(status="degraded",confirmed={slot_key(w.surface,[4.5,-6.5]):pole})
        install(w,"bus-power",pole,[.5,-6.5],991,electric_net=5)
        end=install(w,"bus-power",pole,[11.5,-6.5],992,electric_net=22)
        for i in range(3):
            install(w,"bus-power","inserter",[11.5+i,-7.5],993+i,electric_net=22,status="no_power")
        with patch.object(w,"fresh",return_value=True):
            w.registry.refresh(w)
            step=restore_span(w)
            self.assertEqual((step.name,step.project),("place","bus-kiln-grid"))
            end["electric_net"]=5
            w.registry.refresh(w)
            self.assertIsNone(restore_span(w))
            end["electric_net"]=22
            w.registry.refresh(w)
            w.mem["shared"]=True
            self.assertIsNone(restore_span(w))
            w.mem["shared"]=False
            p["confirmed"].clear()
            self.assertIsNone(restore_span(w))

    def test_previous_mine_visit_can_identify_a_live_pole_gap(self):
        from faiThink.skills.grid_repair import restore_span
        w=self.w
        w.mem["power"]=dict(network=5)
        pole="small-electric-pole"
        w.frames["inv"]["main"]["slots"]=[[1,pole,2]]
        p=build(w,"bus-second-copper-plate",[part(pole,4.5,-6.5)],transport="belt")
        p.update(status="degraded",confirmed={slot_key(w.surface,[4.5,-6.5]):pole})
        install(w,"bus-power",pole,[.5,-6.5],991,electric_net=5)
        install(w,"bus-power",pole,[11.5,-6.5],992,electric_net=350)
        w.registry.refresh(w)
        for i in range(6):
            w.registry.owned["west-"+str(i)]=dict(project="bus-power",surface=w.surface,last=w.view["t"]-4000,
                name="electric-mining-drill",pos=[-310-i*3,146],status="no_power",electric_net=350)
        with patch.object(w,"fresh",return_value=True):
            self.assertEqual(restore_span(w).project,p["id"])
            w.registry.owned["west-0"]["last"]=w.view["t"]-10800
            self.assertIsNone(restore_span(w))
            w.registry.owned["west-0"]["last"]=w.view["t"]-3000
            w.registry.owned[slot_key(w.surface,[11.5,-6.5])]["last"]-=60
            self.assertIsNone(restore_span(w))

    def test_remote_shared_mine_checks_working_drills_after_replacing_the_pole(self):
        from faiThink.skills.grid_repair import restore_span
        w=self.w
        w.mem.update(power=dict(network=5),goal="auto")
        pole="small-electric-pole"
        pos=[-356.5,137.5]
        key=slot_key(w.surface,pos)
        w.frames["inv"]["main"]["slots"]=[[1,pole,1]]
        p=build(w,"ore",[part(pole,*pos)],kind="belt-mine",transport="belt",regional_mine=[-350,160])
        p.update(status="degraded",confirmed={key:pole},missing_units={key:184})
        bank=build(w,"more-ore",[part("electric-mining-drill",-350.5,157.5)],kind="belt-mine")
        rows=[]
        for i in range(20):
            at=[-370.5+(i%8)*3,150.5+(i//8)*3]
            w.registry.owned[slot_key(w.surface,at)]=row=dict(project="ore" if i<10 else bank["id"],
                surface=w.surface,last=w.view["t"]-12000,name="electric-mining-drill",pos=at,
                status="no_power",electric_net=426,unit=600+i)
            rows.append(row)
        for at,net in (([-357.5,131.5],5),([-354.5,144.5],426)):
            w.registry.owned[slot_key(w.surface,at)]=dict(project="ore",surface=w.surface,
                last=w.view["t"]-12000,name=pole,pos=at,electric_net=net)
        self.assertEqual(restore_span(w).expect["destination"],pos)
        w.me.update(pos=[-354,134])
        w.view["origin"]=[-430,64]
        for e in w.registry.owned.values():
            e["last"]=w.view["t"]
        self.assertEqual(restore_span(w).name,"place")
        w.view["t"]=w.tick
        install(w,"ore",pole,pos,620)
        w.registry.owned[key].update(electric_net=5)
        restore_span(w)
        self.assertNotIn("power_restored",p)
        for e in rows:
            e.update(electric_net=5,status="working",last=w.view["t"])
        restore_span(w)
        self.assertEqual(p["power_restored"]["observed"],20)
        self.assertNotIn("power_trip",p)

    def test_multi_pole_cut_prices_the_shortest_repair_from_the_powered_end(self):
        from faiThink.skills.grid_repair import restore_span
        w=self.w
        w.mem.update(power=dict(network=5),goal="auto")
        w.me.update(health=250)
        pole="small-electric-pole"
        w.frames["research"]["researched"].append("electronics")
        w.frames["inv"]["main"]["slots"]=[[1,"wood",12],[2,"copper-plate",9]]
        rows=[part(pole,7*i+.5,4.5) for i in (4,2,1,3)]
        p=build(w,"ore",rows,kind="belt-mine",transport="belt",regional_mine=[37,7])
        p.update(status="degraded",confirmed={slot_key(w.surface,position(e)):pole for e in rows},
                 missing_units={slot_key(w.surface,position(e)):120+i for i,e in enumerate(rows)})
        for i in range(21):
            pos=[40.5+(i%7)*3,2.5+(i//7)*3]
            w.registry.owned[slot_key(w.surface,pos)]=dict(project="ore",surface=w.surface,
                last=w.view["t"],name="electric-mining-drill",pos=pos,status="no_power",electric_net=420,unit=600+i)
        for at,net in (([.5,4.5],5),([35.5,4.5],420)):
            w.registry.owned[slot_key(w.surface,at)]=dict(project="ore",surface=w.surface,
                last=w.view["t"],name=pole,pos=at,electric_net=net)
        self.assertEqual(restore_span(w).expect["amount"],4)
        w.frames["inv"]["main"]["slots"].append([3,pole,4])
        key=slot_key(w.surface,[14.5,4.5])
        unit=p["missing_units"].pop(key)
        self.assertIsNone(restore_span(w))
        p["missing_units"][key]=unit
        for i in range(1,5):
            next_pos=[7*i+.5,4.5]
            step=restore_span(w)
            self.assertEqual(step.expect["pos"],next_pos)
            install(w,"ore",pole,next_pos,130+i)
            w.registry.owned[slot_key(w.surface,next_pos)].update(electric_net=5,last=w.view["t"])
        self.assertNotIn("power_restored",p)
        self.assertEqual(len(p["power_check"]["drills"]),21)
        self.assertIsNone(restore_span(w))

    def test_generic_bridge_does_not_duplicate_a_recent_mine_span(self):
        from faiThink.skills.grid_repair import reconnect
        w=self.w
        w.mem.update(power=dict(network=5),goal="auto")
        pole="small-electric-pole"
        p=build(w,"iron",[part(pole,.5,11.5)],kind="belt-mine",transport="belt",
                regional_mine=[4,33],power_trip=w.tick)
        w.frames["inv"]["main"]["slots"]=[[1,pole,6]]
        for at,net in (([.5,4.5],5),([.5,23.5],420)):
            w.registry.owned[slot_key(w.surface,at)]=dict(project="iron",surface=w.surface,
                last=w.view["t"],name=pole,pos=at,electric_net=net)
        w.registry.owned["drill"]=dict(project="iron",surface=w.surface,
            last=w.view["t"],first=w.tick-2000,name="electric-mining-drill",pos=[2.5,25.5],
            status="no_power",electric_net=420,unit=602)
        self.bus["span_route"]=dict(pid=p["id"],net=420,at=w.tick,grid=5)
        with patch("faiThink.skills.grid_repair.gap",return_value=[]) as proposal:
            reconnect(w)
            proposal.assert_not_called()
            self.bus["span_route"]["at"]-=600
            reconnect(w)
            proposal.assert_called_once()
        self.assertNotIn("span_route",self.bus)

    def test_hidden_span_inspection_requires_ample_recent_evidence_and_materials(self):
        from faiThink.skills.grid_repair import restore_span
        w=self.w
        w.mem["power"]=dict(network=5)
        pole="small-electric-pole"
        w.frames["inv"]["main"]["slots"]=[[1,pole,1]]
        p=build(w,"bus-second-copper-plate",[part(pole,-85.5,3.5)],transport="belt")
        p.update(status="degraded",confirmed={slot_key(w.surface,[-85.5,3.5]):pole})
        for i in range(12):
            w.registry.owned["west-"+str(i)]=dict(project="bus-power",surface=w.surface,last=w.view["t"]-4000,
                name="electric-mining-drill",pos=[-310-i*3,146],status="no_power",electric_net=350)
        for x,net in [(-91.5,350),(-80.5,5)]:
            w.registry.owned[slot_key(w.surface,[x,3.5])]=dict(project=p["id"],surface=w.surface,
                last=w.view["t"]-1000,name=pole,pos=[x,3.5],electric_net=net)
        with patch.object(w,"fresh",return_value=True):
            step=restore_span(w)
            self.assertEqual((step.name,step.project),("walk_to",p["id"]))
            w.mem["failures"][step.key]={"tick":w.tick}
            # An alternate route is valid, but the same failed waypoint isn't.
            retry=restore_span(w)
            self.assertTrue(retry is None or retry.key!=step.key)
            w.mem["failures"].clear()
            w.frames["inv"]["main"]["slots"].clear()
            self.assertIsNone(restore_span(w))
            w.frames["inv"]["main"]["slots"]=[[1,pole,1]]
            w.registry.owned["west-1"]["status"]="working"
            self.assertIsNone(restore_span(w))

    def test_long_timber_trip_needs_independent_oil_outage_on_the_same_network(self):
        from faiThink.skills.grid_repair import restore_span
        w=self.w
        w.mem["power"]=dict(network=5)
        pole="small-electric-pole"
        w.frames["inv"]["main"]["slots"]=[[1,pole,2]]
        p=build(w,"bus-second-copper-plate",[part(pole,4.5,-6.5)],transport="belt")
        p.update(status="degraded",confirmed={slot_key(w.surface,[4.5,-6.5]):pole})
        install(w,"bus-power",pole,[.5,-6.5],991,electric_net=5)
        install(w,"bus-power",pole,[11.5,-6.5],992,electric_net=350)
        build(w,"bus-oil-5",[part("pump",-415,123.5)],transport="belt")
        self.bus["oil_segments"]=["bus-oil-5"]
        w.registry.refresh(w)
        for i in range(38):
            w.registry.owned["west-"+str(i)]=dict(project="bus-power",surface=w.surface,last=w.view["t"]-28000,
                name="electric-mining-drill",pos=[-310-i*3,146],status="no_power",electric_net=350)
        with patch.object(w,"fresh",return_value=True):
            self.assertIsNone(restore_span(w))
            pump=w.registry.owned["oil-5"]=dict(project="bus-oil-5",surface=w.surface,last=w.view["t"]-10422,
                name="pump",pos=[-415,123.5],status="no_power",electric_net=351)
            self.assertIsNone(restore_span(w))
            pump["electric_net"]=350
            self.assertEqual(restore_span(w).project,p["id"])
            w.registry.owned["west-0"].update(status="working",last=w.view["t"])
            self.assertIsNone(restore_span(w))
            w.registry.owned["west-0"].update(status="no_power",last=w.view["t"]-28000)
            pump["last"]=w.view["t"]-72000
            self.assertIsNone(restore_span(w))

    def test_repeat_plant_breach_needs_four_loaded_guns_but_one_during_grid_loss(self):
        from faiThink.plan.security import broken_battery
        w=self.w
        self.bus["station_guard"]=dict(pos=[3,2])
        w.local["breaches"]=[dict(pos=[2,1],lost=17,waves=3,tick=w.tick-30)]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",181]]
        rows=[part("gun-turret",3,i) for i in (2,4,6,8,10)]
        p=build(w,"guard-power",rows)
        p.update(confirmed={slot_key(w.surface,position(r)):r["item"] for r in rows},status="degraded")
        self.assertTrue(broken_battery(w))
        for i,row in enumerate(rows[:4]):
            gun=install(w,"guard-power","gun-turret",position(row),937+i,
                        ammo=[["firearm-magazine",12]])
            w.registry.refresh(w)
            if i==0:
                self.assertFalse(broken_battery(w))
                self.power["status"]="running"
            self.assertEqual(broken_battery(w),i<3)
        gun["ammo"]=[]
        w.registry.refresh(w)
        self.assertTrue(broken_battery(w))
        w.mem["shared"]=True
        self.assertFalse(broken_battery(w))

    def test_repair_preempts_routine_garrison_only_when_covered(self):
        w=self.w
        self.bus["station_guard"]=dict(pos=[3,2])
        self.assertEqual(power_priority(w),722)
        tower=install(w,"guard-power","gun-turret",[3,2],884,ammo=[["firearm-magazine",15]])
        w.registry.refresh(w)
        self.assertEqual(power_priority(w),724)
        tower["ammo"]=[]
        w.registry.refresh(w)
        self.assertEqual(power_priority(w),722)
