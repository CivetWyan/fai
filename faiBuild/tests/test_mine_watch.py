"""Run live-site checks against saved views from the two unmodified starter plots."""
import copy
import gzip
import json
from pathlib import Path
import unittest

import mine_watch
import projects
import source_cases
import yard


def snapshot(name):
    return json.loads(gzip.decompress((Path(projects.__file__).with_name("data")/(name+".json.gz")).read_bytes()))


def remove_drill(v,clear=True):
    drill=next(e for e in v["entities"]if e["name"]=="electric-mining-drill")
    v["entities"].remove(drill)
    v["entities_total"]-=1
    x,y=[int(k-.5)-o for k,o in zip(drill["pos"],v["origin"])]
    if clear:
        for j in range(y-1,y+2):
            row=v["grid"][j]
            v["grid"][j]=row[:x-1]+"..."+row[x+2:]
    return drill


class Watch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.views=snapshot("active_mines")
        cls.req=snapshot("greenfield")
        cls.original={k:projects.plan(r)for k,r in cls.req.items()}

    def test_operating(self):
        for k,v in self.views.items():
            q=projects.plan(kind="diagnose",target=self.req[k],observed=v)
            self.assertEqual(q["present"],q["expected"])
            self.assertEqual(q["stage"],"resources")
            self.assertFalse(q["rescan"])
            actual={r["item"]:r for r in q["mineral_readings"]}
            ore="iron-ore"if k=="steam"else "copper-ore"
            row=actual[ore]
            self.assertEqual(row["status"],"reserve")
            self.assertLess(row["full_speed_min"],row["horizon_min"])
            self.assertGreater(row["now_per_min"],row["demand_per_min"])
            self.assertEqual(row["stock"],8384 if k=="steam"else 5572)
            self.assertEqual(row["decrease"],row["original"]-row["stock"])
            if k=="steam":
                self.assertEqual(actual["water"]["status"],"ok")
                self.assertEqual(actual["coal"]["stock"],2420)

    def test_hidden_ore_is_not_depletion(self):
        v=copy.deepcopy(self.views["steam"])
        q=self.original["steam"]
        x,y,n=next(s for s in q["design"]["source_sites"]if s["item"]=="coal")["deposits"][0]
        next(k for k in v["resources"]if k["name"]=="coal")["tiles"]=[]
        rows,blind=mine_watch.inspect(q,v)
        coal=next(r for r in rows if r["item"]=="coal")
        self.assertEqual(coal["status"],"unknown")
        self.assertTrue(blind)
        self.assertNotIn("stock",coal)

    def test_well_and_shore(self):
        for key in ("nauvis_crude_oil","aquilo_lithium_brine","vulcanus_sulfuric_acid"):
            with self.subTest(key=key):
                r=source_cases.cases()[key]
                q=projects.plan(r)
                a=r["area"]
                v=dict(surface=q["planet"],t=1210,grid=a["rows"],origin=a["origin"],entities=[],resources=a["resources"],
                       territory_checked=True,territory=[])
                row=mine_watch.inspect(q,v)[0][0]
                self.assertEqual(row["status"],"ok")
                self.assertAlmostEqual(row["end_per_min"],q["extraction"]["horizon_per_min"])
                self.assertEqual(mine_watch.inspect(q,dict(v,resources=[]))[0][0]["status"],"depleted")
        v=copy.deepcopy(self.views["steam"])
        # Either actually observed layer still establishes the fluid type.
        v["ground_legend"]={}
        self.assertTrue(any(r["type"]=="shore"and r["status"]=="ok"for r in mine_watch.inspect(self.original["steam"],v)[0]))
        v["fluid_legend"]={}
        shore=next(r for r in mine_watch.inspect(self.original["steam"],v)[0]if r["item"]=="water")
        self.assertEqual(shore["status"],"shore_changed")

    def test_rebuild_one(self):
        r=self.req["steam"]
        v=copy.deepcopy(self.views["steam"])
        site=projects.plan(kind="reconcile",target=r,observed=v)
        self.assertTrue(site["satisfied"])
        drill=remove_drill(v)
        q=projects.plan(kind="reconcile",target=r,observed=v,expected_blueprint=site["original_sha256"])
        self.assertEqual(q["report"]["retained"],237)
        self.assertEqual(q["total_materials"],{"electric-mining-drill":1})
        self.assertEqual(len(yard.decode(q["design"]["blueprint"])["entities"]),1)
        s=q["design"]["place"][0]
        self.assertEqual([s["x"],s["y"]],drill["pos"])
        self.assertEqual(q["placement"]["click"],[-58,9])
        self.assertEqual(q["placement"]["mode"],"normal")

    def test_no_rebuild(self):
        r=self.req["circuit"]
        for reason in ("occupied","resource_unknown","direction"):
            v=copy.deepcopy(self.views["circuit"])
            if reason=="direction":
                e=next(e for e in v["entities"]if e["name"]=="electric-mining-drill")
                e["dir"]=(e["dir"]+4)%16
            else:
                d=remove_drill(v,reason!="occupied")
                if reason=="resource_unknown":
                    for k in v["resources"]:k["tiles"]=[]
            q=projects.plan(kind="reconcile",target=r,observed=v)
            self.assertFalse(q.get("design"))
            self.assertIn(reason,{z["reason"]for z in q["conflicts"]})


if __name__=="__main__":unittest.main()
