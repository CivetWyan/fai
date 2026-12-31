"""Freeze checks and buildable heat connections, including mirrored layouts."""
import base64
import json
import unittest
import zlib

import fb
import geo
import heating
import integrity
import web


class HeatingTests(unittest.TestCase):
    def test_pipe_kw_counts_each_entity_once(self):
        self.assertEqual(heating.KW["pipe"], 1)
        self.assertEqual(heating.KW["pipe-to-ground"], 150)
        d = fb.design("water", 600, planet="aquilo")
        h = d["heating"]
        self.assertEqual(h["status"], "routed")
        self.assertEqual(h["demand_kw"], 1355)
        self.assertEqual(h["by_item"]["chemical-plant"], 200)
        self.assertEqual(h["threshold_c"], 30)
        self.assertEqual(h["pipes"], d["materials"]["heat-pipe"])
        self.assertEqual(h["uncovered"], 0)
        self.assertGreater(len(h["inlets"]), 0)
        self.assertNotIn("heat-pipe", d["plan"]["input_budget"])

    def test_diagonal_contact_without_diagonal_conduction(self):
        ents = [{"n": name} for name in ("heat-pipe", "heat-pipe", "inserter", "pipe")]
        occ = {(i, i): i for i in range(4)}
        ends = [[t] for t in occ]
        state = {"heat_status": "routed", "heat_inlets": [[0, 0]]}
        self.assertEqual(heating.assess(ents, ends, occ, state)["uncovered"], 2)
        state["heat_inlets"].append([1, 1])
        result = heating.assess(ents, ends, occ, state)
        self.assertEqual(result["uncovered"], 1)
        self.assertEqual(result["first_uncovered"], [3, 3])

    def test_blueprint_heat_matches_world(self):
        for flow, side in (("south","east"), ("north","west"), ("east","south"), ("west","north")):
            d = fb.design("heavy-oil", 300, planet="aquilo", origin=(-40,27), flow=flow, side=side)
            bp = json.loads(zlib.decompress(base64.b64decode(d["blueprint"][1:])))["blueprint"]
            pipes = {(e["x"], e["y"]) for e in d["place"] if e["item"] == "heat-pipe"}
            encoded = {(e["position"]["x"]-40, e["position"]["y"]+27) for e in bp["entities"]
                       if e["name"]=="heat-pipe"}
            self.assertEqual(pipes, encoded)
            self.assertTrue(d["heating"]["inlets"])
            for x,y in d["heating"]["inlets"]:
                self.assertIn((x+.5,y+.5), pipes)
            for q in d["ports"]:
                if q.get("feed_from"):
                    self.assertNotIn(tuple(q["feed_from"]), pipes)
            self.assertTrue(d["validation"]["ok"])
            self.assertEqual(d["heating"]["uncovered"], 0)

    def test_cut_off_the_only_inlet(self):
        d = fb.design("water", 600, planet="aquilo")
        x, y = d["heat_inlets"][0]
        d["place"] = [e for e in d["place"] if (e["x"],e["y"]) != (x+.5,y+.5)]
        check = integrity.check(d, d["plan"])
        self.assertEqual(check["heating"]["status"], "disconnected")
        self.assertIn("heating", {i["code"] for i in check["issues"]})

    def test_thermal_aisle_and_tunnels(self):
        for item, rate in (("battery",30), ("plastic-bar",60), ("lithium",30), ("lithium-plate",20)):
            with self.subTest(item=item):
                d = fb.design(item, rate, planet="aquilo")
                self.assertEqual(d["heating"]["status"], "routed")
                self.assertFalse(d["validation"]["issues"])
                if item.startswith("lithium"):
                    ends = [e["type"] for e in d["place"] if geo.etype(e["item"])=="underground-belt"]
                    self.assertGreater(ends.count("input"), 0)
                    self.assertEqual(ends.count("input"), ends.count("output"))

    def test_no_partial_network_or_unresearched_heat_pipes(self):
        for item, rate, opts, reason in (
                # Aquilo discovery now unlocks the preferred ammonia route
                # and already includes heat pipes. Test early oil tech explicitly.
                ("solid-fuel", 30, dict(researched="oil-processing,logistics"), "technology"),
                ("cryogenic-science-pack", 20, {}, "blocked")):
            d = fb.design(item, rate, planet="aquilo", **opts)
            h = d["heating"]
            self.assertEqual(h["status"], reason)
            self.assertGreater(h["uncovered"], 0)
            self.assertEqual(h["pipes"], 0)
            self.assertTrue(d["validation"]["ok"])
            self.assertIn("heating", {q["code"] for q in d["validation"]["issues"]})
            if reason=="blocked":
                self.assertGreater(len(h["blocked"]), 0)
                self.assertLess(len(h["blocked"]), h["uncovered"])

    def test_preview_uses_world_coordinates(self):
        preview = web.preview(dict(item="water", per_min="600", planet="aquilo"))
        pipes = {(e["x"], e["y"]) for e in preview["entities"] if e["item"]=="heat-pipe"}
        for x, y in preview["heating"]["inlets"]:
            self.assertIn((x+.5, y+.5), pipes)
        ordinary = fb.design("electronic-circuit", 60)
        self.assertNotIn("heating", ordinary)
        self.assertNotIn("heat-pipe", ordinary["materials"])

    def test_aquilo_ammonia_fuel_and_oil_fallback(self):
        d = fb.design("solid-fuel",80,planet="aquilo",researched="min,logistics")
        self.assertEqual(d["plan"]["base_inputs"],{"ammoniacal-solution":1200, "crude-oil":480})
        self.assertIn("ice",{q["item"] for q in d["ports"] if q["kind"]=="output"})
        self.assertEqual(d["heating"]["status"], "routed")
        p = fb.call("plan",item="solid-fuel",per_min=80,planet="aquilo",supply={"ammoniacal-solution":0})
        self.assertEqual(p["per_min"],80)
        self.assertEqual(p["base_inputs"],{"crude-oil":3555.56})
