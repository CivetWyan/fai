"""The supply optimizer may only select alternatives that admit a platform layout."""
import unittest

import fb


class PlatformRouteTests(unittest.TestCase):
    def test_limited_metallic_chunks_do_not_select_unbuildable_casting(self):
        original = fb.design("space-platform-foundation", 5, planet="space-platform")
        for qty in (1, 20, 24, 25, 29):
            with self.subTest(chunks=qty):
                d = fb.design("space-platform-foundation", 5, planet="space-platform",
                              supply={"metallic-asteroid-chunk": qty})
                p = d["plan"]
                self.assertTrue(d["validation"]["ok"], d["notes"])
                self.assertTrue(d["blueprint"])
                self.assertGreater(p["per_min"], 0)
                self.assertLessEqual(p["per_min"], 5)
                self.assertEqual(p["requested_per_min"], 5)
                self.assertEqual(set(p["input_budget"]), {"metallic-asteroid-chunk"})
                self.assertLessEqual(p["input_budget"]["metallic-asteroid-chunk"]["net"], qty)
                self.assertFalse(any(s["fluids_in"] or s["fluids_out"] for s in p["stages"]))
                if qty == 29:
                    self.assertEqual(d["blueprint"], original["blueprint"])

    def test_supported_water_and_propellant_routes_remain_available(self):
        for item in ("water", "thruster-oxidizer", "thruster-fuel"):
            with self.subTest(item=item):
                d = fb.design(item, 600, planet="space-platform", supply={"oxide-asteroid-chunk": 0.2})
                self.assertTrue(d["validation"]["ok"], d["notes"])
                self.assertEqual(d["platform"]["output"], "tank")
                self.assertLess(d["plan"]["per_min"], 600)
                self.assertLessEqual(d["plan"]["input_budget"]["oxide-asteroid-chunk"]["net"], 0.2)
