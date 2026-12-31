"""Verify the mine-to-rail-to-receiver topology and live dedicated-line observations."""
from collections import Counter
import copy
import unittest
from unittest.mock import patch

import foreman
import project_web
import projects
import rail_audit
import rail_cases
import yard


class FreightWorks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases=rail_cases.cases()
        cls.plans={k:projects.plan(r) for k,r in cls.cases.items()}
        cls.compact=projects.plan(rail_cases.alternate()["pairauto"])

    def test_normal_and_full_blueprints(self):
        for name,q in [*self.plans.items(),("compact",self.compact)]:
            with self.subTest(name=name):
                d=q["design"]
                self.assertTrue(q["validation"]["ok"])
                self.assertEqual(q["grids"],2)
                self.assertEqual(q["total_materials"]["cargo-wagon"],q["delivery"]["wagons"])
                self.assertEqual(q["total_materials"]["locomotive"],2)
                self.assertEqual(q["total_materials"]["rail-ramp"],2)
                self.assertLessEqual(q["freight_per_min"],q["transfer_limit_per_min"]+1e-5)
                self.assertNotIn("placement",q)
                self.assertEqual(len(d["source_sites"]),q["delivery"]["wagons"])
                for n in ("rail-ramp","rail-support","train-stop"):
                    self.assertIn(n,d["materials"])
                body=yard.decode(d["blueprint"])
                full=yard.decode(q["with_train_blueprint"])
                self.assertEqual(len(body["entities"]),len(d["place"]))
                self.assertEqual(full["entities"][:len(d["place"])],body["entities"])
                self.assertEqual(len(full["entities"]),len(d["place"])+len(q["train"]))
                self.assertEqual(full["schedules"][0]["schedule"]["records"],q["schedule"])
                self.assertEqual(full["schedules"][0]["locomotives"],
                                 [e["entity_number"]for e in full["entities"]if e["name"]=="locomotive"])
                self.assertEqual(Counter((e["item"],e["x"],e["y"])for e in d["place"]),
                   Counter((e["name"],e["position"]["x"]+d["origin"][0],e["position"]["y"]+d["origin"][1])
                           for e in body["entities"]))
                self.assertTrue(all(p["purpose"]=="locomotive"and p["item"]=="solid-fuel"
                                    for p in d["ports"]if p["kind"]=="input"))
                self.assertNotIn(q["freight_item"],q.get("feed_per_min",{}))
                self.assertTrue(all(s["field"]["horizon_ok"]for s in q["connections"]))
                active=set()
                for s in d["source_sites"]:
                    cells={tuple(t[:2])for t in s["deposits"]}
                    self.assertTrue(cells.isdisjoint(active))
                    active.update(cells)

    def test_shorter_non_crossing_aprons(self):
        new=self.compact
        old=self.plans["pair"]
        self.assertEqual(len(new["alternatives"]),4)
        self.assertLess(len(new["design"]["place"]),len(old["design"]["place"])*.7)
        self.assertEqual((new["dock_layout"],new["load_order"]),("both","back"))
        self.assertEqual(new["start"],old["start"])
        self.assertEqual(new["end"],old["end"])
        self.assertEqual(len(new["receivers"]),2)
        paths=[]
        for rec in new["receivers"]:
            path=[rec["from_belt"],*rec["path"],rec["to_belt"]]
            self.assertTrue(all(abs(x-a)+abs(y-b)==1 for (x,y),(a,b) in zip(path,path[1:])))
            self.assertLess(len(path),12)
            paths.append(set(map(tuple,path)))
        self.assertTrue(paths[0].isdisjoint(paths[1]))
        self.assertEqual(new["per_min"],600)
        self.assertEqual(new["freight_per_min"],720)
        self.assertEqual(new["delivery"]["per_train"],4000)

    def test_batch_minimum_and_missing_grids(self):
        q=self.plans["small"]
        self.assertEqual(q["delivery"]["first_departure_min_s"],100)
        self.assertGreater(self.plans["full"]["delivery"]["first_departure_min_s"],333)
        cond,=q["schedule"][0]["wait_conditions"]
        self.assertEqual(cond["condition"],dict(first_signal={"name":"scrap"},comparator="≥",constant=600))
        req=self.cases["small"]
        for delta in (dict(item="water"),dict(per_min=15),dict(wagons=2),dict(batch=2001),dict(batch=0),
                      dict(cycle_seconds=640),dict(plant={"kind":"railworks"}),dict(dock_layout="X"),
                      dict(area=dict(req["area"],resources=[]))):
            with self.subTest(delta=str(delta)[:31]):
                with self.assertRaises(ValueError):projects.plan(dict(req,**delta))

    def test_rolling_stock_submission_never_pastes_ground(self):
        state={"self":{"surface":"fulgora"},"view":{"surface":"fulgora"},"inv":{},"research":{"researched":[]}}
        with patch.object(projects,"plan",return_value=self.plans["small"]):
            v=foreman.advance(self.cases["small"],state)
        self.assertEqual(v["stage"],"specialist")
        self.assertIsNone(v["command"])


