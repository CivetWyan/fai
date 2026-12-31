"""Depletion, blocked interactions and brownouts found during the long Nauvis runs."""
import sys
import unittest
from unittest.mock import Mock, patch

from faiThink.config import CLIENT
from faiThink.core.registry import position
from faiThink.plan import district, extensions, feed_repair as feed
from faiThink.skills import military
from faiThink.skills.base import part, walk
from faiThink.skills.district import construct
from faiThink.skills.gather import gather
from faiThink.tests.offline.helpers import world
from faiThink.tests.offline.test_defense import base, tower
from faiThink.tests.offline.test_science_stall import install


def board():
    w = world()
    w.view.update(grid=["."*160 for i in range(160)], origin=[-80,-80], entities=[], entities_total=0,
                  trees=[], rocks=[], enemies=[], resources=[], fluid_grid=["."*160 for i in range(160)])
    w.by_pos.clear()
    w.me.update(pos=[.5,.5])
    w.local.update(nests={}, dangers=[], base=[0,0],lake_cells=[])
    w.mem["factory_bus"] = dict(jobs=[], surface=w.surface, count=0, lanes=[], stages=dict(second=[]))
    w.mem["finished"] = ["M1.7","M2.1","M2.2"]
    return w


def build(w, pid, parts, kind="district", **kw):
    p = w.registry.register(pid, w.surface, w.tick, kind, parts, **kw)
    p.update(status="running", installed=w.tick-60)
    bus = w.mem["factory_bus"]
    bus["jobs"].append(pid)
    bus["count"] += len(parts)
    return p


