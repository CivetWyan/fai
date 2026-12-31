from unittest import TestCase

from faiThink.core.registry import slot_key
from faiThink.plan.extensions import survey_target
from faiThink.plan.supply_chain import paid_feed,repair,starved
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board,build,install


class PriorityRepair(TestCase):
    def setUp(self):
        w=self.w=board()
        w.mem["goal"]="auto"
        w.frames["inv"]["main"].update(slots=[[1,"transport-belt",30]],free=12)
        bus=w.mem["factory_bus"]
        bus["oil_connected"]=True
        s="regional-iron-plate"
        name="bus-"+s+"-link-mine-"+s+"-iron-ore"
        p=self.p=build(w,name,[part("transport-belt",10.5,4.5,material="iron-ore")],transport="belt")
        p.update(status="degraded",confirmed={slot_key(w.surface,[10.5,4.5]):"transport-belt"})
        bus["stages"][s]=[name]
        box=[3.5,8.5]
        build(w,"bus-materials",[part("iron-chest",*box)],bins={"iron-plate":dict(pos=box)})
        install(w,"bus-materials","iron-chest",box,200)
        self.bin=w.registry.owned[slot_key(w.surface,box)]
        for i in range(6):
            install(w,"bus-iron-plate","stone-furnace",[22+i*2,8],300+i,status="no_ingredients")

    def test_cut_feed_gets_a_trip_only_when_affordable_and_proven(self):
        w=self.w
        self.assertTrue(starved(w,"iron-plate"))
        self.assertIs(paid_feed(w),self.p)
        self.assertEqual(repair(w,self.p).project,self.p["id"])
        self.bin.update(items=[["iron-plate",100]])
        self.assertIsNone(paid_feed(w))
        self.bin.update(items=[])
        self.p["confirmed"]={}
        self.assertIsNone(paid_feed(w))

    def test_restricted_to_clear_solo_field_and_no_fighting(self):
        w=self.w
        w.view["enemies"]=[["small-biter","unit",4,4]]
        self.assertIsNone(paid_feed(w))
        w.view["enemies"]=[]
        w.mem["shared"]=True
        self.assertIsNone(paid_feed(w))
        w.mem.pop("shared")
        self.p["feed_repair"]=dict(tick=w.tick-6001,left=1)
        self.assertIsNone(paid_feed(w))
        self.assertGreater(self.p["feed_retry"],w.tick)

    def shortage(self):
        w=self.w
        for i in range(4):
            install(w,"bus-iron-plate","steel-furnace",[22+i*2,12],400+i,status="no_ingredients")
        key="bus-regional-steel-plate"
        build(w,key,[part("steel-furnace",6,6)],kind="belt-smelt",transport="belt",product="steel-plate")
        row=install(w,key,"steel-furnace",[6,6],812,status="no_ingredients",input=[["iron-plate",3]])
        self.p["parts"].append(part("underground-belt",11.5,4.5,material="iron-ore"))
        self.p["confirmed"][slot_key(w.surface,[11.5,4.5])]="underground-belt"
        w.frames["research"]["researched"]=["logistics","automation","electronics"]
        w.frames["inv"]["main"]["slots"].append([2,"iron-plate",9])
        return row

    def test_stranded_steel_input_can_release_the_iron_deadlock(self):
        from faiThink.plan.supply_chain import restore_feed
        w=self.w
        self.shortage()
        self.assertIs(paid_feed(w),self.p)
        step=restore_feed(w,self.p)
        self.assertEqual(step.name,"take")
        self.assertEqual(step.args,dict(entity=812,item="iron-plate",count=1))
        w.frames["inv"]["main"]["slots"][-1][-1]=10
        step=restore_feed(w,self.p)
        self.assertEqual(step.name,"craft")
        self.assertEqual(step.args["recipe"],"underground-belt")
        self.assertEqual(step.args["count"],1)

    def test_never_drain_running_or_unverified_furnaces_for_a_partial_repair(self):
        w=self.w
        row=self.shortage()
        row.update(status="working")
        self.assertIsNone(paid_feed(w))
        row.update(status="no_ingredients",input=[["iron-plate",5]])
        self.assertIsNone(paid_feed(w))
        row.update(input=[["iron-plate",3]])
        w.frames["inv"]["main"]["slots"][-1][-1]=4
        self.assertIsNone(paid_feed(w))
        w.frames["inv"]["main"]["slots"][-1][-1]=9
        self.bin.update(items=[["iron-plate",1]])
        self.assertIsNone(paid_feed(w))
        self.bin.update(items=[])
        row.update(unit=813)
        self.assertIsNone(paid_feed(w))

    def test_a_wider_breach_does_not_send_five_paid_drills_home(self):
        from faiThink.plan.supply_chain import outpost,outpost_priority
        w=self.w
        w.frames["research"]["researched"]=["electronics","steam-power","electric-mining-drill"]
        parts=[part("electric-mining-drill",-350.5+i*3,141.5) for i in range(9)]
        parts.extend([part("small-electric-pole",-347.5,145.5),part("transport-belt",-350.5,143.5)])
        p=build(w,"bus-reserve-iron-ore-2",parts,kind="belt-mine",transport="belt",
                reserve_ore="iron-ore",regional_mine=[-342.5,145.5])
        p.update(status="degraded",confirmed={slot_key(w.surface,[r["x"],r["y"]]):r["item"] for r in parts})
        w.frames["inv"]["main"].update(slots=[[1,"electric-mining-drill",5],[2,"wood",2],[3,"copper-plate",4]])
        self.assertIsNone(outpost(w))
        install(w,p["id"],"transport-belt",[-350.5,143.5],999)
        self.assertEqual(outpost(w).args["recipe"],"small-electric-pole")
        w.frames["inv"]["main"]["slots"].append([4,"small-electric-pole",2])
        step=outpost(w)
        self.assertEqual(step.name,"walk_to")
        self.assertEqual(step.project,p["id"])
        self.assertEqual(outpost_priority(w,w.mem["factory_bus"]),726)
        w.me["pos"]=[-240.5,88.5]
        self.assertEqual(outpost_priority(w,w.mem["factory_bus"]),729)
        w.frames["inv"]["main"]["slots"].pop(0)
        self.assertEqual(outpost_priority(w,w.mem["factory_bus"]),726)
        self.assertIsNone(outpost(w))
        w.me["pos"]=[-348,144]
        w.frames["inv"]["main"]["slots"].extend([[5,"iron-plate",12],[6,"iron-gear-wheel",9],
                                                 [7,"electronic-circuit",12]])
        step=outpost(w)
        self.assertEqual(step.args["recipe"],"electric-mining-drill")
        self.assertEqual(step.args["count"],1)

    def test_plastic_tap_follows_only_matching_underground_crude_oil_headers(self):
        from faiThink.plan.supply_chain import critical_inputs
        w=self.w
        bus=w.mem["factory_bus"]
        product="low-density-structure"
        target=build(w,"bus-"+product,[part("assembling-machine-2",2.5,5.5)],
                     product=product,transport="belt",stage=product)
        header=build(w,"bus-fluid-flamethrower-ammo",[
            part("pipe",5.5,7.5,fluid="crude-oil"),
            part("pipe-to-ground",6.5,7.5,"west",fluid="crude-oil")],
            transport="belt",stage="flamethrower-ammo")
        pipe=part("pipe-to-ground",12.5,7.5,"east",fluid="crude-oil")
        plastic=build(w,"bus-fluid-plastic-bar",[pipe],transport="belt",stage="plastic-bar")
        header.update(status="degraded",confirmed={slot_key(w.surface,[6.5,7.5]):"pipe-to-ground"})
        bus["stages"].update({p["stage"]:[p["id"]] for p in (target,header,plastic)})
        bus["links"]=[dict(source=product+"-take-plastic-bar",target=product,item="plastic-bar")]
        def suppliers():
            return [site["id"] for site,_ in critical_inputs(w)]
        self.assertEqual(suppliers(),[header["id"]])
        pipe["direction"]="west"
        self.assertFalse(suppliers())
        pipe.update(direction="east",fluid="water")
        self.assertFalse(suppliers())
        pipe["fluid"]="crude-oil"
        header["owner"]="foreign"
        self.assertFalse(suppliers())

    def test_repair_blue_feed_and_finished_core_before_final_link(self):
        from faiThink.plan.supply_chain import critical_inputs,repair_priority
        w=self.w
        bus=w.mem["factory_bus"]
        bus["stages"]["rocket-silo"]=[]
        for stage,product,kind,x in (("blue","chemical-science-pack","belt-science",3.5),
                                    ("space-platform-foundation","space-platform-foundation","belt-line",7.5)):
            p=build(w,"bus-"+product,[part("transport-belt",x,1.5)],kind=kind,transport="belt",
                    stage=stage,product=product,produced_tick=w.tick-200)
            p.update(status="degraded",confirmed={slot_key(w.surface,[x,1.5]):"transport-belt"})
            bus["stages"][stage]=[p["id"]]
        link=build(w,"unfinished",[part("transport-belt",8.5,1.5)],stage=stage,transport="belt")
        link.pop("installed")
        link.update(status="building",confirmed={slot_key(w.surface,[8.5,1.5]):"transport-belt"})
        bus["stages"][stage].append(link["id"])
        self.assertEqual([p["id"] for p,_ in critical_inputs(w)],
                         ["bus-chemical-science-pack","bus-space-platform-foundation"])
        self.assertEqual(repair_priority(w,bus),726)
        w.registry.projects["bus-chemical-science-pack"]["owner"]="foreign"
        self.assertEqual(repair_priority(w,bus),725)
        self.assertEqual([p["id"] for p,_ in critical_inputs(w)],["bus-space-platform-foundation"])

    def test_finished_trunk_takes_affordable_drills_and_keeps_full_design(self):
        from faiThink.skills.district import mining_kit
        w=self.w
        item="electric-mining-drill"
        w.frames["research"]["researched"]=[*w.done,"electric-mining-drill","automation","electronics"]
        rows=[part(item,i*3+.5,220.5) for i in range(48)]
        p=build(w,"bus-reserve-coal-1",rows,kind="belt-mine",transport="belt",reserve_ore="coal",
                regional_mine=[80,220],field_departure=w.tick-90000)
        p.pop("installed")
        p.update(status="building",confirmed={"s":"transport-belt"},shopping={item:17})
        w.frames["inv"]["main"].update(free=20,slots=[[1,"iron-plate",82],[2,"iron-gear-wheel",55],
                                                        [3,"electronic-circuit",48]])
        step=mining_kit(w,p,rows)
        self.assertEqual(step.args,dict(recipe=item,count=5,wait=False))
        self.assertEqual(p["shopping"],{item:5})
        self.assertEqual(p["shopping_left"],{item:48})
        self.assertEqual(len(p["parts"]),48)
        w.me["crafting_queue"]=[[item,5,False]]
        self.assertIsNone(mining_kit(w,p,rows))

    def test_paid_coal_outlet_gets_a_finite_turn_when_old_boilers_are_dry(self):
        from faiThink.plan.feed_repair import coal_relief
        w=self.w
        bus=w.mem["factory_bus"]
        old=build(w,"bus-mine-factory-coal",[part("electric-mining-drill",20.5,22.5)],kind="belt-mine")
        install(w,old["id"],"electric-mining-drill",[20.5,22.5],700,status="no_minable_resources")
        reserve=build(w,"bus-reserve-coal-1",[part("transport-belt",21.5,21.5)],
                      kind="belt-mine",transport="belt",reserve_ore="coal",exhausted=1)
        reserve.pop("installed")
        reserve.update(status="building",created_tick=w.tick-1200,confirmed={"s":"transport-belt"})
        self.assertIsNone(coal_relief(w,bus))
        for i in range(2):
            install(w,"bus-power","boiler",[40+i*4,12],720+i,status="no_fuel")
        self.assertIs(coal_relief(w,bus),reserve)
        reserve["created_tick"]=w.tick-11000
        self.assertIsNone(coal_relief(w,bus))
        reserve["created_tick"]=w.tick-21000
        self.assertIs(coal_relief(w,bus),reserve)
        w.registry.owned[slot_key(w.surface,[20.5,22.5])]["status"]="working"
        self.assertIsNone(coal_relief(w,bus))

    def test_launch_repair_does_not_reverse_at_home_radius_on_last_leg(self):
        from faiThink.plan.supply_chain import restore_inputs
        w=self.w
        w.view["origin"]=[-96,64]
        w.me["pos"]=[-17.36,136.81]
        p=build(w,"bus-rocket-fuel",[part("transport-belt",-44.5,142.5)],kind="belt-line",
                stage="rocket-fuel",product="rocket-fuel",transport="belt")
        p.update(status="degraded",confirmed={slot_key(w.surface,[-44.5,142.5]):"transport-belt"})
        bus=w.mem["factory_bus"]
        bus["stages"]["rocket-fuel"]=[p["id"]]
        self.assertIsNone(restore_inputs(w))
        bus["current"]=p["id"]
        w.mem["active_job"]=dict(name="launch-repair",at=w.tick-2300,last=w.tick-300)
        self.assertEqual(restore_inputs(w).project,p["id"])
        w.me["pos"]=[4.64,132.75]
        w.mem["active_job"]=dict(name="repair-near",at=w.tick-60,last=w.tick-10)
        self.assertEqual(restore_inputs(w).project,p["id"])
        p["input_progress"]["last"]-=1000
        self.assertIsNone(restore_inputs(w))

    def test_installed_launch_product_repairs_only_its_damaged_registered_suppliers(self):
        from faiThink.plan.supply_chain import critical_inputs,restore_inputs
        w=self.w
        bus=w.mem["factory_bus"]
        cpu=build(w,"bus-processing-unit",[part("assembling-machine-2",3.5,1.5)],
                  product="processing-unit",transport="belt",stage="processing-unit")
        source=build(w,"bus-processor-circuits",[part("transport-belt",1.5,4.5)],
                     kind="belt-line",transport="belt",stage="processor-circuits")
        source.update(status="degraded",confirmed={slot_key(w.surface,[1.5,4.5]):"transport-belt"})
        self.p["stage"]="regional-iron-plate"
        bus["stages"].update({s["stage"]:[s["id"]] for s in (cpu,source,self.p)})
        bus["links"]=[dict(source=source["stage"],target=cpu["stage"])]
        def found():
            return [p["id"] for p,_ in critical_inputs(w)]
        self.assertEqual(found(),[source["id"]])
        self.assertEqual(restore_inputs(w).project,source["id"])
        from faiThink.plan.supply_chain import input_time
        # Time spent on a separate rail accident cannot expire this trip.
        before=source["input_progress"]
        before.update(t=w.tick-18000,last=w.tick-15000)
        w.mem["active_job"]=dict(name="rail-network",at=w.tick-16000,last=w.tick-5)
        self.assertEqual(input_time(w,source,1)["spent"],0)
        self.assertEqual(restore_inputs(w).project,source["id"])
        before=source["input_progress"]
        w.mem["active_job"]=dict(name="launch-repair",at=w.tick-800,last=w.tick-300)
        before.update(last=w.tick-300,spent=5000)
        self.assertEqual(input_time(w,source,1)["spent"],5300)
        self.assertFalse(input_time(w,source,2))
        bus["links"].extend([dict(source=self.p["stage"],target=source["stage"]),
                             dict(source=source["stage"],target=self.p["stage"])])
        self.assertEqual(found(),[self.p["id"],source["id"]])
        source["confirmed"]={}
        self.assertEqual(found(),[self.p["id"]])
        self.p["owner"]="foreign"
        self.assertEqual(found(),[])
        self.p["owner"]="self"
        cpu["produced_tick"]=w.tick
        self.assertEqual(found(),[])
        cpu.pop("produced_tick")
        cpu.pop("installed")
        self.assertEqual(found(),[])

    def test_destroyed_assemblers_no_longer_emit_alarms_but_still_need_their_smelter(self):
        from faiThink.plan.supply_chain import critical_inputs
        w=self.w
        bus=w.mem["factory_bus"]
        for stage,item,kind,xy in (("processing-unit","assembling-machine-2","belt-line",[2.5,4.5]),
                                   ("regional-copper-plate","steel-furnace","belt-smelt",[22,6])):
            pid="bus-"+stage
            site=build(w,pid,[part(item,*xy,recipe=stage)],kind=kind,transport="belt",stage=stage,
                       product=stage,produced_tick=w.tick-1800)
            site.update(status="degraded",confirmed={slot_key(w.surface,xy):item})
            bus["stages"][stage]=[pid]
        bus["links"]=[dict(source="regional-copper-plate",target="existing-copper-plate",item="copper-plate"),
                      dict(source="processing-unit-take-copper-plate",target="processing-unit",item="copper-plate")]
        def ids():
            return [p["id"] for p,_ in critical_inputs(w)]
        self.assertEqual(ids(),["bus-regional-copper-plate","bus-processing-unit"])
        bus["links"][0]["target"]="elsewhere"
        self.assertEqual(ids(),["bus-processing-unit"])
        w.registry.projects["bus-processing-unit"]["confirmed"].clear()
        self.assertEqual(ids(),[])

    def test_first_chips_do_not_hide_a_damaged_bank_from_five_hungry_machines(self):
        from faiThink.plan.supply_chain import constrained
        w=self.w
        pid="bus-processing-unit"
        parts=[part("assembling-machine-2",3.5+i*4,1.5,recipe="processing-unit") for i in range(5)]
        cpu=build(w,pid,parts,kind="belt-line",transport="belt",product="processing-unit",
                  produced_tick=w.tick-1)
        alarms=[]
        for i,r in enumerate(parts):
            pos=[r["x"],r["y"]]
            install(w,pid,r["item"],pos,701+i,recipe=cpu["product"],status="item_ingredient_shortage",
                    products_finished=2 if i>=3 else 0)
            alarms.append(w.registry.owned[slot_key(w.surface,pos)])
        w.view["t"]=w.tick
        w.registry.refresh(w)
        self.assertTrue(constrained(w,cpu))
        alarms[0]["status"]="working"
        alarms[1]["status"]="full_output"
        self.assertTrue(constrained(w,cpu))
        alarms[2]["last"]=w.tick-15000
        self.assertFalse(constrained(w,cpu))
        alarms[2].update(last=w.tick,project="foreign")
        self.assertFalse(constrained(w,cpu))

    def test_field_survey_uses_closest_connected_part_of_same_chunk(self):
        w=self.w
        w.me["pos"]=[28.5,17.5]
        step=survey_target(w,[48,16],"铁板",field=True)
        self.assertLess(step.args["x"],39)
        w.me["pos"]=[step.args["x"]-2,step.args["y"]]
        self.assertIsNone(survey_target(w,[48,16],"铁板",field=True))
