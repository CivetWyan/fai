"""Regression cases for multi-planet supply, transport and test instrumentation."""
import base64
import json
import unittest
import zlib
from unittest.mock import patch

import build_reference
import fb
import geo
import ingame_test
import integrity
import plan
import planner_reference as ref


def blueprint(d):
    return json.loads(zlib.decompress(base64.b64decode(d["blueprint"][1:])))["blueprint"]


class BudgetTests(unittest.TestCase):
    def test_graph_units_and_fuel(self):
        self.assertEqual(build_reference.energy("1.5 {{Translation|MW}}", {"MW": 1000}), 1500)
        self.assertIsNone(build_reference.energy("90 kJ", {"kW": 1}))
        self.assertEqual(ref.WIKI["steel-furnace"]["power_kw"], 90)
        self.assertEqual(ref.WIKI["coal"]["fuel_mj"], 4)
        self.assertGreater(ref.direct_votes("copper-cable", "electronic-circuit"), 0)
        for tier, coal in ((1, 4.32), (2, 2.16)):
            p = plan.plan("iron-plate", 60, tier=tier)
            self.assertAlmostEqual(p["input_budget"]["coal"]["net"], coal)
            self.assertAlmostEqual(p["stages"][0]["belt_load"]["coal"], round(coal / 60, 3))
        p = plan.plan("iron-plate", 60, tier=2, supply={"coal": 1})
        self.assertLess(p["per_min"], 28)
        self.assertLessEqual(p["input_budget"]["coal"]["net"], 1)
        p = plan.plan("iron-plate", 60, supply={"coal": 0})
        self.assertEqual(p["stages"][0]["machine"], "electric-furnace")
        self.assertNotIn("coal", p["base_inputs"])

    def test_sizing_checks_the_producer_side_too(self):
        p = plan.plan("processing-unit", 15)
        self.assertEqual(p["belt"], "express-transport-belt")
        self.assertFalse(p["capacity_warnings"])
        p = plan.plan("processing-unit", 15, belt="transport-belt")
        self.assertTrue(any("copper-cable" in w for w in p["capacity_warnings"]))
        p = plan.plan("copper-cable", 600)
        self.assertGreaterEqual(plan.BELTS[p["belt"]] / 2, 10)

    def test_aquilo_balance_and_return(self):
        p = plan.plan("cryogenic-science-pack", 20, planet="aquilo")
        self.assertEqual(p["base_inputs"]["ammoniacal-solution"], 600)
        self.assertEqual(p["base_inputs"]["fluorine"], 60)
        self.assertEqual(p["base_inputs"]["lithium-brine"], 212)
        self.assertEqual(p["recovered_per_min"], {"fluoroketone-hot": 60})
        self.assertEqual(plan.line_surplus(p["stages"], "fluoroketone-hot"), 0)
        # Local solid fuel consumes another 18 ammonia/min and 7.2 crude.
        self.assertEqual(p["base_inputs"]["crude-oil"], 7.2)
        self.assertAlmostEqual(plan.line_surplus(p["stages"], "ammonia") * 60, 310, places=3)
        old=plan.plan("cryogenic-science-pack",20,planet="aquilo",recipe_override={"solid-fuel":"solid-fuel-from-petroleum-gas"})
        self.assertAlmostEqual(plan.line_surplus(old["stages"], "ammonia") * 60,328,places=3)
        self.assertLess(p["base_inputs"]["crude-oil"],old["base_inputs"]["crude-oil"])
        p = plan.plan("cryogenic-science-pack", 20, planet="aquilo", supply={"fluorine": 45})
        self.assertEqual(p["per_min"], 15)
        self.assertEqual(p["recovered_per_min"]["fluoroketone-hot"], 45)

    def test_material_origins_and_machine_evidence(self):
        q = plan.plan("quantum-processor", 6, planet="aquilo")
        self.assertEqual(q["imports"]["carbon-fiber"], "gleba")
        self.assertEqual(q["imports"]["tungsten-carbide"], "vulcanus")
        self.assertNotIn("yumako", q["base_inputs"])
        for item, planet in (("coal", "vulcanus"), ("plastic-bar", "fulgora")):
            p = plan.plan(item, 30, planet=planet)
            self.assertFalse({"spoilage", "yumako", "jellynut"} & set(p["base_inputs"]))
            self.assertFalse(p["extra_inputs"])
            if item == "coal":
                self.assertTrue(p["source_only"])
                self.assertEqual(p["input_sources"]["coal"]["kind"], "drill")
            else:
                self.assertEqual(p["base_inputs"], {"low-density-structure": 24})
                self.assertEqual(p["stages"][0]["recipe"], "low-density-structure-recycling")
        q = plan.plan("holmium-plate", 30, planet="fulgora")
        self.assertEqual(q["imported_machines"], {"foundry": "vulcanus"})
        self.assertEqual(q["base_inputs"]["holmium-ore"], 8)
        q = plan.plan("holmium-plate", 30, planet="fulgora", tier=2)
        self.assertEqual(q["stages"][-1]["machine"], "assembling-machine-2")

    def test_direct_links_count_each_design_once(self):
        cells = []
        for y in (1.5, 5.5):
            cells.extend([dict(n="assembling-machine-2", r="copper-cable", x=1.5, y=y),
                          dict(n="fast-inserter", d=12, x=3.5, y=y),
                          dict(n="assembling-machine-2", r="electronic-circuit", x=5.5, y=y)])
        self.assertEqual(build_reference.direct_links(cells),
                         {("copper-cable", "assembling-machine-2", "electronic-circuit")})


