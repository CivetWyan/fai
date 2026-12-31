"""Nauvis launch preparation, protected construction and interrupted collection."""
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock,patch

from faiThink.core.registry import slot_key
from faiThink.plan.launch_window import STARTER,FLOOR,dispatch,starter_stock
from faiThink.plan.scheduler import Scheduler,Job
from faiThink.plan.workshop_guard import sheltered
from faiThink.skills.base import part,Step
from faiThink.skills.logistics_self import fetch
from faiThink.tests.offline.test_long_run import board,build,install


def base():
    w=board()
    w.mem.update(goal="auto")
    w.frames["research"]["researched"]=[*w.done,"rocket-silo"]
    b=w.mem["factory_bus"]
    b.update(oil_connected=True)
    b["stages"].update({"rocket-silo":["silo-1"],FLOOR:["bus-"+FLOOR]})
    s=build(w,"silo-1",[part("rocket-silo",24.5,15.5)],kind="silo",transport="belt",
            silo=[24.5,15.5],platform=dict(name="first"))
    install(w,s["id"],"rocket-silo",s["silo"],710)
    p=build(w,"bus-"+FLOOR,[part("assembling-machine-2",.5,.5)],kind="belt-line",
            bbox=[[-6,-5],[6,5]],robot_done=w.tick-450)
    install(w,p["id"],"assembling-machine-2",[.5,.5],711)
    pos=[3.5,4.5]
    box=build(w,"bus-pickup-"+FLOOR,[part("iron-chest",*pos)],kind="pickup",transport="belt",
              bins={FLOOR:dict(pos=pos)})
    install(w,box["id"],"iron-chest",pos,712,type="container",items=[[FLOOR,60]])
    w.registry.refresh(w)
    w.frames["inv"]["main"].update(free=35,slots=[[1,"steel-plate",20],[2,"processing-unit",20]])
    return w,s,w.registry.owned[slot_key(w.surface,pos)]


