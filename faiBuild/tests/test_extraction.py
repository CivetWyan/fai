"""On-site mining, wells and shoreline tests. No game connection is needed."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import extraction
import foreman
import geo
import industry as I
import projects
import project_web
import project_evidence
import resource_site
import source_cases
import tech
import terrain
import yard


def view_of(req):
    v=copy.deepcopy(req["area"])
    v["grid"]=v.pop("rows")
    if v.get("liquids"):
        liquid,tiles=next(iter(v.pop("liquids").items()))
        v.update(fluid_grid=[r.replace("~","W").replace("^",".") for r in v["grid"]],
                 fluid_legend={"W":liquid})
        v["grid"]=[s.replace("~","w") for s in v["grid"]]
    v.update(t=1000,entities=[])
    return v


class Sources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases=source_cases.cases()
        cls.plans={k:projects.plan(s) for k,s in cls.cases.items()}

    def blocked(self,req):
        q=projects.call(req)
        self.assertEqual(q["status"],"blocked",str(q)[:180])
        self.assertFalse((q.get("design")or {}).get("blueprint"))

    def test_all_sources(self):
        resources={(w,k) for w,b in resource_site.WORLD.items()
                   for k in [*(t["products"][0]for t in b["resources"].values()),*set(b["tiles"].values())]}
        self.assertEqual({(v["planet"],v["item"])for v in self.cases.values()},resources)
        self.assertEqual(len(self.cases),20)
        for k,r in self.cases.items():
            with self.subTest(case=k):
                q=self.plans[k]
                a,d=q["extraction"],q["design"]
                self.assertTrue(q["validation"]["ok"])
                self.assertTrue(a["horizon_ok"])
                self.assertEqual(q["per_min"],r['per_min'])
                self.assertGreaterEqual(a["peak_per_min"],q['per_min'])
                self.assertEqual(len(yard.decode(d["blueprint"])["entities"]),len(d["place"]))
                cells=[t for e in d["place"]for t in yard.tiles(e)]
                self.assertEqual(len(cells),len(set(cells)))
                self.assertTrue(set(cells)<=terrain.parse(r["area"]))
                self.assertEqual(q["placement"]["click"],foreman.placement(d)["click"])
                self.assertEqual(len([p for p in d["ports"]if p["kind"]=="output"]),1)
                if r["area"].get("outputs"):
                    out=next(p for p in d["ports"]if p["kind"]=="output")
                    self.assertEqual(out["feed_from"],[12.5,4.5])
                if a["type"]=="shore":
                    self.assertEqual(a["peak_per_min"],72000)
                    self.assertNotIn("power",q["requires"])
                    self.assertEqual(geo.size("offshore-pump"),(1,1))
                else:self.assertIn("power",q["requires"])
                if r["planet"]=="aquilo":
                    self.assertEqual(d["heating"]["uncovered"],0)
                    self.assertTrue(d["heat_connections"]["required"])
                    if a["type"]=="well":self.assertEqual(d["heating"]["by_item"]["pumpjack"],50*a["machine_count"])
                if r["planet"]=="fulgora":self.assertTrue(any(p["item"].startswith("lightning")for p in d["place"]))

    def test_conservation(self):
        q=self.plans["nauvis_iron_ore"]
        a=q["extraction"]
        rows=self.cases["nauvis_iron_ore"]["area"]["resources"][0]["tiles"]
        covered=set().union(*(resource_site.square(v["tile"],2)for v in a["drills"]))
        self.assertEqual(a["stock"],sum(n for x,y,n in rows if (x,y)in covered))
        self.assertGreater(sum(v["observed"]for v in a["drills"]),a["stock"])
        self.assertLessEqual(a["full_speed_min"],a["pooled_estimate_min"])
        self.assertNotIn((8,6),covered)
        self.assertLessEqual(max(a["lane_per_min"]),450)
        self.assertEqual(sum(a["lane_per_min"]),180)
        self.assertEqual(self.plans["vulcanus_tungsten_ore"]["extraction"]["machine"],"big-mining-drill")
        q=self.plans["nauvis_uranium_ore"]
        self.assertEqual(q["feed_per_min"],{"sulfuric-acid":45})
        self.assertEqual(q["extraction"]["peak_per_min"],54)
        self.assertEqual(q["supply_jobs"][0]["item"],"sulfuric-acid")
        self.assertIn([-10.5,.5],[p["pipe"]for p in q["design"]["ports"]if p.get("fluid")])

    def test_worlds_and_invalid(self):
        for world,item in (("fulgora","water"),("aquilo","water"),("gleba","iron-ore"),("vulcanus","crude-oil"),
                           ("nauvis","tungsten-ore"),("space-platform","ice"),("fulgora","ice")):
            with self.subTest(planet=world,item=item):
                self.blocked(dict(kind="extract",planet=world,item=item,per_min=1,area={"rows":["."*8]*9}))
        self.blocked(dict(self.cases["vulcanus_tungsten_ore"],machine="electric-mining-drill"))
        self.blocked(dict(self.cases["vulcanus_tungsten_ore"],researched=[]))
        self.blocked(dict(self.cases["fulgora_heavy_oil"],productivity_pct=15))
        for k,v in (("productivity_pct",-5),("horizon_min",0),("per_min",True),("per_min",float("nan"))):
            self.blocked(dict(self.cases["fulgora_scrap"],**{k:v}))
        for tiles in ([[2,1]],[[3,2,-1]],[[0,0,20],[0,0,20]]):
            a=copy.deepcopy(self.cases["nauvis_coal"])
            a["area"]["resources"][0]["tiles"]=tiles
            self.blocked(a)

    def test_poor_patch(self):
        q=projects.plan(dict(self.cases["nauvis_uranium_ore"],horizon_min=1e6))
        self.assertFalse(q["extraction"]["horizon_ok"])
        self.assertIn("extraction_horizon",[p["code"]for p in q["validation"]["issues"]])
        v=copy.deepcopy(self.cases["nauvis_coal"])
        v["area"]["resources"]=[dict(name="coal",tiles=[[0,0,5]])]
        a=projects.plan(dict(v,per_min=20,machine="electric-mining-drill"))
        self.assertLess(a["extraction"]["full_speed_min"],1)
        self.assertEqual(a["extraction"]["stock"],5)
        self.assertEqual(a["extraction"]["horizon_per_min"],0)

    def test_wells(self):
        spec=resource_site.RESOURCES
        oil=extraction.well_rates(spec["crude-oil"],300000,0,60)
        self.assertEqual((oil["now_per_min"],oil["end_per_min"]),(600,528))
        floor=extraction.well_rates(spec["crude-oil"],96000,0,10000)
        self.assertEqual(floor["end_per_min"],120)
        brine=extraction.well_rates(spec["lithium-brine"],60,.5,2)
        self.assertEqual((brine["full_speed_min"],brine["now_per_min"],brine["end_per_min"]),(1,90,0))

    def test_view_grid(self):
        req=self.cases["nauvis_copper_ore"]
        v=view_of(req)
        plain=dict(kind="extract",view=v,item=req["item"],per_min=20,machine="electric-mining-drill")
        self.assertTrue(projects.plan(plain)["extraction"]["horizon_ok"])
        ore=v["resources"][0]
        ore["count"]=len(ore["tiles"])+1
        self.blocked(plain)
        coords={(x,y)for x,y,n in ore["tiles"]}|{(9,5)}
        v["resource_grid"]=["".join("R"if (x,y)in coords else "."for x in range(-16,16))for y in range(-13,13)]
        q=projects.plan(plain)
        self.assertEqual(q["extraction"]["unknown_tiles"],1)
        self.assertNotIn([9,5],q["design"]["source_site"]["survey"])
        v["resource_grid"]=["."*32]*26
        self.blocked(plain)
        v.pop("resource_grid")
        ore["count"]-=1
        v["truncated"]=True
        self.blocked(plain)

    def test_same_tick_occupancy_merges_only_compatible_readings(self):
        v=dict(surface="nauvis",origin=[0,0],grid=["...."]*4,t=9970,
               resource_grid=["....",".R..","....","...."],entities=[])
        def detail(name,n=45):
            return dict(v,resources=[dict(name=name,tiles=[[1,1,n]])])
        a=detail("iron-ore")
        for sequence in ([v,a],[a,v],[v,a,v],[a,v,a]):
            merged=resource_site.site(dict(views=sequence))
            self.assertEqual(resource_site.readings(merged),{(1,1):("iron-ore",45)})
            self.assertFalse(merged["unknown_resources"])
        for sequence in ([a,dict(v,t=9971)],[v],[a,detail("copper-ore")],[a,detail("iron-ore",40),v],
                         [a,dict(v,resource_grid=["...."]*4)]):
            merged=resource_site.site(dict(views=sequence))
            self.assertFalse(resource_site.readings(merged))
            self.assertIn([1,1],merged["unknown_resources"])
        updated=resource_site.site(dict(views=[a,dict(detail("iron-ore",32),t=9972)]))
        self.assertEqual(resource_site.readings(updated),{(1,1):("iron-ore",32)})

    def test_retired_deposits(self):
        old=view_of(self.cases["nauvis_coal"])
        new=dict(old,t=1001,resources=[])
        q=dict(kind="extract",view=dict(views=[new,old]),item="coal",per_min=30)
        self.blocked(q)
        new["t"]=old["t"]
        self.blocked(q)
        new.update(t=1003,grid=["?"*32]*26)
        self.assertTrue(projects.plan(q)["extraction"]["capacity_ok"])
        q["view"]["max_age"]=1
        self.blocked(q)

    def test_shore_and_foreman(self):
        v=view_of(self.cases["fulgora_heavy_oil"])
        q=dict(kind="extract",item="heavy-oil",per_min=300,view=v)
        self.assertEqual(projects.plan(q)["extraction"]["machine"],"offshore-pump")
        v["fluid_legend"]={"W":"water"}
        self.blocked(q)
        v=view_of(self.cases["nauvis_iron_ore"])
        order=dict(kind="extract",item="iron-ore",per_min=175,machine="electric-mining-drill")
        state=dict(self=dict(surface="nauvis"),research=dict(researched=sorted(tech.T),mining_productivity_pct=20),inv={},view=v)
        first=foreman.advance(order,state,observe_only=True)
        self.assertEqual(first["stage"],"review")
        self.assertEqual(first["checkpoint"]["request"]["productivity_pct"],20)
        self.assertFalse(first["command"])
        state["research"]["mining_productivity_pct"]=10
        self.assertEqual(foreman.advance(order,state,first["checkpoint"],observe_only=True)["stage"],"replan")
        v["resources"][0]["tiles"]=[] # a depleted deposit must invalidate a pending import
        self.assertEqual(foreman.advance(order,state,first["checkpoint"],observe_only=True)["stage"],"conflict")

    def test_grade_and_jobs(self):
        q=projects.plan(kind="line",planet="fulgora",item="water",per_min=100)
        self.assertEqual([r["item"]for r in q["extraction_jobs"]],["scrap"])
        run=self.plans["nauvis_iron_ore"]
        proof=dict(kind="extract",world=run["planet"],item=run["item"],sha256=run["blueprint_sha256"],
            field_signature=run["extraction"]["signature"],feed_per_min={},requested=175,per_min=178,
            passed=True,scope="extraction_receipts",case="artificial",seconds=3660)
        with patch.object(project_evidence,"library",return_value=dict(version="test",records=[proof])):
            self.assertTrue(project_evidence.lookup(run))
            for k in ("requested","field_signature","feed_per_min","world"):
                with patch.dict(proof,{k:"mismatch"}):self.assertIsNone(project_evidence.lookup(run))
        preview=project_web.visual(self.cases["nauvis_iron_ore"],run)
        self.assertEqual(sum(bool(row[-1])for row in preview["resources"]),run["extraction"]["unique_tiles"])
        self.assertIsNone(project_evidence.assess(dict(kind="powered",evidence=dict(records=[
            dict(scope="scheduled_pickup",requested=30,missed=0)]))))
