"""The only initial feed on the two-headed recovery train is fuel in its engines."""
import gzip
import json
from pathlib import Path
import unittest

import projects
import yard


class FuelReturn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path=Path(__file__).resolve().parents[1]/"data"/"fulgora_recovery.json.gz"
        cls.request=json.loads(gzip.decompress(path.read_bytes()))
        cls.q=projects.plan(dict(cls.request,inventory={"solid-fuel":15}))

    def test_return_ends_and_overflow(self):
        q=self.q
        self.assertTrue(q["validation"]["ok"])
        self.assertEqual(q["fuel_mode"],"salvage")
        self.assertEqual(len(set(map(tuple,q["fuel_return"]["feeds"]))),2)
        ports=q["design"]["ports"]
        self.assertTrue(all(p["kind"] in ("output","surplus") for p in ports))
        self.assertIn(("ice","surplus"),[(p["item"],p["kind"]) for p in ports])
        fuel,=[p for p in ports if p["item"]=="solid-fuel"]
        self.assertEqual([n-.5 for n in fuel["belt"]],q["fuel_return"]["overflow"])
        self.assertEqual(len(yard.decode(q["with_train_blueprint"])["entities"]),len(q["design"]["place"])+3)

    def test_once_only(self):
        q=self.q
        self.assertEqual(q["startup"]["per_locomotive"],8)
        self.assertEqual(q["total_materials"]["solid-fuel"],16)
        self.assertEqual([p["count"] for p in q["missing_materials"]if p["item"]=="solid-fuel"],[1])
        self.assertIn("starter",q["requires"])
        self.assertNotIn("connect_inputs",q["requires"])

    def test_unsupported_engines(self):
        for change in [{"wagons":2},{"fuel":"coal"},{"plant":None}]:
            with self.subTest(change=change):
                q=projects.call(dict(self.request,start=self.q["start"],end=self.q["end"],**change))
                self.assertEqual(q["status"],"blocked")
                self.assertFalse(q.get("with_train_blueprint"))
