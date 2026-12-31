"""One round trip, per-visit capacity, spoilage and landing inventory."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import projects
import project_web
import project_evidence
import fb
import freshness
import yard
from unittest.mock import patch


def demo(name):
    return next(v["request"]for v in project_web.examples()if v["id"]==name)


class Logistics(unittest.TestCase):
    def test_itinerary(self):
        req=demo("freight")
        p=projects.plan(req)
        self.assertTrue(p['validation']['ok'])
        self.assertEqual(p['per_trip'],{'automation-science-pack':1000})
        self.assertEqual(p['hub_requests'][0],dict(item="automation-science-pack",count=1000,min_delivery=1000,import_from="nauvis"))
        self.assertEqual(p["stops"],["nauvis","gleba","nauvis"])
        self.assertEqual(p['service']['silos'],1)
        self.assertEqual(p['service']['fleet'],1)
        self.assertAlmostEqual(p["service"]["cycle_s"],890)
        self.assertEqual(p['origin_components_per_min']["rocket-fuel"],2.5)
        self.assertEqual(p['origin_buffer']['rocket-fuel'],50)
        self.assertEqual(p['materials_by_planet']['gleba']['cargo-landing-pad'],1)
        self.assertEqual(p['materials_by_planet']['nauvis']['logistic-robot'],32)
        self.assertEqual(p['materials_by_planet']['nauvis']['space-platform-starter-pack'],1)
        self.assertFalse(p["departure_authorized"])
        for task in p["tasks"]:
            child=projects.plan(task["request"])
            self.assertEqual(child["blueprint_sha256"],task["blueprint_sha256"])
            if task["id"]=="origin":
                entities=yard.decode(child['design']["blueprint"])["entities"]
                self.assertTrue(next(x["use_transitional_requests"]for x in entities if x['name']=='rocket-silo'))
                self.assertEqual(len(child['design']["ports"]),4)

    def test_wrong_capacity(self):
        base=demo("freight")
        for change in (dict(period_min=1),dict(load_seconds=110),dict(end="nauvis"),dict(via="fulgora"),
                       dict(hub=dict(slots=59,empty_slots=1)),dict(per_min={"water":1}),dict(planet="fulgora"),
                       dict(per_min={}),dict(landing_area={"rows":["..."]*12})):
            self.assertEqual(projects.call(dict(base,**change))["status"],"blocked")
        q=projects.plan(dict(base,existing_slots=100))
        self.assertTrue(q["validation"]["ok"])
        self.assertNotIn("cargo-landing-pad",q["materials_by_planet"]["gleba"])
        self.assertIsNone(q["tasks"][-1]["blueprint_sha256"])

    def test_window(self):
        # Three full loads in a 350s dwell. The same silo cannot complete
        # two fresh rockets in that window.
        p=projects.plan(dict(demo("freight"),load_seconds=350,per_min={"automation-science-pack":150}))
        z=p["service"]
        self.assertTrue(p["validation"]["ok"])
        self.assertEqual(z["launches_per_visit"],3)
        self.assertEqual(z["silos"],3)
        self.assertEqual(z["per_silo_per_visit"],1)
        self.assertEqual(p['total_materials']["rocket-silo"],3)
        self.assertEqual(p['total_materials']["logistic-robot"],96)
        self.assertEqual(p["pad_targets"],{"automation-science-pack":3000})

    def test_small_lots(self):
        p=projects.plan(demo("perishable"))
        self.assertEqual(p["service"]["fleet"],3)
        self.assertEqual(p["total_materials"]["space-platform-starter-pack"],3)
        self.assertEqual(p["per_trip"][freshness.AG],24)
        self.assertEqual(p["hub_requests"][0]["min_delivery"],24)
        self.assertEqual(p["on_arrival"][freshness.AG]["age_seconds"],970)
        f=p["perishables"][freshness.AG]
        self.assertEqual(f["age_seconds"],1330)
        self.assertAlmostEqual(f["remaining_seconds"],1550)
        self.assertAlmostEqual(f["consumption_factor"],3600/1550)
        for bad in (dict(stock_periods=8),dict(period_min=60),dict(freshness_pct={"stone":40}),dict(freshness_pct=[])):
            self.assertEqual(projects.call(dict(demo("perishable"),**bad))["status"],"blocked")

    def test_duplicates(self):
        for change in (dict(loading_items=["ice","ice"]),dict(loading_items=["water"]),
                       dict(loading_items=["iron-plate"],payload={"ice":2}),dict(loading_items=["stone"],robots=0),
                       dict(loading_items=["ice"],mode="mixed")):
            self.assertEqual(fb.call("rocket",**change)["status"],"blocked")

    def test_single_hull(self):
        def outcome(key,start_tick=201):
            r=dict(kind='flight',platform_key='a',sha256='h',leg=["nauvis","gleba"],checked=True,arrived=True,undamaged=True,first_tick=0,last_tick=200)
            records=[r,dict(r,platform_key=key,first_tick=start_tick,last_tick=400,leg=["gleba","nauvis"])]
            p=dict(blueprint_sha256='h',evidence=dict(records=records),route=dict(legs=[dict(start=x["leg"][0],end=x["leg"][1],partial=False)for x in records]))
            for v in records:v["scope"]="flight_leg"
            with patch.object(project_evidence,"library",return_value={"records":records}):
                return project_evidence.flight_progress(p)
        self.assertFalse(outcome("b")["complete_round_trip_verified"])
        self.assertFalse(outcome("a",180)["complete_round_trip_verified"])
        self.assertTrue(outcome("a")["complete_round_trip_verified"])


class FreshScience(unittest.TestCase):
    def test_spoilage(self):
        req=demo("research-fresh")
        p=projects.plan(req)
        self.assertEqual(p["freshness"]["at_use_pct"],50)
        self.assertEqual(p["freshness"]["remaining_seconds"],1800)
        self.assertEqual(p["freshness"]["consumption_factor"],2)
        self.assertEqual(p["packs_per_min"][freshness.AG],4)
        self.assertEqual(p["packs_per_min"]["automation-science-pack"],2)
        self.assertEqual(p["batch"][freshness.AG],4000//2)
        self.assertEqual(p["interplanetary"]["gleba"]["items"][0]["per_min"],4)
        q=projects.plan(dict(req,supply={freshness.AG:2}))
        self.assertEqual(q["achievable_units_per_min"],2)
        self.assertGreater(q["estimated_minutes"],p["estimated_minutes"])
        self.assertEqual(projects.call(dict(req,age_seconds=2880))["status"],"blocked")
        self.assertEqual(projects.call(dict(req,freshness_pct=101))["status"],"blocked")
        self.assertEqual(fb.call("science",technology="rocket-silo",freshness_pct=50)["status"],"blocked")

    def test_joint(self):
        p=projects.plan(demo("launch-aquilo"))
        route=p["transport"][0]
        self.assertEqual(route["freight_request"]["start"],"fulgora")
        self.assertEqual(route["freight_request"]["end"],"aquilo")
        self.assertEqual(route["freight_request"]["per_min"],route["items_per_min"])


if __name__=="__main__":unittest.main()
