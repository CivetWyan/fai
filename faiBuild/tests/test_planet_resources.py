"""Resource boundaries must survive planning, routing and test-server preparation."""
import unittest
from unittest.mock import patch

import fb
import ingame_test
import integrity
import plan
import planet_checks
import planet_resources as resources
import web


class PlanetSources(unittest.TestCase):
    def test_runtime_map_and_recipes_match_the_planner_snapshot(self):
        actual = resources.PROTOTYPES
        for w, fields in actual["planets"].items():
            self.assertEqual(set(fields["resources"]), set(resources.MAPS[w]["resources"]))
            self.assertEqual(set(fields["tiles"].values()),
                             {k for k, method in resources.NATIVE[w].items() if method == "offshore"})
        for rn, recipe in actual["recipes"].items():
            with self.subTest(recipe=rn):
                self.assertEqual(recipe["inputs"], {x["name"]: x["amount"] for x in plan.R[rn]["ingredients"]})
                self.assertEqual(recipe["outputs"], {x["name"]: round(plan.amount(x), 8) for x in plan.R[rn]["results"]})

    def test_primary_sources_match_space_age(self):
        expected = {
            "nauvis": {"iron-ore", "copper-ore", "stone", "uranium-ore", "coal",
                       "crude-oil", "water", "wood", "raw-fish"},
            "gleba": {"yumako", "jellynut", "stone", "water", "wood"},
            "vulcanus": {"tungsten-ore", "coal", "calcite", "sulfuric-acid", "lava"},
            "fulgora": {"scrap", "heavy-oil"},
            "aquilo": {"fluorine", "lithium-brine", "crude-oil", "ammoniacal-solution"},
            "space-platform": {"oxide-asteroid-chunk", "metallic-asteroid-chunk", "carbonic-asteroid-chunk"},
        }
        self.assertEqual(set(expected), set(plan.PLANET_BASE))
        for w, items in expected.items():
            with self.subTest(planet=w):
                self.assertEqual(set(resources.NATIVE[w]), items)
                allowed = items | (set(resources.SCRAP) if w == "fulgora" else set())
                self.assertEqual(plan.base_for(w), allowed)
                self.assertEqual(set(resources.describe(w)["native"]), items)
                self.assertEqual(set(resources.describe(w)["base"]), allowed)
                self.assertFalse({"iron-plate", "copper-plate", "steam", "plastic-bar"} & allowed)
        with self.assertRaises(ValueError):
            plan.plan("water", 120, planet="unknown-world")

    def test_recycling_is_a_separate_single_pass(self):
        self.assertEqual(resources.SCRAP, {
            "iron-gear-wheel": .2, "solid-fuel": .07, "concrete": .06, "ice": .05,
            "steel-plate": .04, "battery": .04, "stone": .04, "advanced-circuit": .03,
            "copper-cable": .03, "processing-unit": .02, "low-density-structure": .01, "holmium-ore": .01,
        })
        self.assertEqual(resources.SCRAP, {x["name"]: plan.amount(x)
                                          for x in plan.R["scrap-recycling"]["results"]})
        for k, qty in (("iron-plate", 120), ("copper-plate", 12), ("plastic-bar", 48)):
            with self.subTest(item=k):
                d = fb.design(k, 60, planet="fulgora")
                self.assertTrue(d["validation"]["ok"], d["validation"])
                src = "iron-gear-wheel" if k == "iron-plate" else "low-density-structure"
                self.assertEqual(d["plan"]["base_inputs"], {src: qty})
                self.assertEqual(d["plan"]["stages"][0]["recipe"], src + "-recycling")
                self.assertTrue(any(e["item"] == "recycler" for e in d["place"]))

    def test_picker_labels_work_as_cli_inputs_and_supply_caps(self):
        keys = set().union(*resources.LOCAL.values(), *(resources.imports_for(w) for w in resources.LOCAL))
        for item in sorted(keys):
            label = web.ZH[item]
            self.assertEqual(web._item(label), item)
            self.assertEqual(plan.ref.resolve(label), item)
        for word, item in [("氨海", "ammoniacal-solution"), ("重油海", "heavy-oil"),
                           ("硫酸喷口", "sulfuric-acid"), ("锂盐矿", "lithium-brine")]:
            self.assertEqual(plan.ref.resolve(word), item)
        p = fb.call("plan", planet="fulgora", item="电磁瓶", per_min=45, supply="铜线:80")
        self.assertEqual(p["per_min"], 22.5)
        self.assertEqual(p["supply_limits"], {"copper-cable": 80})
        self.assertEqual(fb.call("plan", planet="aquilo", item="水", per_min=600,
                                 supply="氨海:150")["per_min"], 300)

    def test_water_routes_and_quotas(self):
        for w, feed, qty, recipes in [
            ("nauvis", "water", 600, []), ("gleba", "water", 600, []),
            ("fulgora", "ice", 30, ["ice-melting"]),
            ("vulcanus", "sulfuric-acid", 600 / .9, ["acid-neutralisation", "steam-condensation"]),
            ("aquilo", "ammoniacal-solution", 300, ["ammoniacal-solution-separation", "ice-melting"]),
            ("space-platform", "oxide-asteroid-chunk", 4.2, ["oxide-asteroid-crushing", "ice-melting"]),
        ]:
            with self.subTest(planet=w):
                p = plan.plan("water", 600, planet=w)
                self.assertFalse(p["imports"] or p["extra_inputs"])
                self.assertEqual(p["source_only"], not recipes)
                self.assertEqual([s["recipe"] for s in p["stages"]], recipes)
                self.assertEqual(resources.describe(w)["water"], recipes)
                self.assertAlmostEqual(p["input_budget"][feed]["net"], qty, places=4)
                self.assertEqual("water" in p["base_inputs"], not recipes)
                limited = plan.plan("water", 600, planet=w, supply={feed: qty/2})
                self.assertAlmostEqual(limited["per_min"], 300, places=3)
        self.assertAlmostEqual(plan.plan("water", 600, planet="vulcanus")["input_budget"]["calcite"]["net"],
                               600 / 90, places=4)

    def test_direct_acquisition_does_not_clear_a_test_plot(self):
        for w, k in [("fulgora", "ice"), ("vulcanus", "coal"), ("vulcanus", "sulfuric-acid"),
                     ("nauvis", "crude-oil"), ("gleba", "water"), ("aquilo", "fluorine")]:
            with self.subTest(planet=w, item=k):
                opts = dict(item=k, per_min=60, planet=w)
                d = fb.design(**opts)
                self.assertTrue(d["plan"]["source_only"])
                self.assertEqual(d["validation"]["issues"][0]["code"], "source_only")
                self.assertFalse(d["place"] or d["validation"]["ok"])
                self.assertTrue(planet_checks.check(opts)["source_only"])
                with patch.object(ingame_test, "use_surface") as use, self.assertRaises(ValueError):
                    web.do_build(opts)
                use.assert_not_called()

    def test_unsupported_world_or_locked_chain_never_gets_free_inputs(self):
        for item, opts in [
            ("water", dict(planet="fulgora", base=plan.base_for("fulgora") - {"ice"})),
            ("water", dict(planet="fulgora", researched=["automation"])),
            ("water", dict(planet="aquilo", base={"crude-oil", "fluorine"})),
            ("water", dict(planet="vulcanus", base={"sulfuric-acid", "coal"})),
            ("stone", dict(planet="space-platform")),
            ("iron-ore", dict(planet="gleba", researched=[])),
        ]:
            with self.subTest(item=item, opts=opts):
                d = fb.design(item, 60, **opts)
                self.assertFalse(d["validation"]["ok"] or d["blueprint"] or d["place"])
                self.assertTrue(d["plan"]["extra_inputs"])
                self.assertIn("unknown_source", [i["code"] for i in d["validation"]["issues"]])
        with self.assertRaises(ValueError):
            plan.plan("water", planet="fulgora", recipe_override={"water": "coal-synthesis"})
        p = plan.plan("water", planet="fulgora", recipe_override={"water": "steam-condensation"})
        self.assertFalse(p["stages"])
        self.assertTrue(p["extra_inputs"])

    def test_all_standard_cases_identify_their_sources(self):
        for case in planet_checks.scenarios():
            with self.subTest(**case):
                p = plan.plan(**case)
                self.assertFalse(p["extra_inputs"] or p["upstream_inputs"])
                self.assertEqual(set(p["base_inputs"]), set(p["input_sources"]))
                self.assertTrue(p["stages"] or p["source_only"])
                for name, src in p["input_sources"].items():
                    if name in p["imports"]:
                        self.assertEqual(src["kind"], "import")
                        self.assertNotEqual(p["imports"][name], p["planet"])
                    else:
                        self.assertEqual(src["kind"], resources.LOCAL[p["planet"]][name])
                if "water" in p["base_inputs"]:
                    self.assertIn(p["planet"], {"nauvis", "gleba"})


