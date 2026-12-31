"""Campaign handovers. No production benchmarks or live server needed."""
import unittest
from faiThink.plan import route
from faiThink.plan.research_planner import order_for
from faiThink.planners.expedition import cleared, FULGORA_TECH
from faiThink.skills.voyage import source_on_fulgora
from faiThink.skills.fulgora import starting_chips
from faiThink.skills.passenger import resite_luggage
from faiThink.skills.base import part,place
from faiThink.studio.feed import voyage_status
from faiThink.tests.offline.helpers import world
from faiThink.tests.offline.test_voyage import fleet


def onboard_order():
    w=world("cross_arrival")
    ship,q=fleet(w)
    silo=w.registry.projects["silo-1"]
    silo.update(silo=[1.5,1.5],departures=[dict(first=True,tick=1)])
    q["plan"].update(legs=[dict(end="fulgora")])
    kit={"processing-unit":200,"inserter":35,"cargo-landing-pad":1}
    q["mission"]=dict(id="traveller",planet="fulgora",kind="colony",kit=kit,created=5,
                      order=dict(plan=dict(material=kit),order=dict(before=1,cargo={"inserter":35,"processing-unit":90})))
    w.frames["inv"]["opened"]=dict(pos=silo["silo"],silo=dict(rocket_ready=True,rocket_cargo=[["inserter",35]]))
    return w,q,ship


