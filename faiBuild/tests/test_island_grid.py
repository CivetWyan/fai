"""Real observed island pair. A new station must protect its neighbours and both fuel feeds."""
import math
import unittest
from collections import Counter

import district
import geo
import island_grid
import project_web
import projects
import rail_sites
import shuttle
import storm_grid
import terrain
import yard


class IslandSupply(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases={s["id"]:s["request"] for s in project_web.examples()}
        cls.storm=projects.plan(cls.cases["coast-storm"])
        cls.free=projects.plan(cls.cases["coast-free"])

    def test_station_needs_room_behind_the_fuel_belt(self):
        r=self.cases["coast-storm"]
        with self.assertRaisesRegex(ValueError,"车站|接口|站位"):
            projects.plan(dict(r,search=0))
        q=self.storm
        self.assertEqual(q["start"],[145,-37])
        self.assertEqual(q["site_search"]["shift"],[[-8,0],[0,0]])
        self.assertTrue(q["validation"]["ok"])
        self.assertEqual(len(q["design"]["place"]),499)
        self.assertFalse(q["design"]["clear"])
        ports=q["design"]["ports"]
        self.assertEqual(len([p for p in ports if p.get("purpose")=="locomotive"]),2)
        for p in ports:
            self.assertTrue(district._access(p)<=terrain.parse(r["area"]))
        self.assertEqual(terrain.zone(r["area"],(173,-31)),"#")

    def test_pin_either_side(self):
        q=projects.plan(self.cases["coast-one"])
        self.assertEqual(q["end"],self.storm["end"])
        self.assertEqual(q["with_train_blueprint"],self.storm["with_train_blueprint"])
        old=self.cases["coast-free"]
        start=projects.plan(dict(old,start=self.storm["start"]))
        self.assertEqual(start["start"],self.storm["start"])
        self.assertEqual(start["site_search"]["requested"],[self.storm["start"],None])

    def test_unpinned(self):
        q=self.free
        s=q["site_search"]
        self.assertEqual(s["requested"],[None,None])
        self.assertTrue(s["different_land"])
        self.assertGreater(s["crossing_tiles"],50)
        self.assertTrue(q["validation"]["ok"])
        self.assertGreaterEqual(q["connections"][0]["field"]["full_speed_min"],q["horizon_min"])
        self.assertTrue(all(v%2 for p in s["actual"]for v in p))
        self.assertNotEqual(q["start"],q["end"])
        r=self.cases["coast-free"]
        for bad in (dict(area=dict(r["area"],resources=[])),dict(search=6),dict(end=[0,0]),dict(area=None),
                    dict(quiet_seconds=100000),dict(planet="gleba")):
            with self.assertRaises(ValueError):projects.plan(dict(r,**bad))

    def test_no_shared_power_or_overlaps(self):
        for q in (self.storm,self.free):
            self.assertIn("charge",q["requires"])
            self.assertNotIn("separate_power",q["requires"])
            cells=q["design"]["place"]
            banks=[e for e in cells if e.get("block")=="storm_bank"]
            self.assertEqual(Counter(e["item"]for e in banks)["accumulator"],
                             sum(x["accumulators"]for x in q["shore_storage"].values()))
            covered=storm_grid._network(cells)
            used={t for e in cells if e.get("block")!="storm_bank" for t in shuttle._tiles(e)}
            for b in banks:
                tiles=set(yard.tiles(b))
                self.assertFalse(tiles&used)
                used|=tiles
                if b["item"]=="accumulator":self.assertTrue(tiles<=covered)
            for side,b in q["shore_storage"].items():
                self.assertFalse(b["capacity_guaranteed"])
                self.assertEqual(b["coverage"]["uncovered"],0)
                self.assertGreaterEqual(b["from_full_s"],180)
                self.assertAlmostEqual(b["storage_mj"],b["accumulators"]*5)
                self.assertGreaterEqual(b["discharge_mw"],q["shore_power_mw"][side])
                self.assertTrue(b["connected"])
            # Inspect the wire list as published, including base station links.
            bp=yard.decode(q["with_train_blueprint"])
            wires=[w for w in bp["wires"]if w[1]==w[3]==5]
            poles={e["entity_number"]:e for e in bp["entities"]if geo.etype(e["name"])=="electric-pole"}
            deg=Counter()
            links={k:set()for k in poles}
            for i,_,j,_ in wires:
                a,b=poles[i],poles[j]
                def pt(e):return e["position"]["x"],e["position"]["y"]
                self.assertLessEqual(math.dist(pt(a),pt(b)),min(island_grid.REACH[e["name"]]for e in (a,b)))
                deg.update([i,j])
                links[i].add(j)
                links[j].add(i)
            self.assertLessEqual(max(deg.values()),5)
            seen=set()
            parts=0
            for i in links:
                if i in seen:continue
                todo=[i]
                parts+=1
                while todo:
                    p=todo.pop()
                    if p in seen:continue
                    seen.add(p)
                    todo.extend(links[p]-seen)
            self.assertEqual(parts,2)

    def test_mask_search_odd_and_negative(self):
        mask={(0,0),(0,-1),(-1,0),(-1,-1)}
        self.assertEqual(set(rail_sites._pads([15]*4,[-2,-2],mask)),{(-1,-1),(-1,1),(1,-1),(1,1)})
        self.assertNotIn((-1,-1),set(rail_sites._pads([15,13,15,15],[-2,-2],mask)))


class DispatchRail(unittest.TestCase):
    def test_choose_departure_quantity(self):
        r=next(s["request"]for s in project_web.examples()if s["id"]=="orders-rail-early")
        goal=projects.plan(r)
        self.assertTrue(goal["covered"])
        self.assertEqual(goal["selected_source_index"],1)
        self.assertEqual(goal["rail_source"]["limit"],600)
        self.assertEqual(len(goal["orders"]),90)
        self.assertGreater(goal["candidates"][0]["additional_stock"],1000)
        self.assertEqual(goal["additional_stock"],0)
        other=dict(r["alternatives"][0],power_mode="lightning")
        with self.assertRaisesRegex(ValueError,"供电"):
            projects.plan(dict(r,alternatives=[other]))
        other=dict(r["alternatives"][0],horizon_min=121)
        with self.assertRaisesRegex(ValueError,"地点"):
            projects.plan(dict(r,alternatives=[other]))


if __name__=="__main__":unittest.main()
