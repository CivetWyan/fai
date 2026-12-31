"""Units, world constraints and physical structure of the project blocks."""
import unittest
from collections import Counter

import chemistry
import fb
import industry as I
import plan
import power
import rocket
import science
import scrap
import yard


class Power(unittest.TestCase):
    def test_default_sources_and_duty(self):
        for world,mode in power.MODES.items():
            with self.subTest(planet=world):
                q=power.design(world,1)
                self.assertTrue(q['validation']['ok'],q['validation'])
                self.assertEqual(q["mode"],mode)
                self.assertTrue(q["design"]["blueprint"])
                if q["net_mw"] is not None:
                    self.assertGreaterEqual(q["net_mw"],1)
                self.assertLessEqual(set(q["native_per_min"]),set(I.resources.LOCAL[world]))

    def test_boiler_and_repetition(self):
        a=power.design("nauvis",8)
        self.assertEqual(a["total_materials"]["boiler"],5)
        self.assertEqual(a["total_materials"]["steam-engine"],10)
        b=power.design("nauvis",120,reserve_pct=10)
        self.assertGreater(b["copies"],1)
        self.assertGreaterEqual(b["net_mw"],132)
        for k,v in b["design"]["materials"].items():
            self.assertEqual(b["total_materials"][k],v*b["copies"])
        self.assertFalse(power.design("nauvis",1,supply={"coal":0})["validation"]["ok"])

    def test_only_known_modes(self):
        for planet,mode in (("gleba","acid"),("nauvis","lightning"),("space-platform","boiler")):
            with self.assertRaises(ValueError):
                power.design(planet,1,mode)
        for value in (0,-1,"nan","inf",True,None):
            with self.assertRaises(ValueError):
                power.design("nauvis",value)
        self.assertFalse(power.design("nauvis",1,"fusion",researched=[])["validation"]["ok"])

    def test_closed_and_open_cycle(self):
        a=power.design("vulcanus",100)
        self.assertNotIn("water",a["native_per_min"])
        self.assertEqual(set(a["input_per_min"]),{"calcite","sulfuric-acid"})
        f=power.design("nauvis",86,"fusion")
        self.assertEqual(f["total_materials"]["fusion-generator"],2)
        self.assertGreater(f["per_block"]["initial_items"]["fluoroketone-cold"],0)
        self.assertNotIn("fluoroketone-cold",f["input_per_min"])
        self.assertGreater(f["per_block"]["black_start_mw"],10)
        self.assertIn("fusion-power-cell",f["input_per_min"])

    def test_aquilo_ice_from_fuel_chain(self):
        q=power.design("aquilo",37)
        self.assertEqual(q["native_per_min"],{'ammoniacal-solution':1200,'crude-oil':480})
        self.assertEqual(q["shared_streams"][0]["make_per_min"]["ice"],120)
        self.assertAlmostEqual(q["upstream"]["water"]["from_other_outputs"]["ice"],q["input_per_min"]["water"]/20,places=4)
        self.assertNotIn("ice",q["native_per_min"])
        b=yard.decode(q["design"]["blueprint"])
        self.assertEqual(len(b['tiles']),q["total_materials"]["concrete"])
        self.assertTrue(all(t['name']=='concrete' for t in b["tiles"]))
        self.assertTrue(power.design("aquilo",86,"fusion")["design"]["heat_inlets"])

    def test_power_conditions(self):
        q=power.design("雷星",.9,quiet_seconds=180)
        self.assertIsNone(q["net_mw"])
        self.assertGreaterEqual(q["per_block"]["storage_mj"],162)
        self.assertFalse(q["per_block"]["capacity_guaranteed"])
        p=power.design("nauvis",3,"solar")
        self.assertGreaterEqual(p["total_materials"]["accumulator"],60)
        s=power.design("space-platform",1,"solar",orbit="aquilo")
        h=power.design("space-platform",1,"solar",orbit="nauvis")
        self.assertGreater(s["total_materials"]["solar-panel"],h["total_materials"]["solar-panel"])
        self.assertNotIn("accumulator",s["total_materials"])
        self.assertEqual(s["total_materials"]["space-platform-foundation"],len(s["design"]["tiles"]))


