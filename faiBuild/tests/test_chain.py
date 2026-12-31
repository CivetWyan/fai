"""Project-wide ledgers must preserve source and blueprint boundaries."""
import unittest
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

import fb
import projects
import project_web
import industry as I
import cold
import flight
import yard


def example(name):
    return next(x['request']for x in project_web.examples()if x['id']==name)


class Chain(unittest.TestCase):
    def test_sort_once(self):
        q=projects.plan(example("launch-fulgora"))
        self.assertEqual(q["sorted_per_min"],{'solid-fuel':150,'ice':7.5,'low-density-structure':15,'processing-unit':15})
        self.assertAlmostEqual(q["resources_by_planet"]["fulgora"]["scrap"],150/.07*1.1,places=5)
        self.assertEqual(q["resources_by_planet"]["fulgora"]["heavy-oil"],200)
        self.assertEqual(q["heat_mw_by_planet"],{})
        self.assertEqual([s["id"]for s in q["tasks"]],["sort","fulgora.rocket-fuel","final"])
        self.assertEqual(q["tasks"][0]["copies"],3)
        self.assertNotIn("blueprint",q)
        self.assertEqual(q["materials_by_planet"]["fulgora"],q["total_materials"])
        for task in q["tasks"]:
            child=projects.plan(task["request"])
            self.assertEqual(child["blueprint_sha256"],task["blueprint_sha256"])

    def test_caps(self):
        req=example("launch-fulgora")
        for rule in (dict(available={"fulgora":{"scrap":2100}}),dict(power_limits=dict(fulgora=1)),
                     dict(regions={'ghost':{'rows':['..']}}),dict(researched=[])):
            self.assertEqual(projects.call(dict(req,**rule))['status'],"blocked")
        self.assertEqual(projects.call(dict(req,scrap_margin=0,available={'fulgora':{'scrap':2200}}))['status'],"conditional")

    def test_cold(self):
        req=example("launch-aquilo")
        q=projects.plan(req)
        self.assertEqual(q["tasks"][0]["kind"],"cold")
        self.assertEqual(q["tasks"][0]["copies"],3)
        self.assertTrue(q["heat_mw_by_planet"]["aquilo"]>1)
        self.assertGreater(q["resources_by_planet"]["aquilo"]["crude-oil"],900)
        self.assertEqual(q["imports_by_planet"]["aquilo"],{"low-density-structure":15,"processing-unit":15})
        self.assertIn("imports",q["requires"])
        self.assertEqual(q["transport"][0]["source"],"fulgora")
        self.assertFalse(projects.call(dict(req,allow_imports=False))['validation']['ok'])
        self.assertEqual(projects.call(dict(req,period_min=5))["transport"][0]["launches_per_min"],.4)
        for m in q["transport"]:
            self.assertTrue(projects.call(m["request"])["validation"]["ok"])

    def test_ordinary_research(self):
        req=example("research-packs")
        q=projects.plan(req)
        self.assertEqual(q["tasks"][-1]["kind"],"science")
        self.assertEqual(len(q["tasks"]),4)
        self.assertEqual(q["orders_by_planet"]["nauvis"],q["packs_per_min"])
        self.assertEqual(q["imports_by_planet"],{})
        self.assertEqual(q["transport"],[])
        self.assertIn("coal",q["resources_by_planet"]["nauvis"])

    def test_coproducts(self):
        q=projects.plan(example("joint"))
        self.assertEqual(q["sorted_per_min"]["ice"],17)
        self.assertNotIn("water",q['resources_by_planet']['fulgora'])
        self.assertAlmostEqual(q["resources_by_planet"]["fulgora"]["scrap"],40/.07*1.1,places=5)
        self.assertEqual(len([x for x in q["tasks"]if x["kind"]=="scrap"]),1)

    def test_overlapping_areas(self):
        a=dict(origin=[0,0],rows=["."*37]*30)
        q=projects.plan(dict(kind="chain",orders={"iron-plate":25,"copper-plate":25},
                             regions={"nauvis.iron-plate":a,"nauvis.copper-plate":a}))
        self.assertFalse(q["validation"]["ok"])
        self.assertIn("overlap",{x["code"]for x in q["validation"]["issues"]})

    def test_limits_and_unknown_products(self):
        for req in (dict(goal={"kind":"chain"}),dict(orders={"absent":1}),dict(orders={"water":0}),
                    dict(goal=dict(kind="power",inventory={})),dict(orders={"water":5},origins={"water":"gleba"})):
            self.assertEqual(fb.call("chain",**req)["status"],"blocked")
        q=fb.call("chain",orders={"scrap":10},planet="fulgora")
        self.assertEqual(q["resources_by_planet"],{"fulgora":{"scrap":10}})

    def test_fusion_manufacturing(self):
        for item in ("fusion-generator","fusion-reactor"):
            q=projects.plan(example("cold-"+item))
            self.assertTrue(q["validation"]["ok"])
            self.assertNotIn('quantum-processor',q["imports_per_min"])
            self.assertEqual(q["imports_per_min"]["tungsten-carbide"],8)
            self.assertEqual(q["per_block"]["hot_return_per_min"],40)
            self.assertEqual(next(k["machines"]for k in q["stages_per_block"]if k["recipe"]=="quantum-processor"),2)

    def test_direct_ice(self):
        for n in (2,4,5):
            q=cold.design("ice-platform",n)
            d=q["design"]
            self.assertFalse(d["heating"]["uncovered"])
            self.assertTrue(d["logistic_outputs"]["ice-platform"])
            self.assertFalse(any(e.get('requests',{}).get('ice')for e in d["place"]))
            self.assertTrue(any(e["item"]=="long-handed-inserter"for e in d["place"]))


class ColdShips(unittest.TestCase):
    def test_unsupported(self):
        for template in ("35c01058","c39de1d7","063cb872"):
            q=fb.call("flight",mission="aquilo",template=template)
            self.assertEqual(q["status"],"blocked")
            self.assertFalse(q.get("blueprint"))
        self.assertEqual(fb.call("flight",mission="aquilo",template="b385c9a0",solar_columns=0)["status"],"blocked")

    def test_inboard(self):
        for template,level,n in (("22b5c646",3,138),("b385c9a0",2,48)):
            q=fb.call("flight",mission="aquilo",template=template,solar_columns=level)
            self.assertEqual(q["migration"]["added_solar"],n)
            self.assertFalse(q["departure_authorized"])
            b=yard.decode(q["blueprint"])
            self.assertEqual(len(b["tiles"]),len({tuple(t["position"].values())for t in b["tiles"]}))
            self.assertEqual(len(q["trial_status"]["legs"]),2)


if __name__=="__main__":unittest.main()
