"""Replay single-frame and strictly ordered, identity-checked cold-start observations."""
from copy import deepcopy
import gzip
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import foreman
import polar_cases
import preheat
import projects
import project_web
import yard


class PolarStart(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r=json.loads(gzip.decompress((Path(__file__).resolve().parents[1]/"data"/"start_temperatures.json.gz").read_bytes()))
        cls.plants={k:projects.plan(cls.r[k]["target"])for k in ("thaw","melt","base","load")}
        cls.plants.update(tower=cls.plants["thaw"],fission=cls.plants["melt"],branches=cls.plants["melt"])

    def review(self,label,**fields):
        r=dict(self.r[label],**fields)
        with patch("projects.plan",return_value=self.plants[label]):
            return preheat.design(**{k:v for k,v in r.items()if k!="kind"})

    def test_melt_layout(self):
        for key in ("thaw","melt"):
            plant=self.plants[key]
            mode=plant["mode"]
            self.assertEqual(self.r[key]["target"],json.loads(json.dumps(polar_cases.melt_power(mode))))
            self.assertTrue(plant["validation"]["ok"])
            self.assertEqual(plant["blueprint_sha256"],self.r[key]["expected_blueprint"])
            self.assertEqual(plant["grids"],1)
            self.assertFalse(plant["design"]["heating"]["uncovered"])
            self.assertNotIn("water",plant["feed_per_min"])
            self.assertNotIn("water",plant["connected_per_min"])
            self.assertGreater(plant["connected_per_min"]["ammoniacal-solution"],0)
            a=plant["local_water"]
            self.assertGreaterEqual(a["water_per_min"]+1e-5,a["required_per_min"])
            self.assertEqual(plant["bootstrap"]["initial_water"],0)
            self.assertGreaterEqual(plant["bootstrap"]["external_drive_mw"],a["power_mw"])
            self.assertEqual(plant["total_materials"]["offshore-pump"],2)
            tiles=[t for e in plant["design"]["place"]for t in yard.tiles(e)]
            self.assertEqual(len(set(tiles)),len(tiles))
            self.assertFalse(any(p["kind"]=="input"and p["item"]=="water"for p in plant["design"]["ports"]))

    def test_full_exchangers_do_not_imply_readiness(self):
        for name in ("thaw","melt"):
            q=self.review(name)
            self.assertEqual(q["stage"],"thaw")
            self.assertGreater(q["latest"]["frozen"],0)
            self.assertEqual(q["latest"]["melt_linked"],q["latest"]["filled"])
            self.assertEqual(q["latest"]["water"],800)
            self.assertEqual(q["stable_s"],0)
            self.assertTrue(any(e[-1]=="fault"for e in project_web.visual(self.r[name],q)["entities"]))

    def test_trial_needs_stable_telemetry(self):
        for name in ("base","load"):
            q=self.review(name)
            self.assertEqual(q["stage"],"trial")
            self.assertGreater(q["stable_s"],60)
            self.assertEqual(q["latest"]["active"],8)
            self.assertTrue(q["review_only"])
            self.assertEqual(self.review(name,history=[])["stage"],"stabilize")
            self.assertEqual(self.review(name,history=self.r[name]["history"][:1])["stage"],"stabilize")
            self.assertEqual(self.review(name,stable_s=75)["stage"],"stabilize")
        request=self.r["load"]
        state={"view":request["observed"],"self":{"surface":"aquilo"},"inv":{}}
        r=foreman.advance({k:v for k,v in request.items()if k!="observed"},state)
        self.assertEqual(r["stage"],"review")
        self.assertIsNone(r["command"])
        self.assertFalse(r["writes_to_game"])

    def test_thaw_to_distribution_to_trial(self):
        q=self.review("branches")
        self.assertEqual(q["stage"],"distribution")
        self.assertGreater(q["latest"]["minimum"],200)
        self.assertEqual(q["latest"]["active"],2)
        for name in ("tower","fission"):
            q=self.review(name)
            self.assertEqual(q["stage"],"trial")
            self.assertEqual(q["latest"]["auxiliary_visible"],1)
            self.assertEqual(q["latest"]["melt_linked"],4)
            self.assertGreaterEqual(q["stable_s"],60)

    def test_missing_or_foreign_telemetry(self):
        v=deepcopy(self.r["thaw"]["observed"])
        data=next(e for e in v["entities"] if e.get("recipe")=="ice-melting")
        old=data.pop("fluid_net")
        self.assertEqual(self.review("thaw",observed=v)["stage"],"unseen")
        data["fluid_net"]=old
        next(n for n in v["fluid_networks"]if n["id"]==old)["fluids"]=["ammonia"]
        self.assertEqual(self.review("thaw",observed=v)["stage"],"plumbing")
        v=deepcopy(self.r["load"]["observed"])
        e=next(e for e in v["entities"]if e["type"]=="generator")
        e.pop("status")
        self.assertEqual(self.review("load",observed=v)["stage"],"readings")
        e["status"]="working"
        e["electric_net"]+=1
        self.assertEqual(self.review("load",observed=v)["stage"],"network")
        e["unit"]+=2000000
        with self.assertRaisesRegex(ValueError,"编号"):self.review("load",observed=v)
        with self.assertRaisesRegex(ValueError,"蓝图"):self.review("load",expected_blueprint="old")
        with self.assertRaisesRegex(ValueError,"递增"):self.review("load",history=[v])
        with self.assertRaises(ValueError):self.review("load",observed={"views":[v]})
        with self.assertRaises(ValueError):self.review("load",observed=dict(v,surface="fulgora"))
        with self.assertRaises(ValueError):self.review("load",observed=dict(v,entities_total=9999))

if __name__=="__main__":unittest.main()