class DedicatedTrain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data=next(e["request"]for e in project_web.examples()if e["id"]=="trip-return")
        cls.frames=data["history"]+[data["observed"]]
        cls.target=data["target"]
        cls.plan=projects.plan(cls.target)

    def review(self,frame,**kw):
        with patch.object(projects,"plan",return_value=self.plan):
            return rail_audit.design(self.target,frame,**kw)

    def test_actual_transfers(self):
        q=projects.plan(kind="railcheck",target=self.target,observed=self.frames[-1],history=self.frames[:-1])
        self.assertEqual([p["loaded"]for p in q["samples"]],[484,576,600,384,0])
        self.assertEqual([p["reason"]for p in q["samples"]],["load","load","transit","unload","transit"])
        self.assertEqual(q["latest"]["rails"],52)
        self.assertEqual(q["latest"]["grids"],2)
        self.assertEqual(q["mineral_readings"][0]["status"],"ok")
        self.assertEqual(len(q["observed_trips"]),1)
        self.assertEqual(q["observed_trips"][0]["aboard"],600)
        self.assertIsNone(q.get("delivered"))
        self.assertFalse(q["execution"]["writes_to_game"])
        self.assertTrue(q["review_only"])

    def test_foreign_train_and_schedule(self):
        frame=copy.deepcopy(self.frames[0])
        t=frame["trains"][0]
        for opts,stage in [(dict(manual=True),"manual"),(dict(cargo=[["stone",8]]),"cargo"),
                           (dict(state="no_path"),"path"),(dict(schedule={}),"schedule"),
                           (dict(back_movers=0),"consist")]:
            with patch.dict(t,opts):self.assertEqual(self.review(frame)["stage"],stage)
        with patch.dict(frame,trains=[t,dict(t,id=999)]):self.assertEqual(self.review(frame)["stage"],"shared")
        self.assertEqual(self.review(frame,train_id=12345)["stage"],"identity")
        q=next(e for e in frame["entities"]if e["name"]=="rail-ramp")
        with patch.dict(q,links={}):self.assertEqual(self.review(frame)["stage"],"track")
        with patch.dict(q,deconstruct=True):self.assertEqual(self.review(frame)["stage"],"site")
        with self.assertRaises(ValueError):self.review(frame,history=[frame])

    def test_stagnant_and_missing_reads(self):
        a=self.frames[0]
        self.assertEqual(self.review(dict(a,t=a["t"]+1800),history=[a])["stage"],"load_wait")
        self.assertEqual(self.review(dict(a,t=a["t"]+3600),history=[a])["stage"],"load")
        self.assertEqual(self.review(dict(a,entities_total=999))["stage"],"observe")
        with self.assertRaises(ValueError):self.review(dict(a,surface="nauvis"))
        with self.assertRaises(ValueError):self.review({"views":[a]})
        with self.assertRaises(ValueError):self.review(a,expected_blueprint="stale")


if __name__=="__main__":unittest.main()