class Sorting(unittest.TestCase):
    def test_each_machine_count_has_twelve_exits(self):
        for n in range(1,7):
            for turn in I.DIR:
                q=scrap.design(n*150,flow=turn,compact=(n%2==0))
                d=q["design"]
                self.assertTrue(q["validation"]["ok"])
                self.assertEqual(n,d["materials"]["recycler"])
                ents=yard.decode(d["blueprint"])["entities"]
                filters=[e["filter"]["name"]for e in ents if e.get("filter")]
                self.assertEqual(filters,list(I.resources.SCRAP)[:-1])
                self.assertEqual([p["item"]for p in d["ports"] if p["kind"]=="output"],list(I.resources.SCRAP))
                cells=set().union(*(set(yard.tiles(e))for e in d["place"]))
                for p in d["ports"]:
                    dx,dy=I.geo.VEC[I.DIR[p["flow"]]]
                    x,y=map(int,[u//1 for u in p["belt"]])
                    sign=1 if p["kind"]=="output" else -1
                    self.assertNotIn((x+sign*dx,y+sign*dy),cells)

    def test_shared_scrap_and_caps(self):
        q=scrap.design(demand={"copper-cable":160,"ice":13.806,"battery":120})
        self.assertAlmostEqual(q["feed_per_min"],160/.03,places=5)
        self.assertEqual(q["limiting_items"],["copper-cable"])
        self.assertEqual(q["copies"],6)
        self.assertEqual(q["recyclers"],36)
        self.assertFalse(scrap.design(500,demand={"ice":40})["validation"]["ok"])
        self.assertFalse(scrap.design(100,researched=[])["validation"]["ok"])
        for bad in ("water","iron-plate"):
            with self.assertRaises(ValueError):
                scrap.design(demand={bad:1})


class Chemistry(unittest.TestCase):
    def test_joint_fluid_balance_and_startup(self):
        q=chemistry.design("plastic-bar",30)
        self.assertEqual(q["mode"],"cycle")
        self.assertAlmostEqual(q["native_per_min"]["coal"],15+300/(10+(65*.75+20)*2/3)*10,places=4)
        self.assertEqual(q["surplus_per_min"],{})
        self.assertEqual(q["seed_required"],400)
        self.assertEqual(q["startup"]["batches"],8)
        r=q["design"]
        self.assertEqual(r["materials"]["storage-tank"],1)
        self.assertEqual(next(p['initial']for p in r['ports'] if p["kind"]=="prime"),400)
        self.assertNotIn("heavy-oil",r['plan']['base_inputs'])
        self.assertTrue(all(e.get("circuit",{}).get("enable_if")==["heavy-oil",">",200]
                            for e in r["place"] if e.get("recipe")=="heavy-oil-cracking"))

    def test_disposal_changes_route(self):
        q=chemistry.design("rocket-fuel",30)
        self.assertEqual(q["mode"],"simple")
        better=chemistry.design("rocket-fuel",30,sinks={"petroleum-gas":1000})
        self.assertEqual(better["mode"],"cycle")
        self.assertLess(better["native_per_min"]["coal"],q["native_per_min"]["coal"])
        self.assertEqual(better["surplus_per_min"],{"petroleum-gas":480})
        self.assertFalse(chemistry.design("plastic-bar",30,mode="cycle",researched=[])['validation']['ok'])

    def test_light_oil_is_shared(self):
        q=fb.call('plan',item='rocket-fuel',per_min=30,planet='nauvis')
        self.assertAlmostEqual(q["base_inputs"]["crude-oil"],3300/63.75*100,places=2)
        self.assertNotIn("basic-oil-processing",[s['recipe'] for s in q["stages"]])
        self.assertGreater(q["recovered_per_min"]["light-oil"],0)


class OrbitalSupply(unittest.TestCase):
    def test_stationary_loop_uses_the_requested_orbit_and_budget(self):
        import projects
        request=dict(kind="line",item="space-science-pack",planet="space-platform",per_min=12)
        sunny=projects.plan(**request,orbit="nauvis")
        dim=projects.plan(**request,orbit="aquilo")
        self.assertLess(len(sunny["design"]["tiles"]),len(dim["design"]["tiles"]))
        self.assertNotEqual(sunny["request_sha256"],dim["request_sha256"])
        for name,q in (("nauvis",sunny),("aquilo",dim)):
            self.assertTrue(q["validation"]["ok"],q["validation"])
            p=q["design"]["platform"]
            self.assertEqual(p["orbit"],name)
            self.assertEqual(p["solar_pct"],I.LOCATIONS[name]["space_solar_pct"])
            self.assertAlmostEqual(p["capacity_kw"],p["solar_panels"]*p["panel_kw"])
            self.assertGreaterEqual(p["capacity_kw"],1000*q["peak_mw"])
            self.assertLess(p["capacity_kw"]-p["estimated_kw"],p["panel_kw"])
        with self.assertRaises(ValueError):
            projects.line("iron-plate",30,orbit="nauvis")
        with self.assertRaises(ValueError):
            projects.plan(**request,orbit="unknown-body")

    def test_silo_sources(self):
        for w in I.resources.LOCAL.keys()-{"space-platform"}:
            r=rocket.design(w,.3)
            self.assertEqual(r["copies"],1)
            self.assertEqual(set(r["feed_per_min"]),set(rocket.FEEDS))
            self.assertEqual(set(r["feed_per_min"].values()),{15})
            self.assertTrue(r["validation"]["ok"],r["validation"])
            self.assertLessEqual(set(r["native_per_min"]),I.resources.LOCAL[w].keys())
        self.assertAlmostEqual(rocket.design("fulgora")["native_per_min"]["scrap"],150/.07,places=5)
        self.assertNotIn("water",rocket.design("fulgora")["native_per_min"])
        q=rocket.design("aquilo")
        self.assertEqual(q["imports_per_min"],{"low-density-structure":15,"processing-unit":15})
        self.assertEqual(q['import_transport']["launches_per_min"],.125)
        self.assertGreater(rocket.design("aquilo",import_items=[])['import_transport']["launches_per_min"],1.4)
        self.assertIn("heat_inlets",q['design'])

    def test_silo_caps(self):
        self.assertFalse(rocket.design("fulgora",supply={"scrap":2000})["validation"]["ok"])
        self.assertFalse(rocket.design("nauvis",.1,payload={"iron-plate":1001},period_min=10)["validation"]["ok"])
        q=rocket.design(per_min={"iron-plate":1500})
        self.assertEqual(q["launches_per_min"],1.5)
        self.assertGreaterEqual(q["steady_per_min"],1.5)
        self.assertEqual(q["total_materials"]["rocket-silo"],q["copies"])

    def test_science_rate_and_inventory(self):
        a=science.design("rocket-silo",4,lab="lab")
        b=science.design("rocket-silo",4,lab="biolab",delivery="bots")
        self.assertEqual(a["labs"],4)
        self.assertEqual(b["labs"],2)
        self.assertEqual(a["batch"]["chemical-science-pack"],1000)
        self.assertEqual(b["batch"]["chemical-science-pack"],500)
        box=next(e for e in yard.decode(b["design"]["blueprint"])["entities"]if e["name"]=="requester-chest")
        self.assertEqual(len(box["request_filters"]["sections"][0]["filters"]),3)
        self.assertEqual(science.design("rocket-silo",4,supply={"chemical-science-pack":1})["achievable_units_per_min"],2)
        self.assertEqual(science.design("electronics")["trigger"]["type"],I.tech.T['electronics']['trigger']['type'])
        with self.assertRaises(ValueError):
            science.design("research-productivity")
        with self.assertRaises(ValueError):
            science.design("automation",planet="gleba",lab="biolab")
        r=science.design("research-productivity",level=2)
        self.assertEqual(r["total_units"],1440)
        self.assertEqual(len(r["packs_per_min"]),12)
        self.assertEqual(r["origins"]["agricultural-science-pack"],"gleba")
        self.assertEqual(r["origins"]["promethium-science-pack"],"space-platform")
