"""End-to-end ore, shoreline, placement and commissioning contracts."""
import copy
import gzip
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import extraction
import foreman
import industry as I
import outpost
import outpost_cases
import project_evidence
import projects
import terrain
import yard


def snapshot(req):
    v=copy.deepcopy(req["area"])
    v.update(grid=v.pop("rows"),entities=[],t=100)
    return v


class Mines(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases=outpost_cases.cases()
        cls.plans={k:projects.plan(s)for k,s in cls.cases.items()}

    def blocked(self,r):
        reply=projects.call(r)
        self.assertEqual(reply["status"],"blocked",str(reply)[:120])
        self.assertFalse(reply.get("design"))

    def test_link_geometry_and_supply(self):
        for k,q in self.plans.items():
            with self.subTest(case=k):
                d=q["design"]
                self.assertEqual(q["pose"]["anchor"],self.cases[k]["anchor"])
                self.assertEqual(q["grids"],1)
                self.assertTrue(q["validation"]["ok"])
                self.assertEqual(q["feed_per_min"],{})
                self.assertTrue(all(p["kind"]!="input"for p in d["ports"]))
                self.assertEqual(q["placement"]["click"],foreman.placement(d)["click"])
                entities=yard.decode(d["blueprint"])["entities"]
                self.assertEqual(len(entities),len(d["place"]))
                by_tile={t:e for e in d["place"]for t in yard.tiles(e)}
                self.assertEqual(len(by_tile),sum(len(yard.tiles(e))for e in d["place"]))
                self.assertTrue(by_tile.keys()<=terrain.parse(self.cases[k]["area"]))
                self.assertEqual(len(q["connections"]),len(d["source_sites"]))
                for c in q["connections"]:
                    self.assertGreaterEqual(c["horizon_per_min"],c["demand_per_min"])
                    a,b=tuple(c["route_end"]),tuple(c["factory_inlet"])
                    self.assertEqual(extraction.step(a,I.DIR[c["flow"]]),b)
                    self.assertIn(a,by_tile)
                    self.assertIn(b,by_tile)
                    if not c["fluid"]:self.assertEqual(by_tile[a]["direction"],c["flow"])
        self.assertEqual(self.plans["water"]["connected_per_min"],{"scrap":360})
        self.assertEqual(self.plans["water"]["lightning_cover"]["uncovered"],0)
        self.assertEqual(set(self.plans["hot"]["connected_per_min"]),{"tungsten-ore","calcite","lava"})
        self.assertEqual(self.plans["brick"]["connected_per_min"],{"stone":60})

    def test_coal_start(self):
        q=self.plans["steam"]
        self.assertEqual(q["connected_per_min"],{"water":360,"coal":27,"iron-ore":60})
        self.assertEqual(q["bootstrap"]["initial_items"],{"coal":27})
        self.assertIn("starter",q["requires"])
        self.assertNotIn("power",q["requires"])
        p=q["electricity"]
        self.assertGreater(p["field_mw"],0)
        self.assertGreater(p["net_mw"],p["required_mw"])
        self.assertAlmostEqual(p["required_mw"],p["load_mw"]*(1+p["reserve_pct"]/100))

    def test_pinned_output(self):
        r=copy.deepcopy(self.cases["gear"])
        r.pop("anchor")
        q=self.plans["gear"]
        p=q["design"]["ports"][0]
        r["area"]["outputs"]=[dict(item=p["item"],dir=p["flow"],tile=list(outpost.tile(p)))]
        fitted=projects.plan(r)
        self.assertEqual(fitted["design"]["ports"][0]["belt"],p["belt"])
        self.assertEqual(fitted["pose"],q["pose"])

    def test_imported_feeds(self):
        a=dict(self.cases["circuit"],sources=["copper-ore"],anchor=None)
        q=projects.plan(a)
        self.assertEqual(q["feed_per_min"],{"iron-ore":60})
        self.assertEqual(q["connected_per_min"],{"copper-ore":90})
        self.assertIn("external_ports",[k["code"]for k in q["validation"]["issues"]])
        self.assertEqual([p["item"]for p in q["design"]["ports"]if p["kind"]=="input"],["iron-ore"])
        self.assertIn("power",q["requires"])

    def test_invalid_requests(self):
        for args in (dict(anchor=[17,11]),dict(sources=[]),dict(sources=["scrap"]),dict(machines={"coal":"pumpjack"}),
                     dict(plant={"kind":"outpost"}),dict(horizon_min=999999),dict(researched=[]),
                     dict(plant=dict(self.cases["gear"]["plant"],planet="gleba"))):
            with self.subTest(args=args):self.blocked(dict(self.cases["gear"],**args))
        a=copy.deepcopy(self.cases["steam"])
        a["area"]["liquids"]={}
        self.blocked(a)
        self.blocked(dict(self.cases["water"],sources=["water"]))

    def test_recheck(self):
        r=self.cases["circuit"]
        d=self.plans["circuit"]["design"]
        v=snapshot(r)
        check=foreman.inspect_site(d,v)
        self.assertFalse(check["rescan"] or check["conflicts"]or check["mismatches"])
        for site in d["source_sites"]:
            changed=copy.deepcopy(v)
            data=next(t for t in changed["resources"] if t["name"]==site["resource"])
            data["tiles"].remove(site["deposits"][0])
            self.assertTrue(foreman.inspect_site(d,changed)["mismatches"])

    def test_no_borrowed_proof(self):
        q=self.plans["gear"]
        proof=dict(kind="outpost",world=q["planet"],item=q["item"],sha256=q["blueprint_sha256"],
            field_signature=q["field_signature"],requested=q["per_min"],per_min=75,
            passed=True,scope="field_receipts",case="synthetic",seconds=3660)
        with patch.object(project_evidence,"library",return_value=dict(version="test",records=[proof])):
            self.assertTrue(project_evidence.lookup(q))
            for k in ("world","item","field_signature","requested","sha256"):
                with patch.dict(proof,{k:"changed"}):self.assertIsNone(project_evidence.lookup(q))

    def test_natural(self):
        file=Path(outpost.__file__).with_name("data")/"greenfield.json.gz"
        for key,r in json.loads(gzip.decompress(file.read_bytes())).items():
            q=projects.plan(r)
            self.assertTrue(q["validation"]["ok"])
            self.assertFalse(q["feed_per_min"]or q["design"]["clear"])
            self.assertEqual(q["per_min"],45)
            self.assertEqual(len(q["design"]["place"]),{"steam":238,"circuit":185}[key])


if __name__=="__main__":unittest.main()
