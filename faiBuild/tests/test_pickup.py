"""Scheduled pickup evidence must remain tied to the same physical experiment."""
import copy
import unittest

import project_evidence
import project_web
import projects


class Pickup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.req=next(e["request"] for e in project_web.examples()if e["id"]=="take-cu-120")
        cls.q=projects.plan(cls.req)

    def test_minimum_verified(self):
        result=self.q["pickup_check"]
        self.assertEqual(result["status"],"short")
        self.assertEqual(result["requested_slots"],1)
        self.assertGreater(result["selected"]["missed_max"],0)
        okay=[r["slots"] for r in result["tested"] if r["passed"]]
        self.assertGreater(min(okay),1)
        self.assertEqual(result["suggested_slots"],min(okay))
        self.assertTrue(result["external"])
        q=projects.plan(dict(self.req,pickup_slots=min(okay)))
        self.assertEqual(q["blueprint_sha256"],self.q["blueprint_sha256"])
        self.assertEqual(q["pickup_check"]["status"],"passed")
        self.assertEqual(q["total_materials"],self.q["total_materials"])

    def test_one_failure_blocks_a_recommendation(self):
        q=copy.deepcopy(self.q)
        chosen=next(r for r in q["evidence"]["records"]if r["scope"]=="scheduled_pickup"and r["passed"])
        q["evidence"]["records"]=[chosen,dict(chosen,passed=False,missed=1)]
        result=project_evidence.pickup_check(q,chosen["slots"])
        self.assertIsNone(result["suggested_slots"])
        self.assertEqual(result["selected"]["trials"],2)
        self.assertEqual(result["status"],"short")
        q["evidence"]["records"]=[dict(chosen,pause_s=3599),dict(chosen,item="iron-plate"),dict(chosen,requested=105)]
        self.assertIsNone(project_evidence.pickup_check(q))
        self.assertEqual(project_evidence.pickup_check(q,chosen["slots"])["status"],"unverified")

    def test_unknown_capacity(self):
        r=project_evidence.pickup_check(self.q,47)
        self.assertEqual(r["status"],"unverified")
        self.assertIsNone(r["selected"])
        for n in (False,0,-1,2.5):
            self.assertEqual(projects.call(dict(self.req,pickup_slots=n))["status"],"blocked")
