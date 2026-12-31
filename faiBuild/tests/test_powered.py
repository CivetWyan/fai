import unittest

import district
import projects
import startup_stock
import terrain
import yard


class IntegratedPower(unittest.TestCase):
    def red(self, **kw):
        return projects.plan(kind="powered",item="automation-science-pack",per_min=30,**kw)

    def test_shared_coal(self):
        q=self.red(first_fill="auto")
        self.assertTrue(q["validation"]["ok"])
        self.assertEqual(q["grids"],1)
        self.assertEqual(q["feed_per_min"]["coal"],30.24)
        self.assertEqual(q["bootstrap"]["plant_stock"],dict(coal=1))
        self.assertEqual(q["first_fill"],dict(coal=40))
        self.assertEqual(q["bootstrap"]["initial_items"],dict(coal=41))
        self.assertEqual(q["first_fill_ports"][0]["block"],"make")
        self.assertIn("commission",q["requires"])
        self.assertNotIn("replicate",q["requires"])
        coal=[x for x in q["port_feeds"]if x["item"]=="coal"]
        self.assertEqual({x["block"]:x["feed_per_min"] for x in coal},{"make":3.24,"plant":27})
        self.assertAlmostEqual(sum(p["feed_share"]for p in coal),1)
        self.assertFalse(district.blocked_ports(q["design"]))
        self.assertLess(q["electricity"]["design_mw"],q["electricity"]["net_mw"])
        self.assertAlmostEqual(q["electricity"]["load_mw"]+q["electricity"]["auxiliary_mw"],q["peak_mw"])
        self.assertEqual(self.red()["blueprint_sha256"],q["blueprint_sha256"])
        self.assertEqual(self.red(supply={"coal":30})["status"],"blocked")

    def test_split_start(self):
        pts=[dict(kind="input",item="coal",block=k,feed_per_min=f)for k,f in (("make",1),("plant",9),("make",3))]
        q=startup_stock.distribute(pts,dict(coal=7),block="make")
        self.assertEqual([v["amount"]for v in q["first_fill_ports"]],[2,5])
        self.assertNotIn("first_fill",pts[1])
        with self.assertRaises(ValueError):self.red(first_fill={"water":1})
        with self.assertRaises(ValueError):self.red(first_fill={"coal":3.5})

    def test_heat_connectivity(self):
        req=dict(kind="powered",item="lithium",per_min=10,planet="aquilo")
        for mode in ("tower","fission"):
            q=projects.plan(dict(req,mode=mode))
            self.assertTrue(q["validation"]["ok"])
            self.assertNotIn("water",q["native_per_min"])
            self.assertEqual(q["imports_per_min"]["holmium-plate"],2)
            self.assertIn("bootstrap_heat",q["requires"])
            self.assertIn("foundation",q["requires"])
            d=q["design"]
            self.assertFalse(district.blocked_ports(d))
            equipment=q["electricity"]
            thermal=q["heat_distribution"]
            self.assertTrue(thermal["connected"])
            self.assertGreater(thermal["added"],0)
            self.assertEqual(thermal["served"],66)
            self.assertGreater(thermal["distribution_pipes"],thermal["added"])
            self.assertGreater(q["bootstrap"]["preheat_seconds"],equipment["per_block"]["preheat_seconds"])
            self.assertAlmostEqual(equipment["thermal_load_mw"],2.444)
            self.assertEqual(d["materials"]["heat-pipe"],sum(e["item"]=="heat-pipe" for e in d["place"]))
            self.assertEqual(len(yard.decode(d["blueprint"])["entities"]),len(d["place"]))
            self.assertEqual(sorted((e["name"],e["position"]["x"],e["position"]["y"]) for e in yard.decode(d["blueprint"])["entities"]),
                             sorted((e["item"],e["x"],e["y"])for e in d["place"]))
        with self.assertRaises(ValueError):projects.plan(dict(req,mode="fusion"))

    def test_thermal_aux(self):
        q=projects.plan(kind="powered",item="copper-plate",per_min=330,planet="gleba",
                        first_fill={"yumako":60,"jellynut":15})
        b=q["bootstrap"]
        self.assertGreater(b["idle_mw"],b["station_drive_mw"])
        self.assertAlmostEqual(b["external_drive_mw"],b["idle_mw"]+b["station_drive_mw"])
        self.assertEqual(b["initial_items"]["jellynut"],b["plant_stock"]["jellynut"]+15)
        self.assertTrue(all(z["block"]=="make"for z in q["first_fill_ports"]))

    def test_fusion_and_external_power(self):
        q=self.red(mode="fusion",extra_mw=100)
        self.assertTrue(q["validation"]["ok"])
        self.assertEqual(q["station_copies"],2)
        self.assertEqual(len(q["placements"]),3)
        self.assertEqual(q["bootstrap"]["initial_items"]["fluoroketone-cold"],400)
        self.assertNotIn("fluoroketone-cold",q["feed_per_min"])
        self.assertNotIn("fluoroketone-cold",{p["item"]for p in q["port_feeds"]})
        self.assertEqual(q["feed_per_min"]["fusion-power-cell"],.3)
        self.assertGreater(q["electricity"]["surplus_mw"],0)

    def test_stochastic_grid(self):
        q=projects.plan(kind="powered",production="reclaim",item="battery",per_min=4,planet="fulgora")
        self.assertTrue(q["validation"]["ok"])
        self.assertIsNone(q["electricity"]["net_mw"])
        self.assertIn("backup_power",q["requires"])
        self.assertEqual(q["lightning_cover"]["uncovered"],0)
        self.assertEqual(set(q["feed_per_min"]),{"scrap","heavy-oil"})
        self.assertEqual(q["receipt_points"][0]["block"],"main")
        self.assertEqual(q["excluded_points"][0]["block"],"sort")
        self.assertFalse(q["design"]["ports"][q["excluded_points"][0]["index"]]["count_as_delivery"])

    def test_parallel_is_not_replicated(self):
        q=projects.plan(kind="powered",production="reclaim",item="light-oil",per_min=1200,planet="fulgora")
        self.assertTrue(q["validation"]["ok"])
        self.assertEqual(len(q["receipt_points"]),2)
        self.assertEqual(len(q["placements"]),1+q["station_copies"])
        self.assertEqual(q["feed_per_min"],{"scrap":1440,"heavy-oil":1600})
        self.assertNotIn("replicate",q["requires"])

    def test_untrusted_request(self):
        for options in ({"area":{}},{"planet":"gleba"},{"researched":[]},{"supply":{"coal":0}},{"kind":"district"},{"view":{}},{"output":"full"}):
            with self.assertRaises(ValueError):self.red(options=options)
        with self.assertRaises(ValueError):self.red(production="powered")
        self.assertEqual(self.red(area=dict(rows=["."*8]*9,origin=[-25,40]))["status"],"blocked")

    def test_real_site(self):
        a=dict(surface="nauvis",origin=[100,-70],rows=["."*89]*20+["."*22+"#"*24+"."*43]*14+["."*89]*30)
        q=self.red(area=a)
        self.assertTrue(q["validation"]["ok"])
        allowed=terrain.parse(a)
        self.assertTrue(all(t in allowed for e in q["design"]["place"]for t in yard.tiles(e)))
        self.assertTrue(all(t in allowed for p in q["design"]["ports"]for t in district._access(p)))
        self.assertTrue(q["assumptions"]["measured_site"])
        self.assertNotIn("site",q["requires"])
