"""All Aquilo industrial sites must route heat and keep fluid endpoints separate."""
import copy
import unittest
from unittest.mock import patch
import district
import heating
import outpost
import polar_cases
import project_evidence
import projects
import resource_site
import terrain
import yard


class PolarSites(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases=polar_cases.polar_cases()
        cls.sites={k:projects.plan(v)for k,v in cls.cases.items()}

    def test_land_and_coverage(self):
        self.assertEqual(len(self.sites),10)
        for key,q in self.sites.items():
            with self.subTest(key=key):
                a=self.cases[key]["area"]
                self.assertTrue(q["validation"]["ok"])
                self.assertEqual(q["grids"],1)
                d=q["design"]
                cells=[p for e in d["place"]for p in yard.tiles(e)]
                self.assertEqual(len(cells),len(set(cells)))
                self.assertTrue(set(cells)<=terrain.parse(a))
                self.assertEqual(d["heating"]["uncovered"],0)
                self.assertEqual(d["ground"]["count"],len(cells))
                self.assertEqual(q["total_materials"]["concrete"],len(cells))
                bp=yard.decode(d["blueprint"])
                self.assertEqual(len(bp["tiles"]),len(cells))
                self.assertEqual({t["name"]for t in bp["tiles"]},{"concrete"})
                self.assertEqual({tuple(t["position"][k]for k in ("x","y"))for t in bp["tiles"]},set(cells))
                self.assertFalse(d["clear"])
                self.assertEqual(q["heat_distribution"]["check_threshold_c"],30)
                self.assertNotIn("water",q["connected_per_min"])
                self.assertIn("ammoniacal-solution",q["connected_per_min"])
                self.assertGreater(q["heat_distribution"]["thermal_load_mw"],0)
                self.assertTrue(outpost.buried_ok(d["place"]))
                self.assertFalse(set(cells)&{district._port(p)for p in d["ports"]})
                self.assertTrue(set(q["feed_per_min"])<={"holmium-plate","water","solid-fuel","uranium-fuel-cell"})

    def test_meltwater_and_imports(self):
        q=self.sites["water"]
        self.assertEqual(set(q["connected_per_min"]),{"ammoniacal-solution"})
        self.assertFalse(q["feed_per_min"])
        self.assertIn("ice-melting",{p.get("recipe")for p in q["design"]["place"]})
        for name in ("lithium","plate","fluor"):
            site=self.sites[name]
            self.assertEqual(set(site["imports_per_min"]),{"holmium-plate"})
            self.assertGreater(site["feed_per_min"]["holmium-plate"],0)
        with self.assertRaises(ValueError):resource_site.source("aquilo","water")

    def test_paired_and_protected_ends(self):
        for name in ("fuel","fluor"):
            q=self.sites[name]
            rows=q["design"]["place"]
            taps=[e for e in rows if e.get("duty")=="source_link"]
            self.assertGreaterEqual(len(taps),2)
            self.assertEqual(len(taps),sum(2 for r in q["connections"]if r.get("underground")))
            spines={yard.tiles(e)[0]for e in rows if e["item"]=="heat-pipe"}
            for e in taps:
                self.assertEqual(e["item"],"pipe-to-ground")
                x,y=yard.tiles(e)[0]
                self.assertTrue(any((x+u,y+v)in spines for u,v in heating.ADJACENT))
                self.assertFalse(outpost.buried_ok([v for v in rows if v is not e]))
        q=self.sites["fluor"]
        self.assertEqual(len(q["connections"]),4)
        self.assertEqual(set(q["connected_per_min"]),{"ammoniacal-solution","lithium-brine","fluorine","crude-oil"})
        for p in q["design"]["ports"]:
            if not p.get("fluid"):continue
            for link in q["connections"]:
                if not link["fluid"] or link["item"]==p["item"]:continue
                service=district._access(p)
                pts={yard.tiles(e)[0]for e in q["design"]["place"] if e.get("block")==link["source"]
                     and e["item"]in ("pipe","pipe-to-ground")}
                for x,y in pts:
                    self.assertFalse(any((x+u,y+v)in service for u,v in ((1,0),(0,1),(-1,0),(0,-1))))

    def test_power_and_cold_start(self):
        for k,q in self.sites.items():
            with self.subTest(name=k):
                h=q["heat_distribution"]
                self.assertIn("bootstrap_heat",q["requires"])
                self.assertIn("foundation",q["requires"])
                if k in ("tower","fission"):
                    self.assertTrue(h["connected"])
                    self.assertFalse(h["external"]or h["inlet_count"])
                    b=q["bootstrap"]
                    self.assertGreater(b["preheat_seconds"],1200)
                    self.assertEqual(b["external_drive_mw"]>0,k=="tower")
                    self.assertGreaterEqual(q["electricity"]["net_mw"],q["electricity"]["required_mw"])
                    self.assertGreater(h["warm_mass_mj_per_k"],h["distribution_pipes"])
                    fuel="solid-fuel"if k=="tower"else "uranium-fuel-cell"
                    self.assertGreaterEqual(b["plant_stock"][fuel],q["feed_per_min"][fuel]*b["preheat_seconds"]/60-1e-6)
                    self.assertGreater(q["feed_per_min"]["water"],0)
                    self.assertIn("starter",q["requires"])
                else:
                    self.assertTrue(h["external"])
                    self.assertGreater(h["inlet_count"],0)
                    self.assertEqual(h["inlet_count"],len(q["design"]["heat_connections"]["required"]))
                    self.assertIn("power",q["requires"])

    def test_only_use_matching_proof(self):
        q=self.sites["fluor"]
        proof=copy.deepcopy(q["evidence"]["records"][0])
        self.assertEqual(proof["case"],"icefix-fluor")
        self.assertEqual(proof["frozen"],0)
        self.assertTrue(proof["passed"])
        self.assertNotIn("receipt_sha256",proof)
        with patch.object(project_evidence,"library",return_value=dict(version="test",records=[proof])):
            for k in ("feed_per_min","field_signature","sha256"):
                with patch.dict(proof,{k:"mismatch"}):self.assertIsNone(project_evidence.lookup(q))
