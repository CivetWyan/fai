"""Offline regression tests. Run from faibuild with python -m unittest discover -s tests."""
import base64
from collections import Counter
import json
import math
from pathlib import Path
import unittest
from unittest.mock import patch
import zlib

import extend
import fb
import geo
import ingame_test
import plan


class GlebaTests(unittest.TestCase):
    def test_plan_matches_placed_machines(self):
        for item, rate in [("agricultural-science-pack", 20), ("agricultural-science-pack", 60),
                           ("bioflux", 20), ("lubricant", 60), ("iron-ore", 60), ("copper-ore", 60)]:
            with self.subTest(item=item, rate=rate):
                d = fb.design(item, rate, planet="gleba")
                p = d["plan"]
                self.assertEqual(p, fb.call("plan", item=item, per_min=rate, planet="gleba"))
                expected = Counter()
                for st in p["stages"]:
                    expected[st["machine"], st["recipe"]] += st["machines"]
                actual = Counter((e["item"], e["recipe"]) for e in d["place"] if e.get("recipe"))
                self.assertEqual(expected, actual)
                self.assertEqual(set(p["base_inputs"]), {q["item"] for q in d["ports"] if q["kind"] == "input"})
                self.assertEqual(ingame_test.planned_rates(p)["nutrients-from-spoilage"], 0)

    def test_egg_fuel_and_duplicate_yumako_recipe(self):
        d = fb.design("agricultural-science-pack", 20, planet="gleba")
        p = d["plan"]
        rates = ingame_test.planned_rates(p)
        self.assertEqual(sum(st["recipe"] == "yumako-processing" for st in p["stages"]), 2)
        self.assertAlmostEqual(rates["yumako-processing"] * 60, p["base_inputs"]["yumako"], delta=0.01)
        self.assertGreater(rates["nutrients-from-yumako-mash"], 0)
        self.assertGreater(rates["nutrients-from-bioflux"], 0)
        self.assertEqual(d["seed"][0]["after"], "nutrients-from-bioflux")
        gates = [e["circuit"]["enable_if"] for e in d["place"] if e.get("circuit")]
        self.assertIn(["nutrients", "<", 90], gates)
        self.assertIn(["nutrients", "<", 10], gates)
        capped = plan.plan(p["target"], 20, planet="gleba", supply={"yumako": 20})
        self.assertLessEqual(capped["base_inputs"]["yumako"], 20)
        self.assertLess(capped["per_min"], 20)

    def test_productivity_and_returned_egg(self):
        result = plan.R["pentapod-egg"]["results"][0]
        self.assertEqual(plan.gross_out(result, 0.5), 2.5)
        self.assertEqual(plan.net_out(plan.R["pentapod-egg"], "pentapod-egg", 0.5), 1.5)
        # One science machine has 45/min nominal capacity, with 25% delivery headroom.
        stage = next(s for s in plan.plan("agricultural-science-pack", planet="gleba")["stages"]
                     if s["recipe"] == "agricultural-science-pack")
        self.assertEqual(stage["max_crafts_per_machine"] * 60 * 1.5, 45)
        for item, rate in [("agricultural-science-pack", 33.75), ("pentapod-egg", 12)]:
            p = plan.plan(item, planet="gleba")
            self.assertEqual(p["per_min"], rate)
            self.assertEqual(next(st["machines"] for st in p["stages"] if st["recipe"] == item), 1)

    def test_fuel_capacity_and_machine_loads(self):
        for rate, count in [(20, 2), (60, 5)]:
            p = plan.plan("agricultural-science-pack", rate, planet="gleba")
            stages = {s["recipe"]: s for s in p["stages"]}
            fuel = stages["nutrients-from-bioflux"]
            eggs = stages["pentapod-egg"]
            self.assertEqual(fuel["machines"], count)
            self.assertAlmostEqual(fuel["max_crafts_per_machine"] * 60, 3.6)
            for st in (eggs, fuel):
                loads = st["machine_crafts_per_s"]
                self.assertEqual(len(loads), st["machines"])
                self.assertAlmostEqual(sum(loads), st["crafts_per_s"])
                self.assertTrue(all(0 <= q <= st["max_crafts_per_machine"] for q in loads))
                self.assertTrue(all(q == st["max_crafts_per_machine"] for q in loads[:-1]))
            if rate == 20:
                self.assertAlmostEqual(p["base_inputs"]["yumako"], 33.73)
                self.assertEqual([round(x * 60, 2) for x in eggs["machine_crafts_per_s"]], [8, 0.89])

    def test_supply_after_replanning(self):
        for supply in [{"yumako": 2.60}, {"yumako": 20, "jellynut": 6.03}, {"water": 10.02}]:
            p = plan.plan("agricultural-science-pack", 20, planet="gleba", supply=supply)
            self.assertGreater(p["per_min"], 0)
            for name, limit in supply.items():
                self.assertLessEqual(p["base_inputs"][name], limit)
            if supply == {"yumako": 2.60}:
                self.assertAlmostEqual(p["per_min"], 0.928)
                fixed = plan.plan("农业瓶", 20, planet="gleba", supply=supply, reserve_pct=15)
                self.assertAlmostEqual(fixed["per_min"], 1.34)
                self.assertLessEqual(p["input_budget"]["yumako"]["recommended"], 2.60)
                net_only = plan.plan("agricultural-science-pack", 20, planet="gleba", supply=supply, reserve_pct=0)
                self.assertAlmostEqual(net_only["per_min"], 1.541)
                self.assertLessEqual(ingame_test.planned_rates(p)["yumako-processing"] * 60, 2.60)

    def test_science_arm_keeps_seed_and_respects_backpressure(self):
        for rate, arms in [(20, 1), (60, 2)]:
            d = fb.design("agricultural-science-pack", rate, planet="gleba", origin=(11, 22),
                          flow="east", side="north")
            entities = {(e["x"], e["y"]): e for e in d["place"]}
            science = [e for e in entities.values() if {"bioflux", "pentapod-egg"} <= set(e.get("filters", []))]
            self.assertEqual(len(science), arms)
            for arm in science:
                self.assertEqual(arm["override_stack_size"], 2)
                source = entities[tuple(arm["circuit"]["read_at"][0])]
                self.assertEqual(source["item"], "decider-combinator")
                self.assertEqual(source["circuit"]["enable_if"][:2], ["agricultural-science-pack", "<"])
                self.assertEqual(source["circuit"]["requires"], ["pentapod-egg", ">", 2 * arms])
            bp = json.loads(zlib.decompress(base64.b64decode(d["blueprint"][1:])))["blueprint"]
            for e in bp["entities"]:
                if e["name"] != "decider-combinator":
                    continue
                n = e["entity_number"]
                self.assertTrue(any(w[:2] == [n, 1] for w in bp["wires"]))
                self.assertTrue(any(w[2:] == [n, 3] for w in bp["wires"]))
                params = e["control_behavior"]["decider_conditions"]
                self.assertEqual(params["conditions"][1]["compare_type"], "and")
                self.assertFalse(params["outputs"][0]["copy_count_from_input"])

    def test_egg_loop_demand_and_surplus(self):
        d = fb.design("agricultural-science-pack", 20, planet="gleba")

        def gates(filters):
            return [e["circuit"]["enable_if"] for e in d["place"] if e.get("filters") == filters and e.get("circuit")]

        self.assertEqual(gates(["pentapod-egg", "nutrients"]), [["pentapod-egg", "<", q] for q in (8, 4)])
        self.assertEqual(gates(["bioflux", "nutrients"]), [["nutrients", "<", q] for q in (90, 30)])
        self.assertCountEqual(gates(["yumako-mash"]), [["nutrients", "<", q] for q in (1, 10, 5)])
        burner = next(e for e in d["place"] if e.get("filters") == ["pentapod-egg"])
        self.assertEqual(burner["override_stack_size"], 1)
        test = next(e["circuit"] for e in d["place"] if [e["x"], e["y"]] == burner["circuit"]["read_at"][0])
        self.assertEqual(test["enable_if"], ["pentapod-egg", ">=", 8])
        self.assertEqual(test["requires"], ["agricultural-science-pack", ">=", 14])
        self.assertEqual(test["or_if"], ["pentapod-egg", ">=", 11])
        bp = json.loads(zlib.decompress(base64.b64decode(d["blueprint"][1:])))["blueprint"]
        self.assertCountEqual([e["override_stack_size"] for e in bp["entities"] if "override_stack_size" in e], [1, 1, 2, 2, 2, 4, 4])
        tests = [e["control_behavior"]["decider_conditions"]["conditions"]
                 for e in bp["entities"] if e["name"] == "decider-combinator"]
        self.assertEqual(next(t for t in tests if len(t) == 3)[2]["compare_type"], "or")

    def test_mid_rate_adds_both_supply_and_consumption_cells(self):
        d = fb.design("农业瓶", 40, planet="gleba")
        for key in ("agricultural-science-pack", "bioflux", "yumako-processing", "jellynut-processing"):
            stage = next(s for s in d["plan"]["stages"] if s["recipe"] == key and not s.get("role"))
            self.assertEqual(stage["machines"], 2)
            self.assertEqual(sum(e.get("recipe") == key and e["item"] == "biochamber" for e in d["place"]), 2)

    def test_belt_choice_matches_the_generated_loop(self):
        for item in ("农业瓶", "iron-ore"):
            for belt in (None, "transport-belt", "fast-transport-belt", "express-transport-belt"):
                d = fb.call("design", item=item, per_min=20, planet="gleba", belt=belt)
                expected = belt or "turbo-transport-belt"
                self.assertEqual(d["plan"]["belt"], expected)
                self.assertEqual({e["item"] for e in d["place"] if e["item"].endswith("transport-belt")}, {expected})

    def test_parallel_consumers_keep_the_breeder_buffer(self):
        d = fb.design("农业瓶", 60, planet="gleba")
        def limits(filters):
            return [e["circuit"]["enable_if"][2] for e in d["place"]
                    if e.get("filters") == filters and e.get("circuit")]

        self.assertEqual(limits(["pentapod-egg", "nutrients"]), [16, 16, 16, 7])
        self.assertEqual(limits(["bioflux", "nutrients"]), [150, 150, 150, 150, 30])
        requires = [e["circuit"]["requires"] for e in d["place"] if "requires" in e.get("circuit", {})]
        self.assertEqual(requires.count(["pentapod-egg", ">", 4]), 2)
        fruit = [e for e in d["place"] if e.get("override_stack_size") == 2
                 and e.get("circuit", {}).get("enable_if", [])[:2] == ["nutrients", "<"]]
        self.assertCountEqual([e["circuit"]["enable_if"][2] for e in fruit], [13, 27])

    def test_no_decider_before_research(self):
        d = fb.design("agricultural-science-pack", 20, planet="gleba", researched="min")
        self.assertNotIn("decider-combinator", d["materials"])
        self.assertTrue(any("no seed reserve" in note for note in d["notes"]))
        self.assertFalse(any("requires" in e.get("circuit", {}) for e in d["place"]))

    def test_core_fuels_itself_and_clears_stale_output(self):
        d = fb.design("nutrients", 85, planet="gleba")
        p = d["plan"]
        self.assertAlmostEqual(p["base_inputs"]["yumako"], 20)
        self.assertNotIn("nutrients-from-bioflux", ingame_test.planned_rates(p))
        entities = d["place"]
        starter = next(e for e in entities if e.get("recipe") == "nutrients-from-spoilage")
        self.assertTrue(any(e.get("filters") == ["spoilage"] and e["x"] == starter["x"] + 2
                            and e["direction"] == "west" for e in entities))
        self.assertTrue(any(e.get("bar") == 1 for e in entities))

    def test_ore_feedback_and_startup(self):
        for ore in ("iron-ore", "copper-ore"):
            bact = ore.replace("ore", "bacteria")
            d = fb.design(ore, 60, planet="gleba")
            p = d["plan"]
            self.assertNotIn(ore, p["base_inputs"])
            self.assertEqual(set(p["base_inputs"]), {"yumako", "jellynut"})
            local = next(s for s in p["stages"] if s["recipe"] == "bioflux")
            self.assertEqual(local["crafts_per_s"] * 60 * 6, 12)
            # An existing factory may still bring in its own bioflux.
            import plan
            supplied = plan.plan(ore, 60, planet="gleba", base=plan.base_for("gleba") | {"bioflux"})
            self.assertEqual(supplied["base_inputs"]["bioflux"], 12)
            self.assertEqual(supplied["input_sources"]["bioflux"]["kind"], "specified")
            self.assertEqual(ingame_test.planned_rates(p)[bact], 0)
            gates = [e["circuit"] for e in d["place"] if e.get("circuit")]
            self.assertIn([bact, "<", 6], [c["enable_if"] for c in gates])
            stops = [c for c in gates if c["mode"] == "hold" and c["enable_if"] == [ore, "<", 4]]
            self.assertEqual(len(stops), len(p["base_inputs"]))
            self.assertTrue(all(c["read_kind"] == ["transport-belt"] for c in stops))

    def test_extension_preserves_old_exits_and_connects_requested_pipe(self):
        data = json.loads(Path(__file__).with_name("extend_gleba.json").read_text(encoding="utf-8"))
        old, area = data["existing"], data["area"]
        d = extend.design_extension("lubricant", 60, old, area, planet="gleba")
        self.assertEqual(d["failed"], [])
        self.assertEqual({tap["item"] for tap in d["extend"]["taps"]}, {"nutrients", "jellynut"})
        self.assertEqual({s["recipe"] for s in d["plan"]["stages"]}, {"biolubricant", "jellynut-processing"})
        new_tiles = set(extend.analyse(d)["occ"])
        for port in old["ports"]:
            if port["kind"] == "output":
                x, y = map(math.floor, port["belt"])
                dx, dy = geo.VEC[extend.DIRS[port["flow"]]]
                self.assertNotIn((x + dx, y + dy), new_tiles)
        outlet = next(q for q in d["ports"] if q["item"] == "lubricant")
        self.assertEqual(outlet["belt_tile"], [60, -2])
        self.assertEqual(outlet["feed_from"], [61, -2])
        self.assertIn((60, -2), new_tiles)

    def test_reopen_uses_existing_build(self):
        port = {"item": "iron-ore", "b": [5, 6], "f": [4, 6]}
        ctx = {"blocked": [port]}
        with patch.dict("os.environ", {"REOPEN_SECONDS": "1200"}), \
                patch.object(ingame_test, "prepare", return_value={}), \
                patch.object(ingame_test, "build", return_value=ctx) as build, \
                patch.object(ingame_test, "measure") as measure, \
                patch.object(ingame_test, "sc", return_value="[[3.5,6.5]]") as sc, patch("builtins.print"):
            ingame_test.run("iron-ore", 60, 1800)
        build.assert_called_once()
        self.assertEqual([call.args for call in measure.call_args_list], [(ctx, 1800), (ctx, 1200)])
        self.assertIn("station('iron-ore',5,6,4,6,false)", sc.call_args.args[0])
        self.assertEqual(ctx["sink_chests"]["iron-ore"], [[3.5, 6.5]])
