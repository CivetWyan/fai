"""Dedicated smelting and advance ore orders for the ground launch programme."""
from collections import Counter
from unittest import TestCase

from faiThink.io.faibuild import FaiBuild
from faiThink.plan.regional import metal_order, need_remote
from faiThink.planners.branches import design, tech_for
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board, build


class DedicatedMetals(TestCase):
    def setUp(self):
        self.w=w=board()
        w.frames["research"]["researched"]=["automation","automation-2","logistics","logistics-2",
            "fast-inserter","steel-processing","advanced-material-processing","electric-mining-drill"]
        self.bus=w.mem["factory_bus"]
        self.bus["stages"]["blue"]=[]
        w.mem["power"]=dict(network=7,capacity_kw=30000)

    def test_shortage_of_bricks_releases_one_survey_only_after_real_output(self):
        from unittest.mock import patch
        from faiThink.planners import furnace_start as f
        from faiThink.core.registry import position,slot_key
        w=self.w
        self.enterContext(patch.object(w,"fresh",return_value=True))
        w.mem["goal"]="auto"
        self.bus["oil_connected"]=w.tick
        rows=[part(f.FURNACE,i*3,4,section="steel-plate") for i in range(9)]
        site=build(w,f.SITE,rows,kind="belt-smelt",transport="belt",stage="regional-steel-plate")
        site.pop("installed")
        site.update(status="building",pole_audit={"retained":19})
        w.frames["inv"]["main"]["slots"]=[[1,"steel-plate",50],[2,"stone-brick",11]]
        self.assertIsNone(f.ahead(w))
        for i,r in enumerate(rows[:4]):
            pos=position(r)
            w.registry.installed(w.surface,dict(name=f.FURNACE,pos=pos,unit=30+i),site["id"],w.tick)
            w.registry.owned[slot_key(w.surface,pos)]["products_finished"]=1
        self.assertEqual(f.ahead(w),"electronic-circuit")
        self.assertEqual(site["status"],"building")
        w.frames["inv"]["main"]["slots"][1][-1]=40
        self.assertIsNone(f.ahead(w))
        w.frames["inv"]["main"]["slots"][1][-1]=11
        w.registry.owned.pop(slot_key(w.surface,pos))
        self.assertIsNone(f.ahead(w))

    def test_feed_from_the_first_furnace_without_waiting_for_the_whole_row(self):
        from unittest.mock import patch
        from faiThink.planners import furnace_start as f
        w=self.w
        self.enterContext(patch.object(w,"fresh",return_value=True))
        w.mem["goal"]="auto"
        w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",3]]
        stage="regional-steel-plate"
        site=build(w,f.SITE,[part(f.FURNACE,-19,-10)],kind="belt-smelt",transport="belt",stage=stage)
        site.pop("installed")
        site.update(status="building",pole_audit={"retained":19})
        name=f.SITE+"-link-main"
        link=build(w,name,[part("transport-belt",i+.5,3.5,"east",material="steel-plate") for i in range(3)],
                   stage=stage,transport="belt")
        link.pop("installed")
        link["status"]="planned"
        self.bus["stages"][stage]=[site["id"],name]
        orders=[site,link]
        self.assertIs(f.outlet(w,orders),link)
        link["parts"][0]["material"]="iron-plate"
        self.assertIsNone(f.outlet(w,orders))
        link["parts"][0]["material"]="steel-plate"
        w.me["pos"]=[-90,-10]
        self.assertIsNone(f.outlet(w,orders))
        poles=[part(f.POLE,i+.5,10.5) for i in range(17)]
        self.assertEqual(f.batch(w,site,poles+site["parts"]),poles[:8])
        self.assertEqual(f.batch(w,site,poles[8:]+site["parts"]),poles[8:16])

    def test_faibuild_steel_chain_keeps_both_furnace_products(self):
        tech=tech_for(self.w)+["advanced-material-processing"]
        work=design(FaiBuild(),tech,"steel-plate",90,["iron-ore","coal"],tier=2,extension=5)
        furnaces=[r for r in work.rows if r["item"]=="steel-furnace"]
        self.assertEqual(Counter(r["section"] for r in furnaces),{"iron-plate":12,"steel-plate":12})
        self.assertFalse(any(r.get("recipe") for r in furnaces))
        supply={q["item"]:q["feed_per_min"] for q in work.ports}
        self.assertEqual(supply["iron-ore"],450)
        self.assertEqual(supply["steel-plate"],90)
        self.assertGreater(supply["coal"],30)
        self.assertFalse(any(r["item"].endswith("-chest") for r in work.rows))

    def test_survey_keeps_a_distant_non_destructive_hit_but_yields_to_real_losses(self):
        from faiThink.plan.progress import survey_window,construction_priority
        from faiThink.planners.regional import MAX_AGE
        w=self.w
        w.mem["goal"]="auto"
        self.bus.update(oil_connected=w.tick,metal_crew=dict(started=w.tick-MAX_AGE))
        w.frames["inv"]["main"]["slots"]=[]
        distant=dict(pos=[300,0],tick=w.tick,lost=False)
        w.local["attacks"]=[distant]
        w.mem["under_attack"]=w.tick
        self.assertTrue(survey_window(w,self.bus))
        self.assertEqual(construction_priority(w,surveying=True),724)
        distant["lost"]=True
        self.assertFalse(survey_window(w,self.bus))
        self.assertLess(construction_priority(w,surveying=True),724)
        distant.update(lost=False,pos=[8,8])
        self.assertFalse(survey_window(w,self.bus))
        w.local["attacks"].clear()
        w.view["enemies"]=[["small-biter","unit",12,10]]
        self.assertFalse(survey_window(w,self.bus))
        w.view["enemies"].clear()
        self.bus["metal_crew"]["started"]=w.tick-2*MAX_AGE
        self.assertFalse(survey_window(w,self.bus))

    def test_reprice_only_unbuilt_poles_and_light_both_banks_before_requesting_24_furnaces(self):
        from faiThink.planners.nauvis_metals import furnace_line
        from faiThink.planners.bus_audit import audit
        from faiThink.planners.branches import foundation
        from faiThink.planners import furnace_start as f
        from faiThink.core.registry import position,slot_key
        w=self.w
        w.mem["goal"]="auto"
        b=furnace_line(FaiBuild(),tech_for(w)+["advanced-material-processing"],"steel-plate",450)
        support=[part("electric-mining-drill",-10.5,-4.5,"south",section="coal"),
                 part("electric-mining-drill",-10.5,.5,"north",section="iron-ore"),
                 *[part("transport-belt",x,y,"east") for x in (-10.5,-9.5) for y in (-2.5,-1.5)],
                 part(f.POLE,-8.5,-4.5),part(f.POLE,-8.5,.5),part(f.POLE,-4.5,.5)]
        build(w,"feed",support)
        q=build(w,f.SITE,b.rows,kind="belt-smelt",transport="belt",product="steel-plate")
        q.pop("installed")
        q.update(status="building",shopping={"steel-furnace":24})
        pole=next(r for r in q["parts"] if r["item"]==f.POLE)
        q["confirmed"]={slot_key(w.surface,position(pole)):f.POLE}
        self.assertIs(f.pending(w),q)
        f.reduce_order(w,q)
        self.assertIn(pole,q["parts"])
        self.assertLess(q["pole_audit"]["retained"],24)
        self.assertFalse(audit([foundation(w)])["issues"])
        self.assertEqual(len(q["parts"])+len(support),self.bus["count"])
        self.assertNotIn("shopping",q)
        links=f.batch(w,q,q["parts"])
        self.assertGreater(len(links),100)
        self.assertFalse({f.FURNACE,f.POLE}&{r["item"] for r in links})
        furnaces=[r for r in q["parts"] if r["item"]==f.FURNACE]
        order=f.batch(w,q,furnaces)
        self.assertEqual(Counter(r["section"] for r in order),{"iron-plate":2,"steel-plate":2})
        first=order[0]
        self.assertNotEqual(f.batch(w,q,[r for r in furnaces if r!=first])[0]["section"],first["section"])
        w.mem["shared"]=True
        self.assertIsNone(f.pending(w))

    def test_steel_shortage_starts_a_stone_line_before_red_circuits(self):
        from faiThink.plan.regional import bootstrap_steel,early_steel
        from faiThink.planners.nauvis_metals import furnace_line
        w=self.w
        w.mem["goal"]="auto"
        self.bus.update(oil_connected=w.tick)
        self.bus["stages"]["military-science-pack"]=[]
        w.frames["research"]["researched"].append("flamethrower")
        w.frames["inv"]["main"]["slots"]=[[1,"steel-plate",10]]
        build(w,"bus-chemical-science-pack",[part("transport-belt",12.5,1.5)],produced_tick=w.tick)
        build(w,"bus-steel-plate",[part("stone-furnace",5,i*3,section="steel-plate")
              for i in range(7)],kind="belt-smelt",product="steel-plate")
        self.assertTrue(early_steel(w))
        self.assertEqual(metal_order(w),"steel-plate")
        tech=tech_for(w)+["advanced-material-processing"]
        line=furnace_line(FaiBuild(),tech,"steel-plate",450,starter=bootstrap_steel(w))
        self.assertEqual(Counter(r["section"] for r in line.rows if r["item"]=="stone-furnace"),
                         {"iron-plate":12,"steel-plate":12})
        self.assertEqual(next(p["feed_per_min"] for p in line.ports if p["kind"]=="output"),45)
        self.assertFalse(any(r["item"]=="steel-furnace" or r["item"].endswith("-chest") for r in line.rows))
        w.frames["inv"]["main"]["slots"]=[[1,"steel-plate",100],[2,"steel-plate",44]]
        self.assertFalse(bootstrap_steel(w))
        self.assertIsNone(metal_order(w))
        self.bus["stages"]["regional-steel-plate"]=[]
        w.frames["inv"]["main"]["slots"]=[]
        self.assertFalse(early_steel(w))
        self.assertIsNone(metal_order(w))

    def test_capacity_trigger_never_orders_twice_or_during_a_brownout(self):
        w=self.w
        for item in ("steel-plate","copper-plate"):
            build(w,"bus-"+item,[part("stone-furnace",5,i*3,section=item) for i in range(7)],
                  kind="belt-smelt",product=item)
        self.assertIsNone(metal_order(w))
        self.bus["stages"].update({"advanced-circuit":[],"processing-unit":[]})
        self.assertEqual(metal_order(w),"steel-plate")
        self.bus["metal_retry"]={"steel-plate":w.tick+60}
        self.assertEqual(metal_order(w),"copper-plate")
        self.bus["stages"]["regional-copper-plate"]=[]
        self.assertIsNone(metal_order(w))
        self.bus["metal_retry"].clear()
        w.mem["power"]["capacity_kw"]=12600
        self.assertIsNone(metal_order(w))

    def test_fully_upgraded_furnaces_do_not_hide_a_depleted_bank(self):
        from unittest.mock import patch
        from faiThink.plan.regional import ore_limits
        w=self.w
        self.bus["stages"]["electronic-circuit"]=[]
        for i,prefix in enumerate(("bus-","bus-second-")):
            build(w,prefix+"iron-plate",[part("steel-furnace",5+i*3,j*3,section="iron-plate") for j in range(15)],
                  kind="belt-smelt",product="iron-plate")
        working=dict(status="working")
        dry=dict(status="no_minable_resources")
        full=dict(status="waiting_for_space_in_destination")
        banks=[[working]*6+[dry]*11,[full]*10+[working]*8]
        with patch("faiThink.plan.feed_repair.deposits",return_value=banks):
            self.assertEqual(ore_limits(w,"iron-plate"),{"bus-iron-plate":180,"bus-second-iron-plate":450})
            self.assertEqual(metal_order(w),"iron-plate")
            banks[0]=[working]*12
            self.assertIsNone(metal_order(w))
            banks[0]=[working]*6
            self.bus["stages"]["regional-iron-plate"]=[]
            self.assertIsNone(metal_order(w))

    def test_second_steel_line_needs_actual_foundation_belt_and_insufficient_supply(self):
        from faiThink.plan.regional import hull_smelter
        from faiThink.planners.industry_bus import FLOOR
        from faiThink.planners.nauvis_metals import HULL_STEEL
        w=self.w
        self.bus["stages"][FLOOR]=[]
        line=build(w,"bus-"+FLOOR,[part("assembling-machine-2",2,3,recipe=FLOOR)],
                   kind="belt-line",product=FLOOR,forecast_rate=18)
        steel=build(w,"bus-regional-steel-plate",[part("steel-furnace",5,i*3,section="steel-plate")
                    for i in range(12)],kind="belt-smelt",product="steel-plate")
        self.assertFalse(hull_smelter(w))
        steel["produced_tick"]=w.tick-30
        self.assertFalse(hull_smelter(w))
        build(w,"bus-"+FLOOR+"-take-steel-plate",[part("transport-belt",9,8,material="steel-plate")])
        self.assertTrue(hull_smelter(w))
        line["forecast_rate"]=4
        self.assertFalse(hull_smelter(w))
        line["forecast_rate"]=18
        self.bus["stages"][HULL_STEEL]=[]
        self.assertFalse(hull_smelter(w))

    def test_engine_production_moves_pipeline_ahead_of_idle_labs(self):
        from faiThink.plan.extensions import pipeline_ready
        from faiThink.tests.offline.test_long_run import install
        w=self.w
        pid="bus-chemical-science-pack"
        self.bus["stages"]["blue"]=[pid]
        build(w,pid,[part("assembling-machine-2",5.5,1.5,recipe="engine-unit")])
        row=install(w,pid,"assembling-machine-2",[5.5,1.5],82,recipe="engine-unit",products_finished=0)
        w.registry.refresh(w)
        self.assertFalse(pipeline_ready(w))
        row["products_finished"]=3
        w.registry.refresh(w)
        self.assertTrue(pipeline_ready(w))
        self.bus["oil_connected"]=w.tick
        self.assertFalse(pipeline_ready(w))

    def test_short_order_can_use_plates_instead_of_crossing_the_map(self):
        from faiThink.skills.base import walk
        from faiThink.skills.logistics_self import local_batch
        w=self.w
        pid="bus-steel"
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",100]]
        trip=walk(w,[110,20],"取料",project=pid,detour=False)
        action=local_batch(w,pid,"transport-belt",9,trip)
        self.assertEqual(action.args["count"],5)
        self.assertIsNone(local_batch(w,pid,"transport-belt",44,trip))
        w.frames["research"]["researched"]=[*w.done,"electronics"]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",67],[2,"electronic-circuit",7],[3,"iron-gear-wheel",12]]
        trip.expect["pos"]=list(w.pos)
        trip.expect["destination"]=[w.pos[0]+90,w.pos[1]]
        self.assertEqual(local_batch(w,pid,"inserter",6,trip).args["count"],6)
        self.assertIsNone(local_batch(w,pid,"inserter",8,trip))
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",26]]
        self.assertIsNone(local_batch(w,pid,"transport-belt",9,trip))

    def test_full_downstream_bank_defers_an_optional_scan_until_there_is_demand(self):
        from unittest.mock import patch
        w=self.w
        self.bus["oil_connected"]=w.tick
        build(w,"mine",[part("electric-mining-drill",.5,.5)])
        build(w,"bus-chemical-science-pack",[part("assembling-machine-2",5.5,3.5)],produced_tick=w.tick)
        pid="bus-second-copper-plate"
        build(w,pid,[part("stone-furnace",10,10)],transport="belt")
        rows=[[dict(pos=[120+3*i,150],status=status,project="mine",last=w.tick)
               for i in range(n)] for n,status in ((4,"working"),(3,"waiting_for_space_in_destination"))]
        for i in range(5):
            w.registry.owned[str(i)]=dict(surface=w.surface,project=pid,name="stone-furnace",
                                         last=w.tick,status="full_output")
        def choice():
            return need_remote(w,"copper-ore",rows)
        self.assertIsNone(choice())
        with patch("faiThink.plan.regional.horizon",return_value=14):
            self.assertEqual(choice(),1)
        rows[1][0]["last"]-=10800
        self.assertEqual(choice(),1)
        rows[1][0]["last"]=w.tick
        for e in rows[1][:2]:
            e["status"]="working"
        self.assertIsNone(choice())
        for e in w.registry.owned.values():
            e["status"]="no_ingredients"
        self.assertEqual(choice(),1)

    def test_in_progress_ore_survey_has_a_bounded_window_of_its_own(self):
        from faiThink.plan.progress import survey_window
        from faiThink.planners.regional import MAX_AGE
        w=self.w
        w.mem["goal"]="auto"
        w.frames["inv"]["main"]["slots"]=[]
        self.bus.update(oil_connected=w.tick,mine_crew=dict(started=w.tick-120))
        self.assertFalse(survey_window(w,self.bus))
        self.assertTrue(survey_window(w,self.bus,mining=True))
        w.frames["inv"]["main"]["slots"]=[[1,"gun-turret",3]]
        self.assertTrue(survey_window(w,self.bus,mining=True))
        w.local["staging_raid"]=dict(target=[120,30])
        self.assertFalse(survey_window(w,self.bus,mining=True))
        w.local.pop("staging_raid")
        w.view["enemies"]=[["medium-biter","unit",15,12]]
        self.assertFalse(survey_window(w,self.bus,mining=True))
        w.view["enemies"]=[]
        self.bus["mine_crew"]["started"]=w.tick-MAX_AGE
        self.assertTrue(survey_window(w,self.bus,mining=True))
        self.bus["mine_crew"]["started"]=w.tick-2*MAX_AGE
        self.assertFalse(survey_window(w,self.bus,mining=True))

    def test_fewer_tiles_can_cost_more_than_a_plain_belt_detour(self):
        from faiThink.planners.bus_blocks import Block
        from faiThink.planners.industry_bus import route_cost
        def price(item,n):
            block=Block("feed",[part(item,i+.5,1.5) for i in range(n)])
            return route_cost([block],self.w.done)
        self.assertGreater(price("fast-underground-belt",2),price("transport-belt",24))
        self.assertLess(price("underground-belt",2),price("transport-belt",24))

    def test_new_iron_feed_enters_before_the_circuit_arm_never_after_it(self):
        from faiThink.planners.bus_audit import supply_lanes
        types=["transport-belt","inserter","transport-belt","underground-belt",
               "underground-belt","splitter","transport-belt","inserter","transport-belt"]
        graph={0:{1},1:{2},2:{3},3:{4},4:{5},5:{6,2},6:{7,8}}
        self.assertEqual(supply_lanes(graph,types,{7}),{2,3,4,5,6})
        self.assertFalse(supply_lanes(graph,types,set()))

    def test_metal_lane_does_not_follow_a_second_inserter_or_inactive_furnace(self):
        from faiThink.planners.bus_audit import furnace_outputs
        types=["furnace","inserter","transport-belt","underground-belt","underground-belt",
               "splitter","transport-belt","inserter","transport-belt","furnace","inserter","transport-belt"]
        graph={i:{i+1} for i in range(11) if i!=8}
        graph[5].add(2)
        self.assertEqual(furnace_outputs(graph,types,{0}),{2,3,4,5,6})
        self.assertEqual(furnace_outputs(graph,types,{9}),{11})

    def test_bulk_metal_uses_the_main_line_with_a_fallback_for_boxed_in_sites(self):
        from faiThink.planners.industry_bus import metal_sources
        points=[(4,1),(20,8)]
        for metal in ("iron-plate","copper-plate","steel-plate"):
            self.assertEqual(metal_sources(metal,points,{(20,8)},150,0),[(20,8)])
            self.assertEqual(metal_sources(metal,points,{(20,8)},150,4),points)
            self.assertEqual(metal_sources(metal,points,set(),150,0),points)
            self.assertEqual(metal_sources(metal,points,{(20,8)},4,0),points)
        self.assertEqual(metal_sources("plastic-bar",points,{(20,8)},144,0),points)

    def test_legacy_belt_supplied_before_the_last_drill_stops(self):
        w=self.w
        p=build(w,"mine",[part("electric-mining-drill",.5,.5)])
        rows=[[dict(pos=[120+3*i,150],status="working",project="mine")
               for i in range(n)] for n in (8,4)]
        self.assertIsNone(need_remote(w,"iron-ore",rows))
        self.bus["oil_connected"]=w.tick
        self.assertIsNone(need_remote(w,"iron-ore",rows))
        build(w,"bus-chemical-science-pack",[part("assembling-machine-2",5.5,3.5)],produced_tick=w.tick)
        self.assertEqual(need_remote(w,"iron-ore",rows),1)
        for r in rows[0]:
            r["status"]="waiting_for_space_in_destination"
        self.assertIsNone(need_remote(w,"iron-ore",rows))
        p["regional_mine"]=[122,154]
        for r in rows[0]:
            r["status"]="working"
        self.assertIsNone(need_remote(w,"iron-ore",rows))
