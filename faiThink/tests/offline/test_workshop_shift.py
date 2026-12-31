import unittest

from faiThink.plan import progress
from faiThink.tests.offline.test_raids import front


def workshop():
    w=front()
    bus=w.mem["factory_bus"]
    key="bus-electronic-circuit"
    bus.update(stages={"blue":[],"electronic-circuit":[key]},jobs=[key],oil_connected=True)
    p=w.registry.register(key,w.surface,w.tick-12000,"belt-line",
                          [dict(item="transport-belt",x=25.5,y=10.5)],transport="belt")
    progress.workshop_clock(w,bus)
    progress.workshop_clock(w,bus)
    return w,bus,p


class WorkshopShift(unittest.TestCase):
    def test_supplied_port_gets_a_bounded_trip_for_verified_progress(self):
        from faiThink.skills.base import Step
        from faiThink.core.registry import slot_key
        w,bus,p=workshop()
        p["district"]="space-platform-foundation"
        bus["current"]=p["id"]
        c=bus["workshop_clock"]
        c.update(until=w.tick+180,batch_end=w.tick+3900)
        w.mem["active_job"]={"name":"factory"}
        pos=[-60,7]
        src=slot_key(w.surface,pos)
        w.registry.owned[src]=dict(name="steel-chest",pos=pos,unit=151,surface=w.surface,
                                   project=p["id"],items=[["advanced-circuit",40]])
        receipt=Step("walk_to",{},dict(workshop_source=dict(item="advanced-circuit",source=pos,
                     unit=151,minimum=6)),"robot-port-1","取机器人平台材料")
        progress.workshop_delivery(w,receipt)
        self.assertEqual(c["until"],w.tick+2100)
        w.status["server_tick"]+=600
        progress.workshop_delivery(w,receipt)
        self.assertEqual(c["until"],w.tick+1500)
        w.me["pos"]=[0,1]
        w.registry.owned[src]["unit"]=152
        progress.workshop_delivery(w,receipt)
        self.assertEqual(c["until"],w.tick+1500)
        w.registry.owned[src]["unit"]=151
        progress.workshop_delivery(w,receipt)
        self.assertEqual(c["until"],w.tick+2100)
        w.status["server_tick"]+=1800
        progress.workshop_delivery(w,Step("take",{},{},"robot-port-1","取料"))
        self.assertEqual(c["until"],c["batch_end"])

    def test_preventive_raid_waits_for_the_protected_window_to_end(self):
        from faiThink.planners import raids
        w,bus,p=workshop()
        self.assertIsNotNone(raids.objective(w))
        self.assertIsNone(raids.stage(w))
        self.assertNotIn("staging_raid",w.local)
        bus["workshop_clock"]["until"]=w.tick
        self.assertEqual(raids.stage(w).name,"walk_to")
        self.assertIn("sortie",w.local)

    def test_distant_alarm_preserves_time_for_new_work(self):
        w,bus,p=workshop()
        w.local["attacks"]=[dict(pos=[-300,140],tick=w.tick-60,lost=True)]
        self.assertEqual(progress.construction_priority(w,disconnected=True),725)
        w.local["attacks"][0]["pos"]=[40,4]
        self.assertFalse(progress.workshop_shift(w,bus))
        w.local["attacks"]=[]
        w.local["staging_raid"]=dict(start=w.tick)
        self.assertFalse(progress.workshop_shift(w,bus))
        w.local.pop("staging_raid")
        w.mem["shared"]=True
        self.assertFalse(progress.workshop_shift(w,bus))

    def test_far_edge_of_own_workshop_does_not_cancel_the_turn(self):
        w,bus,p=workshop()
        bus["current"]=p["id"]
        w.me["pos"]=[-32,138]
        p["parts"].append(dict(item="chemical-plant",x=-31.5,y=135.5))
        self.assertTrue(progress.workshop_shift(w,bus))
        bus["current"]="another"
        self.assertFalse(progress.workshop_shift(w,bus))
        bus["current"]=p["id"]
        w.me["pos"]=[-32,170]
        self.assertFalse(progress.workshop_shift(w,bus))
        w.me["pos"]=[-32,138]
        w.local["attacks"]=[dict(pos=[-40,150],tick=w.tick-20,lost=True)]
        self.assertFalse(progress.workshop_shift(w,bus))

    def test_next_inlet_inherits_only_the_unused_portion_of_the_turn(self):
        w,bus,p=workshop()
        end=bus["workshop_clock"]["until"]
        p.update(installed=w.tick,status="installed",stage="electronic-circuit")
        key="bus-electronic-inlet"
        w.registry.register(key,w.surface,w.tick,"district",[dict(item="transport-belt",x=27.5,y=4.5)],
                            stage=p["stage"],transport="belt")
        bus["stages"][p["stage"]].append(key)
        bus["jobs"].append(key)
        progress.workshop_clock(w,bus)
        self.assertTrue(progress.workshop_shift(w,bus))
        self.assertEqual(bus["workshop_clock"]["until"],end)
        self.assertEqual(bus["workshop_clock"]["site"],key)

    def test_an_attack_on_a_half_built_line_does_not_dispatch_the_next_survey(self):
        w,bus,p=workshop()
        p.update(status="degraded",kind="district")
        progress.workshop_clock(w,bus)
        self.assertEqual(progress.workshop_order(w,bus),[p])
        self.assertTrue(progress.workshop_shift(w,bus))
        self.assertNotIn("dispatch_since",bus)
        p["installed"]=w.tick
        progress.workshop_clock(w,bus)
        self.assertFalse(progress.workshop_order(w,bus))

    def test_eight_new_receipts_extend_a_long_line_with_a_hard_deadline(self):
        w,bus,site=workshop()
        site["parts"].extend(dict(item="transport-belt",x=26.5+i,y=10.5) for i in range(80))
        bus["current"]=site["id"]
        w.mem["active_job"]=dict(name="factory")
        start=w.tick
        clock=bus["workshop_clock"]
        self.assertEqual(clock["until"],start+4200)
        for i,t in enumerate((2000,4000,6000,7500)):
            w.status["server_tick"]=start+t
            for j in range(8):
                w.registry.installed(w.surface,dict(name="transport-belt",pos=[25.5+8*i+j,10.5]),
                                     site["id"],w.tick)
            progress.workshop_clock(w,bus)
            self.assertEqual(clock["until"],min(start+9000,w.tick+3900))
        w.status["server_tick"]=start+9001
        progress.workshop_clock(w,bus)
        self.assertFalse(progress.workshop_shift(w,bus))

    def test_real_work_resets_clock_and_shift_is_bounded(self):
        w,bus,p=workshop()
        self.assertTrue(progress.workshop_shift(w,bus))
        last=bus["workshop_clock"]["last"]
        w.registry.installed(w.surface,dict(name="gun-turret",pos=[60,9]),"guard",w.tick)
        progress.workshop_clock(w,bus)
        self.assertEqual(bus["workshop_clock"]["last"],last)
        w.registry.installed(w.surface,dict(name="transport-belt",pos=[25.5,10.5]),p["id"],w.tick)
        progress.workshop_clock(w,bus)
        self.assertEqual(bus["workshop_clock"]["last"],w.tick)
        w.status["server_tick"]=w.tick+4201
        progress.workshop_clock(w,bus)
        self.assertFalse(progress.workshop_shift(w,bus))
        p.update(installed=w.tick,status="degraded")
        progress.workshop_clock(w,bus)
        self.assertNotIn("workshop_clock",bus)

    def test_finish_local_silo_when_receipt_crosses_shift_boundary(self):
        for delay,job,stock,extend in ((175,"factory",3,True),(301,"factory",3,False),
                                       (175,"factory",2,False),(175,"repair",3,False)):
            w,bus,p=workshop()
            bus["current"]=p["id"]
            p.update(kind="silo",stage="rocket-silo")
            bus["stages"]["rocket-silo"]=bus["stages"].pop("electronic-circuit")
            p["parts"]=[dict(item="rocket-silo",x=25.5,y=10.5)]+[
                dict(item="fast-inserter",x=x+.5,y=15.5) for x in (22,25,28)]
            clock=bus["workshop_clock"]
            clock["until"]=w.tick-delay
            w.mem["active_job"]=dict(name=job)
            w.frames["inv"]["main"]["slots"]=[[1,"fast-inserter",stock]]
            w.registry.installed(w.surface,dict(name="rocket-silo",pos=[25.5,10.5]),p["id"],w.tick)
            progress.workshop_clock(w,bus)
            self.assertEqual(clock["until"],w.tick+2400 if extend else w.tick-delay)
            self.assertEqual(progress.workshop_shift(w,bus),extend)

    def test_only_a_new_receipt_and_a_complete_kit_can_extend_a_local_batch_once(self):
        for stock in (0,3):
            w,bus,p=workshop()
            bus["current"]=p["id"]
            clock=bus["workshop_clock"]
            clock["until"]=w.tick+240
            for i in range(1,4):
                p["parts"].append(dict(item="transport-belt",x=25.5+i,y=10.5))
            if stock:
                w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",stock]]
            else:
                w.frames["inv"]["main"]["slots"]=[]
            progress.workshop_clock(w,bus)
            self.assertEqual(clock["until"],w.tick+240)
            w.registry.installed(w.surface,dict(name="transport-belt",pos=[25.5,10.5]),p["id"],w.tick)
            progress.workshop_clock(w,bus)
            expected=w.tick+(2400 if stock else 240)
            self.assertEqual(clock["until"],expected)
            w.status["server_tick"]=expected-100
            w.registry.installed(w.surface,dict(name="transport-belt",pos=[26.5,10.5]),p["id"],w.tick)
            progress.workshop_clock(w,bus)
            self.assertEqual(clock["until"],expected)

    def test_paid_district_conveyor_can_finish_after_a_remote_alarm(self):
        w,bus,old=workshop()
        old.update(installed=w.tick,status="running")
        pid="bus-circuit-copper-feed-link-test"
        rows=[dict(item="underground-belt",x=x+.5,y=10.5) for x in range(48)]
        p=w.registry.register(pid,w.surface,w.tick-12000,"district",rows,
                              transport="belt",stage="circuit-copper-feed")
        bus["stages"][p["stage"]]=[pid]
        bus["current"]=pid
        bus["jobs"].append(pid)
        for i,r in enumerate(rows[:20]):
            w.registry.installed(w.surface,dict(unit=800+i,name=r["item"],
                                 pos=[r["x"],r["y"]]),pid,w.tick-9000)
        w.frames["inv"]["main"]["slots"]=[[1,"underground-belt",28]]
        w.mem["active_job"]=dict(name="factory")
        progress.workshop_clock(w,bus)
        clock=bus["workshop_clock"]
        clock.update(until=w.tick+300,retry=w.tick+3000)
        self.assertTrue(progress.paid_link(w,bus,p))
        self.assertEqual(progress.construction_priority(w,disconnected=True),726)
        # Lag of one exporter update after a receipt keeps the same
        # assignment, never a new one or one facing a fresh threat.
        w.status["mirror_tick"]=w.tick-72
        self.assertFalse(progress.workshop_shift(w,bus))
        clock["last"]=w.tick-24
        self.assertTrue(progress.workshop_shift(w,bus))
        self.assertFalse(progress.safe_shift(w,bus))
        w.view["enemies"].append(["big-biter","unit",49,0])
        self.assertFalse(progress.workshop_shift(w,bus))
        w.view["enemies"].pop()
        w.status["mirror_tick"]=w.tick-170
        self.assertFalse(progress.workshop_shift(w,bus))
        w.status["mirror_tick"]=w.tick
        progress.workshop_clock(w,bus)
        self.assertEqual(clock["until"],w.tick+2400)
        clock.update(until=w.tick+300)
        progress.workshop_clock(w,bus)
        self.assertEqual(clock["until"],w.tick+300)
        w.frames["inv"]["main"]["slots"][0][2]=27
        self.assertEqual(progress.construction_priority(w,disconnected=True),725)
        p["parts"][-1]["item"]="assembling-machine-2"
        self.assertFalse(progress.conveyor(p))

    def test_distant_damage_cannot_deny_next_survey_forever(self):
        w,bus,p=workshop()
        p.update(installed=w.tick,status="degraded")
        w.registry.register("bus-chemical-science-pack",w.surface,w.tick-6000,"belt-science",
                            [dict(item="transport-belt",x=27,y=8)],produced_tick=w.tick-5800)
        w.frames["research"]["researched"].append("plastics")
        progress.workshop_clock(w,bus)
        self.assertFalse(progress.expansion_shift(w,bus))
        bus["dispatch_since"]=w.tick-3600
        w.local["attacks"]=[dict(pos=[-300,140],tick=w.tick-60,lost=True)]
        self.assertTrue(progress.expansion_shift(w,bus))
        self.assertEqual(progress.construction_priority(w,disconnected=True),725)
        bus["dispatch_since"]=w.tick-9000
        self.assertFalse(progress.expansion_shift(w,bus))
        bus["metal_crew"]=dict(started=w.tick-5500,dispatched=True)
        w.me["pos"]=[-160,0]
        self.assertTrue(progress.expansion_shift(w,bus))
        w.local["attacks"][0]["pos"]=[-149,2]
        self.assertFalse(progress.expansion_shift(w,bus))
        w.local["attacks"]=[]
        bus["metal_crew"]["started"]=w.tick-21601
        self.assertFalse(progress.expansion_shift(w,bus))

    def test_regional_mine_can_finish_its_shift_outside_town(self):
        w,bus,p=workshop()
        p["stage"]="regional-iron-plate"
        bus["stages"][p["stage"]]=bus["stages"].pop("electronic-circuit")
        w.me["pos"]=[-300,150]
        self.assertTrue(progress.workshop_shift(w,bus))
        w.local["attacks"]=[dict(pos=[-300,140],tick=w.tick-60,lost=False)]
        self.assertFalse(progress.workshop_shift(w,bus))

    def test_paid_field_trip_extends_only_for_new_ground(self):
        w,bus,p=workshop()
        bus["current"]=p["id"]
        p.update(stage="regional-iron-plate",field_departure=w.tick-500)
        p["parts"][0].update(x=-360.5,item="piercing-rounds-magazine")
        bus["stages"][p["stage"]]=bus["stages"].pop("electronic-circuit")
        clock=bus["workshop_clock"]
        clock.update(until=w.tick+600,last=w.tick)
        w.me["pos"]=[-125,0]
        progress.workshop_clock(w,bus)
        self.assertEqual(clock["until"],w.tick+2400)
        clock["until"]-=1000
        initial=clock["until"]
        w.me["pos"]=[-100,0]
        progress.workshop_clock(w,bus)
        self.assertEqual(clock["until"],initial)
        w.me["pos"]=[-225,0]
        progress.workshop_clock(w,bus)
        self.assertGreater(clock["until"],initial)
        self.assertTrue(progress.workshop_shift(w,bus))
        w.local["attacks"]=[dict(pos=[-239,5],tick=w.tick,lost=True)]
        self.assertFalse(progress.workshop_shift(w,bus))
