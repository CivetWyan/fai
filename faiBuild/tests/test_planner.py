"""Cross-check the portable Wiki index, route choices and rendered machinery."""
from collections import Counter
import unittest

import build_reference
import fb
import geo
import plan
import planner_reference as ref
import router
import tech


class ReferenceTests(unittest.TestCase):
    def test_cross_language_lookup_and_provenance(self):
        result = fb.call("reference", item="电路板")
        self.assertEqual(result["item"], "electronic-circuit")
        wiki = result["wiki"]
        self.assertIn("electromagnetic-plant", wiki["producers"])
        self.assertEqual(set(wiki["ingredients"]), {"iron-plate", "copper-cable"})
        self.assertTrue(wiki["source"].startswith("https://wiki.factorio.com/"))
        plant = result["player_designs"]["electromagnetic-plant"]
        self.assertGreater(plant["count"], 0)
        self.assertLessEqual(plant["count"], result["counts"]["version2"])
        self.assertTrue(plant["example"])
        self.assertEqual(ref.resolve("草瓶"), "agricultural-science-pack")
        self.assertEqual(ref.resolve("Agricultural Science Pack"), "agricultural-science-pack")
        self.assertEqual(ref.resolve("unknown-local-prototype"), "unknown-local-prototype")
        self.assertEqual(fb.call("plan", item="电路板", per_min=60, planet="fulgora", supply="铁板:20")["per_min"], 30)

    def test_graph_filters_technology_and_prefers_space_age(self):
        def node(name, kind="item"):
            return dict(type=kind, label=name, source="https://wiki.factorio.com/" + name,
                        fields=[dict(key="internal-name", value=name),
                                dict(key="stack-size", value="{{Quality|100|200}}")])

        nodes = {"a": node("electronic-circuit"), "b": node("iron-plate"), "c": node("copper-plate"),
                 "z": node("electronic-circuit", "technology")}
        nodes["z"]["label"] = "technology name"
        edges = [dict(source="a", target="b", type="需要原料", variant="space-age"),
                 dict(source="a", target="c", type="需要原料")]
        rec = build_reference.graph_index(nodes, edges)["electronic-circuit"]
        self.assertEqual(rec["ingredients"], ["iron-plate"])
        self.assertEqual(rec["zh"], "electronic-circuit")
        self.assertEqual(rec["stack-size"], 100)
        self.assertEqual(ref.resolve("农业瓶"), "agricultural-science-pack")
        self.assertEqual(ref.resolve("绿电路板"), "electronic-circuit")

    def test_native_plant_and_explicit_restrictions(self):
        p = plan.plan("electronic-circuit", 60, planet="fulgora")
        self.assertEqual(p["stages"][-1]["machine"], "electromagnetic-plant")
        self.assertEqual(p["base_inputs"], {"iron-gear-wheel": 80, "copper-cable": 120})
        self.assertEqual(p["stages"][0]["recipe"], "iron-gear-wheel-recycling")
        self.assertTrue(p["evidence"][-1]["producer_match"])
        self.assertTrue(p["evidence"][-1]["ingredient_match"])
        for kw in (dict(planet="fulgora", tier=2), dict(planet="nauvis"),
                   dict(planet="fulgora", researched=["electronics", "automation-2"],
                        base={"iron-plate", "copper-cable"})):
            limited = plan.plan("electronic-circuit", 60, **kw)
            self.assertEqual(limited["stages"][-1]["machine"], "assembling-machine-2")
        self.assertIsNone(plan.machine_for("casting-iron-gear-wheel", tech=tech.Tech([]), planet="vulcanus"))
        locked = plan.plan("electronic-circuit", 60, planet="fulgora", researched=["electronics", "automation-2"])
        self.assertTrue(locked["extra_inputs"])
        self.assertFalse(locked["stages"])

    def test_wrong_surface_is_not_fixed_by_an_unlocked_machine(self):
        p = plan.plan("agricultural-science-pack", 10, planet="nauvis")
        self.assertFalse(p["stages"])
        self.assertTrue(any("unavailable" in n for n in p["notes"]))

    def test_machine_counts_and_projected_power(self):
        for item, rate in [("electronic-circuit", 60), ("advanced-circuit", 60), ("processing-unit", 10)]:
            d = fb.design(item, rate, planet="fulgora")
            self.assertEqual(Counter(e["recipe"] for e in d["place"] if e.get("recipe")),
                             Counter({s["recipe"]: s["machines"] for s in d["plan"]["stages"]
                                      if s["machine"] != "recycler"}))
            self.assertEqual(sum(e["item"] == "recycler" for e in d["place"]),
                             sum(s["machines"] for s in d["plan"]["stages"] if s["machine"] == "recycler"))
            poles = [e for e in d["place"] if e["item"] == "small-electric-pole"]
            for e in d["place"]:
                if geo.etype(e["item"]) == "inserter":
                    self.assertTrue(any(max(abs(e[k] - pole[k]) for k in ("x", "y")) <= 2 for pole in poles), e)