class PlannerIntegration(unittest.TestCase):
    def test_smelter_supply_preserves_seed_and_limits_shared_inventory(self):
        d = fb.design("stack-inserter", 6, planet="gleba")
        self.assertTrue(d["validation"]["ok"], d["validation"])
        self.assertEqual(set(d["plan"]["base_inputs"]), {"yumako", "jellynut", "water"})
        rules = {tuple(e["circuit"]["enable_if"]) for e in d["place"]
                 if e.get("circuit", {}).get("enable_if")}
        self.assertIn(("iron-bacteria", "<", 1), rules)
        self.assertIn(("iron-bacteria", "<", 29), rules)
        self.assertIn(("iron-bacteria", ">=", 15), rules)
        self.assertIn(("processing-unit", "<", 7), rules)
        self.assertFalse(plan.plan("stack-inserter", 2, planet="gleba").get("limit_ore_buffers"))

    def test_fulgora_mock_bus_has_room_for_all_recovered_inputs(self):
        q = dict(item="电磁瓶", planet="fulgora", layout="bus", existing=True, per_min=20)
        for n, orient in ((20, "south-east"), (45, "east-north")):
            r = web.preview(dict(q, per_min=n, orient=orient))
            self.assertTrue(r["validation"]["ok"], r["validation"])
            self.assertIn("ice", {lane["item"] for lane in r["existing"]})
            self.assertNotIn("water", r["base_inputs"])
        for args, code in ((dict(item="废料"), "source_only"), (dict(base="-冰"), "unknown_source")):
            r = web.preview(dict(q, **args))
            self.assertFalse(r["entities"])
            self.assertEqual(r["validation"]["issues"][0]["code"], code)

    def test_recycler_rows_need_unlocked_sorting_parts(self):
        q = dict(item="电磁瓶", per_min=20, planet="fulgora", researched="min")
        u = web.preview(q)
        self.assertFalse(u["entities"])
        self.assertEqual(u["validation"]["issues"][0]["code"], "missing_logistics")
        self.assertIn("物流学", u["validation"]["issues"][0]["message"])
        self.assertNotIn("water", u["base_inputs"])
        u = web.preview(dict(q, researched="min,logistics"))
        self.assertTrue(u["validation"]["ok"], u["validation"])
        self.assertEqual(u["water_production"][0]["recipe"], "ice-melting")

    def test_bacteria_drain_and_live_harvest_are_distinct(self):
        d = fb.design("carbon-fiber", 20, planet="gleba")
        self.assertTrue(d["validation"]["ok"])
        waste = {q["item"] for q in d["ports"] if q["kind"] == "output" and q.get("byproduct")}
        self.assertTrue(waste & {"iron-ore", "copper-ore"})
        for name in ("iron-bacteria", "copper-bacteria"):
            d = fb.design(name, 60, planet="gleba")
            self.assertTrue(d["validation"]["ok"], d["validation"])
            self.assertTrue({name, name.replace("-bacteria", "-ore")} <=
                            {q["item"] for q in d["ports"] if q["kind"] == "output"})

    def test_electromagnetic_science_contains_real_ice_melting(self):
        p = web.preview(dict(planet="fulgora", item="电磁科技瓶", per_min="20"))
        self.assertTrue(p["validation"]["ok"], p["validation"])
        self.assertEqual(p["input_sources"]["ice"]["kind"], "scrap")
        self.assertEqual(p["input_sources"]["heavy-oil"]["kind"], "offshore")
        self.assertNotIn("water", p["input_budget"])
        self.assertEqual(p["water_production"], [dict(recipe="ice-melting", per_min=122.716)])
        self.assertAlmostEqual(p["input_budget"]["ice"]["net"] * 20, 122.716, places=3)
        self.assertTrue(any(e["item"] == "chemical-plant" and e["recipe"] == "ice-melting"
                            for e in p["entities"]))
        feeds = {q["item"] for q in p["ports"] if q["kind"] == "input"}
        self.assertEqual(feeds, set(p["base_inputs"]))
        self.assertTrue({"ice", "heavy-oil"} <= feeds <= plan.base_for("fulgora"))
        self.assertEqual(p["imported_machines"], {"foundry": "vulcanus"})
        self.assertFalse(p["imports"])

    def test_scrap_budget_combines_outputs_and_tightens_not_replaces_limits(self):
        p = plan.plan("电磁瓶", 20, planet="fulgora")
        self.assertEqual(p["scrap_budget"]["bottlenecks"], ["copper-cable"])
        self.assertAlmostEqual(p["scrap_budget"]["per_min"], 2370.37037, places=4)
        req = dict(planet="fulgora", item="电磁瓶", per_min=20, supply="废料:1000")
        q = web.preview(req)
        self.assertEqual(q["per_min"], 8.437)
        self.assertLessEqual(q["scrap_budget"]["per_min"], 1000)
        self.assertFalse(q["unused_limits"])
        ctx = web.prepare(req)
        self.assertEqual(ctx["pl"]["supply_limits"]["ice"], 50)
        capped = plan.plan("water", 600, planet="fulgora", supply={"scrap": 400, "ice": 10})
        self.assertEqual(capped["per_min"], 200)
        self.assertEqual(capped["input_budget"]["ice"]["limit"], 10)
        zero = web.preview(dict(req, supply="冰:0"))
        self.assertEqual(zero["per_min"], 0)
        self.assertFalse(zero["validation"]["ok"])

    def test_explicit_stock_and_import_are_not_local_resources(self):
        req = dict(planet="fulgora", item="电磁瓶", per_min=20)
        p = web.preview(dict(req, supply="水:1"))
        self.assertEqual(p["unused_limits"], ["water"])
        self.assertNotIn("water", p["base_inputs"])
        self.assertEqual(fb.call("plan", **req, supply="水:1")["unused_limits"], ["water"])
        p = web.preview(dict(req, base="水，铁板"))
        self.assertEqual(p["input_sources"]["water"]["kind"], "specified")
        self.assertEqual(p["input_sources"]["iron-plate"]["kind"], "specified")
        self.assertFalse(p["water_production"])
        self.assertNotIn("ice", p["base_inputs"])
        p = web.preview(dict(planet="aquilo", item="cryogenic-science-pack", per_min=20))
        self.assertEqual(p["imports"]["holmium-plate"], "fulgora")
        self.assertEqual(p["input_sources"]["holmium-plate"]["kind"], "import")
        self.assertNotIn("holmium-plate", plan.base_for("aquilo"))
        p = plan.plan("battery", 30, planet="aquilo")
        self.assertNotIn("sulfuric-acid", p["base_inputs"])
        self.assertTrue({"ice-melting", "sulfur", "sulfuric-acid"} <= {s["recipe"] for s in p["stages"]})

    def test_disabling_a_source_also_disables_its_local_derivatives(self):
        for planet, key, base in [("fulgora", "水", "-冰"), ("fulgora", "水", "-废料"),
                                   ("aquilo", "cryogenic-science-pack", "-holmium-plate")]:
            with self.subTest(planet=planet, base=base):
                kw = dict(item=key, planet=planet, per_min=60, base=base)
                p = fb.call("plan", **kw)
                self.assertTrue(p["extra_inputs"])
                self.assertTrue(p["unresolved_demand"])
                self.assertTrue(set(p["extra_inputs"]).isdisjoint(p["base_inputs"]))
                self.assertFalse(web.preview(kw)["validation"]["ok"])
        p = fb.call("plan", item="水", planet="fulgora", per_min=600,
                    base="-废料，冰", supply="废料:0，冰:30")
        self.assertEqual(p["per_min"], 600)
        self.assertEqual(p["input_sources"]["ice"]["kind"], "specified")
        self.assertIsNone(p["scrap_budget"])

    def test_scrap_fill_in_uses_unrounded_demands(self):
        for rate, scrap, oil in [(20, 2370.371, 320.988), (45, 5333.334, 722.223)]:
            kw = dict(item="电磁科技瓶", planet="fulgora", per_min=rate)
            q = fb.call("plan", **kw)
            caps = q["scrap_budget"]["test_limits"]
            self.assertEqual(caps, {"scrap": scrap, "heavy-oil": oil})
            actual = fb.call("plan", supply=f"废料:{scrap}，重油:{oil}", **kw)
            self.assertEqual(actual["per_min"], rate)
            self.assertNotIn("test_limits", actual["scrap_budget"])
            self.assertEqual(actual["base_inputs"], q["base_inputs"])
            self.assertNotIn("water", actual["supply_limits"])
            self.assertFalse(actual["constrained_inputs"])

    def test_first_pass_inventory_and_capacity_are_separate_from_local_recyclers(self):
        p = plan.plan("电磁瓶", 45, planet="fulgora")
        b = p["scrap_budget"]
        self.assertEqual(b["sorting"], dict(machine_per_min=150, recyclers=36,
                                             belt="transport-belt", belt_per_min=900, belts=6))
        self.assertEqual(b["surplus"]["copper-cable"], 0)
        self.assertEqual(b["surplus"]["ice"], 252.8611)
        self.assertEqual(b["surplus"]["solid-fuel"], b["products"]["solid-fuel"])
        for k, amount in b["products"].items():
            self.assertAlmostEqual(b["surplus"][k] + p["input_budget"].get(k, {}).get("net", 0),
                                   amount, delta=.00015)
        self.assertEqual(sum(s["machines"] for s in p["stages"] if s["machine"] == "recycler"), 2)
        q = plan.plan("water", 900, planet="fulgora")["scrap_budget"]["sorting"]
        self.assertEqual((q["recyclers"], q["belts"]), (6, 1))
        q = plan.plan("water", 900.00001, planet="fulgora")["scrap_budget"]["sorting"]
        self.assertEqual((q["recyclers"], q["belts"]), (7, 2))

    def test_manual_placement_power_links_follow_orientation(self):
        import geo
        for flow, side in [("south", "east"), ("west", "north"), ("east", "south")]:
            d = fb.design("water", 600, planet="vulcanus", origin=(400, -400), flow=flow, side=side)
            poles = {(e["x"], e["y"]) for e in d["place"] if geo.etype(e["item"]) == "electric-pole"}
            links = [((e["x"], e["y"]), tuple(q)) for e in d["place"] for q in e.get("copper_to", ())]
            self.assertTrue(links)
            self.assertTrue(all(a in poles and b in poles and a != b for a, b in links))

    def test_shared_heavy_oil_control_reads_the_correct_tank(self):
        import base64
        import json
        import zlib
        kw = dict(item="电磁瓶", planet="fulgora", per_min=20)
        for orientation in ["south-east", "west-north", "south-west"]:
            d = web.prepare(dict(kw, orient=orientation, supply="重油:320.988"))["fd"]
            self.assertTrue(d["validation"]["ok"], d["validation"])
            tank, = [e for e in d["place"] if e["item"] == "storage-tank"]
            cracker, = [e for e in d["place"] if e.get("recipe") == "heavy-oil-cracking"]
            self.assertEqual(cracker["circuit"]["read_at"], [[tank["x"], tank["y"]]])
            self.assertEqual(cracker["circuit"]["enable_if"], ["light-oil", "<", 80])
            bp = json.loads(zlib.decompress(base64.b64decode(d["blueprint"][1:])))["blueprint"]
            m = next(e for e in bp["entities"] if e.get("recipe") == "heavy-oil-cracking")
            t = next(e for e in bp["entities"] if e["name"] == "storage-tank")
            control = m["control_behavior"]["circuit_condition"]
            self.assertEqual(control["first_signal"], {"name": "light-oil", "type": "fluid"})
            self.assertIn([m["entity_number"], 1, t["entity_number"], 1], bp["wires"])
        for options in [{}, {"supply": "废料:2400"}, {"item": "轻油", "supply": "重油:400"}]:
            q = web.preview(dict(kw, **options))
            self.assertIsNone(q["light_oil_limit"])

    def test_missing_port_budget_is_rejected(self):
        d = fb.design("water", 600, planet="fulgora")
        d["ports"][0]["item"] = "water"
        invalid = integrity.check(d, d["plan"])
        self.assertFalse(invalid["ok"])
        self.assertIn("unbudgeted", {v["code"] for v in invalid["issues"]})

    def test_source_validation_checks_the_origin_not_just_the_port_name(self):
        d = fb.design("water", 600, planet="fulgora")
        d["plan"]["input_sources"]["ice"]["kind"] = "offshore"
        self.assertIn("invalid_source", {v["code"] for v in integrity.check(d, d["plan"])["issues"]})
        row = planet_checks.check(dict(planet="nauvis", item="holmium-plate", per_min=10))
        self.assertTrue(row["ok"] and row["source_only"], row["issues"])
        self.assertEqual(row["imports"], {"holmium-plate": "fulgora"})

    def test_batch_does_not_report_receipts_for_a_resource(self):
        import contextlib
        import io
        import planet_trials as trials
        lab = trials.Lab()
        with patch.object(lab, "clear"), patch.object(trials.game, "build") as build, \
                patch.object(trials, "run_lines") as meter, contextlib.redirect_stdout(io.StringIO()):
            row, = trials.run_batch(lab, [("fulgora", "ice", 60, {})], 600, 4)
        build.assert_not_called()
        meter.assert_not_called()
        self.assertTrue(row["source_only"])
        self.assertEqual(row["source"]["kind"], "scrap")
        self.assertNotIn("stability", row)

    def test_byproduct_offtake_cannot_count_or_remove_target(self):
        c = dict(item="iron-plate", sink_chests={"iron-plate": [[10.5, 20.5]], "stone": [[1.5, 4.5]]})
        lua = ingame_test.drain_byproducts(c)
        self.assertIn("'stone',1.5,4.5", lua)
        self.assertNotIn("10.5", lua)
        self.assertNotIn("iron-plate", lua)
        self.assertNotIn("count=count+", lua)
        self.assertNotIn("stone", ingame_test.read_item_output(c))


if __name__ == "__main__":
    unittest.main()