class Recovery(unittest.TestCase):
    def test_interrupted_last_placement_does_not_renew_an_emergency_forever(self):
        w=board()
        bus=w.mem["factory_bus"]
        bus["stages"]["blue"]=[]
        for i in range(7):
            pos=[i+.5,4.5]
            key=f"bus-finished-repair-{i}"
            p=build(w,key,[part("transport-belt",*pos)],transport="belt")
            p.update(status="building",shopping={"transport-belt":1})
            install(w,key,"transport-belt",pos,8080+i,dir=0,type="transport-belt")
        self.assertFalse(district.mass_damage(w))
        row=w.at(pos,"transport-belt")
        row["dir"]=4
        district.close_repair(w,p)
        self.assertEqual(p["status"],"building")
        row["dir"]=0
        district.close_repair(w,p)
        self.assertEqual(p["status"],"installed")
        self.assertNotIn("shopping",p)
        self.assertNotIn("produced_tick",p)

    def test_first_arrival_with_a_broken_iron_feed_precedes_ammo_repairs(self):
        w=board()
        plant=build(w,"bus-power",[part("boiler",12,10)],produced_tick=w.tick)
        mine=build(w,"bus-reserve-iron-ore-2",[part(feed.BELT,i+.5,.5) for i in range(10)],
                   kind="belt-mine",reserve_ore="iron-ore",transport="belt",field_departure=1)
        mine.pop("installed")
        mine.update(status="building",confirmed={str(i):1 for i in range(9)})
        store=build(w,"bus-pickup-"+military.AP,[part("iron-chest",1.5,8.5)],transport="belt")
        store["status"]="degraded"
        with patch.object(district,"construct",side_effect=lambda wm,p:p["id"]):
            self.assertEqual(district.emergency_supply(w),mine["id"])
            mine["status"]="installed"
            self.assertEqual(district.emergency_supply(w),store["id"])
            plant["status"]="degraded"
            self.assertIsNone(district.emergency_supply(w))
            plant["status"]="running"
            store["owner"]="foreign"
            self.assertIsNone(district.emergency_supply(w))

    def test_repair_outlying_mine_without_round_trip_for_seven_belts(self):
        w=board()
        w.me["pos"]=[242.5,.5]
        w.view["origin"]=[160,-80]
        w.frames["inv"]["main"].update(free=18,slots=[[1,"iron-plate",128],[2,"iron-gear-wheel",45]])
        w.frames["research"]["researched"]=["automation","logistics"]
        build(w,"bus-power",[part("boiler",12,10)],produced_tick=w.tick)
        mine=build(w,"bus-reserve-iron-ore-2",[part(feed.BELT,i+240.5,3.5) for i in range(7)],
                   kind="belt-mine",reserve_ore="iron-ore",transport="belt")
        mine.update(status="degraded")
        self.assertEqual(list(district.local_outages(w)),[mine["id"]])
        with patch("faiThink.skills.district.fetch",side_effect=AssertionError("left mine")):
            step=district.emergency_supply(w)
        self.assertEqual((step.name,step.args["recipe"],step.args["count"]),("craft",feed.BELT,4))
        w.frames["inv"]["main"]["slots"]=[]
        self.assertFalse(list(district.local_outages(w)))

    def test_belt_only_repairs_collect_finished_belts_first(self):
        w=board()
        w.frames["inv"]["main"]["slots"]=[]
        mine=build(w,"bus-reserve-iron-ore-2",[part(feed.BELT,i+.5,.5) for i in range(26)],
                   kind="belt-mine",reserve_ore="iron-ore",transport="belt",field_departure=1)
        source=dict(pos=[10.5,2.5],items=[[feed.BELT,53]],last=w.tick)
        with (patch.object(w.registry,"sources",return_value=[source]),
              patch("faiThink.skills.district.fetch",return_value="belts") as get):
            self.assertEqual(construct(w,mine),"belts")
            self.assertEqual(get.call_args.args[1],"transport-belt")
            self.assertEqual(get.call_args.kwargs["minimum"],20)

    def test_extra_station_only_renews_dry_fuel_drills(self):
        w=board()
        mine=build(w,"bus-mine-station-coal",[part(feed.DRILL,.5,.5),part(feed.DRILL,4.5,.5),
                   part(feed.BELT,2.5,.5,material="coal")],kind="belt-mine")
        station=build(w,"bus-station",[part("boiler",10,1),part("boiler",14,1),
                      part(feed.BELT,10.5,2.5,material="coal")],kind="belt-power",produced_tick=1)
        w.mem["factory_bus"]["stages"]["station"]=[mine["id"],station["id"]]
        self.assertEqual(len(feed.links(w,"coal",2)),1)
        self.assertEqual(feed.station_deficit(w),0)
        install(w,mine["id"],feed.DRILL,[.5,.5],291,status="no_minable_resources")
        install(w,mine["id"],feed.DRILL,[4.5,.5],292,status="waiting_for_space_in_destination")
        w.registry.refresh(w)
        self.assertEqual(feed.station_deficit(w),1)
        p=build(w,"bus-station-reserve-1",[part(feed.DRILL,8.5,8.5)],kind="belt-mine",
                station_reserve=True)
        install(w,p["id"],feed.DRILL,[8.5,8.5],293,status="working")
        w.registry.refresh(w)
        self.assertEqual(feed.station_deficit(w),0)

    def test_lab_batch_delivers_first_machine_without_waiting_for_four(self):
        from faiThink.skills.district import short_batch
        from faiThink.skills.base import craft
        w=board()
        w.frames["research"]["researched"]=["electronics","automation-science-pack","automation","logistics"]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",200],[2,"copper-plate",150]]
        step=short_batch(w,craft(w,"lab",4,"bus-laboratory","备料"))
        self.assertEqual((step.args["count"],step.expect["amount"]),(1,1))
        step=short_batch(w,craft(w,"transport-belt",10,"bus-grid","备料"))
        self.assertEqual((step.args["count"],step.expect["amount"]),(10,20))

    def test_queued_belt_walks_to_site_once_without_reordering_paid_ingredients(self):
        from faiThink.skills.district import pending_materials
        w=board()
        w.me["crafting_queue"]=[["iron-gear-wheel",1,True],["transport-belt",1,False]]
        self.assertEqual(pending_materials(w,{"transport-belt":3,"iron-gear-wheel":1}),
                         {"transport-belt":1,"iron-gear-wheel":1})
        p=build(w,"bus-test",[part("transport-belt",40.5,.5),part("transport-belt",41.5,.5)],
                transport="belt")
        with patch.object(w,"fresh",return_value=True):
            action=construct(w,p)
            self.assertEqual(action.name,"walk_to")
            self.assertFalse(w.mem.get("shortage"))
            w.me.update(pos=[37.5,.5])
            self.assertIsNone(construct(w,p))
            self.assertEqual(p["remaining"],2)
            w.me["crafting_queue"]=[]
            w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",2]]
            action = construct(w,p)
            self.assertEqual(action.name, "place_series")
            self.assertEqual(action.args["marks"], [[40.5,.5,0],[41.5,.5,0]])

    def test_rejected_interaction_cannot_trigger_another_cross_map_walk(self):
        import asyncio
        from faiThink.plan.scheduler import Scheduler, Job
        from faiThink.skills.base import Step
        w=board()
        blocked=Step("insert",dict(item="automation-science-pack"),dict(pos=[49.5,.5]),"lab-1")
        w.mem["failures"][blocked.key]=dict(tick=w.tick,count=w.cfg["executor"]["retry_limit"])
        work=Step("craft",dict(item="repair-pack"),{})
        jobs=[Job("lab",750,lambda:blocked),Job("work",500,lambda:work)]
        self.assertIs(asyncio.run(Scheduler(w,Mock()).choose(jobs)),work)
        self.assertGreater(w.mem["deferred"]["lab"],w.tick)

    def test_two_jobs_walking_back_and_forth_yield_to_current_site(self):
        from faiThink.plan.scheduler import Scheduler, Job
        from faiThink.skills.base import Step
        w=board()
        w.mem["goal"]="auto"
        scheduler=Scheduler(w,Mock())
        for x in (0,39,1,40):
            w.mem["active_job"]=dict(name="steam" if x<20 else "coal")
            scheduler.completed(Step("walk_to",{},dict(pos=[x,.5])))
        job=Job("steam",722,lambda:None)
        back=Step("walk_to",{},dict(pos=[2,.5]))
        self.assertTrue(scheduler.reversing(job,back))
        self.assertFalse(scheduler.reversing(Job("coal",693,lambda:None),back))
        scheduler.completed(Step("take",{},{}))
        self.assertFalse(scheduler.reversing(job,back))

    def test_empty_burner_outside_view_does_not_pull_away_a_repair(self):
        from faiThink.skills.logistics_self import acquire
        w=board()
        pos=[.5,-86.5]
        build(w,"furnace",[part("stone-furnace",*pos)],kind="burner",product="iron-plate",furnace=pos)
        row=dict(pos=pos,name="stone-furnace",unit=991,status="no_fuel")
        w.registry.installed(w.surface,row,"furnace",w.tick-9000)
        self.assertIsNone(acquire(w,"iron-plate",22,"steam-1"))
        w.registry.local(w.surface)[0]["status"]="working"
        self.assertEqual(acquire(w,"iron-plate",22,"steam-1").name,"walk_to")

    def test_starter_power_is_repaired_after_district_design(self):
        w=board()
        build(w,"bus-power",[part("steam-engine",3.5,2.5)],kind="belt-power")
        plant=w.registry.projects["bus-power"]
        plant.pop("installed")
        plant["status"]="planned"
        starter=w.registry.register("steam-1",w.surface,w.tick,"steam",[part("offshore-pump",7.5,1.5)])
        starter.update(status="degraded")
        with patch("faiThink.skills.power.steam",return_value=(True,None)) as restore:
            district.restore_power(w)
            restore.assert_called_once_with(w)
        self.assertEqual(starter["status"],"running")
        self.assertEqual(plant["status"],"planned")

    def test_unfinished_mine_repair_holds_off_oil_expansion(self):
        w=board()
        well=w.registry.register("well-1",w.surface,w.tick,"oil",[part("pumpjack",20.5,3.5)])
        well["status"]="running"
        build(w,"bus-petrochem",[part("oil-refinery",5.5,3.5)])
        w.mem["factory_bus"]["stages"]["blue"]=["bus-petrochem"]
        p=build(w,"bus-mine-copper-ore",[part(feed.DRILL,12.5,4.5)])
        p["status"]="building"
        with patch("faiThink.skills.oil_trunk.feed",return_value=(True,None)) as build_oil:
            extensions.oil_supply(w)
            build_oil.assert_not_called()
            p["status"]="installed"
            extensions.oil_supply(w)
            build_oil.assert_called_once()

    def test_starter_reserves_plates_once_turret_has_a_working_load(self):
        from faiThink.planners.defense import resupply
        w=base()
        row=tower(w)
        row["ammo"]=[[military.AMMO,23]]
        w.registry.refresh(w)
        gun=w.registry.local(w.surface,military.TOWER)[0]
        gun["refilling"]=True
        from faiThink.core.registry import slot_key
        w.local["refill_goal"]=dict(key=slot_key(w.surface,row["pos"]),since=w.tick)
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",100]]
        self.assertIsNone(resupply(w,urgent=True,protect_order=True))
        w.frames["inv"]["main"]["slots"].append([2,military.AMMO,38])
        self.assertEqual(resupply(w,urgent=True,protect_order=True).args["count"],37)

    def test_depleted_ap_supply_does_not_block_a_second_ordinary_post(self):
        from faiThink.planners import defense
        w=board()
        p=build(w,"guard-sector",[part(military.TOWER,6,2),part(military.TOWER,10,2)],kind="defense")
        install(w,p["id"],military.TOWER,[6,2],800,ammo=[[military.AP,5]])
        w.registry.refresh(w)
        w.frames["inv"]["main"]["slots"]=[[1,military.TOWER,1],[2,military.AMMO,20]]
        with patch.object(defense,"reload_tower",return_value=None):
            step=defense.service(w,p)
            self.assertEqual(step.name,"place")
            self.assertEqual(step.args["x"],10)

    def test_distant_top_up_only_crafts_the_actual_shortfall(self):
        w=base()
        row=tower(w)
        row["ammo"]=[[military.AMMO,6]]
        w.registry.refresh(w)
        w.me['pos']=[row["pos"][0]+20,row["pos"][1]]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",100]]
        w.frames["inv"]["ammo"]["slots"]=[[1,military.AMMO,38]]
        gun=w.registry.local(w.surface,military.TOWER)[0]
        with patch.object(military,"prepare",return_value="craft") as make:
            self.assertEqual(military.reload_tower(w,gun,target=20),"craft")
            self.assertEqual(make.call_args.args[2],1)

    def test_covered_repair_before_rebuilding_the_same_destroyed_grid(self):
        from faiThink.plan import security
        from faiThink.planners import defense
        w=board()
        w.frames["research"]["researched"]=["gun-turret"]
        w.local["breaches"]=[dict(pos=[20,20],tick=w.tick-10,lost=62,waves=6,hits=128)]
        build(w,"bus-power",[part("boiler",10,9)])["produced_tick"]=w.tick-5000
        install(w,"bus-startup","small-electric-pole",[19,21],900)
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",179],[2,"copper-plate",80]]
        with patch.object(defense,"cover",return_value="guard") as act:
            self.assertEqual(security.hold_sector(w,emergency=True),"guard")
            self.assertEqual(act.call_args.args[-1],4)
            w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",45]]
            self.assertIsNone(security.hold_sector(w,emergency=True))
            w.me["crafting_queue"]=[[military.TOWER,1,False]]
            w.frames["inv"]["ammo"]["slots"]=[[3,military.AP,25]]
            self.assertEqual(security.hold_sector(w,emergency=True),"guard")
            w.me["crafting_queue"]=[]
            w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",300]]
            for n in range(2):
                install(w,"guard-a",military.TOWER,[22+n*3,24],903+n,ammo=[[military.AMMO,20]])
            w.registry.refresh(w)
            self.assertIsNone(security.hold_sector(w,emergency=True))
            self.assertEqual(security.hold_sector(w),"guard")

    def test_garrison_picks_one_stack_before_crossing_the_base(self):
        from faiThink.plan.security import reserve_from_bins,prime_post
        w=board()
        w.mem["factory_bus"]["stages"]["blue"]=[]
        w.local["breaches"]=[dict(pos=[4,3],tick=w.tick-1000,lost=32)]
        w.frames["inv"]["main"].update(free=25,slots=[[1,"iron-plate",140]])
        w.frames["inv"]["ammo"]["slots"]=[[3,military.AMMO,10]]
        pid="bus-pickup-"+military.AP
        q=[-40.5,8.5]
        build(w,pid,[part("iron-chest",*q)],"pickup",bins={military.AP:dict(pos=q)})
        chest=install(w,pid,"iron-chest",q,912,items=[[military.AP,100]])
        self.assertIsNone(reserve_from_bins(w))
        install(w,"guard-sector-west",military.TOWER,[3,3],913,ammo=[])
        self.assertEqual(prime_post(w).args["count"],20)
        take=reserve_from_bins(w)
        self.assertEqual((take.name,take.args["item"],take.args["count"]),("take",military.AP,100))
        w.frames["inv"]["ammo"]["slots"].append([1,military.AP,40])
        self.assertIsNone(reserve_from_bins(w))
        w.frames["inv"]["ammo"]["slots"].pop()
        w.me["pos"]=[29.5,32.5]
        w.registry.refresh(w)
        self.assertIsNone(reserve_from_bins(w))
        w.frames["inv"]["ammo"]["slots"]=[[3,military.AMMO,4]]
        self.assertEqual(reserve_from_bins(w).args["entity"],912)
        w.view["enemies"]=[["small-biter","unit",30,34]]
        self.assertIsNone(reserve_from_bins(w))
        w.view["enemies"]=[]
        w.me["pos"]=[.5,.5]
        w.frames["inv"]["ammo"]["slots"]=[[3,military.AMMO,10]]
        chest["items"]=[[military.AP,2]]
        self.assertIsNone(reserve_from_bins(w))
        chest.update(items=[[military.AP,100]],unit=111)
        self.assertIsNone(reserve_from_bins(w))

    def test_severe_loss_can_be_one_previously_verified_production_line(self):
        from faiThink.core.registry import slot_key
        w=board()
        bus=w.mem["factory_bus"]
        bus["stages"]["blue"]=["bus-chemical-science-pack"]
        build(w,"bus-power",[part("boiler",10,9)])["produced_tick"]=1
        line=build(w,"bus-chemical-science-pack",[part("transport-belt",.5+i,2.5) for i in range(80)],
                   transport="belt",label="chemical")
        line["status"]="degraded"
        keys=[slot_key(w.surface,position(r)) for r in line["parts"]]
        line["confirmed"]={key:"transport-belt" for key in keys[:36]}
        line["dry_slots"]={key:1 for key in keys[:2]}
        self.assertFalse(district.mass_damage(w))
        line["dry_slots"]={}
        self.assertEqual(district.supplies_priority(w),724)
        station=build(w,"bus-station",[part("steam-engine",3.5,4.5)],"belt-power",transport="belt")
        station["status"]="degraded"
        with patch.object(district,"construct",side_effect=lambda wm,p:p["id"]):
            self.assertEqual(district.emergency_supply(w),"bus-station")
            station["status"]="installed"
            self.assertEqual(district.emergency_supply(w),line["id"])
        line["confirmed"]={keys[0]:"transport-belt"}
        self.assertTrue(district.mass_damage(w))
        w.view["enemies"]=[["small-biter","unit",2,5]]
        self.assertEqual(district.supplies_priority(w),722)
        w.view["enemies"]=[]
        line["status"]="installed"
        self.assertFalse(district.mass_damage(w))
        self.assertNotIn("repair_until",bus)

    def test_two_breaches_cannot_trade_the_same_turret_while_it_is_crafting(self):
        from faiThink.plan.security import hold_sector
        from faiThink.planners import defense
        w=board()
        w.frames["research"]["researched"]=["gun-turret"]
        build(w,"bus-power",[part("boiler",10,9)])["produced_tick"]=w.tick-5000
        for n,x in enumerate((10,35)):
            install(w,"bus-startup","small-electric-pole",[x+1,21],900+n)
        w.local["breaches"]=[dict(pos=[x,20],tick=w.tick-50,lost=n,waves=5,hits=120)
                             for x,n in [(10,96),(35,64)]]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",180],[2,"copper-plate",40],
                [3,"iron-gear-wheel",20],[4,military.AMMO,50]]
        self.assertEqual(hold_sector(w,emergency=True).args["recipe"],military.TOWER)
        order=w.local["sector_order"]
        w.me["crafting_queue"]=[[military.TOWER,1,False]]
        w.me["pos"]=[order["pos"][0]+3,order["pos"][1]]
        w.local["breaches"][1]["lost"]=120
        with patch.object(defense,"cover") as other:
            self.assertIsNone(hold_sector(w,emergency=True))
            other.assert_not_called()
        w.me["crafting_queue"]=[]
        w.frames["inv"]["main"]["slots"].append([5,military.TOWER,1])
        placement=hold_sector(w,emergency=True)
        self.assertEqual((placement.name,placement.project),("place",order["id"]))
        w.status["server_tick"]=w.tick+3601
        self.assertNotEqual(hold_sector(w,emergency=True).project,order["id"])
        self.assertNotIn("sector_order",w.local)

    def test_repair_core_wall_after_wide_wave_split_between_incidents(self):
        from faiThink.plan.security import plant_overrun,rebuild_screen
        w=board()
        bus=w.mem["factory_bus"]
        bus["stages"]["blue"]=[]
        bus["station_guard"]=dict(pos=[1,0],u=1,v=0)
        w.frames["research"]["researched"]=["stone-wall"]
        w.frames["inv"]["main"].update(free=35,slots=[[1,"stone-wall",11]])
        w.local["breaches"]=[dict(pos=pt,lost=n,waves=1,tick=w.tick-1000)
                             for pt,n in [([12,1],10),([-8,8],17)]]
        self.assertTrue(plant_overrun(w,[1,0]))
        for layer in (1,2):
            build(w,"wall-line-"+str(layer),[part("stone-wall",9.5+layer,i+.5)
                                                for i in range(-4,5)],"wall")["status"]="degraded"
        for i in range(3):
            self.assertIsNone(rebuild_screen(w))
            install(w,"guard-power",military.TOWER,[5,-3+3*i],955+i,ammo=[[military.AP,15]])
            w.registry.refresh(w)
        step=rebuild_screen(w)
        self.assertEqual(step.project,"wall-line-1")
        w.registry.projects[step.project]["status"]="running"
        self.assertEqual(rebuild_screen(w).project,"wall-line-2")
        w.mem["shared"]=True
        self.assertIsNone(rebuild_screen(w))

    def test_no_site_does_not_call_builder_back_from_another_post(self):
        from faiThink.planners import defense
        w=board()
        pid="guard-sector-76-50"
        q=[76,50]
        with patch.object(defense.Site,"locate",return_value=None):
            self.assertIsNone(defense.cover(w,pid,q,0,1,2))
        with patch.object(w,"visible",return_value=False):
            self.assertIsNone(defense.cover(w,pid,q,0,1,2))
            w.status["server_tick"]=w.tick+3601
            self.assertEqual(defense.cover(w,pid,q,0,1,2).name,"walk_to")

    def test_guard_can_use_a_rear_mark_or_defer_when_first_gun_is_loaded(self):
        from faiThink.planners import defense
        from faiThink.skills.base import part
        w=board()
        q=[12,3]
        pid="guard-sector-12-3"
        install(w,"guard-sector-12-1",military.TOWER,[10,1],960,ammo=[[military.AP,11]])
        w.registry.refresh(w)
        def locate(rows,near,**opts):
            return [part(military.TOWER,9,4)] if near==q else []
        with patch.object(defense.Site,"locate",side_effect=locate),patch.object(defense,"service"):
            defense.cover(w,pid,q,1,0,2)
        self.assertEqual(w.registry.projects[pid]["parts"][0]["x"],9)
        blocked="guard-sector-12-4"
        with patch.object(defense.Site,"locate",return_value=None):
            self.assertIsNone(defense.cover(w,blocked,[12,4],1,0,2))
        self.assertEqual(w.local["post_retry"][blocked],w.tick+14400)

    def test_partial_turret_refill_finishes_before_next_site_visit(self):
        from faiThink.plan.security import hold_sector
        from faiThink.planners import defense
        from faiThink.skills.base import Step
        w=board()
        w.frames["research"]["researched"]=["gun-turret"]
        pid="guard-sector-36-58"
        p=build(w,pid,[part(military.TOWER,36,54),part(military.TOWER,36,58)],
                "defense",anchor=[36,58])
        p["status"]="degraded"
        install(w,pid,military.TOWER,[36,54],960,ammo=[[military.AMMO,2]])
        install(w,"bus-startup","small-electric-pole",[35,56],961)
        build(w,"bus-power",[part("boiler",10,9)])["produced_tick"]=1
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",200]]
        w.registry.refresh(w)
        w.local["breaches"]=[dict(pos=[36,58],tick=w.tick-1800,lost=23,waves=4,hits=44)]
        take=Step("take",dict(entity=99,item=military.AMMO,count=60),dict(pos=[3,-16]),pid)
        with patch.object(defense,"cover",return_value=take):
            self.assertIs(hold_sector(w,emergency=True),take)
        self.assertEqual(w.local["sector_supply"]["id"],pid)
        with patch.object(defense,"cover",return_value="other"),patch.object(defense,"service",return_value=take):
            self.assertIs(hold_sector(w,emergency=True),take)
            w.frames["inv"]["ammo"]["slots"]=[[1,military.AMMO,80]]
            self.assertEqual(hold_sector(w,emergency=True),"other")
            self.assertNotIn("sector_supply",w.local)

    def test_nearby_breach_before_more_expensive_distant_history(self):
        from faiThink.plan.security import hold_sector
        from faiThink.planners import defense
        w=board()
        w.frames["research"]["researched"]=["gun-turret"]
        w.mem["factory_bus"]["stages"]["blue"]=[]
        home,far=[20,20],[38,-70]
        w.local["breaches"]=[dict(pos=pos,tick=w.tick-500,lost=n,waves=5,hits=120)
                             for pos,n in [(far,96),(home,64)]]
        build(w,"bus-power",[part("boiler",10,9)])["produced_tick"]=w.tick-5000
        install(w,"bus-startup","small-electric-pole",[19,21],900)
        install(w,"bus-startup","small-electric-pole",[39,-72],901)
        w.frames["inv"]["main"]["slots"]=[[1,military.TOWER,1],[2,military.AMMO,50]]
        with patch.object(defense,"cover",return_value="guard") as act:
            self.assertEqual(hold_sector(w,emergency=True),"guard")
            self.assertEqual(act.call_args.args[2],home)
            w.view["enemies"]=[["small-biter","unit",39,-75]]
            self.assertEqual(hold_sector(w,emergency=True),"guard")
            self.assertEqual(act.call_args.args[2],far)

    def test_industrial_crossfire_allows_local_third_gun_without_supply_trip(self):
        from faiThink.plan.security import hold_sector
        from faiThink.planners import defense
        w=board()
        w.frames["research"]["researched"]=["gun-turret"]
        w.mem["factory_bus"]["stages"]["blue"]=[]
        w.local["breaches"]=[dict(pos=[20,20],tick=w.tick-7800,lost=58,waves=5,hits=121)]
        build(w,"bus-power",[part("boiler",10,9)])["produced_tick"]=w.tick-5000
        install(w,"bus-startup","small-electric-pole",[19,21],900)
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",180],[2,"copper-plate",40],
                [3,"iron-gear-wheel",20],[4,military.AMMO,50]]
        with patch.object(defense,"prepare",return_value="batch") as make:
            self.assertEqual(hold_sector(w,emergency=True),"batch")
            self.assertEqual(make.call_args.args[2],2)
        w.registry.projects.pop("guard-sector-20-20")
        for n in range(2):
            install(w,"guard-a",military.TOWER,[22+n*3,24],903+n,ammo=[[military.AMMO,20]])
        w.registry.refresh(w)
        with patch.object(defense,"cover",return_value="guard") as act:
            self.assertEqual(hold_sector(w,emergency=True),"guard")
            self.assertEqual(act.call_args.args[-1],3)
            w.frames["inv"]["main"]["slots"].pop()
            self.assertIsNone(hold_sector(w,emergency=True))
            self.assertEqual(hold_sector(w),"guard")

    def test_repeated_industrial_breach_survives_the_end_of_the_alert(self):
        from faiThink.plan.security import hold_sector
        from faiThink.planners import defense
        w=board()
        w.frames["research"]["researched"]=["gun-turret"]
        w.local["breaches"]=[dict(pos=[20,20],tick=w.tick-8000,lost=70,waves=5,hits=100)]
        w.frames["inv"]["main"]["slots"]=[[1,military.TOWER,1]]
        self.assertIsNone(hold_sector(w))
        install(w,"bus-iron-plate","stone-furnace",[20,20],901)
        with patch.object(defense,"cover",return_value="protect") as fn:
            self.assertEqual(hold_sector(w),"protect")
            self.assertEqual(fn.call_args.args[-1],2)
            w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",10]]
            self.assertIsNone(hold_sector(w))
            w.frames["inv"]["main"]["slots"]=[[1,military.TOWER,1]]
            for n in range(2):
                install(w,"guard-a",military.TOWER,[22+n*3,24],903+n)
            self.assertIsNone(hold_sector(w))

    def test_unlisted_metal_pickup_gets_builder_time_until_installed(self):
        from faiThink.plan.progress import AFTER, builder_focus, construction_clock
        from faiThink.plan.security import construction_pending
        w = board()
        bus = w.mem["factory_bus"]
        bus["stages"] = {"kiln": []}
        p = w.registry.register("bus-metals", w.surface, w.tick, "pickup",
                                [part("wooden-chest", 1.5, 1.5)])
        self.assertTrue(construction_pending(w))
        construction_clock(w, dict(placed=2))
        w.status.update(server_tick=w.tick+AFTER, mirror_tick=w.tick+AFTER)
        construction_clock(w, dict(placed=2))
        self.assertTrue(builder_focus(w))
        p["status"] = "installed"
        construction_clock(w, dict(placed=3))
        self.assertFalse(builder_focus(w))
        self.assertFalse(construction_pending(w))
        self.assertEqual(bus["jobs"], [])

    def test_factory_keeps_focus_between_pickup_and_second_survey(self):
        from faiThink.plan.progress import AFTER, builder_focus, construction_clock
        from faiThink.plan.security import construction_pending
        w = board()
        w.mem["goal"] = "auto"
        bus = w.mem["factory_bus"]
        bus["stages"] = {"kiln": []}
        construction_clock(w, dict(placed=5))
        self.assertTrue(construction_pending(w))
        bus["survey"] = {"second": 0}
        w.status.update(server_tick=w.tick+AFTER, mirror_tick=w.tick+AFTER)
        construction_clock(w, dict(placed=5))
        self.assertTrue(builder_focus(w))
        bus["stages"]["second"] = []
        construction_clock(w, dict(placed=5))
        self.assertFalse(builder_focus(w))
        self.assertFalse(construction_pending(w))

    def test_science_gains_cannot_hide_builder_starvation_during_repairs(self):
        from faiThink.plan.progress import construction_clock,builder_focus
        w=board()
        p=build(w,"bus-building",[part("transport-belt",1.5,1.5)])
        p["status"]="building"
        construction_clock(w,dict(placed=1,science=10))
        w.status.update(server_tick=w.tick+4500,mirror_tick=w.tick+4500)
        construction_clock(w,dict(placed=1,science=16))
        self.assertTrue(builder_focus(w))
        construction_clock(w,dict(placed=2,science=16))
        self.assertTrue(builder_focus(w))
        p["status"]="running"
        construction_clock(w,dict(placed=2,science=16))
        self.assertFalse(builder_focus(w))

    def test_extend_existing_plant_wall_out_to_the_furthest_armed_post(self):
        from faiThink.plan.security import station_screen
        w=board()
        w.frames["research"]["researched"]=["stone-wall"]
        w.frames["inv"]["main"].update(free=45,slots=[[1,"stone-brick",55]])
        w.mem["factory_bus"]["station_guard"]=dict(pos=[.5,.5],u=1,v=0)
        guns=[dict(project="guard-power",pos=[5.,i]) for i in (-8.,8.)]
        raids=[dict(pos=[5,8],tick=w.tick,lost=15)]
        self.assertIsNone(station_screen(w,raids,guns))
        for i in range(-8,5):
            install(w,"wall-old","stone-wall",[11.5,i+.5],9100+i,type="wall")
        w.registry.refresh(w)
        step=station_screen(w,raids,guns)
        self.assertEqual(step.args["count"],9)
        self.assertEqual(w.registry.projects[step.project]["bbox"],[[11.5,5.5],[11.5,13.5]])

    def test_production_preserves_scarce_iron_at_half_loaded_remote_station(self):
        from faiThink.planners.defense import can_wait_for_patrol
        w=base()
        row=tower(w)
        row["ammo"]=[[military.AMMO,11]]
        w.me["pos"]=[row["pos"][0]+30,row["pos"][1]]
        self.assertTrue(can_wait_for_patrol(w,row,None))
        row["ammo"]=[[military.AMMO,9]]
        self.assertFalse(can_wait_for_patrol(w,row,None))

    def test_repair_does_not_cross_base_for_one_magazine_in_an_unrelated_gun(self):
        from faiThink.planners.defense import resupply
        w=base()
        row=tower(w)
        row["ammo"]=[[military.AMMO,19]]
        w.registry.refresh(w)
        w.me["pos"]=[row["pos"][0]+46,row["pos"][1]]
        breach=dict(pos=w.pos,tick=w.tick)
        w.local["defense_report"]=dict(attack=breach)
        self.assertIsNone(resupply(w,urgent=True,protect_order=True))
        breach["pos"]=row["pos"]
        row["ammo"]=[[military.AMMO,11]]
        w.registry.refresh(w)
        self.assertIsNotNone(resupply(w,urgent=True,protect_order=True))
        breach["pos"]=w.pos
        row["ammo"]=[[military.AMMO,5]]
        w.registry.refresh(w)
        self.assertIsNotNone(resupply(w,urgent=True,protect_order=True))
        w.local.pop("refill_goal")
        self.assertIsNone(resupply(w,urgent=True,protect_order=True))
        row["ammo"]=[[military.AMMO,4]]
        w.registry.refresh(w)
        self.assertIsNotNone(resupply(w,urgent=True,protect_order=True))

    def test_unrelated_magazines_cannot_trigger_minutes_of_ap_orders(self):
        from faiThink.planners.defense import available_target
        w=base()
        w.frames["inv"]["main"]["slots"]=[[1,military.AMMO,100]]
        row=tower(w)
        row["ammo"]=[[military.AP,18]]
        self.assertEqual(available_target(w,row),20)
        w.frames["inv"]["main"]["slots"].append([2,military.AP,12])
        self.assertEqual(available_target(w,row),30)
        w.frames["inv"]["main"]["slots"][-1][2]=55
        self.assertEqual(available_target(w,row),60)

    def test_station_load_prefers_ap_but_does_not_mix_or_empty_smg(self):
        w=base()
        w.frames["research"]["researched"].append("military-2")
        w.frames["inv"]["ammo"]["slots"]=[[1,military.AP,35]]
        row=tower(w)
        row["ammo"]=[]
        w.registry.refresh(w)
        gun=w.registry.local(w.surface,military.TOWER)[0]
        gun["project"]="guard-power"
        step=military.reload_tower(w,gun)
        self.assertEqual((step.name,step.args["count"]),("move_items",20))
        self.assertEqual(step.expect["item"],military.AP)
        row["ammo"]=[[military.AMMO,1]]
        step=military.reload_tower(w,gun)
        self.assertEqual((step.name,step.args["item"]),("insert",military.AMMO))

    def test_bring_incoming_ammo_to_the_pinned_turret_while_crafting(self):
        from faiThink.planners.defense import resupply
        from faiThink.core.registry import slot_key
        w=board()
        tower=install(w,"guard-west",military.TOWER,[-65,8],834,
                      ammo=[[military.AP,1]],type="ammo-turret")
        w.registry.refresh(w)
        w.local["refill_goal"]=dict(key=slot_key(w.surface,tower["pos"]),since=w.tick)
        w.frames["inv"]["ammo"]["slots"]=[[1,military.AP,24]]
        w.me["crafting_queue"]=[[military.AP,10,False]]
        step=resupply(w,urgent=True,protect_order=True)
        self.assertEqual((step.name,step.project),("walk_to","guard-west"))
        w.me["crafting_queue"]=[[military.AP,2,False]]
        self.assertIsNone(resupply(w,urgent=True,protect_order=True))

    def test_magazine_workshop_can_get_a_turn_inside_a_busy_construction_window(self):
        from faiThink.skills.magazines import priority
        w=board()
        w.mem["factory_bus"].update(station_guard={"pos":[5,1]},build_until=w.tick+600)
        self.assertGreater(priority(w),719)
        w.me["pos"]=[250,180]
        self.assertLess(priority(w),719)

    def test_magazines_use_a_verified_return_lane_if_secondary_lane_is_full(self):
        from faiThink.skills import magazines as post
        w=board()
        r=part(feed.BELT,.5,.5,"east",material="iron-plate")
        build(w,post.SOURCE,[part(feed.BELT,4.5,4.5,"north",material="iron-plate")])
        build(w,post.RETURN,[r])
        install(w,"bus-grid",post.POLE,[3.5,.5],922,electric_net=7)
        belt=install(w,post.RETURN,feed.BELT,position(r),923,dir=4,type=feed.BELT)
        w.registry.refresh(w)
        self.assertEqual(post.layout(w)[1],position(r))
        belt["unit"]+=1
        self.assertIsNone(post.layout(w))

    def test_ammunition_shop_uses_owned_second_iron_belt_only(self):
        from faiThink.skills import magazines as post
        w=board()
        w.frames["research"].update(researched=["automation"])
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",120]]
        r=part(feed.BELT,.5,.5,"east",material="iron-plate")
        build(w,post.SOURCE,[r])
        power=install(w,"bus-grid",post.POLE,[3.5,.5],922,electric_net=7)
        belt=install(w,post.SOURCE,feed.BELT,position(r),923,dir=4,type=feed.BELT)
        w.registry.refresh(w)
        post.supply_post(w)
        pid="bus-pickup-"+military.AMMO
        self.assertNotIn(pid,w.registry.projects)
        w.mem["factory_bus"]["station_guard"]=dict(pos=[10,5])
        belt["unit"]+=1
        self.assertIsNone(post.layout(w))
        belt["unit"]-=1
        post.supply_post(w)
        shop=w.registry.projects[pid]
        self.assertEqual(shop["feed"],position(r))
        self.assertEqual(shop["bins"][military.AMMO]["limit"],1)
        self.assertEqual(shop["parts"][2]["recipe"],military.AMMO)
        self.assertEqual(shop["transport"],"belt")
        self.assertNotIn(pid,w.mem["factory_bus"]["jobs"])

    def test_hold_smg_against_ranged_spitters_at_retreat_boundary(self):
        from faiThink.reflex.reflex import defend
        w=base()
        x,y=w.pos
        units=[["small-spitter","unit",x+15+i*.2,y,10] for i in range(10)]
        shot=defend(w,1,units)
        self.assertEqual(shot.name,"shoot")
        self.assertTrue(shot.args["hold_position"])
        self.assertEqual(shot.args["target"],units[0][2:4])
        self.assertIsNone(defend(w,.2,units))
        self.assertIsNone(defend(w,1,[["big-biter","unit",x+15,y,350]]))
        self.assertIsNone(defend(w,1,[["small-spitter","unit",x+19,y,10]]))
        w.frames["inv"]["guns"]["slots"]=[[1,"pistol",1]]
        self.assertIsNone(defend(w,1,units[:1]))

    def test_report_coalesces_warnings_and_requires_progress_to_mark_recovery(self):
        import json
        import sqlite3
        from faiThink.report import summarize
        with sqlite3.connect(":memory:") as db:
            db.execute("create table snapshot(id integer, data text)")
            db.execute("insert into snapshot values (1, ?)",[json.dumps(dict(tick=24000,
                       industrial=dict(since=18000,alert="pending")))])
            db.execute("create table journal(id integer primary key,tick integer,wall real,kind text,data text)")
            for t,event,at,job in [(4800,"industry_stalled",0,"ammunition"),
                                  (9000,"industry_stalled",0,"repair-base"),
                                  (10800,"industry_resumed",0,None),
                                  (16000,"industry_stalled",11000,"factory"),
                                  (22700,"industry_stalled",18000,"factory")]:
                db.execute("insert into journal(tick,wall,kind,data)values (?,?,?,?)",
                    [t,t/60,event,json.dumps(dict(since=at,job=job,reason="waiting"))])
            gaps=summarize(db)["industrial_gaps"]
            self.assertEqual([g["status"] for g in gaps],["resumed","last_seen","ongoing"])
            self.assertEqual(gaps[0]["jobs"],["ammunition","repair-base"])
            self.assertEqual((gaps[0]["observed_s"],gaps[-1]["observed_s"]),(180,100))
            self.assertEqual(summarize(db,6000,10800)["industrial_gaps"][0]["observed_s"],80)
        db.close()

    def test_count_progress_not_walks_fuel_or_ammo_crafts(self):
        from faiThink.plan.progress import monitor, inspect_supply, AFTER
        from faiThink.tests.offline.test_science_stall import observe
        w=board()
        w.me.update(health=250,connected=True)
        st=Mock()
        observe(w, 1, .2)
        build(w,"bus-mine-coal",[part(feed.DRILL,98.5,.5)],kind="belt-mine",resource="coal")
        row=dict(name=feed.DRILL,unit=653,pos=[98.5,.5],status="working")
        w.registry.installed(w.surface,row,"bus-mine-coal",w.tick-600)
        w.me.update(crafting_queue=[[military.AMMO,20]])
        monitor(w,st)
        original=w.tick
        observe(w,AFTER+60,.2)
        w.me.update(crafting_queue=[])
        w.frames["inv"]["main"]["slots"]=[[1,military.AMMO,20]]
        w.mem["active_job"]=dict(name="fuel")
        monitor(w,st)
        self.assertIn("停滞", w.summary()["stall"])
        self.assertEqual(w.mem["industrial"]["since"],original)
        self.assertEqual(inspect_supply(w).project, "inspect-supply")
        self.assertEqual(st.commit.call_args.args[1],"industry_stalled")
        observe(w, 30, .21)
        monitor(w,st)
        self.assertIsNone(w.summary()["stall"])
        self.assertIsNone(inspect_supply(w))
        self.assertEqual(st.commit.call_args.args[1],"industry_resumed")
        w.mem["paused"]=True
        observe(w, AFTER+60, .21)
        monitor(w,st)
        self.assertNotIn("industrial",w.mem)

    def test_progress_requires_confirmations_or_real_craft_output(self):
        from faiThink.plan.progress import monitor, AFTER
        from faiThink.tests.offline.test_science_stall import observe
        w=board()
        w.me.update(health=250,connected=True,crafting_queue=[[feed.BELT,10]])
        w.frames["inv"]["main"]["slots"]=[]
        st=Mock()
        observe(w,1)
        monitor(w,st)
        project=build(w,"production",[part(feed.BELT,1.5,3.5)])
        observe(w,AFTER+1)
        monitor(w,st)
        self.assertTrue(w.summary()["stall"])
        w.me["crafting_queue"]=[[feed.BELT,9]]
        w.frames["inv"]["main"]["slots"]=[[1,feed.BELT,2]]
        monitor(w,st)
        self.assertFalse(w.summary()["stall"])
        observe(w,AFTER+1)
        monitor(w,st)
        self.assertTrue(w.summary()["stall"])
        install(w,project["id"],feed.BELT,[1.5,3.5],654)
        monitor(w,st)
        self.assertFalse(w.summary()["stall"])

    def test_use_research_time_for_belts_while_feeder_is_supplied(self):
        w=board()
        w.mem.pop("factory_bus")
        w.frames["research"].update(current="logistics",researched=["automation","automation-science-pack"])
        w.frames["inv"]["main"].update(free=60,slots=[[1,"iron-plate",170]])
        red=w.registry.register("red",w.surface,w.tick,"production",[part("inserter",1.5,3.5)])
        red["started"]=w.tick or 1
        step=district.stage_materials(w)
        self.assertEqual((step.name,step.args["recipe"]),("craft","transport-belt"))
        w.mem["factory_bus"]={"jobs":[]}
        self.assertIsNone(district.stage_materials(w))

    def test_postpone_last_remote_wall_during_factory_construction(self):
        from faiThink.plan.security import protect_posts
        w=board()
        w.frames["research"]["researched"]=["stone-wall"]
        w.frames["inv"]["main"]["slots"]=[[1,"stone-wall",1]]
        w.local["breaches"]=[dict(tick=w.tick,lost=16,hits=30,waves=5,pos=[305,2])]
        w.me["pos"]=[303,1]
        w.view["origin"]=[224,-80]
        rows=[part("stone-wall",306.5,i+.5) for i in range(3)]
        w.registry.register("wall-sector-far",w.surface,w.tick,"wall",rows)
        for i in range(2):
            install(w,"wall-sector-far","stone-wall",[306.5,i+.5],841+i)
        install(w,"guard-sector-far",military.TOWER,[303,3],851,ammo=[[military.AMMO,20]])
        w.registry.refresh(w)
        with patch("faiThink.plan.security.construction_pending",return_value=True):
            self.assertEqual(protect_posts(w).name,"place")
            w.me["pos"]=[0,0]
            self.assertIsNone(protect_posts(w))

    def test_already_planned_wall_covers_the_armed_post_during_an_industry_alert(self):
        from faiThink.plan.security import protect_posts
        from faiThink.skills.placement import permission
        w=board()
        w.frames["research"]["researched"]=["stone-wall"]
        w.frames["inv"]["main"]["slots"]=[[1,"stone-wall",5]]
        w.mem["industrial"]={"alert":"pending"}
        w.local["breaches"]=[dict(tick=w.tick, lost=27,hits=50,waves=5,pos=[2,1.5])]
        rows=[part("stone-wall",5.5,i+.5) for i in range(-2,3)]
        w.registry.register("wall-east",w.surface,w.tick,"wall",rows)
        self.assertIsNone(protect_posts(w))
        install(w,"guard-power",military.TOWER,[3,1],949,ammo=[[military.AMMO,20]])
        w.registry.refresh(w)
        step=protect_posts(w)
        self.assertEqual(step.name,"place_series")
        self.assertIsNone(permission(w,step))
        w.registry.projects["wall-east"]["kind"]="defense"
        self.assertIsNotNone(permission(w,step))

    def test_first_load_avoids_locking_a_guard_to_one_stray_ap_magazine(self):
        w=board()
        w.frames["research"]["researched"]=["military","military-2","automation"]
        w.frames["inv"]["ammo"]["slots"]=[[1,military.AP,10]]
        w.frames["inv"]["main"]["slots"]=[[1,military.AP,1],[2,"iron-plate",100]]
        gun=install(w,"guard-west",military.TOWER,[3,1],949,ammo=[])
        w.registry.refresh(w)
        step=military.reload_tower(w,w.registry.local(w.surface,military.TOWER)[0],target=20)
        self.assertEqual((step.name,step.args.get("recipe")),("craft",military.AMMO))

    def test_queued_magazines_keep_empty_slot_compatible_with_the_order(self):
        w=board()
        w.frames["research"]["researched"]=["military","military-2","automation"]
        w.me["crafting_queue"]=[[military.AMMO,18,False]]
        w.frames["inv"]["ammo"]["slots"]=[[1,military.AP,1],[3,military.AMMO,14]]
        w.frames["inv"]["main"]["slots"]=[]
        install(w,"guard-south",military.TOWER,[3,1],949,ammo=[])
        w.registry.refresh(w)
        gun=w.registry.local(w.surface,military.TOWER)[0]
        self.assertIsNone(military.reload_tower(w,gun,target=20))
        w.frames["inv"]["main"]["slots"]=[[1,military.AMMO,12]]
        step=military.reload_tower(w,gun,target=20)
        self.assertEqual((step.name,step.args["item"]),("insert",military.AMMO))

    def test_guard_restores_station_even_after_another_attack(self):
        from faiThink.plan.security import guard_station
        w=board()
        w.frames["inv"]["main"]["slots"]=[[1,military.TOWER,1]]
        build(w,"bus-power",[part("boiler",2,1.5)],kind="belt-power")
        w.local["breaches"]=[dict(tick=w.tick, lost=10,hits=50,waves=1,pos=[2,1.5])]
        elsewhere=dict(tick=w.tick,lost=1,hits=2,waves=1,pos=[50,35])
        step=guard_station(w,dict(attack=elsewhere,source=None,risk=3))
        self.assertEqual(step.project,"guard-power")
        self.assertEqual(step.name,"place")
        w.local["breaches"]=[]
        self.assertEqual(guard_station(w,dict(attack=None,source=None,risk=0)).key,step.key)
        self.assertEqual(len(w.registry.projects["guard-power"]["parts"]),1)

    def test_stranded_repair_research_respects_actual_belt_permissions(self):
        from faiThink.social.ownership import check
        from faiThink.tests.offline.test_science_stall import observe
        w=board()
        observe(w,1,.08)
        w.frames["research"].update(researched=["automation-science-pack","automation"],current="repair-pack")
        w.research_since=w.tick-2000
        w.frames["inv"]["main"]["slots"]=[[1,"lab",1]]
        build(w,"bus-laboratory",[part("lab",4.5,4.5)],transport="belt")["status"]="planned"
        self.assertIsNone(district.finish_repairs(w))
        p=w.registry.register("lab-1",w.surface,w.tick,"lab",
              [part("lab",8.5,8.5),part("wooden-chest",8.5,11.5)],lab=[8.5,8.5])
        p["status"]="degraded"
        action=district.finish_repairs(w)
        self.assertEqual((action.name,action.project),("place","lab-1"))
        row=install(w,p["id"],"lab",[8.5,8.5],679,status="missing_science_packs",electric_net=1)
        w.registry.refresh(w)
        w.frames["inv"]["main"]["slots"]=[[1,"automation-science-pack",25]]
        step=district.finish_repairs(w)
        self.assertEqual((step.name,step.args["count"],step.args["entity"]),("insert",23,679))
        self.assertIsNone(check(w,step))
        self.assertEqual(p["status"],"degraded")
        row["status"]="working"
        self.assertIsNone(district.finish_repairs(w))
        row["status"]="missing_science_packs"
        w.frames["research"]["current"]="stone-wall"
        self.assertIsNone(district.finish_repairs(w))

    def test_damaged_bootstrap_lab_is_rebuilt_before_feeding_it(self):
        w=board()
        w.mem.pop("factory_bus")
        w.registry.projects.update({"lab-1":dict(status="degraded"),
                                    "steam-1":dict(pole=[2.5,2.5],status="running")})
        with patch.object(district,"next_research",return_value=None),patch(
                "faiThink.skills.power.lab_array",return_value=(False,"rebuild")):
            self.assertEqual(district.bootstrap(w,None),"rebuild")

    def test_offscreen_loss_keeps_ownership_until_actual_visit(self):
        from faiThink.plan.field_repair import pending_losses,respond
        from faiThink.core.registry import slot_key
        w=board()
        p=build(w,"bus-oil-1",[part("pipe",155.5,12.5)])
        pos=position(p["parts"][0])
        row=dict(name="pipe",pos=pos,unit=403)
        w.registry.installed(w.surface,row,p["id"],w.tick-500)
        w.local["attacks"]=[dict(pos=pos,name="pipe",lost=True,tick=w.tick-120)]
        key=slot_key(w.surface,pos)
        with patch.object(w,"fresh",return_value=True):
            self.assertEqual(respond(w).project,"inspect-damage")
        self.assertIn(key,w.registry.owned)
        w.local["attacks"]=[]
        self.assertEqual(len(list(pending_losses(w))),1)
        w.view["origin"]=[32,-64]
        w.registry.refresh(w)
        self.assertEqual(p["status"],"degraded")
        self.assertEqual(list(pending_losses(w)),[])
        self.assertNotIn(key,w.registry.owned)

    def test_well_kit_and_defense_after_offscreen_raid(self):
        from faiThink.plan.field_repair import respond
        w=board()
        q=[156.5,10.5]
        p=w.registry.register("well-1",w.surface,w.tick-2000,"well",[part("pumpjack",*q)],drill=q)
        p.update(started=w.tick-1600,status="running")
        w.registry.installed(w.surface,dict(name="pumpjack",pos=q,unit=80),"well-1",w.tick-900)
        w.local["attacks"]=[dict(pos=q,name="pumpjack",lost=True,tick=w.tick-300)]
        with patch.object(w,"fresh",return_value=True),patch("faiThink.skills.logistics_self.supply") as supply:
            supply.return_value=(False,"prepare")
            self.assertEqual(respond(w),"prepare")
            bill=supply.call_args.args[1]
            self.assertEqual(bill["pumpjack"],1)
            self.assertEqual(bill["gun-turret"],2)
            self.assertGreaterEqual(bill[military.AMMO],2*w.cfg["reflex"]["ammo_min"])
            supply.return_value=(True,None)
            action=respond(w)
            self.assertEqual((action.name,action.project),("walk_to","guard-well"))
            w.view["origin"]=[32,-64]
            w.registry.refresh(w)
            self.assertEqual(p["status"],"degraded")
            with patch("faiThink.planners.defense.cover",return_value=None),patch("faiThink.skills.oil.well",return_value=(False,"restore")):
                self.assertEqual(respond(w),"restore")
            self.assertEqual(supply.call_count,2)

    def test_defer_unreachable_wall_before_returning_or_spending_bricks(self):
        from faiThink.planners.defense import barricade
        from faiThink.skills.base import place
        w=board()
        pid="wall-north"
        segment=part("stone-wall",.5,-85.5)
        p=w.registry.register(pid,w.surface,w.tick,"wall",[segment])
        key=place(segment,pid,"").key
        w.mem["failures"][key]=dict(tick=w.tick-6100,count=2,failure="unreachable")
        w.frames["inv"]["main"]["slots"]=[[1,"stone-brick",50]]
        self.assertIsNone(barricade(w,pid,[]))
        w.frames["inv"]["main"]["slots"].append([2,"stone-wall",1])
        self.assertIsNone(barricade(w,pid,[]))
        self.assertNotEqual(p["status"],"running")
        p["parts"].append(part("stone-wall",2.5,2.5))
        self.assertEqual(barricade(w,pid,[]).expect["pos"],[2.5,2.5])
        w.mem["industrial"]=dict(alert="stalled")
        w.mem["under_attack"]=w.tick-1200
        self.assertIsNone(barricade(w,pid,[]))
        w.mem["under_attack"]=w.tick
        self.assertEqual(barricade(w,pid,[]).name,"place")

    def test_unreachable_wall_does_not_pull_builder_back_across_view_boundary(self):
        w=board()
        w.frames["research"].update(researched=["repair-pack"])
        w.frames["inv"]["main"]["slots"]=[[1,military.PACK,3]]
        pos=[.5,-85.5]
        row=dict(name="stone-wall",pos=pos,unit=473,health=343,max_health=350)
        w.registry.installed(w.surface,row,"wall-north",w.tick)
        w.registry.local(w.surface)[0].update(row)
        self.assertEqual(military.repair(w).name,"walk_to")
        w.mem["failures"][f"repair:repair::{pos}"]=dict(tick=w.tick-6000,count=4,error="repair made no progress")
        self.assertIsNone(military.repair(w))
        other=install(w,"guard-power",military.TOWER,[4,0],488,health=212,max_health=400)
        w.registry.refresh(w)
        self.assertEqual(military.repair(w).args["entity"],other["unit"])

    def test_repair_clears_obstruction_then_retries_other_targets(self):
        w=base()
        row=tower(w)
        row.update(health=300,max_health=400)
        w.registry.refresh(w)
        w.me["pos"]=[row["pos"][0]+3,row["pos"][1]]
        first=military.repair(w)
        w.mem["failures"][first.key]=dict(tick=w.tick,count=2,error="repair made no progress")
        w.view["trees"]=[[row["pos"][0],row["pos"][1]+1.5]]
        step=military.repair(w)
        self.assertEqual(step.name,"mine")
        self.assertEqual(step.args["target"],w.view["trees"][0])
        w.mem["failures"][step.key]=dict(tick=w.tick,count=1)
        self.assertIsNone(military.repair(w))

    def test_destroyed_empty_drill_does_not_strand_the_other_eight(self):
        from faiThink.skills.district import survey
        w=board()
        drill=part(feed.DRILL,.5,3.5,"north")
        belt=part(feed.BELT,.5,1.5,"east",section="iron-ore")
        p=build(w,"bus-mine-iron-ore",[drill,belt],kind="belt-mine")
        install(w,p["id"],feed.DRILL,position(drill),901,status="no_minable_resources")
        w.by_pos.clear()
        w.registry.refresh(w)
        self.assertEqual(survey(w,p)[0],[belt])
        self.assertEqual(w.mem["factory_bus"]["count"],1)
        self.assertFalse(w.registry.owned)
        p["status"]="installed"
        self.assertEqual(feed.replacement(w,"iron-ore"),0)
        self.assertEqual(survey(w,p)[0],[belt])
        self.assertEqual(w.mem["factory_bus"]["count"],1)

        self.assertIsNone(district.inspection_machine(p))
        live = part(feed.DRILL, 5.5, 3.5, "north")
        p["parts"].append(live)
        self.assertIs(district.inspection_machine(p), live)

    def test_dry_rejection_requires_the_exact_slot_and_prior_ownership(self):
        from faiThink.skills.district import survey
        from faiThink.skills.base import place
        w=board()
        drill=part(feed.DRILL,.5,3.5,"north")
        p=build(w,"bus-expand-iron-ore",[drill],kind="belt-mine")
        key=place(drill,p["id"],"").key
        fail=w.mem["failures"][key]=dict(failure="invalid",error="no resource in the electric-mining-drill mining area at [0.5, 3.5]")
        self.assertEqual(survey(w,p)[0],[drill])
        install(w,p["id"],feed.DRILL,position(drill),902,status="working")
        w.by_pos.clear()
        w.registry.refresh(w)
        fail["failure"]="interrupted"
        self.assertEqual(survey(w,p)[0],[drill])
        fail["failure"]="invalid"
        self.assertEqual(survey(w,p)[0],[])
        self.assertEqual(w.mem["factory_bus"]["count"],0)

    def test_kiln_repair_does_not_prioritize_a_different_ore(self):
        import asyncio
        from faiThink.plan.progress import kiln_duty,mine_priority
        w=board()
        bus=w.mem["factory_bus"]
        bus["oil_connected"]=True
        bus["stages"].update(blue=[],kiln=[])
        w.mem.update(goal="auto",under_attack=0)
        for i,name in enumerate(("coal","stone")):
            p=build(w,"bus-reserve-"+name+"-1",[part(feed.DRILL,20.5+6*i,13.5)],
                    kind="belt-mine",reserve_ore=name,exhausted=0,transport="belt",label=name)
            p.pop("installed")
            p.update(status="building")
        self.assertTrue(kiln_duty(w,bus))
        self.assertEqual(mine_priority(w,bus),725)
        with patch.object(feed,"construct",side_effect=lambda wm,p:p["id"]):
            self.assertEqual(asyncio.run(feed.restore(w,Mock())),"bus-reserve-stone-1")
        w.me["pos"]=[-155,-210]
        self.assertFalse(kiln_duty(w,bus))
        w.me["pos"]=[0,0]
        w.registry.projects["bus-reserve-stone-1"]["created_tick"]=w.tick-7200
        self.assertFalse(kiln_duty(w,bus))

    def test_resume_stone_after_other_repairs_expire_its_first_shift(self):
        import asyncio
        from faiThink.plan.progress import kiln_duty
        w=board()
        bus=w.mem["factory_bus"]
        bus["oil_connected"]=True
        bus["stages"].update(blue=[],kiln=[])
        w.mem.update(goal="auto",under_attack=0)
        build(w,"bus-mine-stone",[part(feed.DRILL,23.5,15.5)],kind="belt-mine")
        install(w,"bus-mine-stone",feed.DRILL,[23.5,15.5],1800,status="no_minable_resources")
        name="bus-reserve-stone-1"
        p=build(w,name,[part(feed.DRILL,28.5,16.5),part(feed.BELT,28.5,14.5)],
                kind="belt-mine",reserve_ore="stone",exhausted=0,transport="belt",label="stone")
        p.pop("installed")
        p.update(status="building",created_tick=w.tick-155000)
        self.assertFalse(kiln_duty(w,bus))
        install(w,name,feed.BELT,[28.5,14.5],1801)
        self.assertTrue(kiln_duty(w,bus))
        with patch.object(feed,"construct",side_effect=lambda wm,p:p["id"]):
            self.assertEqual(asyncio.run(feed.restore(w,Mock())),name)
            p["kiln_clock"]["tick"]=w.tick-5400
            self.assertIsNone(asyncio.run(feed.restore(w,Mock())))
        self.assertFalse(kiln_duty(w,bus))
        p["kiln_retry"]=w.tick
        self.assertTrue(kiln_duty(w,bus))
        p["owner"]="foreign"
        self.assertFalse(kiln_duty(w,bus))

    def test_expired_remote_stone_and_rail_orders_take_turns(self):
        from faiThink.plan.progress import kiln_duty
        w=board()
        bus=w.mem["factory_bus"]
        bus.update(oil_connected=True)
        bus["stages"].update(blue=[],kiln=[])
        w.mem.update(goal="auto",under_attack=0)
        build(w,"bus-mine-stone",[part(feed.DRILL,23.5,15.5),part(feed.DRILL,26.5,15.5)],kind="belt-mine")
        install(w,"bus-mine-stone",feed.DRILL,[23.5,15.5],1800,status="no_minable_resources")
        install(w,"bus-mine-stone",feed.DRILL,[26.5,15.5],1801,status="working")
        name="bus-reserve-stone-2"
        p=build(w,name,[part(feed.DRILL,170.5,16.5),part(feed.BELT,170.5,14.5)],
                kind="belt-mine",reserve_ore="stone",resource="stone",regional_mine=[170.5,14.5],
                exhausted=0,transport="belt",label="stone")
        p.pop("installed")
        p.update(status="building",created_tick=w.tick-16000)
        with patch("faiThink.plan.rail_reserve.duty",return_value={"pid":"healthy-copper"}):
            self.assertFalse(kiln_duty(w,bus))
            bus["current"]=name
            p["kiln_clock"]=dict(tick=w.tick-200)
            w.me["pos"]=[167,16]
            self.assertTrue(kiln_duty(w,bus))
        w.me["pos"]=[10,10]
        with patch("faiThink.plan.rail_reserve.duty",return_value=None):
            self.assertTrue(kiln_duty(w,bus))
            p.update(kiln_retry=w.tick+60)
            self.assertFalse(kiln_duty(w,bus))

    def test_kiln_can_fill_a_half_empty_starter_seam_before_the_final_drill_expires(self):
        w=board()
        w.mem["goal"]="auto"
        bus=w.mem["factory_bus"]
        bus["oil_connected"]=True
        for stage in ("blue","kiln","concrete","military-science-pack"):
            bus["stages"][stage]=[]
        for i,name in enumerate(("concrete","military-science-pack")):
            build(w,"bus-"+name,[part(feed.BELT,22.5+i,5.5)],transport="belt",produced_tick=1)
        rows=[part(feed.DRILL,4*i+.5,10.5) for i in range(2)]
        build(w,"bus-mine-stone",rows,kind="belt-mine",transport="belt",produced_tick=1)
        for i,r in enumerate(rows):
            install(w,"bus-mine-stone",feed.DRILL,position(r),805+i,
                    status="working" if i else "no_minable_resources")
        target=part(feed.BELT,4.5,12.5,material="stone")
        build(w,"bus-kiln-link-mine-stone-stone",[target])
        self.assertEqual(feed.links(w,"stone",0),[target])
        self.assertFalse(feed.links(w,"stone",1))
        fuel=part(feed.BELT,3.5,12.5,material="coal")
        build(w,"bus-kiln-link-mine-factory-coal-coal",[fuel])
        self.assertEqual(feed.links(w,"coal",1),[fuel])
        self.assertFalse(feed.links(w,"coal",0))
        build(w,"bus-stone-brick",[part("stone-furnace",8+i*2,14) for i in range(2)],
              transport="belt",produced_tick=1)
        for i in range(2):
            install(w,"bus-stone-brick","stone-furnace",[8+i*2,14],520+i,status="no_ingredients")
        self.assertEqual(feed.replacement(w,"stone"),0)
        last=w.registry.local(w.surface,feed.DRILL)[-1]
        for status in ("no_power","waiting_for_space_in_destination"):
            last["status"]=status
            self.assertIsNone(feed.replacement(w,"stone"))
        last["status"]="working"
        kiln=w.registry.local(w.surface,"stone-furnace")[0]
        kiln["status"]="full_output"
        self.assertIsNone(feed.replacement(w,"stone"))
        kiln["status"]="working"
        self.assertEqual(feed.replacement(w,"stone"),0)
        build(w,"bus-reserve-stone-1",[part(feed.DRILL,14.5,10.5)],kind="belt-mine",
              reserve_ore="stone",exhausted=0)
        self.assertIsNone(feed.replacement(w,"stone"))

    def test_save_the_last_iron_for_a_new_upstream_belt(self):
        w=board()
        ore="iron-ore"
        for group,pid in enumerate(("bus-mine-"+ore,"bus-second-"+ore)):
            rows=[part(feed.DRILL,4*i+.5,10*group+.5) for i in range(5)]
            build(w,pid,rows,kind="belt-mine")
            for i,r in enumerate(rows):
                install(w,pid,feed.DRILL,position(r),810+10*group+i,
                        status="no_minable_resources" if not group else "working")
        last=w.registry.local(w.surface,feed.DRILL)[-1]
        last["status"]="no_minable_resources"
        self.assertIsNone(feed.replacement(w,ore))  # use existing ore first
        build(w,"bus-crossfeed-"+ore,[part(feed.BELT,3.5,5.5,"north")],exhausted=0)
        self.assertEqual(feed.replacement(w,ore),1)
        last["status"]="no_power"
        self.assertIsNone(feed.replacement(w,ore))
        last["status"]="no_minable_resources"
        other=part(feed.DRILL,32.5,4.5)
        backup=build(w,"bus-reserve-iron-ore-1",[other],kind="belt-mine",reserve_ore=ore,exhausted=1)
        ls=w.registry.local(w.surface,feed.DRILL)
        ls[-2]["status"]="no_minable_resources"
        install(w,backup["id"],feed.DRILL,position(other),871,status="working")
        self.assertIsNone(feed.replacement(w,ore))
        w.registry.local(w.surface,feed.DRILL)[-1]["status"]="no_minable_resources"
        self.assertEqual(feed.replacement(w,ore),1)
        backup["status"]="degraded"
        self.assertIsNone(feed.replacement(w,ore))

    def test_reserve_mine_must_also_be_dry_before_replanning(self):
        w=board()
        ore="coal"
        pid="bus-mine-coal"
        belt=part(feed.BELT,.5,1.5,"east",section=ore)
        drill=part(feed.DRILL,.5,3.5,"north",section=ore)
        build(w,pid,[belt,drill],kind="belt-mine",resource=ore)
        install(w,pid,feed.DRILL,position(drill),801,status="no_minable_resources")
        self.assertEqual(feed.links(w,ore,0),[belt])
        self.assertEqual(feed.replacement(w,ore),0)
        other=part(feed.DRILL,9.5,4.5,"north",section=ore)
        backup=build(w,"bus-reserve-coal-1",[other],kind="belt-mine",reserve_ore=ore,exhausted=0)
        install(w,backup["id"],feed.DRILL,position(other),802,status="working")
        self.assertIsNone(feed.replacement(w,ore))
        w.registry.local(w.surface,feed.DRILL)[1]["status"]="no_minable_resources"
        self.assertEqual(feed.replacement(w,ore),0)

    def test_successful_harvest_skips_stale_tree_and_stays_in_one_small_patch(self):
        from faiThink.skills.gather import harvested,extra_timber
        w=board()
        w.view["trees"]=[[2,0],[5,0],[23,0]]
        one=gather(w,"wood",1,"bus-test")
        harvested(w,one)
        self.assertEqual(gather(w,"wood",1,"bus-test").args["target"],[5,0])
        two=extra_timber(w,"bus-test")
        self.assertEqual(two.args["target"],[5,0])
        self.assertIsNone(extra_timber(w,"other"))
        w.view["enemies"]=[["small-biter","unit",10,1]]
        self.assertIsNone(extra_timber(w,"bus-test"))
        w.view["enemies"]=[]
        harvested(w,two)
        self.assertIsNone(extra_timber(w,"bus-test"))
        w.view["trees"].append([7,0])
        w.local["wood_trip"]["since"]-=1200
        self.assertIsNone(extra_timber(w,"bus-test"))

    def test_harvest_trip_remembers_enemies_outside_the_next_view(self):
        from faiThink.skills.gather import safe_route
        w=board()
        w.view["enemies"]=[["small-biter","unit",53,38,15]]
        self.assertFalse(safe_route(w,"wood")([80,50]))
        w.view["enemies"]=[]
        self.assertFalse(safe_route(w,"wood")([80,50]))
        self.assertTrue(safe_route(w,"wood")([-90,50]))
        w.local["harvest_threats"]["4,3"]["tick"]-=5401
        self.assertTrue(safe_route(w,"wood")([80,50]))

    def test_view_edge_does_not_turn_an_active_wood_trip_around(self):
        w=board()
        w.local["scouting"]={"bus-build:wood":dict(pos=[-125,0],progress=w.tick,frontier=False,
                            distance=125,step="walk",sent=w.tick)}
        w.local["resources"]={"wood":{"trees:-4,0":dict(pos=[-125,0])}}
        w.view["trees"]=[[70,0]]
        self.assertLess(gather(w,"wood",1,"bus-build").args["x"],0)
        w.view["trees"].append([15,0])
        self.assertEqual(gather(w,"wood",1,"bus-build").args["target"],[15,0])

    def test_stone_collection_avoids_a_visible_raid_and_selects_a_specific_rock(self):
        w=board()
        w.view["rocks"]=[["big-rock",8,0],["huge-rock",-13,0]]
        w.view["enemies"]=[["small-biter","unit",34,0,15]]
        step=gather(w,"stone",10,"bus-power")
        self.assertEqual(step.args["target"],[-13,0])
        self.assertEqual(step.args["exact_natural"],"huge-rock")
        self.assertEqual(step.expect["item"],"stone")

    def test_walking_to_a_rock_cannot_forget_a_mining_failure(self):
        w=board()
        w.view["rocks"]=[["big-sand-rock",15,0],["huge-rock",35,0]]
        mine=gather(w,"stone",10,"power")
        w.mem["failures"][mine.key]=dict(tick=w.tick,count=1)
        w.me["pos"]=[-10,0]
        step=gather(w,"stone",10,"power")
        self.assertEqual(step.name,"walk_to")
        self.assertEqual(step.expect.get("destination",step.expect["pos"]),[35,0])

    def test_wood_plans_one_safe_tree_even_when_another_is_closer(self):
        w = board()
        w.view["trees"] = [[2,0],[-12,0]]
        w.local["nests"] = dict(n=dict(pos=[28,0]))
        step = gather(w, "wood", 20, "opening")
        self.assertEqual((step.args["target"], step.args["count"]), ([-12,0],1))
        self.assertEqual(step.expect["item"],"wood")

    def test_belt_drift_only_completes_final_approach_within_interaction_range(self):
        from faiThink.exec.executor import observed
        from faiThink.skills.base import approach, place
        w=board()
        w.me.update(build_distance=10,walking=False)
        action=place(part("inserter",16.5,.5),"bus-iron-plate","")
        step=approach(w,action)
        self.assertEqual(step.expect["interaction"],[16.5,.5])
        w.me["pos"]=[12.5,1.5]
        self.assertTrue(observed(w,step))
        self.assertFalse(observed(w,action))
        self.assertFalse(observed(w,walk(w,step.expect["pos"],"普通目的地",tol=.1)))
        w.me["walking"]=True
        self.assertFalse(observed(w,step))
        w.me.update(pos=[4.5,.5],walking=False)
        self.assertFalse(observed(w,step))
        far=approach(w,place(part("inserter",72.5,.5),"bus-iron-plate",""))
        self.assertNotIn("interaction",far.expect)
        self.assertEqual(step.args["tol"],1)
        self.assertGreaterEqual(far.args["tol"],2.5)
        w.me["pos"]=[far.args["x"]-2.5,far.args["y"]]
        self.assertTrue(observed(w,far))
        w.me["pos"]=[4.5,.5]
        w.view["entities"]=[dict(type="transport-belt",pos=far.expect["pos"])]
        revised=approach(w,place(part("inserter",72.5,.5),"bus-iron-plate",""))
        self.assertLess(revised.args["x"],far.args["x"])

    def test_across_water_walk_uses_reachable_side(self):
        w = board()
        # A U-shaped detour is necessary even though the straight waypoint is dry.
        for i in range(60,100):
            line = w.view["grid"][i]
            w.view["grid"][i] = line[:90]+"W"+line[91:]
        step = walk(w,[65.5,.5],"巡检",project="repair")
        w.mem["failures"][step.key]=dict(tick=w.tick,count=1,failure="unreachable")
        step2 = walk(w,[65.5,.5],"巡检",project="repair")
        self.assertNotEqual(step.key, step2.key)
        self.assertGreater(abs(step2.args["y"]), 10)
        self.assertEqual(w.tile(step2.expect["pos"]), ".")

    def test_equipped_ammo_counts_towards_take_receipt(self):
        from types import SimpleNamespace
        with patch.object(sys,"path",[str(CLIENT),*sys.path]):
            import skills
        inv=dict(main=dict(slots=[]),ammo=dict(slots=[[1,"firearm-magazine",12]]))
        hp=SimpleNamespace(perc=dict(inv=inv,self={}))
        with patch.object(skills,"cursor",return_value=None):
            before=skills.carried_inventory(hp)
            inv["ammo"]["slots"][0][2]+=28
            after=skills.carried_inventory(hp)
        self.assertEqual(after["firearm-magazine"]-before["firearm-magazine"],28)

    def test_tree_covering_same_turret_on_second_attempt(self):
        with patch.object(sys,"path",[str(CLIENT),*sys.path]):
            import skills
        target = dict(name="gun-turret",type="ammo-turret",unit=4966,pos=[58,-33])
        tree = ["tree-03",[58.13,-31.06]]
        with patch.object(skills,"view",return_value=dict(entities=[target])):
            first = skills.click_point(None,target)
            second = skills.click_point(None,target,avoid=tree)
        def inside(point, box):
            x,y=point
            return box[0]<x<box[2] and box[1]<y<box[3]
        box = skills.sel_box(tree[0],*tree[1])
        self.assertTrue(inside(first,box))
        self.assertFalse(inside(second,box))
        self.assertTrue(inside(second,skills.sel_box(target["name"],*target["pos"])))

    def test_turret_failure_is_local_and_queue_does_not_oscillate(self):
        w = base()
        tower(w)
        step = military.reload_tower(w,w.registry.local(w.surface,"gun-turret")[0])
        w.mem["failures"][step.key] = dict(tick=w.tick,count=3)
        self.assertIsNone(military.reload_tower(w,w.registry.local(w.surface,"gun-turret")[0]))
        w.me["crafting_queue"] = [[military.AMMO,20]]
        self.assertIsNone(military.unload(w,"guard",30))
        self.assertIsNotNone(military.unload(w,"guard",10,minimum=10))

    def test_depleted_whole_outlet_and_verified_link(self):
        w=board()
        ore="iron-ore"
        # Both drills on the original outlet must be dry. All crossings are
        # derived from belt positions, with no hard-coded save coordinates.
        for i,(pid,y) in enumerate((("bus-mine-"+ore,.5),("bus-expand-"+ore,.5),("bus-second-"+ore,3.5))):
            r=part(feed.DRILL,-5.5-i*4,y,"east",section=ore)
            build(w,pid,[r],kind="belt-mine",resource=ore)
            install(w,pid,r["item"],position(r),500+i,status="no_minable_resources" if not i else "working")
        for i,pid in enumerate(("bus-link-mine-iron-ore-iron-ore","bus-second-link-second-iron-ore-iron-ore")):
            r=part(feed.BELT,.5,.5+3*i,"east",material=ore)
            build(w,pid,[r])
            install(w,pid,r["item"],position(r),600+i,dir=4,type=feed.BELT)
        self.assertIsNone(feed.depleted(w,ore))
        w.registry.local(w.surface,feed.DRILL)[1].update(status="no_minable_resources")
        self.assertEqual(feed.depleted(w,ore),0)
        crossings = list(feed.crossings(w,ore,0))
        self.assertEqual(len(crossings),1)
        self.assertEqual(crossings[0][-1],"north")
        w.registry.projects["bus-link-mine-iron-ore-iron-ore"]["parts"][0]["material"]="copper-ore"
        self.assertFalse(list(feed.crossings(w,ore,0)))
        w.registry.local(w.surface,feed.DRILL)[2]["status"]="no_minable_resources"
        self.assertIsNone(feed.depleted(w,ore))

    def test_lost_iron_supply_uses_owned_drills_without_waiting_for_the_other_seven(self):
        w=board()
        smelt=build(w,"bus-iron-plate",[part("stone-furnace",4,4)],kind="belt-smelt")
        smelt["produced_tick"]=w.tick
        p=build(w,"bus-expand-iron-ore",[part(feed.DRILL,-40.5+i*4,12.5) for i in range(9)],
                kind="belt-mine",resource="iron-ore",transport="belt")
        p.update(status="building",shopping={feed.DRILL:9})
        w.frames["inv"]["main"]["slots"]=[[1,feed.DRILL,2],[2,"iron-plate",1]]
        with patch.object(w,"fresh",return_value=True):
            step=district.recover_iron(w)
            self.assertEqual((step.name,step.args["item"]),("place",feed.DRILL))
            w.frames["inv"]["main"]["slots"]=[]
            district.recover_iron(w)
            self.assertEqual(p["shopping"][feed.DRILL],1)
            w.registry.projects["bus-second-iron-plate"]=dict(produced_tick=w.tick)
            self.assertIsNone(district.recover_iron(w))

    def test_power_recovery_keeps_priority_until_repaired(self):
        w=board()
        from faiThink.social.ownership import check
        p=build(w,"bus-power",[part("boiler",8.5,.5)],kind="belt-power",transport="belt")
        self.assertIsNone(district.power_damage(w))
        p["status"]="degraded"
        with patch.object(district,"construct",return_value="rebuild"):
            self.assertEqual(district.restore_power(w),"rebuild")
            p["status"]="building"
            self.assertEqual(district.restore_power(w),"rebuild")
        p["status"]="running"
        row=install(w,p["id"],"boiler",[8.5,.5],700,status="no_fuel")
        install(w,"lab","lab",[12.5,.5],701,status="no_power")
        w.frames["inv"]["main"]["slots"]=[[1,"coal",80]]
        self.assertIsNone(district.restore_power(w))
        starter=w.registry.register("steam-1",w.surface,w.tick,"steam",
                  [part("boiler",2.5,.5)],burners=[[2.5,.5]],pole=[4.5,.5])
        starter["status"]="running"
        startup=install(w,starter["id"],"boiler",[2.5,.5],702,status="no_fuel")
        step=district.restore_power(w)
        self.assertEqual((step.name,step.project,step.args["entity"]),("fuel","steam-1",702))
        self.assertTrue(step.expect["black_start"])
        self.assertIsNone(check(w,step))
        w.mem["factory_bus"]["last_prime"]=w.tick
        self.assertIsNone(district.restore_power(w))
        w.mem["factory_bus"].pop("last_prime")
        bank=build(w,"bus-regional-power",[part("steam-engine",21.5,.5)])
        gen=install(w,bank["id"],"steam-engine",[21.5,.5],703,status="working",electric_net=9)
        w.mem["power"]=dict(network=9,capacity_kw=900)
        w.registry.refresh(w)
        self.assertIsNone(district.restore_power(w))
        self.assertIsNone(district.fuel(w))
        gen.update(status="no_input_fluid")
        w.registry.refresh(w)
        self.assertTrue(district.restore_power(w).expect["black_start"])
        row["status"]="working"
        w.registry.refresh(w)
        self.assertIsNone(district.restore_power(w))
        row["status"]="no_fuel"
        w.registry.refresh(w)
        startup["unit"]+=1
        self.assertIsNone(district.restore_power(w))

    def test_in_progress_launch_keeps_stage_without_forging_rate_milestones(self):
        w=board()
        w.mem["factory_bus"]["launch_phase"]="M5.2"
        w.registry.projects["bus-chemical-science-pack"]=dict(product="chemical-science-pack",
            surface=w.surface,status="commissioning",transport="belt",produced_tick=w.tick)
        district.update(w,Mock())
        self.assertEqual(w.mem["milestone"],"M5.2")
        self.assertNotIn("M3.5",w.mem["finished"])
        self.assertNotIn("M5.2",w.mem["finished"])

    def test_chemical_machine_waits_for_actual_recipe_unlock(self):
        w=board()
        r=part("chemical-plant",2.5,1.5,recipe="plastic-bar")
        p=build(w,"bus-petrochem",[r],stage="blue")
        install(w,p["id"],r["item"],position(r),999,type="assembling-machine",dir=0)
        with patch.object(w,"fresh",return_value=True):
            self.assertIsNone(construct(w,p))
            self.assertEqual(p["status"],"awaiting-research")
            district.update(w,Mock())
            self.assertEqual(p["status"],"awaiting-research")
            w.frames["research"]["researched"] = ["plastics"]
            district.update(w,Mock())
            self.assertEqual(p["status"],"building")
            self.assertEqual(construct(w,p).args["recipe"],"plastic-bar")
        self.assertNotIn("M3.3",w.mem["finished"])

    def test_advanced_survey_tracks_distant_inputs_not_initial_spawn(self):
        from faiThink.planners.industry_bus import CPU,LDS,FUEL
        w=board()
        bus=w.mem["factory_bus"]
        ports={CPU:[-196.5,88.5],LDS:[-112.5,12.5],FUEL:[-144.5,-20.5]}
        bus["spares"]=[dict(item=k,kind="output",feed_from=q) for k,q in ports.items()]
        centers=extensions.workshop_centers(w,"rocket-silo",[.5,.5])
        self.assertEqual(len(centers),len(set(map(tuple,centers))))
        self.assertTrue(all(abs(a-b)<80 for p in ports.values() for a,b in zip(p,centers[0])))
        self.assertLess(centers[0][0],-96)
        w.me["pos"]=[48.5,-64.5]
        self.assertEqual(centers,extensions.workshop_centers(w,"rocket-silo",[.5,.5]))

    def test_chemical_survey_visits_all_port_regions(self):
        ports=[[3.5,23.5],[-20.5,.5],[-41.5,-45.5],[9.5,25.5],[14.5,-2.5]]
        for cursor in range(9):
            center = extensions.chemical_center(ports,[-16,11],cursor)
            self.assertTrue(all(abs(a-b)<80 for p in ports for a,b in zip(center,p)))


class AllocationRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_memory_error_replays_committed_intent_as_readback_only(self):
        from dataclasses import asdict
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from faiThink.core.runtime import Runtime
        from faiThink.core.store import Store
        from faiThink.skills.base import Step
        w=board()
        w.me.update(health=250,connected=True)
        step=Step("craft",dict(recipe="transport-belt",count=1),
                  dict(kind="stock",item="transport-belt",before=0,delta=2),"bus-stock","备料")
        w.mem["pending"]=dict(step=asdict(step),surface=w.surface,tick=w.tick)
        w.mem["tick"]=w.tick
        w.mem["paused"]=True
        client=AsyncMock()
        p=Mock(wm=w,client=client)
        async def start(timeout):
            p.wm.observe(w.status, w.frames)
        p.start=AsyncMock(side_effect=start)
        with TemporaryDirectory() as d, Store(d) as store:
            store.commit(w.tick,"intent",w.mem["pending"],w.mem)
            run=Runtime(p, store, SimpleNamespace(minutes=None,attach=False))
            sessions=[]
            async def play():
                sessions.append(1)
                if len(sessions)==1:
                    w.mem.pop("pending")
                    w.mem["bad_write"]=True
                    raise ExceptionGroup("workers",[MemoryError()])
                self.assertNotIn("bad_write",run.wm.mem)
                self.assertTrue(run.wm.mem["paused"])
                self.assertEqual(run.wm.mem["pending"]["step"]["args"]["count"],1)
                run.executor._verify=AsyncMock(return_value=True)
                self.assertTrue(await run.executor.recover())
                self.assertTrue(run.executor._verify.await_count)
            run.session=play
            with patch("faiThink.core.runtime.asyncio.sleep",new=AsyncMock()):
                await run.run()
            self.assertEqual(len(sessions),2)
            client.cancel.assert_awaited_once()
            client.send.assert_not_awaited()
            self.assertTrue(store.recent("memory_recovered",1)[0]["pending"])
            self.assertNotIn("pending",store.load())

    async def test_raid_preempts_survey_and_empty_worker_error_is_recoverable(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import AsyncMock
        from faiThink.planners import survey_worker as survey
        w=board()
        w.me.update(health=250,connected=True)
        worker=Mock(returncode=None,communicate=AsyncMock(return_value=(b"",b"")),wait=AsyncMock())
        with TemporaryDirectory() as folder, patch.object(survey.asyncio,"create_subprocess_exec",
                new=AsyncMock(return_value=worker)),patch("faiThink.reflex.reflex.emergency",return_value=True) as danger:
            with self.assertRaises(InterruptedError):
                await survey.propose(w,w,Path(folder))
            worker.kill.assert_called_once()
            danger.return_value=False
            worker.returncode=2
            with self.assertRaisesRegex(ValueError,"返回码 2"):
                await survey.propose(w,w,Path(folder))

    async def test_unrelated_errors_do_not_restart_the_controller(self):
        from unittest.mock import AsyncMock
        from faiThink.core.runtime import Runtime
        run=Runtime(Mock(wm=board()),Mock(),Mock(minutes=None))
        run.session=AsyncMock(side_effect=ExceptionGroup("unrelated",[ValueError()]))
        run.finish=AsyncMock()
        with self.assertRaises(ExceptionGroup):
            await run.run()
        self.assertEqual(run.session.await_count,1)

