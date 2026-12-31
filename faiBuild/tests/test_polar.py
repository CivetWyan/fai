"""Aquilo loading and residual heat contracts, arm endpoints and byproduct priority."""
import collections
import unittest
import geo
import projects
import yard


class PolarLoading(unittest.TestCase):
    def make(self,**args):
        return projects.plan(kind="cold_launch",**{"load_item":"cryogenic-science-pack",**args})

    def test_ammonia_to_orbit(self):
        p=self.make()
        self.assertTrue(p["validation"]["ok"])
        self.assertEqual((p["copies"],p["batch"]),(1,1000))
        self.assertEqual(p["imports_per_min"],{"processing-unit":15.75,"low-density-structure":15.75})
        self.assertEqual(p["payload_per_min"],{"cryogenic-science-pack":315})
        self.assertEqual(set(p["native_per_min"]),{"crude-oil","ammoniacal-solution"})
        self.assertEqual(p["fuel_per_min"],15.75)
        self.assertEqual(p["hub_requests"],[dict(item="cryogenic-science-pack",count=1000,
                min_delivery=1000,quality="normal",import_from="aquilo")])
        self.assertNotIn("rocket-fuel",p["feed_per_min"])
        d=p["design"]
        self.assertEqual(d["heating"]["uncovered"],0)
        self.assertEqual(set(p["feed_per_min"]),{q["item"]for q in d["ports"]})
        bp=yard.decode(d["blueprint"])
        es=bp["entities"]
        names=collections.Counter(e["name"]for e in es)
        names.update(t["name"]for t in bp["tiles"])
        self.assertEqual(names["concrete"],d["ground"]["count"])
        self.assertEqual(dict(names),d["materials"])
        self.assertEqual(names["rocket-silo"],1)
        self.assertTrue(next(e["use_transitional_requests"]for e in es if e["name"]=="rocket-silo"))
        self.assertIn("ammonia-rocket-fuel",{e.get("recipe") for e in es})
        self.assertIn("heating-tower",names)
        self.assertIn("isolated_logistics",p["requires"])
        self.assertFalse(p["execution"]["writes_to_game"])

    def test_scaling_and_charging(self):
        p=self.make(launches_per_min=.6,charging_ports=2)
        self.assertEqual(p["copies"],2)
        self.assertEqual(p["total_materials"]["roboport"],6)
        self.assertEqual(p["total_materials"]["logistic-robot"],200)
        h=p["design"]["heating"]
        self.assertEqual(len(h["charging_ports"]),2)
        self.assertNotIn(h["roboport"],h["charging_ports"])
        self.assertEqual(p["startup_per_block"]["roboport"],h["roboport"])
        self.assertEqual(p["total_materials"]["solid-fuel"],p["startup_per_block"]["solid_fuel"]*2)
        self.assertEqual(p["imports_per_min"]["processing-unit"],31.5)
        self.assertIn("replicate",p["requires"])

    def test_bootstrap_and_validation(self):
        p=self.make(advanced=False,launches_per_min=.14,load_item="lithium-plate",origin=[175,-50],flow="east")
        self.assertTrue(p["validation"]["ok"])
        self.assertNotIn("cryogenic-plant",p["design"]["materials"])
        self.assertEqual(p["batch"],500)
        self.assertEqual(p["design"]["heating"]["tower"],p["startup_per_block"]["tower"])
        for config in (dict(planet="gleba"),dict(robots=-1),dict(charging_ports=4),dict(load_item="ice"),
                       dict(advanced="no"),dict(load_item="water")):
            with self.assertRaises(ValueError):self.make(**config)
        for config,reason in ((dict(supply={"processing-unit":12}),"supply"),(dict(researched=[]),"research"),
                              (dict(max_mw=.2),"power"),(dict(hub=dict(contents={},slots=2)),"capacity")):
            q=self.make(**config)
            self.assertEqual(q["status"],"blocked")
            self.assertIn(reason,[x["code"]for x in q["validation"]["issues"]])
            self.assertFalse(q["design"].get("blueprint"))

    def test_extra_heat_taps(self):
        q=projects.plan(kind="line",planet="aquilo",item="heating-tower",per_min=2)
        d=q["design"]
        h=d["heat_access"]
        self.assertGreater(h["max_hops"],h["with_optional_hops"])
        self.assertFalse(h["blocked"])
        grid={t:e["item"]for e in d["place"]for t in yard.tiles(e)}
        for opt in h["required"]+h["optional"]:
            self.assertEqual(grid[tuple(opt["pipe"])],"heat-pipe")
            self.assertNotIn(tuple(opt["connect_from"]),grid)
            self.assertEqual(sum(abs(a-b)for a,b in zip(opt["pipe"],opt["connect_from"])),1)

    def test_ice_reserve(self):
        for direction,side in (("south","east"),("east","south")):
            p=projects.plan(kind="line",planet="aquilo",item="ice-platform",per_min=10,flow=direction,side=side)
            self.assertTrue(p["validation"]["ok"])
            d=p["design"]
            out=next(v for v in d["ports"]if v["item"]=="ammonia")
            self.assertEqual(out["kind"],"output")
            pump=next(e for e in d["place"]if e["item"]=="pump")
            tank=next(e for e in d["place"]if e["item"]=="storage-tank")
            c=pump["circuit"]
            self.assertEqual(c["read_at"],[[tank["x"],tank["y"]]])
            self.assertEqual(c["enable_if"],["ammonia",">",out["overflow_above"]])
            self.assertGreaterEqual(out["overflow_above"],1600)
            self.assertFalse(d["heating"]["uncovered"])

    def test_smelter_pairs(self):
        q=projects.plan(kind="line",planet="gleba",item="low-density-structure",per_min=26)
        d=q["design"]
        self.assertTrue(q["validation"]["ok"])
        grid={t:i for i,e in enumerate(d["place"])for t in yard.tiles(e)if e["item"]=="electric-furnace"}
        direct=[]
        for e in d["place"]:
            if e["item"]!="long-handed-inserter":continue
            x,y=geo.inserter_ends(dict(e,n=e['item'],d=yard.I.DIR[e['direction']]))
            if x in grid and y in grid:direct.extend((grid[x],grid[y]))
        self.assertEqual(len(set(direct)),14)
        self.assertEqual(len(direct),14)