class Program(unittest.IsolatedAsyncioTestCase):
    def turn_around(self):
        from faiThink.plan import space_program as program
        from faiThink.planners.orbit import FLOOR
        w=world("silo_cargo")
        ship=w.frames["world"]["platforms"][0]
        w.cfg["social"]["keep_distance"]=0
        p=w.registry.register("silo-1",w.surface,w.tick,"silo",
            [part("rocket-silo",17.5,10.5)],silo=[17.5,10.5],transport="belt",inputs=[],
            platform=dict(name=ship["name"],index=ship["index"],hub=ship["hub"]["unit"]),
            departures=[dict(first=True,tick=w.tick-600)])
        p["status"]="running"
        w.registry.installed(w.surface,w.at(p["silo"]),"silo-1",w.tick)
        for slot in w.frames["inv"]["main"]["slots"]:
            if slot[1]==FLOOR:
                slot[2]=2
        w.mem["factory_bus"]=dict(stages={key:[] for key,tech in program.WORKS})
        for key in program.TAKEOFF:
            pid="bus-pickup-"+key
            w.registry.projects[pid]=dict(status="installed",kind="pickup",surface=w.surface,id=pid)
        w.mem["finished"]=["M5.1","M5.2","M5.3","M5.4","M5.5"]
        return w,p

    async def test_first_launch_does_not_close_the_next_freight_manifest(self):
        from unittest.mock import Mock
        from faiThink.plan import space_program
        from faiThink.planners.orbit import FLOOR
        from faiThink.skills.launch import permission,acknowledge
        w,p=self.turn_around()
        st=Mock()
        step=await space_program.advance(w,st)
        self.assertEqual((step.name,step.args["item"],step.args["count"]),("insert",FLOOR,2))
        w.frames["inv"]["opened"]["silo"]["rocket_cargo"].append([FLOOR,2])
        step=await space_program.advance(w,st)
        self.assertEqual(step.name,"send_cargo_to_orbit")
        self.assertIsNone(permission(w,step))
        acknowledge(w,step)
        self.assertEqual(len(p["departures"]),2)
        self.assertEqual((await space_program.advance(w,st)).name,"close_gui")
        w.frames["inv"].pop("opened")
        self.assertIsNone(await space_program.advance(w,st))

    async def test_build_foundation_line_before_starter_pack(self):
        from unittest.mock import Mock,patch
        from faiThink.plan import space_program
        from faiThink.planners.orbit import FLOOR
        w,p=self.turn_around()
        p.update(platform=dict(name="new"),departures=[])
        del w.mem["factory_bus"]["stages"][FLOOR]
        with patch("faiThink.plan.extensions.survey") as plan:
            await space_program.advance(w,Mock())
            self.assertEqual(plan.await_args.args[-1],FLOOR)
            self.assertEqual(w.mem["factory_bus"]["launch_phase"],"M5.3")

    def test_late_packs_use_reserved_lab_inputs_and_wait_for_all_rail_inputs(self):
        from faiThink.plan.space_program import lab_order, LAB_WORKS, YELLOW, PURPLE
        w,_=self.turn_around()
        bus=w.mem["factory_bus"]
        w.frames["research"]["researched"]=[t for _,t in LAB_WORKS]
        self.assertIsNone(lab_order(w))
        bus["spares"]=[dict(item=item,block="chemical-labs",kind="input") for item in (YELLOW,PURPLE)]
        self.assertEqual(lab_order(w),YELLOW)
        bus["lab_retry"]={YELLOW:w.tick+10}
        for k,t in LAB_WORKS[1:-1]:
            self.assertEqual(lab_order(w),k)
            bus["stages"][k]=[]
        self.assertEqual(lab_order(w),PURPLE)
        bus["stages"][PURPLE]=[]
        self.assertIsNone(lab_order(w))
        bus["lab_retry"].clear()
        self.assertEqual(lab_order(w),YELLOW)

    def test_first_star_needs_no_foreign_science(self):
        from faiThink.config import prototypes
        known=set(order_for(FULGORA_TECH,set()))
        self.assertTrue(cleared(known,destination="fulgora"))
        self.assertFalse(cleared(known-{"planet-discovery-fulgora"},destination="fulgora"))
        packs={k for n in known for k,_ in (prototypes()["technologies"][n].get("unit") or {}).get("ingredients",[])}
        self.assertEqual(packs,{x+"-science-pack" for x in ("automation","logistic","chemical","space")})

    def test_restart_keeps_unfinished_cargo_and_physical_destination(self):
        w,q,ship=onboard_order()
        self.assertEqual(route.selected(w,"vulcanus"),"fulgora")
        self.assertTrue(route.in_progress(w,"fulgora"))
        source_on_fulgora(w,q,ship)
        m=q["mission"]
        self.assertEqual(m.get("local_supply"),{"processing-unit":200})
        self.assertEqual(m["order"]["order"]["cargo"],{"inserter":35})
        self.assertEqual(m["order"]["plan"]["material"],m["kit"])
        self.assertNotIn("processing-unit",m["kit"])
        self.assertEqual(voyage_status(w)["stage"],"补给发射")
        m.update(grounded=50,received=60)
        self.assertTrue(route.in_progress(w,"fulgora"))
        m["complete"]=61
        self.assertFalse(route.in_progress(w,"fulgora"))
        self.assertEqual(voyage_status(w)["stage"],"地表科研")

    def test_dont_change_departed_or_loaded_manifest(self):
        w,q,ship=onboard_order()
        frame=w.frames["inv"]["opened"]["silo"]
        frame["rocket_cargo"].append(["processing-unit",10])
        source_on_fulgora(w,q,ship)
        self.assertNotIn("local_supply",q["mission"])
        frame["rocket_cargo"].pop()
        w.registry.projects["silo-1"]["departures"].append(dict(tick=6,cargo={"processing-unit":10}))
        source_on_fulgora(w,q,ship)
        self.assertNotIn("local_supply",q["mission"])

    def test_local_recycling_checks_consumption(self):
        w=world("scrap")
        w.frames["inv"]["main"]["slots"]=[[1,"scrap",25]]
        w.frames["self"]["crafting_queue"]=[]
        action=starting_chips(w,"salvage")
        self.assertEqual(action.args["recipe"],"scrap-recycling")
        self.assertEqual(action.expect["item"],"scrap")
        self.assertLess(action.expect["delta"],0)

    def test_reserved_luggage_is_never_resited(self):
        w,q,ship=onboard_order()
        d=part("steel-chest",8.5,9.5)
        p=w.registry.register("traveller",w.surface,w.tick,"traveller",[d],site="silo-1")
        w.mem["failures"][place(d,p["id"],"").key]=dict(failure="refused")
        resite_luggage(w,p)
        self.assertNotEqual(p["parts"][0],d)
        p["inventory"]={"iron-plate":10}
        saved=p["parts"][0]
        w.mem["failures"][place(saved,p["id"],"").key]=dict(failure="refused")
        resite_luggage(w,p)
        self.assertEqual(saved,p["parts"][0])
