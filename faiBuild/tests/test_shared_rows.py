"""Regressions for shared intermediate rows with several competing consumers."""
import unittest
import fb
import plan


class SharedRowTests(unittest.TestCase):
    def test_paired_reserve_and_auto_belt(self):
        for world, product, target, n, counts in [
            ("vulcanus", "turbo-splitter", 3, 6, (5, 3)),
            ("nauvis", "utility-science-pack", 15, 30, (6, 4)),
        ]:
            with self.subTest(product=product):
                # Test the conventional wire assembler rather than direct
                # molten-copper casting by specifying a stocked plate bus.
                base = plan.base_for(world) | {"copper-plate", "iron-plate", "plastic-bar"}
                p = plan.plan(product, target, planet=world, base=base)
                self.assertEqual(p["belt"], "express-transport-belt")
                reserve = {s["recipe"]: s for s in p["stages"] if s.get("reserve_machines")}
                self.assertEqual(set(reserve), {"copper-cable", "electronic-circuit"})
                self.assertEqual((reserve["copper-cable"]["machines"],
                                  reserve["electronic-circuit"]["machines"]), counts)
                for s in reserve.values():
                    self.assertAlmostEqual(s["load"], s["crafts_per_s"] /
                                           (s["max_crafts_per_machine"]*s["machines"]), places=3)
                # Preserve both raw-material accounting and requested production.
                reference = plan.plan(product, target, planet=world, base=base, layout="bus")
                self.assertEqual(reference["input_budget"], p["input_budget"])
                self.assertEqual(reference["per_min"], p["per_min"])
                for q in (reference, plan.plan(product, n, planet=world, base=base),
                          plan.plan(product, target, planet=world, tier=3, base=base)):
                    self.assertFalse(any(s.get("reserve_machines") for s in q["stages"]))

    def test_manual_belt_and_cap_are_respected(self):
        item = "utility-science-pack"
        p = plan.plan(item, 15, base=plan.base_for("nauvis") | {"copper-plate"}, belt="fast-transport-belt")
        self.assertEqual(p["belt"], "fast-transport-belt")
        self.assertFalse(any(s.get("reserve_machines") for s in p["stages"]))
        self.assertTrue(any("带速限制" in n for n in p["notes"]))
        need = p["input_budget"]["copper-plate"]["recommended"]
        limited = plan.plan(item, 15, supply={"copper-plate": need})
        self.assertFalse(any(s.get("reserve_machines") for s in limited["stages"]))
        self.assertTrue(any("抢料" in n for n in limited["notes"]))
        self.assertLessEqual(limited["input_budget"]["copper-plate"]["net"], need)
        ample = plan.plan(item, 15, supply={"copper-plate": 4*need})
        self.assertEqual(ample["belt"], "express-transport-belt")
        self.assertEqual(ample["base_inputs"], p["base_inputs"])

    def test_plan_and_placement_use_same_counts(self):
        for mode in ("rows", "bus"):
            opts = dict(item="utility-science-pack", per_min=15, layout=mode)
            theory = fb.call("plan", **opts)
            d = fb.call("design", **opts)
            self.assertTrue(d["validation"]["ok"], d["validation"])
            self.assertEqual(theory["belt"], d["plan"]["belt"])
            for s in d["plan"]["stages"]:
                if s["recipe"] in ("copper-cable", "electronic-circuit"):
                    self.assertEqual(s["machines"], sum(e.get("recipe")==s["recipe"] for e in d["place"]))