class Window(IsolatedAsyncioTestCase):
    def test_walk_during_last_prepaid_craft_without_counting_it_as_loaded(self):
        from faiThink.skills.launch import prepare_manifest
        w,s,_=base()
        w.commanded=("launch",)
        w.frames["world"]["platforms"]=[dict(name="first",index=1,location="nauvis",hub=dict(unit=900))]
        ship=w.frames["world"]["platforms"][0]
        s.update(platform=dict(name="first",index=1),departures=[dict(first=True)],
                 packing=dict(stamp=dict(unit=710,platform=1,first=False,before=1,cargo={FLOOR:3}),
                              remaining={FLOOR:3}))
        w.me["crafting_queue"]=[[FLOOR,3,False]]
        pending,step=prepare_manifest(w,s,ship,{FLOOR:3},False)
        self.assertTrue(pending)
        self.assertEqual(step.name,"walk_to")
        self.assertEqual(s["packing"]["remaining"],{FLOOR:3})
        self.assertEqual(len(s["departures"]),1)
        w.me["crafting_queue"]=[[FLOOR,2,False]]
        with patch("faiThink.skills.launch.supply",return_value=(False,None)):
            self.assertEqual(prepare_manifest(w,s,ship,{FLOOR:3},False),(True,None))
            w.me["crafting_queue"]=[[FLOOR,3,False]]
            w.mem["decision_stop"]=dict(at=w.tick)
            self.assertEqual(prepare_manifest(w,s,ship,{FLOOR:3},False),(True,None))

    def test_recover_funded_shipment_after_window_and_supply_line_expire(self):
        from faiThink.plan.launch_window import finish_manifest
        w,s,_=base()
        s.update(departures=[dict(first=True)],platform=dict(name="first",index=1))
        bus=w.mem["factory_bus"]
        bus.update(launch_window=dict(stamp=["orbit",1],at=w.tick-90000))
        w.registry.projects["bus-pickup-"+FLOOR]["status"]="degraded"
        ship=dict(index=1,hub=dict(unit=810,contents=[[FLOOR,100]]),location="nauvis")
        p=build(w,"orbit-white-1",[part("solar-panel",41.5,13.5)],kind="orbital",index=1,hub=810,silo_id=s["id"],
                plan=dict(material={FLOOR:150}),order=dict(before=1,cargo={FLOOR:50}))
        box=build(w,"silo-1-cargo",[part("steel-chest",24.5,23.5)],kind="storage")
        install(w,box["id"],"steel-chest",[24.5,23.5],713,type="container",items=[[FLOOR,50]])
        w.registry.refresh(w)
        row=w.registry.owned[slot_key(w.surface,[24.5,23.5])]
        silo=w.registry.owned[slot_key(w.surface,s["silo"])]
        silo.update(rocket_observation=dict(state="rocket_ready",tick=w.tick))
        with patch("faiThink.skills.launch.platform",return_value=ship):
            self.assertTrue(finish_manifest(w,bus,s))
            for target,key,value in ((row,"project","other"),(row,"last",w.tick-8100),(row,"items",[[FLOOR,49]]),
                                     (p,"hub",811),(ship["hub"],"contents",[[FLOOR,150]]),(p["order"],"before",0),
                                     (silo["rocket_observation"],"state","working")):
                with patch.dict(target,{key:value}):
                    self.assertFalse(finish_manifest(w,bus,s),key)

    def test_broken_outlet_allows_mixed_order_only_after_delivery(self):
        from faiThink.plan.launch_window import cargo_work
        w,s,_=base()
        s.update(departures=[dict(first=True),dict(first=False)],platform=dict(name="first",index=1))
        w.registry.projects["bus-pickup-"+FLOOR]["status"]="degraded"
        ship=dict(index=1,hub=dict(unit=810,contents=[[FLOOR,100]]),location="nauvis")
        p=build(w,"orbit-white-1",[part("solar-panel",41.5,13.5)],kind="orbital",index=1,hub=810,silo_id=s["id"],
                plan=dict(material={FLOOR:118,"inserter":10}),order=dict(before=1,cargo={FLOOR:50},stock={FLOOR:50}))
        silo=w.registry.owned[slot_key(w.surface,s["silo"])]
        silo.update(rocket_observation=dict(state="rocket_ready",parts=50,tick=w.tick))
        with patch("faiThink.skills.launch.platform",return_value=ship):
            self.assertEqual(cargo_work(w,s),{FLOOR:18,"inserter":10})
            self.assertEqual(p["order"]["before"],1)
            silo["rocket_observation"]["tick"]=w.tick-18000
            with patch.object(w,"visible",return_value=False):
                self.assertIsNone(cargo_work(w,s))
                self.assertEqual(cargo_work(w,s,inspection=True),{FLOOR:18,"inserter":10})
                ship["hub"]["contents"]=[[FLOOR,99]]
                self.assertIsNone(cargo_work(w,s,inspection=True))
            silo["rocket_observation"]["tick"]=w.tick
            ship["hub"]["contents"]=[[FLOOR,99]]
            self.assertIsNone(cargo_work(w,s))
            ship["hub"]["contents"]=[[FLOOR,110]]
            w.mem["shared"]=True
            self.assertIsNone(cargo_work(w,s))

    def test_collection_bridges_timeout_without_claiming_a_departure(self):
        from faiThink.plan.launch_window import finish_manifest
        from faiThink.skills.base import transfer
        from faiThink.skills.orbit import supplies
        w,s,_=base()
        s.update(departures=[dict(first=True)],platform=dict(name="first",index=1))
        bus=w.mem["factory_bus"]
        bus.update(launch_window=dict(stamp=["orbit",1],at=w.tick-8300))
        ship=dict(index=1,hub=dict(unit=810,contents=[[FLOOR,100]]),location="nauvis")
        p=build(w,"orbit-white-1",[part("solar-panel",41.5,13.5)],kind="orbital",index=1,hub=810,silo_id=s["id"],
                plan=dict(material={FLOOR:150}))
        take=transfer(w,"take",w.at([3.5,4.5]),FLOOR,50,s["id"],"装货")
        with patch("faiThink.skills.orbit.load",return_value=take):
            self.assertIs(supplies(w,s,p,ship)[1],take)
        self.assertFalse(finish_manifest(w,bus,s))
        w.mem.update(take.effects)
        ticket=w.mem["orbit_pickup"]
        ticket["at"]-=1600
        self.assertFalse(finish_manifest(w,bus,s))
        w.frames["inv"]["main"]["slots"].append([3,FLOOR,50])
        self.assertTrue(finish_manifest(w,bus,s))
        bus["mission"]=dict(job="launch-window",site=s["id"],start=w.tick-5900,best=-1,
                            progress=w.tick-5900,last=w.tick-200,until=-2,walking_only=True)
        agent=Scheduler(w,Mock()).missions
        self.assertEqual(agent.review(bus),"launch-window")
        self.assertEqual(bus["mission"]["progress"],ticket["at"])
        self.assertFalse(bus["mission"]["walking_only"])
        self.assertEqual(bus["mission"]["best"],-1)
        p["order"]["cargo"][FLOOR]=49
        self.assertFalse(finish_manifest(w,bus,s))
        p["order"]["cargo"][FLOOR]=50
        s["departures"].append(dict(first=False))
        self.assertFalse(finish_manifest(w,bus,s))
        self.assertIsNone(agent.review(bus))
        self.assertEqual(bus["mission_results"][-1][1],"confirmed")
        s["departures"].pop()
        ticket["at"]=w.tick-3600
        self.assertFalse(finish_manifest(w,bus,s))

    def test_verified_partial_load_keeps_the_same_silo_only_briefly(self):
        from faiThink.plan.launch_window import paid_handover
        w,s,e=base()
        s.update(departures=[dict(first=True)])
        w.mem.update(manifest_receipt=dict(at=w.tick-900,before=1,site="silo-1",unit=710))
        self.assertTrue(paid_handover(w))
        w.mem["manifest_receipt"]["unit"]=811
        self.assertFalse(paid_handover(w))
        w.mem["manifest_receipt"].update(unit=710,at=w.tick-2100)
        self.assertFalse(paid_handover(w))
        w.mem["manifest_receipt"]["at"]=w.tick
        s["departures"].append(dict(first=False))
        self.assertFalse(paid_handover(w))

    def test_short_mirror_lag_does_not_send_the_crew_across_the_base(self):
        w,s,e=base()
        self.enterContext(patch.object(w,"fresh",return_value=True))
        w.mem.update(active_job=dict(name="inspect-reserve"),last_verified_tick=w.tick-20,under_attack=w.tick-5000)
        w.me["health"]=250
        w.status["mirror_tick"]=w.tick-w.cfg["reflex"]["lag_caution_ticks"]
        scheduler=Scheduler(w,Mock())
        walk=Step("walk_to",{},dict(pos=[61,0]),"guard")
        order=Job("ammunition",720,None)
        self.assertTrue(scheduler.crossing_on_lag(order,walk))
        self.assertFalse(scheduler.crossing_on_lag(Job("ammunition",729,None),walk))
        w.view["enemies"]=[["small-biter","unit",0,2]]
        self.assertFalse(scheduler.crossing_on_lag(order,walk))
        w.view["enemies"]=[]
        w.mem["last_verified_tick"]-=70
        self.assertFalse(scheduler.crossing_on_lag(order,walk))

    def test_accepted_paid_patch_does_not_change_when_a_second_site_gets_closer(self):
        from faiThink.plan.missions import repair_offer
        from faiThink.plan.strategist import Strategist
        w,s,_=base()
        w.me["health"]=250
        b=w.mem["factory_bus"]
        s.update(departures=[dict(first=True)])
        w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",4]]
        scheduler=Scheduler(w,Mock())
        supervisor=scheduler.missions
        strategy=Strategist(w,Mock(),scheduler)
        for stage,xy in (("processing-unit",[3.5,7.5]),("rocket-fuel",[43.5,40.5])):
            site=build(w,"bus-"+stage,[part("transport-belt",*xy)],
                       stage=stage,transport="belt",kind="belt-line")
            b["stages"][stage]=[site["id"]]
            site.update(status="degraded",confirmed={slot_key(w.surface,xy):"transport-belt"})
        proposal=Job("launch-repair",725,lambda:None)
        supervisor.prepare(b,[proposal],strategy)
        key="bus-processing-unit"
        self.assertEqual(supervisor.selected.site,key)
        self.assertEqual(proposal.priority,728)
        step=proposal.propose()
        self.assertEqual(step.project,key)
        w.mem["active_job"]=dict(name="launch-repair",at=w.tick,last=w.tick)
        supervisor.selected_step(step,b,strategy)
        w.me["pos"]=[43,39]
        self.assertEqual(repair_offer(w,b).site,key)
        self.assertEqual(proposal.propose().project,key)
        self.assertEqual(supervisor.review(b),"launch-repair")
        install(w,key,"transport-belt",[3.5,7.5],803)
        supervisor.review(b)
        self.assertEqual(b["mission_results"][-1][1],"confirmed")
        self.assertEqual(repair_offer(w,b).site,"bus-rocket-fuel")
        self.assertIsNone(proposal.propose())
        w.mem["shared"]=True
        self.assertIsNone(repair_offer(w,b))

    def test_new_launch_repair_needs_real_stock_before_crafting(self):
        from faiThink.plan.missions import repair_offer,close_feed
        w,s,_=base()
        w.me["health"]=250
        w.frames["research"]["researched"].append("logistics")
        w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",5],[2,"iron-plate",9]]
        s.update(departures=[dict(first=True)])
        b=w.mem["factory_bus"]
        site=build(w,"blue",[part("underground-belt",6.5,4.5)],stage="processing-unit",
                   transport="belt",kind="district")
        b["stages"]["processing-unit"]=["blue"]
        site.update(status="degraded",confirmed={slot_key(w.surface,[6.5,4.5]):"underground-belt"})
        self.assertIsNone(repair_offer(w,b))
        box=[-9.5,11.5]
        depot=build(w,"bus-materials",[part("iron-chest",*box)],kind="pickup",
                    bins={"iron-plate":dict(pos=box,limit=3)},transport="belt")
        chest=install(w,depot["id"],"iron-chest",box,909,items=[["iron-plate",21]],type="container")
        w.registry.owned[slot_key(w.surface,box)]["items"]=[["iron-plate",21]]
        self.assertEqual(repair_offer(w,b).site,"blue")
        self.assertEqual(close_feed(w,b,"blue").args,dict(entity=909,item="iron-plate",count=1))
        chest["unit"]=910
        self.assertIsNone(repair_offer(w,b))
        chest.update(unit=909,items=[])
        self.assertIsNone(close_feed(w,b,"blue"))
        w.frames["inv"]["main"]["slots"][1][-1]=10
        self.assertEqual(repair_offer(w,b).site,"blue")
        self.assertEqual(close_feed(w,b,"blue").args["recipe"],"underground-belt")
        site["confirmed"]={}
        self.assertIsNone(repair_offer(w,b))

    def test_pole_shopping_can_cross_the_dispatch_radius_but_expires(self):
        from faiThink.plan.supply_chain import restore_inputs
        w,s,e=base()
        s.update(departures=[dict(first=True)])
        site=build(w,"bus-processing-unit",[part("small-electric-pole",7.5,3.5)],
                   stage="processing-unit",transport="belt",kind="belt-line")
        w.mem["factory_bus"]["stages"]["processing-unit"]=[site["id"]]
        site.update(status="degraded",confirmed={slot_key(w.surface,[7.5,3.5]):"small-electric-pole"},
                    shopping={"small-electric-pole":1},pole_obstructions={"a":w.tick},
                    repair_batch=dict(start=41,at=w.tick-10801))
        fetching=Step("walk_to",{},dict(gather="wood",pos=[-88,100]),site["id"])
        with patch("faiThink.skills.district.construct",return_value=fetching):
            self.assertIs(restore_inputs(w),fetching)
            w.me["pos"]=[-150,120]
            site["input_progress"]["spent"]=6000
            self.assertIs(restore_inputs(w),fetching)
            site["pole_trip"]["start"]-=6700
            self.assertIsNone(restore_inputs(w))

    def test_funded_batch_starts_even_after_heavy_damage(self):
        from faiThink.plan.supply_chain import paid_recovery
        w,s,e=base()
        lost=[part("transport-belt",i+.5,.5) for i in range(32)]+[part("small-electric-pole",3.5,4.5)]
        site=dict(installed=w.tick-500,owner="self",surface=w.surface,stage="processing-unit")
        self.assertFalse(paid_recovery(w,site,lost))
        w.frames["inv"]["main"]["slots"].append([3,"transport-belt",25])
        self.assertTrue(paid_recovery(w,site,lost))
        w.frames["inv"]["main"]["slots"].pop()
        site["repair_batch"]=dict(start=33,at=w.tick-3600)
        self.assertTrue(paid_recovery(w,site,lost[25:]))
        site["repair_batch"]["at"]-=7200
        self.assertFalse(paid_recovery(w,site,lost[25:]))

    def test_silo_conveyor_outside_workshop_is_included_and_paid_for(self):
        from faiThink.plan.supply_chain import silo_gaps,repair_priority,critical_inputs
        w,s,e=base()
        bus=w.mem["factory_bus"]
        site=build(w,"bus-rocket-silo-link-rocket-fuel-rocket-fuel",[part("transport-belt",8.5,4.5)],
                   stage="rocket-silo",transport="belt")
        bus["stages"]["rocket-silo"].append(site["id"])
        site.update(status="degraded",confirmed={slot_key(w.surface,[8.5,4.5]):"transport-belt"})
        self.assertFalse(list(silo_gaps(w,bus)))
        s["departures"]=[dict(first=True)]
        self.assertEqual(next(critical_inputs(w))[0]["id"],site["id"])
        self.assertLess(repair_priority(w,bus),728)
        w.frames["inv"]["main"]["slots"].append([3,"transport-belt",1])
        self.assertEqual(repair_priority(w,bus),728)
        site["input_retry"]=w.tick+1000
        self.assertFalse(list(silo_gaps(w,bus)))

    def test_avoid_repeat_walk_to_unfinished_silo(self):
        from faiThink.skills.launch import operate
        w,s,e=base()
        s.update(status="running",departures=[dict(first=True)])
        unit=w.registry.owned[slot_key(w.surface,s["silo"])]
        unit["rocket_observation"]=dict(state="building_rocket",parts=34,tick=w.tick-2700)
        with patch.object(w,"visible",return_value=False),patch.object(w,"at",return_value=None):
            self.assertEqual(operate(w,s),(None,None))
            unit["rocket_observation"]["tick"]-=1100
            self.assertEqual(operate(w,s)[1].name,"walk_to")

    def test_manifest_extension_is_bounded_and_uses_departure_count(self):
        from faiThink.plan.launch_window import paid_handover
        w,s,e=base()
        w.mem["factory_bus"]["launch_window"]=dict(stamp=["orbit",1],at=w.tick-5800)
        s.update(departures=[dict(first=True)],packing=dict(stamp=dict(before=1),remaining={FLOOR:2}))
        self.assertFalse(paid_handover(w))
        w.mem.update(active_job=dict(name="launch-window",last=w.tick-310))
        self.assertTrue(paid_handover(w))
        w.mem["active_job"]["last"]-=600
        self.assertFalse(paid_handover(w))
        w.frames["inv"]["main"]["slots"].append([3,FLOOR,2])
        self.assertTrue(paid_handover(w))
        s["departures"].append(dict(first=False))
        self.assertFalse(paid_handover(w))
        s["departures"].pop()
        w.mem["factory_bus"]["launch_window"]["at"]-=2400
        self.assertFalse(paid_handover(w))

    def test_only_a_seen_ready_rocket_and_real_stock_protect_an_interrupted_collection(self):
        from faiThink.plan.launch_window import paid_handover
        w,s,e=base()
        window=w.mem["factory_bus"]["launch_window"]=dict(stamp=["orbit",1],at=w.tick-2300)
        s.update(departures=[dict(first=True)],packing=dict(stamp=dict(unit=710,before=1,cargo={FLOOR:50}),
                                                          remaining={FLOOR:50}))
        w.mem["active_job"]=dict(name="mine-kit",last=w.tick)
        self.assertFalse(paid_handover(w))
        site=w.registry.owned[slot_key(w.surface,s["silo"])]
        site["rocket_observation"]=dict(tick=w.tick-1000,state="rocket_ready")
        self.assertTrue(paid_handover(w))
        e["items"]=[[FLOOR,49]]
        self.assertFalse(paid_handover(w))
        e["items"]=[[FLOOR,50]]
        window["at"]-=3100
        self.assertFalse(paid_handover(w))

    def test_paid_pickup_yields_in_cooldown_and_after_liftoff(self):
        from faiThink.plan.launch_window import paid_handover
        w,s,e=base()
        self.assertTrue(paid_handover(w))
        w.mem["factory_bus"]["launch_window"]=dict(stamp=["first",0],at=w.tick-6200)
        self.assertFalse(paid_handover(w))
        w.me.update(crafting_queue=[[STARTER,1]])
        self.assertTrue(paid_handover(w))
        s["departures"]=[dict(first=True)]
        self.assertFalse(paid_handover(w))

    def test_repeat_survey_cannot_displace_the_first_departure(self):
        from faiThink.plan.regional import launch_before_retry
        w,s,e=base()
        bus=w.mem["factory_bus"]
        w.registry.projects["bus-"+FLOOR].update(produced_tick=w.tick-1800)
        e["items"]=[]
        self.assertFalse(launch_before_retry(w,bus))
        bus["metal_attempt"]={"steel-plate":1}
        self.assertTrue(launch_before_retry(w,bus))
        s.update(departures=[dict(first=True)])
        self.assertFalse(launch_before_retry(w,bus))

    async def test_complete_kit_without_a_steel_expansion(self):
        w,s,e=base()
        e["items"]=[[FLOOR,59]]
        self.assertFalse(starter_stock(w))
        self.assertIsNone(await dispatch(w))
        e["items"]=[[FLOOR,60]]
        self.assertTrue(starter_stock(w))
        take=await dispatch(w)
        self.assertEqual((take.name,take.args["item"],take.args["count"]),("take",FLOOR,60))
        w.frames["inv"]["main"]["slots"].append([3,FLOOR,60])
        order=await dispatch(w)
        self.assertEqual((order.name,order.args["recipe"]),("craft",STARTER))
        w.frames["inv"]["main"]["slots"]=[]
        w.me.update(crafting_queue=[[STARTER,1]])
        self.assertIsNone(await dispatch(w))
        w.me.update(crafting_queue=[])
        w.frames["inv"]["main"]["slots"]=[[1,STARTER,1]]
        first=await dispatch(w)
        self.assertEqual(first.name,"create_named_platform")
        w.mem["shared"]=True
        self.assertIsNone(await dispatch(w))

    async def test_first_receipt_can_only_trigger_orbital_cargo(self):
        w,s,e=base()
        s.update(staged_starter=w.tick-300,departures=[dict(first=True,tick=w.tick-260)])
        s["platform"].update(index=8,hub=17)
        with patch("faiThink.skills.orbit.orbital") as cargo:
            await dispatch(w)
            cargo.assert_awaited_once_with(w)
            w.mem["factory_bus"]["launch_window"]["at"]-=6000
            await dispatch(w)
            self.assertEqual(cargo.await_count,1)

    def test_distant_nest_needs_two_live_covered_positions(self):
        w,_,_=base()
        b=w.mem["factory_bus"]
        w.view["enemies"]=[["small-biter","unit",36,4]]
        guns=build(w,"post",[part("gun-turret",3,1),part("gun-turret",3,8)],kind="defense")
        for i,pos in enumerate(([3,1],[3,8])):
            self.assertFalse(sheltered(w,b))
            install(w,guns["id"],"gun-turret",pos,740+i,ammo=[["piercing-rounds-magazine",12]])
        w.registry.refresh(w)
        self.assertTrue(sheltered(w,b))
        w.mem["under_attack"]=w.tick
        self.assertFalse(sheltered(w,b))
        w.local.update(attacks=[dict(tick=w.tick,pos=[-355,170])])
        self.assertTrue(sheltered(w,b))
        w.local.update(attacks=[dict(tick=w.tick,pos=[11,0])])
        self.assertFalse(sheltered(w,b))
        w.local.update(attacks=[])
        w.view["enemies"].append(["small-biter","unit",25,5])
        self.assertFalse(sheltered(w,b))

    def test_paid_floor_pickup_behind_functioning_forward_battery(self):
        from faiThink.plan.progress import safe_shift
        w,s,_=base()
        b=w.mem["factory_bus"]
        s.update(departures=[dict(tick=1)],packing=dict(stamp=dict(before=1),remaining={FLOOR:50}))
        w.me.update(health=250,max_health=250)
        oil="crude-oil"
        tower="flamethrower-turret"
        key="bus-"+FLOOR
        line=build(w,"flame-"+key,[part(tower,15.5,y,"east") for y in (3,7)],kind="flame",
                   workshop_spur=key,oil=oil)
        post=build(w,"post",[part("gun-turret",6,y) for y in (3,7)],kind="defense")
        for i,y in enumerate((3,7)):
            gun=install(w,line["id"],tower,[15.5,y],770+i,dir=4,fluid=[[oil,199]])
            install(w,post["id"],"gun-turret",[6,y],780+i,ammo=[["piercing-rounds-magazine",12]])
        w.registry.refresh(w)
        hit=dict(name=tower,pos=[15.5,7],tick=w.tick-150)
        w.local["attacks"]=[hit]
        w.mem["under_attack"]=hit["tick"]
        def go():
            return safe_shift(w,b,transit=True,workshop=True)
        self.assertTrue(go())
        self.assertFalse(safe_shift(w,b))
        hit["lost"]=True
        self.assertFalse(go())
        hit["lost"]=False
        w.view["enemies"]=[["medium-spitter","unit",23,8]]
        self.assertFalse(go())
        w.view["enemies"]=[]
        gun["health"]=430
        self.assertFalse(go())
        gun["health"]=1400
        gun["fluid"]=[]
        self.assertFalse(go())

    async def test_pickup_survives_multi_stop_repair_diversion(self):
        w,s,e=base()
        w.me["pos"]=[-136,24]
        w.view["origin"]=[-210,-55]
        sched=Scheduler(w,Mock())
        for job,step in (("launch-repair",fetch(w,FLOOR,s["id"],count=60,minimum=20)),
                         ("factory",Step("walk_to",{},dict(pos=[-124,37]),"pipe")),
                         ("repair-near",Step("walk_to",{},dict(pos=[-128,12]),"repair")),
                         ("launch-repair",fetch(w,FLOOR,s["id"],count=60,minimum=20))):
            w.mem["active_job"]=dict(name=job)
            sched.completed(step)
        self.assertTrue(sched.depot)
        step=await sched.choose([Job("factory",726,Mock()),Job("launch-repair",725,Mock())])
        self.assertEqual(step.expect["pickup_order"]["unit"],712)
        e["items"]=[]
        self.assertIsNone(sched.resume_pickup())
