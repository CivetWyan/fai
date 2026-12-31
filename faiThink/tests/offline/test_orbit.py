import time
import unittest
from collections import Counter
from copy import deepcopy

from faiThink.exec.executor import observed
from faiThink.plan.milestones import met
from faiThink.planners.orbit import COLLECTOR, FLOOR, WHITE, manifests, pilot, science
from faiThink.skills.orbit import measure, orbital, permission, stage_project
from faiThink.tests.offline.helpers import world


def launched():
    w = world("first_platform")
    ship = w.frames["world"]["platforms"][0]
    silo = w.registry.register("silo-1", w.surface, w.tick, "silo",
                              [dict(item="rocket-silo",x=1.5,y=1.5)],
                              platform=dict(name=ship["name"], index=ship["index"]),
                              departures=[dict(first=True)])
    return w, ship, silo


class Orbit(unittest.IsolatedAsyncioTestCase):
    def test_exact_dynamic_cargo_and_destination(self):
        from faiThink.skills.launch import load, permission as launch_permission
        w = world("silo_cargo")
        w.cfg["social"]["keep_distance"] = 0
        ship = w.frames["world"]["platforms"][0]
        p = w.registry.register("silo-1", w.surface, w.tick, "silo",
            [dict(item="rocket-silo", x=17.5, y=10.5)], silo=[17.5,10.5],
            platform=dict(name=ship["name"], index=ship["index"]))
        p["status"] = "running"
        w.registry.installed(w.surface, w.at(p["silo"]), "silo-1", w.tick)
        cargo = {COLLECTOR:1, FLOOR:2}
        step = load(w,p,ship,cargo)
        self.assertEqual((step.name,step.args["item"]),("place","steel-chest"))
        for slot in w.frames["inv"]["main"]["slots"]:
            if slot[1] == FLOOR:
                slot[2] = 2
        step = load(w,p,ship,cargo)
        self.assertEqual((step.name, step.args["count"]), ("insert", 2))
        w.frames["inv"]["opened"]["silo"]["rocket_cargo"].append([FLOOR,2])
        step = load(w,p,ship,cargo)
        self.assertEqual(step.name, "send_cargo_to_orbit")
        self.assertIsNone(launch_permission(w,step))
        step.args["platform_surface_index0"] += 1
        self.assertIsNotNone(launch_permission(w,step))

    def test_collect_three_loads_at_once_without_changing_the_first_manifest(self):
        from unittest.mock import patch
        from faiThink.core.registry import slot_key
        from faiThink.skills.base import part,transfer
        from faiThink.skills.orbit import supplies
        from faiThink.tests.offline.test_launch_window import base
        from faiThink.tests.offline.test_long_run import install,build
        w,s,_=base()
        s.update(departures=[dict(first=True)],silo=[-149.5,15.5])
        ship=dict(hub=dict(unit=801,contents=[[FLOOR,150]]),location="nauvis")
        p=dict(silo_id=s["id"],hub=801,plan=dict(material={FLOOR:318}))
        hold=build(w,"silo-1-cargo",[part("steel-chest",-145.5,16.5)],kind="storage")
        cache=install(w,hold["id"],"steel-chest",[-145.5,16.5],813,type="container",usable_slots=48,items=[])
        w.registry.owned[slot_key(w.surface,cache["pos"])].update(usable_slots=48,items=[])
        source=w.at([3.5,4.5])
        source.update(items=[[FLOOR,215]])
        take=transfer(w,"take",source,FLOOR,50,s["id"],"领取")
        def run():
            with patch("faiThink.skills.orbit.load",return_value=take) as loader:
                step=supplies(w,s,p,ship)[1]
                self.assertEqual(loader.call_args.args[-1],{FLOOR:50})
                return step.args["count"]
        self.assertEqual(run(),150)
        self.assertEqual(p["order"]["trips"],3)
        source["items"]=[[FLOOR,109]]
        self.assertEqual(run(),100)
        source["items"]=[[FLOOR,98]]
        self.assertEqual(run(),50)
        source["items"]=[[FLOOR,240]]
        saved=w.registry.owned[slot_key(w.surface,cache["pos"])]
        saved["items"]=[[FLOOR,100]]
        self.assertEqual(run(),50)
        saved.update(items=[],usable_slots=1)
        self.assertEqual(run(),50)
        saved["usable_slots"]=48
        ship["hub"]["contents"]=[[FLOOR,260]]
        self.assertEqual(run(),50)
        ship["hub"]["contents"]=[[FLOOR,150]]
        w.mem["shared"]=True
        self.assertEqual(run(),50)
        w.mem["shared"]=False
        s["departures"].append(dict(tick=w.tick))
        self.assertEqual(supplies(w,s,p,ship),(False,None))

    def test_shopping_for_partial_rocket_outside_view_rechecks_contents(self):
        from unittest.mock import patch
        from faiThink.skills.launch import load
        from faiThink.skills.base import walk
        w=world("silo_cargo")
        ship=w.frames["world"]["platforms"][0]
        p=w.registry.register("silo-1",w.surface,w.tick,"silo",
            [dict(item="rocket-silo",x=17.5,y=10.5)],silo=[17.5,10.5],transport="belt",
            platform=dict(name=ship["name"],index=ship["index"]))
        p["status"]="running"
        w.registry.installed(w.surface,w.at(p["silo"]),p["id"],w.tick)
        cargo={COLLECTOR:1,FLOOR:20}
        self.assertEqual(load(w,p,ship,cargo).name,"close_gui")
        self.assertEqual(p["packing"]["remaining"],{FLOOR:20})
        gui=w.frames["inv"].pop("opened")
        trip=walk(w,[140,20],"collect",project=p["id"])
        with (patch.object(w,"visible",return_value=False),patch.object(w,"at",return_value=None),
              patch("faiThink.skills.launch.supply",return_value=(False,trip)) as shop):
            self.assertIs(load(w,p,ship,cargo),trip)
            shop.assert_called_once_with(w,{FLOOR:20},p["id"])
            for slot in w.frames["inv"]["main"]["slots"]:
                if slot[1]==FLOOR:
                    slot[2]=20
            self.assertEqual(load(w,p,ship,cargo).name,"walk_to")
            self.assertNotIn("packing",p)
        self.assertEqual(load(w,p,ship,cargo).name,"open_gui")
        w.frames["inv"]["opened"]=gui
        gui["silo"]["rocket_cargo"].append(["iron-plate",1])
        with self.assertRaises(ValueError):
            load(w,p,ship,cargo)
        gui["silo"]["rocket_cargo"].pop()
        self.assertEqual(load(w,p,ship,cargo).name,"insert")
        gui["silo"]["rocket_cargo"].append([FLOOR,20])
        self.assertEqual(load(w,p,ship,cargo).name,"send_cargo_to_orbit")

    async def test_real_platform_view_and_incomplete_construction(self):
        from faiThink.planners.orbit import sections
        from faiThink.skills.orbit import progress
        w = world("remote")
        design = await science(w.done,pilot())
        strips = sections(design)
        self.assertEqual([len(s["rows"]) for s in strips],[151,48,36])
        self.assertCountEqual([tuple(t) for s in strips for t in s["tiles"]], map(tuple,design["tiles"]))
        self.assertFalse(all(w.visible([r["x"],r["y"]]) for r in design["rows"]))
        self.assertTrue(all(w.visible([r["x"],r["y"]]) for r in strips[0]["rows"]))
        p = dict(parts=strips[0]["rows"])
        self.assertEqual(len(progress(w,p)),150)
        self.assertEqual(len(progress(world("building_white"),p)),0)
        self.assertEqual(p["progress"],dict(built=114, ghosts=37, missing=0))

    async def test_stationary_white_uses_local_sun_and_keeps_the_existing_collector(self):
        from faiThink.planners.orbit import STARTER,decode,sections
        from faiThink.skills.base import footprint
        w=world("remote")
        first=pilot()
        old=await science(w.done,first)
        plan=await science(w.done,first,orbit="nauvis")
        self.assertLess(plan["material"][FLOOR],old["material"][FLOOR]//2)
        self.assertLess(len(manifests(plan["material"])),len(manifests(old["material"]))//2)
        self.assertEqual(len(sections(plan)),1)
        self.assertTrue(all(w.visible([r["x"],r["y"]]) for r in plan["rows"]))
        self.assertEqual(plan["power"]["panel_kw"],180)
        self.assertGreaterEqual(plan["power"]["capacity_kw"],plan["power"]["estimated_kw"])
        self.assertEqual(plan["power"]["solar_panels"],plan["material"]["solar-panel"])
        self.assertEqual(plan["material"][COLLECTOR],2)
        self.assertLessEqual(plan["material"][FLOOR],320)
        self.assertLessEqual(len(manifests(plan["material"])),9)
        bp=decode(plan["string"])
        collectors=[e for e in bp["entities"] if e["name"]==COLLECTOR]
        self.assertCountEqual([e["chunk-filter"][0]["name"] for e in collectors],
                              [k+"-asteroid-chunk" for k in ("metallic","carbonic","oxide")])
        existing=next(e for e in collectors if e["position"]==dict(x=8.5,y=.5))
        self.assertEqual(existing["chunk-filter"][0]["name"],"metallic-asteroid-chunk")
        ids={r["entity_number"] for r in bp["entities"]}
        self.assertTrue(bp["wires"])
        self.assertTrue(all(a in ids and b in ids for a,i,b,j in bp["wires"]))
        self.assertFalse(any(r["name"].endswith("electric-pole") for r in bp["entities"]))
        # Every collector hangs one column over the edge. Nothing else
        # can overhang. The whole surface must grow from the starter.
        base=STARTER|set(map(tuple,plan["tiles"]))
        for r in plan["rows"]:
            self.assertEqual(len(footprint(r)-base),3 if r["item"]==COLLECTOR else 0)
        connected=set(STARTER)
        pending=list(STARTER)
        while pending:
            x,y=pending.pop()
            for pt in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
                if pt in base and pt not in connected:
                    pending.append(pt)
                    connected.add(pt)
        self.assertEqual(connected,base)

    async def test_nauvis_second_assembler_costs_at_most_one_extra_launch_or_falls_back(self):
        from unittest.mock import patch
        from faiThink.planners.orbit import science_layout
        w=world("remote")
        first=pilot()
        basic=await science_layout(w.done,first,"nauvis",12)
        better=await science(w.done,first,orbit="nauvis")
        self.assertEqual((basic["forecast_rate"],better["forecast_rate"]),(12,30))
        self.assertLessEqual(len(manifests(better["material"])),len(manifests(basic["material"]))+1)
        self.assertEqual(better["material"]["assembling-machine-2"],2)
        self.assertEqual(better["material"][COLLECTOR],basic["material"][COLLECTOR])
        self.assertEqual(better["bounds"],basic["bounds"])
        self.assertNotIn("measured",better)
        costly=dict(better,material=dict(better["material"],crusher=1000))
        for bad in (costly,ValueError("pilot mismatch")):
            with patch("faiThink.planners.orbit.science_layout",side_effect=[basic,bad]):
                self.assertIs(await science(w.done,first,orbit="nauvis"),basic)

    async def test_ground_supplies_and_no_duplicate_flight(self):
        w, ship, silo = launched()
        first = stage_project(w,silo,ship,pilot())
        self.assertEqual(first["plan"]["material"], {FLOOR:12, COLLECTOR:1})
        # Two tiles and one collector are all that is missing. Don't send the same load twice.
        from faiThink.skills.orbit import supplies
        from unittest.mock import patch
        with patch("faiThink.skills.orbit.load") as send:
            self.assertFalse(supplies(w,silo,first,ship)[0])
            self.assertEqual(send.call_args.args[-1],{FLOOR:2, COLLECTOR:1})
            silo["departures"].append(dict(first=False,tick=w.tick))
            self.assertEqual(supplies(w,silo,first,ship),(False,None))
            self.assertEqual(send.call_count,1)
        ship["hub"]["contents"] = [[FLOOR,12],[COLLECTOR,1]]
        step = await orbital(w,"collector")
        self.assertEqual(step.name, "remote_view")
        self.assertIsNone(permission(w, step))
        self.assertFalse(observed(w, step))
        ship["hub"]["unit"] += 1
        self.assertIsNotNone(permission(w, step))
        with self.assertRaises(ValueError):
            await orbital(w,"collector")

    async def test_normal_quality_real_plan_and_measured_science(self):
        w, ship, silo = launched()
        with self.assertRaises(ValueError):
            await science(w.done)
        plan = await science(w.done|{WHITE},pilot())
        self.assertEqual(plan["material"][COLLECTOR], 5)
        loads = manifests(plan["material"])
        self.assertGreater(len(loads),1)
        stock = Counter()
        for r in loads:
            stock.update(r)
        self.assertEqual(stock,plan["material"])
        p = stage_project(w,silo,ship,plan)
        p["started"] = 0
        p["status"] = "commissioning"
        self.assertFalse(met(w, {"facility":"robot-built"}))
        for i in range(3):
            t = 18000*(i+1)
            w.status["server_tick"] = t
            w.frames["world"]["t"] = t
            ship["hub"]["contents"] = [[WHITE, 700+55*i]]
            w.changed["world"] = time.monotonic()
            measure(w,p,ship)
            if i<2:
                self.assertNotEqual(p["status"],"running")
        self.assertEqual(p.get("rates",{}).get("measured"), 11)
        self.assertEqual(p["status"],"running")
        self.assertTrue(met(w, {"produced_rate":dict(item=WHITE,per_min=10,window_s=600)}))
        bad = deepcopy(ship)
        bad["hub"]["unit"] += 1
        bad["hub"]["contents"] = [[WHITE,0]]
        measure(w,p,bad)
        self.assertEqual(p["rates"]["measured"],11)
