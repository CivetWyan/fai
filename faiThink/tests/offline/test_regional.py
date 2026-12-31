"""Long-haul power and ore corridors share the same observed field rules."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from faiThink.io.faibuild import FaiBuild
from faiThink.plan.regional import corridor, deposits, survey_fields
from faiThink.planners.branches import foundation
from faiThink.planners.bus_audit import audit
from faiThink.planners.regional import corridor_area, MAX_AGE
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board, build


class Regional(TestCase):
    def test_duplicate_plant_needs_sustained_brownout_and_running_previous_set(self):
        from faiThink.plan.regional import next_station
        from faiThink.tests.offline.test_long_run import install
        w=board()
        w.mem["power"]=dict(network=5,capacity_kw=30600,load_kw=41000)
        bus=w.mem["factory_bus"]
        self.assertEqual(next_station(w),"regional-station")
        plant=build(w,"bus-regional-station",[part("steam-engine",6.5,4.5)],kind="belt-power",
                    produced_tick=w.tick-4200)
        bus["stages"]["regional-station"]=[plant["id"]]
        for i in range(5):
            install(w,plant["id"],"inserter",[2.5+i,.5],100+i,status="low_power",electric_net=5)
        engine=install(w,plant["id"],"steam-engine",[6.5,4.5],111,status="working",electric_net=5)
        w.registry.refresh(w)
        self.assertIsNone(next_station(w))
        bus["low_power_since"]=w.tick-1250
        self.assertEqual(next_station(w),"regional-station-2")
        engine["status"]="no_input_fluid"
        w.registry.refresh(w)
        self.assertIsNone(next_station(w))
        w.mem["power"]["load_kw"]=12000
        self.assertIsNone(next_station(w))
        self.assertNotIn("low_power_since",bus)
        bus["regional_crew"]=dict(key="regional-station-2")
        self.assertEqual(next_station(w),"regional-station-2")

    def test_remaining_ore_never_counts_shared_tiles_twice(self):
        from faiThink.plan.regional import horizon,need_remote
        w=board()
        w.mem["factory_bus"]["stages"]["blue"]=[]
        build(w,"mine",[part("electric-mining-drill",.5,.5)])
        rows=[[dict(pos=[x,.5],status="working",project="mine") for x in (.5,3.5)]]
        w.view["resources"]=[dict(name="iron-ore",count=1,tiles=[[2,0,600]])]
        self.assertEqual(horizon(w,"iron-ore",rows),10)
        self.assertEqual(need_remote(w,"iron-ore",rows),0)
        w.view["resources"][0]["count"]=2
        self.assertIsNone(horizon(w,"iron-ore",rows))
        self.assertIsNone(need_remote(w,"iron-ore",rows))
        for r in rows[0]:
            r["status"]="waiting_for_space_in_destination"
        w.view["resources"][0]["count"]=1
        self.assertIsNone(need_remote(w,"iron-ore",rows))

    def test_multiple_hits_on_the_ore_branch_call_for_a_first_gun_only(self):
        from faiThink.plan.security import hold_sector
        from faiThink.tests.offline.test_long_run import install
        w=board()
        w.frames["research"]["researched"]=["gun-turret"]
        w.frames["inv"]["main"]["slots"]=[[1,"gun-turret",1],[2,"firearm-magazine",20]]
        build(w,"bus-power",[part("steam-engine",4.5,7.5)],produced_tick=1)
        install(w,"bus-power","steam-engine",[4.5,7.5],56,electric_net=3)
        incident=dict(tick=w.tick-100,pos=[4.5,7.5],lost=4,hits=12,waves=2)
        w.local["breaches"]=[incident]
        self.assertIsNone(hold_sector(w,emergency=True))
        incident["waves"]=3
        self.assertEqual(hold_sector(w,emergency=True).args["item"],"gun-turret")
        install(w,"guard-old","gun-turret",[12,-1],57,ammo=[["firearm-magazine",24]])
        w.registry.refresh(w)
        self.assertIsNone(hold_sector(w,emergency=True))

    def test_laser_support_requires_backups_and_an_observed_grid(self):
        from faiThink.plan import laser
        from faiThink.tests.offline.test_long_run import install
        from faiThink.core.registry import position
        w=board()
        q=[35.5,-8.5]
        w.local["breaches"]=[dict(lost=6,waves=3,tick=w.tick-50,pos=q)]
        w.mem["power"]=dict(network=5,capacity_kw=30000)
        self.assertFalse(list(laser.targets(w)))
        install(w,"gun","gun-turret",[38,-10],45,ammo=[["firearm-magazine",20]])
        w.registry.refresh(w)
        self.assertEqual(list(laser.targets(w)),[q])
        self.assertIsNone(laser.layout(w,q))
        install(w,"pole","small-electric-pole",[15.5,-5.5],46,electric_net=5)
        w.registry.refresh(w)
        rows=laser.layout(w,q)
        self.assertEqual(rows[-1]["item"],laser.LASER)
        self.assertGreater(len(rows),1)
        anchor=position(rows[-1])
        p=w.registry.register("laser-post-1",w.surface,w.tick,"laser-post",rows,anchor=anchor)
        p["status"]="installed"
        laser.service(w,p)
        self.assertNotEqual(p["status"],"running")
        row=install(w,p["id"],laser.LASER,anchor,47,electric_net=5,status="low_power")
        w.registry.refresh(w)
        laser.service(w,p)
        self.assertNotEqual(p["status"],"running")
        row["status"]="working"
        w.registry.refresh(w)
        laser.service(w,p)
        self.assertEqual(p["status"],"running")

    def test_laser_stock_and_priority_follow_a_powered_defended_breach(self):
        from faiThink.plan import laser
        from faiThink.tests.offline.test_long_run import install
        w=board()
        w.mem.update(goal="auto",power=dict(network=5,capacity_kw=30600))
        w.mem["factory_bus"]["oil_connected"]=w.tick
        w.frames["research"]["researched"]=[laser.LASER]
        bag=w.frames["inv"]["main"]
        bag.update(free=38,slots=[[1,"steel-plate",50],[2,"electronic-circuit",40],[3,"battery",1]])
        q=[35.5,-8.5]
        w.local["breaches"]=[dict(lost=16,waves=4,tick=w.tick-50,pos=q)]
        pos=[7.5,7.5]
        pid="bus-pickup-battery"
        build(w,pid,[part("iron-chest",*pos)],transport="belt",bins={"battery":dict(pos=pos,limit=2)})
        box=install(w,pid,"iron-chest",pos,32,type="container",usable_slots=2,items=[["battery",45]])
        self.assertIsNone(laser.carry(w))
        install(w,"gun","gun-turret",[38,-10],45,ammo=[["firearm-magazine",20]])
        w.registry.refresh(w)
        self.assertIsNone(laser.carry(w,outpost=[-340,150]))
        self.assertEqual(laser.carry(w,outpost=q).args["count"],23)
        self.assertEqual(laser.priority(w),715)
        box["usable_slots"]=40
        self.assertIsNone(laser.carry(w))
        bag["slots"][-1][2]=24
        self.assertEqual(laser.priority(w),725)
        self.assertIsNone(laser.carry(w))
        w.view["enemies"]=[["small-biter","unit",7,8]]
        self.assertEqual(laser.priority(w),715)
        w.view["enemies"]=[]
        w.mem["power"]["capacity_kw"]=12000
        self.assertEqual(laser.priority(w),715)

    def test_last_pole_after_tower_installation_does_not_require_another_laser(self):
        from faiThink.plan import laser
        from faiThink.tests.offline.test_long_run import install
        w=board()
        w.mem.update(goal="auto",power=dict(network=5,capacity_kw=30600))
        w.mem["factory_bus"]["oil_connected"]=w.tick
        w.frames["research"]["researched"]=[laser.LASER]
        w.frames["inv"]["main"].update(free=38,slots=[[1,"small-electric-pole",1]])
        pole=part("small-electric-pole",4.5,2.5)
        p=build(w,"laser-post-1",[pole,part(laser.LASER,5,5)],kind="laser-post",anchor=[5,5],
                last_build=w.tick-20000)
        p["status"]="building"
        install(w,p["id"],laser.LASER,[5,5],680,status="no_power")
        self.assertTrue(laser.paid_connection(w,p))
        step=laser.reinforce(w)
        self.assertEqual((step.name,step.args["item"]),("place","small-electric-pole"))
        self.assertNotIn("check_after",p)
        w.frames["inv"]["main"]["slots"]=[]
        self.assertFalse(laser.paid_connection(w,p))

    def test_paid_laser_can_shield_the_local_mine_before_returning_to_a_prepared_site(self):
        from faiThink.plan import laser
        from faiThink.tests.offline.test_long_run import install
        w=board()
        w.mem.update(goal="auto",power=dict(network=5,capacity_kw=30600))
        w.mem["factory_bus"]["oil_connected"]=w.tick
        w.frames["research"]["researched"]=[laser.LASER]
        w.local.update(base=[330,0],breaches=[dict(lost=12,waves=3,tick=w.tick-20,pos=[12,0])])
        w.frames["inv"]["main"].update(free=23,slots=[[1,laser.LASER,1]])
        install(w,"gun","gun-turret",[14,4],45,ammo=[["firearm-magazine",20]])
        install(w,"pole","small-electric-pole",[18.5,1.5],46,electric_net=5)
        w.registry.refresh(w)
        pid="laser-post-1"
        w.registry.register(pid,w.surface,w.tick,"laser-post",[part(laser.LASER,250,12)],anchor=[250,12])
        build(w,"bus-pickup-battery",[part("iron-chest",60.5,60.5)],kind="pickup",transport="belt")
        self.assertTrue(laser.nearby_emergency(w))
        self.assertEqual(laser.priority(w),725)
        step=laser.reinforce(w)
        self.assertEqual(step.project,"laser-post-2")
        self.assertEqual(laser.posts_near_first(w)[0]["id"],"laser-post-2")
        self.assertEqual(laser.reinforce(w).project,"laser-post-2")
        self.assertEqual(w.registry.projects[pid]["status"],"building")

    def test_remote_dispatch_uses_stocked_ammunition_only_in_the_base(self):
        from faiThink.skills.district import field_ammo
        from faiThink.tests.offline.test_long_run import install
        from faiThink.skills.military import AP
        w=board()
        w.frames["inv"]["main"].update(free=45,slots=[])
        w.frames["inv"]["ammo"]["slots"]=[]
        w.frames["research"]["researched"]=["military"]
        pid="bus-pickup-"+AP
        build(w,pid,[part("wooden-chest",10.5,4.5)],kind="pickup",transport="belt",bins={AP:dict(pos=[10.5,4.5])})
        install(w,pid,"wooden-chest",[10.5,4.5],614,items=[[AP,85]])
        w.registry.refresh(w)
        project=dict(id="bus-mine-regional-station-coal")
        step=field_ammo(w,project)
        self.assertEqual((step.name,step.args["count"]),("take",85))
        w.frames["inv"]["main"]["slots"]=[[1,AP,55]]
        self.assertIsNone(field_ammo(w,project))
        w.frames["inv"]["main"]["slots"]=[]
        w.local["base"]=[20,-160]
        self.assertIsNone(field_ammo(w,project))

    def test_station_dispatch_includes_separate_coal_link_and_only_one_shopping_trip(self):
        from faiThink.skills.district import mining_kit,station_order
        w=board()
        w.frames["inv"]["main"].update(free=45,slots=[[1,"small-electric-pole",16]])
        stage="regional-station-2"
        grid=w.registry.register("grid",w.surface,w.tick,"district",[part("small-electric-pole",.5,.5)],stage=stage)
        link=w.registry.register("link",w.surface,w.tick,"district",
                                 [part("transport-belt",i+.5,2.5) for i in range(109)],stage=stage)
        link["status"]="planned"
        w.mem["factory_bus"]["stages"][stage]=["grid","link"]
        with patch("faiThink.skills.district.fetch") as take:
            self.assertIs(mining_kit(w,grid,grid["parts"]),take.return_value)
            self.assertEqual(take.call_args.args[1],"transport-belt")
            self.assertEqual(take.call_args.kwargs["count"],109)
            w.frames["inv"]["main"]["slots"]+=[[2,"transport-belt",100],[3,"transport-belt",9]]
            self.assertIsNone(mining_kit(w,grid,grid["parts"]))
            grid.update(status="installed",installed=w.tick)
            link["status"]="building"
            self.assertEqual(station_order(w,link,link["parts"][90:]),link["parts"][90:])
            w.frames["inv"]["main"]["slots"]=[]
            mining_kit(w,link,link["parts"])
            take.assert_called_once()
            self.assertEqual(link["field_departure"],w.tick)
            link["shopping"]={"transport-belt":8}
            w.local["base"]=list(w.pos)
            w.status["server_tick"]=w.tick+36001
            self.assertIs(mining_kit(w,link,link["parts"]),take.return_value)
            self.assertNotIn("shopping",link)
            self.assertEqual(link["loading_since"],w.tick)
            self.assertEqual(take.call_count,2)
            self.assertEqual(take.call_args.kwargs["count"],109)

    def test_completed_remote_post_does_not_request_an_impossible_inspection(self):
        from faiThink.planners.defense import cover
        w=board()
        key="guard-sector-82-228"
        p=build(w,key,[part("gun-turret",82,233)],kind="defense",anchor=[82.5,228.5])
        self.assertIsNone(cover(w,key,[82.5,221.5],0,1,1,radius=11))
        self.assertEqual(cover(w,key,[82.5,221.5],0,1,2,radius=11).name,"walk_to")

    def test_paid_remote_repair_before_returning_to_the_other_iron_supply(self):
        from faiThink.plan.district import emergency_supply
        w=board()
        w.local["base"]=[-180,0]
        build(w,"bus-power",[part("boiler",4.5,2.5)],produced_tick=w.tick-500)
        remote=build(w,"bus-mine-ore",[part("transport-belt",200.5,3.5)],kind="belt-mine",
                     reserve_ore="iron-ore",transport="belt",label="iron")
        here=build(w,"bus-mine-regional-station-coal",[part("transport-belt",5.5,3.5)],
                   kind="belt-mine",transport="belt",label="coal")
        remote["status"]=here["status"]="degraded"
        w.frames["inv"]["main"].update(free=30,slots=[[1,"transport-belt",2]])
        self.assertEqual(emergency_supply(w).project,here["id"])
        here["status"]="installed"
        self.assertEqual(emergency_supply(w).project,remote["id"])

    def test_distant_drills_take_the_belt_order_and_pay_for_underground_pairs(self):
        from faiThink.skills.district import mining_kit
        from unittest.mock import Mock
        w=board()
        w.frames["inv"]["main"].update(free=45,slots=[])
        w.frames["research"]["researched"]=["logistics"]
        p=dict(id="bus-reserve-iron-ore-2",regional_mine=[-350,160])
        parts=[part("transport-belt",i+.5,.5) for i in range(240)]
        parts+= [part("underground-belt",i+.5,4.5) for i in range(2)]
        step=Mock()
        with patch("faiThink.skills.district.fetch",return_value=step) as take:
            self.assertIs(mining_kit(w,p,parts),step)
            self.assertEqual(take.call_args.args[1],"transport-belt")
            self.assertEqual(take.call_args.kwargs["count"],245)
            w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",100],
                  [2,"transport-belt",100],[3,"transport-belt",45],[4,"iron-plate",10]]
            action=mining_kit(w,p,parts)
            self.assertEqual(action.args["recipe"],"underground-belt")
            self.assertEqual(action.args["count"],1)
            self.assertIn("field_departure",p)

    def test_power_the_new_remote_drills_before_backtracking_for_a_short_gap(self):
        from faiThink.skills.district import finish_mine_grid
        from faiThink.tests.offline.test_science_stall import install
        w=board()
        w.mem["goal"]="auto"
        w.me["pos"]=[100,-130]
        w.frames["research"]["researched"]=["electronics"]
        w.view["origin"]=[32,-192]
        w.frames["inv"]["main"]["slots"]=[[1,"wood",1],[2,"copper-plate",5]]
        rows=[part("small-electric-pole",x+.5,-126.5) for x in (100,103)]
        rows.append(part("transport-belt",-61.5,-34.5))
        p=build(w,"bus-reserve-stone-2",rows,kind="belt-mine",reserve_ore="stone",regional_mine=[100,-130])
        p.pop("installed")
        e=install(w,p["id"],"electric-mining-drill",[104.5,-130.5],70,status="no_power")
        job=finish_mine_grid(w,p,rows,[rows[-1]])
        self.assertEqual((job.args["recipe"],job.args["count"]),("small-electric-pole",1))
        self.assertIsNone(finish_mine_grid(w,p,rows,rows[:1]))
        self.assertIsNone(finish_mine_grid(w,p,rows[:-1],[]))
        e["status"]="working"
        w.registry.refresh(w)
        self.assertIsNone(finish_mine_grid(w,p,rows,[rows[-1]]))

    def test_separated_silo_feeds_have_a_common_survey(self):
        from faiThink.plan.regional import silo_trip
        from faiThink.planners.regional import silo_ports
        from faiThink.planners.industry_bus import CPU,FUEL,LDS
        w=board()
        ends=w.mem["factory_bus"]["spares"]=[
            dict(item=item,block=item,kind="output",feed_from=pos) for item,pos in
            ((CPU,[-41.5,83.5]),(LDS,[64.5,54.5]),(FUEL,[-94.5,143.5]))]
        self.assertEqual(silo_ports(w),ends)
        for i in range(3):
            route=silo_trip(ends,[15,0],i)
            self.assertGreater(len(route),1)
            for end in ends:
                self.assertTrue(any(max(abs(x-y) for x,y in zip(end["feed_from"],q))<78
                                for q in route))
        ends[0]["block"]="extra"
        self.assertIsNone(silo_ports(w))

    def test_lab_trip_combines_occupied_launch_belts_and_reserved_outlets(self):
        from faiThink.plan.regional import laboratory_trip
        from faiThink.planners.industry_bus import YELLOW,FRAME,CPU,LDS
        from faiThink.planners.regional import laboratory
        w=board()
        w.mem["factory_bus"]["spares"]=[
            dict(item=YELLOW,kind="input",block="chemical-labs",feed_from=[-7.5,73.5]),
            dict(item=FRAME,kind="output",block=FRAME,feed_from=[66.5,94.5])]
        for item,point in ((CPU,(-50.5,-63.5)),(LDS,(-89.5,26.5))):
            build(w,"bus-"+item,[part("transport-belt",*point,material=item)])
        for cursor in range(3):
            trip=laboratory_trip(w,YELLOW,[0,0],cursor)
            self.assertGreater(len(trip),1)
            for x,y in ((-7,74),(66,95),(-51,-64),(-90,26)):
                self.assertTrue(any(max(abs(x-a),abs(y-b))<78 for a,b in trip))
        w.mem["factory_bus"]["spares"].pop(0)
        self.assertIsNone(laboratory_trip(w,YELLOW,[0,0]))
        with self.assertRaisesRegex(ValueError,"黄瓶"):
            laboratory(w,[],"rocket-silo")

    def test_connected_field_only_prepares_unoccupied_wells(self):
        from faiThink.plan.petroleum import expansion_order
        w=board()
        bus=w.mem["factory_bus"]
        bus["stages"]["advanced-circuit"]=[]
        port=[-559.5,160.5]
        w.local["resources"]["crude-oil"]={"known":dict(pos=port,count=10)}
        p=w.registry.register("well-1",w.surface,w.tick,"well",[part("pumpjack",*port)],drill=port,
                              wells=[port,[-550,152],[-548,162]],forecast=dict(horizon_per_min=3940))
        p.update(status="running")
        self.assertIsNone(expansion_order(w))
        bus["oil_connected"]=w.tick-1000
        order=expansion_order(w)
        self.assertEqual(order["demand"],5260)
        self.assertEqual(order["kit"]["pumpjack"],7)
        p["forecast"]["horizon_per_min"]=9200
        self.assertEqual(expansion_order(w)["kit"]["pumpjack"],7)
        w.local["resources"]["crude-oil"]["known"]["count"]=4
        self.assertEqual(expansion_order(w)["kit"]["pumpjack"],1)
        w.local["resources"]["crude-oil"]["known"]["count"]=3
        self.assertIsNone(expansion_order(w))

    def test_coal_field_uses_an_overlapping_return_survey(self):
        w=board()
        source=[41.5,47.5]
        target=[89.5,223.5]
        w.local["resources"]["coal"]={
            "near":dict(pos=[4,0],amount=800000,count=90),
            "far":dict(pos=target,amount=1285000,count=266)}
        self.assertEqual(deposits(w,"coal",[source],200000),[(target,source)])
        points=corridor(target,source)
        self.assertEqual(points,[(80,176),(80,112)])
        points=corridor([-350,164],[27,-10])
        self.assertGreater(len(points),2)
        for a,b in zip(points,points[1:]):
            self.assertLessEqual(max(abs(x-y) for x,y in zip(a,b)),96)
        w.local["nests"]={"danger":dict(pos=[72,136])}
        self.assertEqual(deposits(w,"coal",[source],200000),[])

    def test_ore_trip_detours_around_nest_and_recent_death(self):
        from faiThink.planners.field_path import clearance
        w=board()
        w.me["pos"]=[74.5,61.5]
        w.local["explored"]=[[i,j] for i in range(-2,12) for j in range(-8,6)]
        w.local["nests"]={"east":dict(pos=[147.5,40.5])}
        w.local["dangers"]=[dict(pos=[99.34,26.63],tick=w.tick-600)]
        target=[240,-112]
        _,step=survey_fields(w,"test",[target],"矿区")
        self.assertEqual(step.expect["destination"],target)
        self.assertGreater(clearance(w.pos,step.expect["pos"],[99,27]),36)
        self.assertGreater(clearance(w.pos,step.expect["pos"],[147,40]),65)

    def test_worker_leaves_a_massed_swarm_before_contact(self):
        from faiThink.reflex.reflex import exposed_to_swarm
        w=board()
        w.me["pos"]=[93.56,21.66]
        w.view["origin"]=[0,-64]
        w.view["enemies"]=[["small-spitter","unit",124.+i*.15,19.+i%6] for i in range(24)]
        move=exposed_to_swarm(w)
        self.assertEqual(move.project,"reflex")
        self.assertLess(move.expect["pos"][0],80)
        w.view["enemies"]=w.view["enemies"][:3]
        self.assertIsNone(exposed_to_swarm(w))

    def test_other_job_must_not_reverse_a_worker_retreat(self):
        from faiThink.reflex.reflex import exposed_to_swarm,returns_to_swarm
        from faiThink.skills.base import walk
        w=board()
        w.me["pos"]=[87,24]
        w.view["origin"]=[0,-64]
        w.view["enemies"]=[["medium-biter","unit",127.+i*.15,19.+i%6] for i in range(24)]
        self.assertIsNotNone(exposed_to_swarm(w))
        w.me["pos"]=[68,10]
        for project in ("bus-space-platform-foundation","robot-rebuild","repair"):
            blocked=walk(w,[88.5,27.5],"核对电杆",project=project)
            self.assertTrue(returns_to_swarm(w,blocked))
        self.assertFalse(returns_to_swarm(w,walk(w,[42,40],"补货",project="factory")))
        w.view["enemies"]=[]
        self.assertTrue(returns_to_swarm(w,blocked))
        w.local["swarm_front"]["tick"]-=2800
        self.assertFalse(returns_to_swarm(w,blocked))

    def test_outdated_transient_view_is_revisited(self):
        w=board()
        points=[(16,16),(112,16)]
        with patch.object(w,"fresh",return_value=True):
            seen,step=survey_fields(w,"coal",points,"煤田")
            self.assertIsNone(seen)
            self.assertEqual(step.name,"walk_to")
            self.assertEqual(len(next(iter(w.field_scans.values()))),1)
            w.me["pos"]=[110,14]
            w.view["t"]=w.tick-MAX_AGE-1
            seen,step=survey_fields(w,"coal",points,"煤田")
            self.assertIsNone(seen)
            self.assertLess(step.expect["pos"][0],w.pos[0])

    def test_merged_terrain_honours_old_plans_and_stale_or_partial_frames(self):
        w=board()
        w.view.pop("resource_grid",None)
        build(w,"planned",[part("small-electric-pole",.5,3.5)])
        view=dict(deepcopy(w.view),origin=[16,-80],t=w.tick-300)
        fb=FaiBuild()
        _,land=corridor_area(w,fb,[view])
        self.assertNotIn((0,3),land)
        self.assertIn((130,3),land)
        self.assertIn((-30,3),land)
        for invalid in (dict(view,t=w.tick-MAX_AGE-1),dict(view,entities_total=3),dict(view,surface="fulgora")):
            with self.assertRaises(ValueError):
                corridor_area(w,fb,[invalid])

    def test_pumpjack_needs_power_and_its_relay_is_part_of_the_grid(self):
        w=board()
        pole="small-electric-pole"
        build(w,"bus-grid",[part(pole,.5,.5)])
        w.registry.register("well-1-relay-1",w.surface,w.tick,"relay",[part(pole,7.5,.5)])
        w.registry.register("well-1",w.surface,w.tick,"well",
                            [part(pole,14.5,.5),part("pumpjack",14.5,3.5)])
        build(w,"bus-oil-1",[part(pole,21.5,.5),part("pump",21.5,2,"south")])
        w.mem["factory_bus"]["oil_segments"]=["bus-oil-1"]
        block=foundation(w)
        self.assertFalse(audit([block])["issues"])
        self.assertEqual(len(w.mem["factory_bus"]["jobs"]),2)
        w.registry.projects["well-1-relay-1"]["status"]="abandoned"
        self.assertTrue(audit([foundation(w)])["issues"])