class LayoutTests(unittest.TestCase):
    def test_detects_battery_side_loading_holmium(self):
        base = {"battery", "electronic-circuit", "superconductor", "holmium-plate", "electrolyte"}
        d = fb.design("supercapacitor", 20, planet="fulgora", base=base)
        self.assertTrue(d["validation"]["ok"])
        # Reproduce the old west-going overshoot into the neighbouring input.
        x, y = next(p["belt"] for p in d["ports"] if p["item"] == "holmium-plate")
        first = min(e["x"] for e in d["place"] if e["y"] == y and e["direction"] == "west"
                    and geo.etype(e["item"]) == "transport-belt")
        while first > x + 1:
            first -= 1
            d["place"].append(dict(item=d["plan"]["belt"], x=first, y=y, direction="west"))
        self.assertIn("mixed_lanes", {q["code"] for q in integrity.check(d, d["plan"])["issues"]})

    def test_five_solids_and_coolant(self):
        for item, rate in (("quantum-processor", 6), ("cryogenic-science-pack", 20)):
            d = fb.design(item, rate, planet="aquilo", flow="east", side="south")
            self.assertTrue(d["validation"]["ok"], d["validation"]["issues"])
            # The cold science line recovers surplus ammonia through its own tank.
            reserve = int(item == "cryogenic-science-pack")
            self.assertEqual(d["materials"]["storage-tank"], 2 + reserve)
            pumps = [e for e in d["place"] if e["item"] == "pump"
                     and e.get("circuit", {}).get("enable_if", [])[:2] == ["ammonia", ">"]]
            self.assertEqual(len(pumps), reserve)
            self.assertNotIn("fluoroketone-hot", [p["item"] for p in d["ports"]])
            sensor = next(e["circuit"] for e in d["place"]
                          if e.get("circuit", {}).get("enable_if", [""])[0] == "signal-everything")
            self.assertEqual(sensor["read_kind"].count("storage-tank"), 2)
            self.assertTrue(any(e.get("control_behavior", {}).get("circuit_condition", {})
                                .get("first_signal") == {"name": "signal-everything", "type": "virtual"}
                                for e in blueprint(d)["entities"]))

    def test_platform_tank_and_pipes(self):
        for item in ("water", "thruster-fuel", "thruster-oxidizer"):
            d = fb.design(item, 600, planet="space-platform")
            self.assertTrue(d["validation"]["ok"])
            self.assertEqual(d["platform"]["output"], "tank")
            self.assertEqual(d["materials"]["storage-tank"], 1)
            self.assertEqual([q["item"] for q in d["ports"] if q.get("fluid")], [item])
            self.assertTrue(d["tiles"])
            self.assertTrue(all(e.get("filters") != [item] for e in d["place"]))
            self.assertEqual(d["plan"]["belt"], "turbo-transport-belt")
            self.assertTrue(d["platform"]["estimated_kw"] > 0)
        self.assertEqual(fb.design("ice", 30, planet="space-platform",
                                   belt="transport-belt")["platform"]["belt"], "transport-belt")

    def test_seed_processor_never_puts_mash_on_the_loop(self):
        for fruit, short in (("yumako", "yumako-mash"), ("jellynut", "jelly")):
            d = fb.design("artificial-" + fruit + "-soil", 10, planet="gleba")
            self.assertTrue(d["validation"]["ok"], d["validation"]["issues"])
            self.assertIn(fruit + "-seed", {p["item"] for p in d["ports"] if p["kind"] == "output"})
            outlets = [e for e in d["place"] if short in (e.get("filters") or [])]
            self.assertTrue(outlets)
            positions = {tile: e["item"] for e in d["place"] for tile in geo.tiles(dict(
                x=e["x"], y=e["y"], n=e["item"], d=integrity.DIRECTIONS[e["direction"]]))}
            for e in outlets:
                _, drop = geo.inserter_ends(dict(n=e["item"], x=e["x"], y=e["y"],
                                                   d=integrity.DIRECTIONS[e["direction"]]))
                self.assertNotIn(geo.etype(positions[drop]), geo.BELT_TYPES)

    def test_parallel_sections_keep_budget_and_match_in_world(self):
        from collections import Counter
        baseline = plan.plan("processing-unit", 15, belt="transport-belt")
        self.assertGreater(baseline["required_sections"], 1)
        for layout in ("rows", "bus", "compact"):
            d = fb.design("processing-unit", 15, belt="transport-belt", layout=layout,
                          origin=(10, 80), flow="east", side="south")
            p = d["plan"]
            self.assertTrue(d["validation"]["ok"], d["validation"]["issues"])
            self.assertFalse(p["capacity_warnings"])
            self.assertEqual(p["base_inputs"], baseline["base_inputs"])
            count = p["parallel_sections"]
            self.assertEqual(count, baseline["required_sections"])
            sections = set(range(1, count + 1))
            self.assertEqual({x["section"] for x in d["ports"] if x["kind"] == "output"}, sections)
            for material in p["base_inputs"]:
                self.assertEqual({x["section"] for x in d["ports"] if x["item"] == material}, sections)
            if "bus" in d:
                self.assertEqual({x["section"] for x in d["bus"]["lanes"]}, sections)
            # Furnaces select recipes from the incoming material.
            installed = Counter(e.get("recipe") or e["item"] for e in d["place"])
            furnaces = Counter()
            for s in p["stages"]:
                if geo.etype(s["machine"]) == "furnace":
                    furnaces[s["machine"]] += s["machines"]
                else:
                    self.assertEqual(installed[s["recipe"]], s["machines"])
                self.assertEqual(s["machines_per_section"] * count, s["machines"])
            for name, count in furnaces.items():
                self.assertEqual(installed[name], count)
            self.assertEqual(len(blueprint(d)["entities"]), len(d["place"]))

    def test_gate_requires_splitter_and_headroom(self):
        d = fb.design("supercapacitor", 20, planet="fulgora")
        gates = [e for e in d["place"] if geo.etype(e["item"]) == "transport-belt" and "circuit" in e]
        self.assertTrue(gates)
        outputs = set()
        for e in d["place"]:
            if geo.etype(e["item"]) != "splitter":
                continue
            direction = integrity.DIRECTIONS[e["direction"]]
            dx, dy = geo.VEC[direction]
            for x, y in geo.tiles(dict(x=e["x"], y=e["y"], n=e["item"], d=direction)):
                outputs.add((x+dx+0.5, y+dy+0.5))
        for e in gates:
            self.assertIn((e["x"], e["y"]), outputs)
            self.assertGreater(e["circuit"]["enable_if"][2], 32)
        # A single free-running trunk has no upstream boundary. Reading the
        # whole belt across a stopping gate here would deadlock.
        d = fb.design("fluoroketone-cold", 120, planet="aquilo")
        self.assertFalse(any(e.get("circuit") for e in d["place"] if geo.etype(e["item"]) == "transport-belt"))

    def test_output_readers_only_consume_at_assigned_ports(self):
        lua = ingame_test.read_item_output(dict(item="nutrients", sink_chests={
            "nutrients": [[4.5, 9.5]], "spoilage": [[6.5, 7.5]]}))
        self.assertIn("remove_item", lua)
        self.assertIn("4.5,9.5", lua)
        self.assertNotIn("6.5,7.5", lua)
        self.assertNotIn("area=", lua)
        lua = ingame_test.read_fluid_output(dict(item="water",
            fluid_output=[("pipe", 1.5, 3.5), ("pipe", 7.5, 3.5)]))
        self.assertIn("1.5,3.5", lua)
        self.assertIn("7.5,3.5", lua)
        self.assertIn("flow.name=='water'", lua)
        self.assertNotIn("get_item_count", lua)

    def test_spawner_upkeep(self):
        for n, amount in [(1, 1), (30, 1), (31, 2)]:
            p = plan.plan("biter-egg", n)
            self.assertEqual(p["input_budget"]["bioflux"]["net"], amount)
            self.assertEqual(p["stages"][0]["fuel_per_min"]["bioflux"], amount)
        p = plan.plan("productivity-module-3", 1)
        self.assertNotIn("biter-egg", p["base_inputs"])
        self.assertEqual(p["imports"]["bioflux"], "gleba")
        self.assertIn("captive-biter-spawner", {s["machine"] for s in p["stages"]})
        p = plan.plan("productivity-module-3", 1, base=plan.base_for("nauvis") | {"biter-egg"})
        self.assertIn("biter-egg", p["base_inputs"])
        self.assertNotIn("captive-biter-spawner", {s["machine"] for s in p["stages"]})

    def test_planet_case_list(self):
        import planet_checks as checks
        cases = list(checks.scenarios())
        self.assertEqual(set(plan.PLANET_BASE), set(checks.CASES))
        self.assertGreaterEqual(len(cases), 180)
        self.assertTrue(all(q["item"] in plan.I or plan.is_fluid(q["item"]) for q in cases))
        self.assertEqual(len(list(checks.scenarios("aquilo", "quantum-processor", True))), 3)
        self.assertEqual(len(list(checks.scenarios("space-platform", "thruster-fuel", True))), 1)
        row = checks.check(next(checks.scenarios("aquilo", "water")))
        self.assertTrue(row["ok"], row["issues"])
        self.assertEqual(len(row["sha256"]), 64)

    def test_fixed_research_and_safe_stations(self):
        with patch.object(ingame_test, "sc") as sc:
            ingame_test._apply_research({"researched": None})
            command = sc.call_args.args[0]
            self.assertIn("f.reset()", command)
            self.assertNotIn("research_all_technologies()", command)
            self.assertIn("max_level", command)
        self.assertNotIn("b.destroy()", ingame_test._STATION.split("if not feed and #arms==0 then")[-1])
