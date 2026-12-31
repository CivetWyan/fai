import time
import unittest
from unittest.mock import Mock

from faiThink.exec.executor import observed
from faiThink.plan.industry_phase import smelting_gap
from faiThink.planners.expedition import inspect_leg, shuttle
from faiThink.planners.orbit import WHITE
from faiThink.skills.base import part
from faiThink.skills.flight import permission, sail
from faiThink.skills.landing import PAD, landing, reconcile
from faiThink.skills.orbit import stage_project
from faiThink.skills.railway import train
from faiThink.social.ownership import check
from faiThink.tests.offline.helpers import world


def ship_and_silo(w):
    ship = w.frames["world"]["platforms"][0]
    silo = w.registry.register("silo-1",w.surface,1,"silo",[part("rocket-silo",1.5,1.5)],
        platform=dict(name=ship["name"],index=ship["index"]),departures=[dict(first=True)])
    return ship, silo


class Expedition(unittest.IsolatedAsyncioTestCase):
    def test_real_landing_pad_receipt_and_delivery(self):
        from faiThink.tests.offline.helpers import frame
        w = world("landing")
        ship, silo = ship_and_silo(w)
        source = stage_project(w,silo,ship,{"stage":"white","label":"test",
                              "rows":[part("solar-panel",5.5,5.5)]})
        source.update(started=1000,status="running",rates={"measured":11})
        p = w.registry.register("landing-nauvis",w.surface,110000,"landing",
                                [part(PAD,41,8)],outlet=[41,8],inputs=[],orders={})
        store = Mock()
        proof = dict(sent_tick=120225, key="landing-nauvis:place:cargo-landing-pad:[41, 8]",
                     failure="blocked",receipt={"data":{"near":["cargo-landing-pad@42,8"]}})
        last = dict(surface=w.surface,tick=120000,inventory={PAD:1})
        store.recent.side_effect = lambda kind,n: [proof] if kind=="result" else []
        reconcile(w,store)
        self.assertEqual(p["outlet"],[41,8])
        store.recent.side_effect = lambda kind,n: [proof] if kind=="result" else [last]
        w.mem["shared"] = True
        reconcile(w,store)
        self.assertFalse(w.registry.owns(w.surface,w.at([42,8])))
        w.mem["shared"] = False
        reconcile(w,store)
        self.assertEqual(p["outlet"],[42,8])
        step = landing(w)
        self.assertEqual(step.name,"set_request")
        self.assertIsNone(check(w,step))
        self.assertFalse(observed(w,step))
        step.args["count"] = 500
        self.assertIsNotNone(check(w,step))
        step.args["count"] = 200
        w.observe(**frame("pad_delivery"))
        self.assertTrue(observed(w,step))
        self.assertIsNotNone(check(w,step))
        self.assertIsNone(landing(w))
        self.assertEqual((p["status"],p["received"]),("running",200))

    async def test_real_ship_hardware_and_departure_interlock(self):
        w = world("ship")
        w.mem["goal"] = "flight"
        ship, silo = ship_and_silo(w)
        plan = await shuttle(w.done)
        p = stage_project(w,silo,ship,plan)
        p.update(started=w.tick-60,status="running")
        self.assertEqual(plan["expected_weight"],ship["weight"])
        self.assertEqual(len(p["parts"]),724)
        with self.assertRaises(ValueError):
            await shuttle(w.done, "aquilo")
        review = await inspect_leg(w,p,1)
        self.assertTrue(review["trial_only"])
        self.assertNotEqual(review["stage"],"review")
        self.assertIsNone(await sail(w,p,ship))
        # Isolate the schedule guard from the live cold-start review.
        p["review"].update(stage="review",original_sha256=plan["source_hash"])
        self.assertIsNone(await sail(w,p,ship))
        ship["drive"].update(paired=4,fuel=15000,oxidizer=15000)
        w.changed["world"] = time.monotonic()
        step = await sail(w,p,ship)
        self.assertEqual(step.name,"add_train_station")
        self.assertIsNone(check(w,step))
        self.assertFalse(observed(w,step))
        step.args["station"] = "aquilo"
        self.assertIsNotNone(permission(w,step))
        step.args["station"] = "vulcanus"
        ship["schedule"] = {"records":[{"station":"vulcanus"}]}
        self.assertTrue(observed(w,step))
        step = await sail(w,p,ship)
        self.assertFalse(step.args["stopped"])
        self.assertIsNone(check(w,step))
        ship["drive"]["damaged"] = 1
        self.assertIsNotNone(check(w,step))

    async def test_campaign_only_sends_observed_round_trip(self):
        from faiThink.planners.expedition import cleared
        w = world("cross_arrival")
        plan = await shuttle(w.done)
        self.assertTrue(cleared(w.done,plan))
        self.assertTrue(cleared(w.done,await shuttle(w.done,"fulgora"),"fulgora"))
        self.assertFalse(cleared(w.done,plan,"fulgora"))
        self.assertFalse(cleared(world("ship").done,plan))
        self.assertFalse(cleared(w.done,plan,"gleba"))
        self.assertTrue(cleared(w.done,await shuttle(w.done,"gleba"),"gleba"))
        self.assertFalse(cleared(w.done,dict(plan,source_hash="changed")))
        self.assertFalse(cleared(w.done,dict(plan,expected_weight=330000)))
        plan["legs"][0]["partial"] = True
        self.assertFalse(cleared(w.done,plan))

    def test_train_identity_is_the_three_cars(self):
        w = world("railway")
        tr = w.view["trains"][0]
        cars = list(reversed(tr["carriage_units"]))
        self.assertEqual(train(w,dict(cars=cars)),tr)
        self.assertFalse(tr["manual"])
        self.assertEqual(len(tr["schedule"]["records"]),2)
        self.assertIsNone(train(w,dict(cars=cars[:-1]+[999999])))
        tr["back_movers"] = 0
        self.assertIsNone(train(w,dict(cars=cars)))

    def test_smelters_follow_actual_recipe_demand(self):
        w = world("ship")
        self.assertIsNone(smelting_gap(w))
        for pid, product, rate in [("red","automation-science-pack",6),
                                   ("red-main","automation-science-pack",30),
                                   ("green","logistic-science-pack",32)]:
            w.registry.register(pid,w.surface,0,"line",[part("wooden-chest",0.5,0.5)],
                                product=product,target=rate,started=1)
        counts = {"iron-ore":0,"copper-ore":0}
        for _ in range(32):
            gap = smelting_gap(w)
            if not gap:
                break
            i, ore = gap
            counts[ore] += 1
            p = w.registry.register(f"electric-{ore}-{i}",w.surface,0,"electric",
                [part("stone-furnace",i,0)],product=ore.replace("-ore","-plate"),resource=ore)
            self.assertEqual(smelting_gap(w),gap)
            p["status"] = "running"
        self.assertEqual(counts,{"iron-ore":14,"copper-ore":5})
        self.assertIsNone(smelting_gap(w))
