"""Runtime-pinned fluid boxes and the preview's evidence gate."""
import unittest
from unittest.mock import patch

import fb
import geo
import layout
import planet_checks
import trial_evidence
import web


class FluidBoxTests(unittest.TestCase):
    def test_pins_are_ordinal_within_role(self):
        # Refinery boxes 1,2 are inputs. 3,4,5 are outputs.
        _, _, inputs, outputs = layout.fluid_rotation("oil-refinery", 1, 1, "basic-oil-processing")
        self.assertEqual((inputs, outputs), ([2], [5]))
        _, _, inputs, outputs = layout.fluid_rotation("oil-refinery", 1, 1, "simple-coal-liquefaction")
        self.assertEqual((inputs, outputs), ([1], [3]))
        _, _, inputs, outputs = layout.fluid_rotation("oil-refinery", 2, 3, "advanced-oil-processing")
        self.assertEqual((inputs, outputs), ([1, 2], [3, 4, 5]))

    def test_turned_and_mirrored_refineries(self):
        for flow, side in (("south","east"), ("north","west"), ("west","south"), ("east","south")):
            d = fb.design("petroleum-gas", 300, planet="aquilo", flow=flow, side=side)
            self.assertTrue(d["validation"]["ok"])
            m = next(e for e in d["place"] if e["item"]=="oil-refinery")
            self.assertEqual(m["recipe"], "basic-oil-processing")
            direction = {"north":0, "east":4, "south":8, "west":12}[m["direction"]]
            pipes = {(e["x"],e["y"]) for e in d["place"] if e["item"]=="pipe-to-ground"}
            for c in geo.fluid_conns(m["item"],direction):
                dx,dy=geo.VEC[c["side"]]
                tap=(m["x"]-2+c["col"]+dx,m["y"]-2+c["row"]+dy)
                self.assertEqual(tap in pipes,c["index"] in (2,5))

    def test_explicit_runtime_index_is_not_silently_ignored(self):
        r = geo.GD["recipes"]["basic-oil-processing"]
        with patch.dict(r["ingredients"][0], fluidbox_index=7):
            with self.assertRaises(ValueError):
                layout.fluid_rotation("oil-refinery",1,1,"basic-oil-processing")


class EvidenceTests(unittest.TestCase):
    def test_exact_hash_rate_and_conditions(self):
        d = fb.design("water", 600, planet="aquilo")
        catalog = {planet_checks.fingerprint(d):dict(planet="aquilo",item="water",target=600)}
        import json
        with patch.object(trial_evidence, "DATA") as data:
            data.is_file.return_value = True
            data.read_text.return_value = json.dumps(catalog)
            row = web.preview(dict(planet='aquilo',item='water',per_min='600.0'))
            self.assertEqual(row['tested']['target'], 600)
            self.assertTrue(row["fluid"])
            self.assertIsNone(trial_evidence.match(d, True))
            for override in ({"per_min": 601}, {"supply_limits": {"test":10}},
                             {"researched":[]}, {"planet":"nauvis"}, {"target":"ice"}):
                with patch.dict(d['plan'],override):
                    self.assertIsNone(trial_evidence.match(d))

    def test_measurements_do_not_cross_supply_conditions(self):
        import json
        d = fb.design("water", 600, planet="fulgora")
        sig = planet_checks.fingerprint(d)
        limited = dict(planet="fulgora", item="water", target=600, limits={"ice": 30})
        entry = dict(planet="fulgora", item="water", target=600, metered=[limited])
        with patch.object(trial_evidence, "DATA") as data:
            data.is_file.return_value = True
            data.read_text.return_value = json.dumps({sig: entry})
            self.assertNotIn("metered", trial_evidence.match(d))
            with patch.dict(d["plan"], supply_limits={"ice": 30}):
                self.assertEqual(trial_evidence.match(d), limited)
            for caps in ({"ice": 30.001}, {"ice": 30, "scrap": 600}):
                with patch.dict(d["plan"], supply_limits=caps):
                    self.assertIsNone(trial_evidence.match(d))
            data.read_text.return_value = json.dumps({sig: {"metered": [limited]}})
            self.assertIsNone(trial_evidence.match(d))
