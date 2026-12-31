import unittest

from faiBrain.agent import baseline, check_spec, progress, transfers
from faiBrain.inspect_tools import know
from faiBrain.lines import route
from faiBrain.model import BadFormat
from faiBrain.opening import project, validate
from faiThink.config import settings
from faiThink.core.blackboard import World


ORE, IRON = "iron-ore", "iron-plate"
GEAR = "iron-gear-wheel"
FURNACE = "stone-furnace"
OFF = dict(kind="hands_off", name="assembling-machine-1", item=GEAR, per_min=48, minutes=10)


class Lines(unittest.TestCase):
    def setUp(self):
        self.wm = World(settings())
        self.wm.observe(dict(server_tick=3000, mirror_tick=3000), {
            "self": dict(t=3000, surface="nauvis", pos=[0, 0], health=250),
            "inv": dict(t=3000, main=dict(slots=[])),
            "research": dict(t=3000, researched=["automation", "logistics", "electronics"]),
            "view": dict(t=3000, surface="nauvis", origin=[-16, -16], grid=["."*32]*32, entities=[])})
        self.state = dict(checks=[OFF])

    def add(self, unit, name, pos, **fields):
        row = dict(unit=unit, name=name, pos=pos, **fields)
        self.wm.view["entities"].append(row)
        self.wm.registry.installed("nauvis", row, "brain", 10)
        return row

    def review(self, delivered, a, b):
        source = self.add(1, "burner-mining-drill", [0, 0], status="working", dir=0)
        x = self.add(2, FURNACE, [0, -2], recipe=IRON, products_finished=0)
        y = self.add(3, FURNACE, [3, -2], recipe=IRON, products_finished=0)
        self.state["checks"] = [dict(kind="supplies", name=source["name"], target=FURNACE, item=ORE),
                                dict(kind="production", name=FURNACE, item=IRON, count=20)]
        baseline(self.wm, self.state)
        if delivered:
            x["input"] = [[ORE, 1]]
            progress(self.wm, self.state)
        for machine, count in [(x, a), (y, b)]:
            machine.update(output=[[IRON, count]], input=[], products_finished=count)
        return progress(self.wm, self.state, details=True)

    def test_review_counterexamples(self):
        for delivered, a, b, expected in ((False, 0, 20, False), (True, 0, 0, False),
                                         (True, 20, 0, True), (True, 1, 20, False), (True, 20, 22, True)):
            with self.subTest(delivered=delivered, a=a, b=b):
                self.setUp()
                facts = self.review(delivered, a, b)
                self.assertEqual(all(c["met"] for c in facts), expected)
                if expected:
                    self.assertEqual([facts[0]["evidence"]["receiver"], facts[1]["evidence"]["unit"]], [2, 2])

    def test_separate_and_explicit_bindings(self):
        self.review(True, 1, 21)
        supply, production = self.state["checks"]
        supply.update(bind="x", unit=2)
        production.update(bind="y", unit=3)
        check_spec(self.state["checks"])
        self.assertTrue(all(c["met"] for c in progress(self.wm, self.state)))
        production["bind"] = "x"
        self.assertFalse(all(c["met"] for c in progress(self.wm, self.state)))

    def test_all_three_checks_bind_even_when_output_is_removed(self):
        self.review(True, 0, 0)
        self.state["checks"].append(dict(OFF, name=FURNACE, item=IRON, per_min=2, bind="same"))
        for check in self.state["checks"]:
            check["bind"] = "same"
        check_spec(self.state["checks"])
        progress(self.wm, self.state)
        a = self.wm.find(2)
        a["products_finished"] = 20
        self.wm.view["t"] += 36000
        facts = progress(self.wm, self.state, details=True)
        self.assertTrue(all(f["met"] for f in facts), facts)
        self.assertEqual([facts[0]["evidence"]["receiver"], facts[1]["evidence"]["unit"],
                          facts[2]["evidence"]["unit"]], [2, 2, 2])

    def test_replacement_has_no_receipt(self):
        self.review(True, 20, 0)
        self.wm.view["entities"].pop(1)
        self.add(4, FURNACE, [0, -2], recipe=IRON, products_finished=22, output=[[IRON, 22]])
        self.assertFalse(progress(self.wm, self.state)[0]["met"])

    def line(self, x=0):
        box = self.add(x+1, "wooden-chest", [x+.5, .5], items=[[IRON, 1600]])
        self.add(x+2, "inserter", [x+1.5, .5], pickup=box["pos"], drop=[x+2.5, .5])
        belt = self.add(x+3, "transport-belt", [x+2.5, .5], belt_in=[], lanes_read=True)
        self.add(x+4, "inserter", [x+3.5, .5], pickup=belt["pos"], drop=[x+4.5, .5])
        machine = self.add(x+5, OFF["name"], [x+5.5, .5], products_finished=0, recipe=GEAR)
        return box, belt, machine

    def sample(self, ticks=0):
        self.wm.view["t"] += ticks
        return progress(self.wm, self.state, details=True)[0]

    def test_prefilled_box(self):
        box, _, machine = self.line()
        self.sample()
        box["items"][0][1] -= 1000
        machine["products_finished"] = 500
        fact = self.sample(36000)
        self.assertFalse(fact["met"])
        self.assertEqual(fact["evidence"]["decrease"], {IRON: 1000})

    def test_prefilled_belt_and_incomplete_chain(self):
        _, belt, machine = self.line()
        belt["belt"] = {"left": [[IRON, 4]]}
        self.sample()
        machine["products_finished"] = 500
        belt.pop("belt")
        self.assertFalse(self.sample(36000)["met"])
        belt["belt_in"] = [dict(off_view=True)]
        self.assertIn("无法核验", self.sample()["cause"])
        belt["belt_in"] = []
        belt.pop("lanes_read")
        self.assertIn("无法核验", self.sample()["cause"])

    def test_idle_upstream_furnace_does_not_change_chain(self):
        source, _, machine = self.line()
        source.update(name="electric-furnace", status="no_ingredients")
        self.add(6, "electric-mining-drill", [.5, -2.5], dir=8)
        self.sample()
        source.update(recipe=IRON, status="working")
        machine["products_finished"] = 480
        self.assertTrue(self.sample(36000)["met"])
        source["unit"] = 7
        machine["products_finished"] = 960
        self.assertFalse(self.sample(36000)["met"])

    def test_two_unrelated_lines(self):
        box, _, _ = self.line()
        stock, _, active = self.line(8)
        self.sample()
        box["items"][0][1] += 1000
        stock["items"][0][1] -= 1000
        active["products_finished"] = 500
        self.assertFalse(self.sample(36000)["met"])

    def test_manual_resets_then_restarts(self):
        for action, item in (("insert", IRON), ("fuel", "coal"), ("craft", GEAR)):
            with self.subTest(action=action):
                self.setUp()
                _, _, machine = self.line()
                self.sample()
                event = dict(name=action, item=item, count=1, unit=93, tick=18000)
                transfers(self.state, dict(manual_events=[event]))
                machine["products_finished"] = 480
                fact = self.sample(36000)
                self.assertFalse(fact["met"])
                self.assertEqual(fact["evidence"]["last_reset"], event)
                self.assertIn("18000", fact["cause"])
                machine["products_finished"] += 480
                self.assertTrue(self.sample(36000)["met"])

    def test_other_craft_does_not_reset(self):
        _, _, machine = self.line()
        self.sample()
        transfers(self.state, dict(manual_events=[dict(name="craft", item="pipe", tick=18000)]))
        machine["products_finished"] = 480
        self.assertTrue(self.sample(36000)["met"])

    def test_schema(self):
        check_spec([OFF])
        for field in ("per_min", "minutes"):
            with self.assertRaises(BadFormat):
                check_spec([dict(OFF, **{field: 0})])
        with self.assertRaises(ValueError):
            validate("connect", {"from": 1, "to": 2, "carry": "pipe"})

    def test_shortage_and_obstruction(self):
        p = dict(item=GEAR, per_min=60, near=[0, 0])
        state = dict(tool="build_line", id="shortage", params=p)
        with self.assertRaisesRegex(ValueError, "缺建材"):
            project(self.wm, state)
        self.assertIn("transport-belt", state["needs"]["missing"])
        self.wm.view["grid"][18] = "#"*32
        with self.assertRaisesRegex(ValueError, "地形"):
            project(self.wm, state)
        self.assertFalse(self.wm.registry.projects)

    def test_direct_drill_and_obstruction(self):
        self.add(1, "burner-mining-drill", [0, 0], dir=0)
        self.add(2, "transport-belt", [.5, -5.5], dir=0)
        spec = {"from": 1, "to": 2, "item": ORE}
        parts, _ = route(self.wm, spec)
        self.assertTrue(all(r["item"] == "transport-belt" for r in parts))
        with self.assertRaisesRegex(ValueError, "缺建材"):
            project(self.wm, dict(tool="connect", params=spec))
        self.wm.view["grid"][11] = "#"*32
        with self.assertRaisesRegex(ValueError, "地形"):
            route(self.wm, spec)

    def test_opening_ledger(self):
        items = {"lab": 1, "steam-engine": 1, "offshore-pump": 1, "boiler": 1,
                 "small-electric-pole": 2, "automation-science-pack": 10}
        bill = know(items=items, furnaces=3)
        self.assertEqual((bill["raw"][ORE], bill["raw"]["copper-ore"]), (98, 26))
        self.assertEqual(bill["smelt_s"][IRON], 105.6)
        self.assertEqual(bill["make"]["copper-cable"], 32)
        items["burner-mining-drill"] = 1
        self.assertEqual(know(items=items)["raw"][ORE], 107)
        bill = know(items=items, stock={GEAR: 3, IRON: 8, ORE: 1, "burner-mining-drill": 1})
        self.assertEqual(bill["raw"][ORE], 83)
        self.assertEqual(bill["make"][IRON], 84)
        self.assertNotIn("copper-cable", bill["from_stock"])