class CapacityTests(unittest.TestCase):
    def test_long_arm_is_sized_separately(self):
        d = fb.design("advanced-circuit", 60, planet="fulgora")
        row = d["plan"]["stages"][-1]
        near, far = row["input_lanes"]
        self.assertEqual(row["machines"], 2)
        self.assertIn("copper-cable", near)
        self.assertLessEqual(sum(row["belt_load"][k] for k in far) / row["machines"], 0.99)
        self.assertFalse(any("belt B needs" in n for n in d["notes"]))

    def test_substitute_before_throttling_and_replan_inputs(self):
        p = plan.plan("iron-gear-wheel", 60, planet="vulcanus", supply={"iron-plate": 20})
        self.assertEqual(p["per_min"], 60)
        self.assertEqual([s["recipe"] for s in p["stages"]], ["molten-iron-from-lava", "casting-iron-gear-wheel"])
        self.assertEqual(set(p["base_inputs"]), {"lava", "calcite"})
        self.assertEqual([st["fluid_load"]["molten-iron"] for st in p["stages"]], [6.67, 6.67])
        self.assertTrue(any("casting-iron-gear-wheel" in w and w.startswith("supply") for w in p["why"]))
        q = plan.plan("electronic-circuit", 60, planet="vulcanus", supply={"copper-plate": 10, "lava": 200})
        self.assertEqual(q["per_min"], 12.857)
        self.assertEqual(set(q["base_inputs"]), {"lava", "calcite"})
        # With plates explicitly on the bus, only copper casting consumes lava.
        q = plan.plan("electronic-circuit", 60, planet="vulcanus",
                      base=plan.base_for("vulcanus") | {"copper-plate", "iron-plate"},
                      supply={"copper-plate": 10, "lava": 200})
        self.assertEqual(q["per_min"], 30)
        self.assertEqual(q["base_inputs"]["lava"], 200)
        self.assertNotIn("copper-plate", q["base_inputs"])

    def test_no_free_imports_locked_technology_or_overriding_user_choice(self):
        for opts in [dict(base={"iron-plate"}), dict(researched=["automation"]),
                     dict(recipe_override={"iron-gear-wheel": "iron-gear-wheel"})]:
            with self.subTest(opts=opts):
                p = plan.plan("iron-gear-wheel", 60, planet="vulcanus", supply={"iron-plate": 20}, **opts)
                self.assertEqual(p["per_min"], 10)
                self.assertEqual(p["base_inputs"], {"iron-plate": 20})

    def test_query_order_does_not_choose_routes(self):
        items = ["water", "rocket-fuel", "petroleum-gas", "lubricant", "iron-plate"]
        def collect(order):
            return {item: plan.recipes_for(item, plan.base_for("vulcanus")) for item in order}
        plan._cost.cache_clear()
        fwd = collect(items)
        plan._cost.cache_clear()
        self.assertEqual(collect(reversed(items)), fwd)

    def test_third_belt_reaches_each_machine(self):
        for name in ("oil-refinery", "fusion-reactor-equipment"):
            base = {x["name"] for x in plan.R[name]["ingredients"]}
            d = fb.design(name, 4, base=base)
            row = d["plan"]["stages"][-1]
            self.assertEqual(len(row["input_lanes"]), 3)
            self.assertCountEqual([n for belt in row["input_lanes"] for n in belt], base)
            self.assertEqual({p["item"] for p in d["ports"] if p["kind"] == "input"}, base)
            self.assertEqual(d["materials"]["long-handed-inserter"], row["machines"] * 2)
            for lane in row["input_lanes"][1:]:
                self.assertLessEqual(sum(row["belt_load"][k] for k in lane) / row["machines"], 0.99 + 1e-6)

    def test_space_loop_retains_circuit_anchors_and_electric_furnace(self):
        for item in ("space-science-pack", "iron-plate", "carbon", "ice"):
            d = fb.design(item, 20, planet="space-platform", origin=(8, 12))
            self.assertTrue(d["blueprint"] and d["tiles"])
            belts = {(e["x"], e["y"]) for e in d["place"] if e["item"] == d["plan"]["belt"]}
            reads = [tuple(pt) for e in d["place"] if "circuit" in e for pt in e["circuit"]["read_at"]]
            self.assertTrue(reads and set(reads) <= belts)
            if item in ("space-science-pack", "iron-plate"):
                self.assertIn("electric-furnace", d["materials"])
                self.assertNotIn("foundry", d["materials"])

    def test_trail_collision_does_not_block_a_free_tile(self):
        tile = (2, 3)
        same_bit = next((x, 3) for x in range(3, 50000) if (hash((x, 3)) ^ hash(tile)) & 2047 == 0)
        first = (tile, router.E_, False)
        path = router._Trail(None, first, None)
        branch = router._Trail(path, ((7, 3), router.E_, True), first)
        self.assertIn(tile, branch)
        self.assertIn((3, 3), branch)
        self.assertNotIn((3, 3), path)
        self.assertNotIn((4, 3), branch)
        self.assertNotIn(same_bit, path)

    def test_difficult_belt_can_be_rerouted_without_an_extra_input(self):
        d = fb.design("utility-science-pack", 20)
        self.assertFalse(any("no belt path" in n for n in d["notes"]))
        self.assertFalse(any(p["kind"] == "connect" for p in d["ports"]))
        self.assertCountEqual([p["item"] for p in d["ports"] if p["kind"] == "input"], list(d["plan"]["base_inputs"]))
