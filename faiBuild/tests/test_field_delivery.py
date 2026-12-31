"""Replay independent receipt histories from identical sites with different plumbing."""
import unittest
from unittest.mock import patch

import outpost_cases
import polar_cases
import projects
import source_cases
import timed_delivery


class FieldDelivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src=outpost_cases.cases()["water"]
        direct=dict(src,plant=dict(src["plant"],outlet_tanks=False))
        cls.job=dict(kind="dispatch",source=src,alternatives=[direct],
                     orders=[dict(at_s=60,every_s=60,repeat=60,count=300)])

    def test_water(self):
        q=projects.plan(self.job)
        self.assertEqual(q["item"],"water")
        self.assertEqual(q["selected_source_index"],1)
        a,b=q["candidates"]
        self.assertTrue(a["usable"] and b["usable"])
        self.assertGreater(a["tank_count"],b["tank_count"])
        self.assertGreater(a["additional_stock"],b["additional_stock"])
        self.assertGreater(b["additional_stock"],0)
        self.assertEqual(b["additional_stock"],q["additional_stock"])
        self.assertGreaterEqual(len(q["experiments"]),2)
        self.assertEqual(q["total"],18000)
        self.assertEqual(q["receipt_basis"],"trial_start")
        self.assertFalse(q["covered"])

    def test_baseline(self):
        e=next(r for r in source_cases.cases().values() if r["planet"]=="nauvis" and r["item"]=="iron-ore")
        q=projects.plan(kind="dispatch",source=e,orders=[dict(at_s=0,count=10),dict(at_s=60,count=120)])
        self.assertEqual(q["receipt_basis"],"after_baseline")
        self.assertEqual(q["orders"][0]["confirmed"],0)
        self.assertEqual(q["additional_stock"],10)
        q=projects.call(dict(kind="dispatch",source=polar_cases.polar_cases()["plate"],orders=[dict(at_s=0,count=1)]))
        self.assertEqual(q["status"],"blocked")

    def test_matching_sites(self):
        src=self.job["source"]
        orders=self.job["orders"]
        def dispatch(job,orders,**_):
            if job.get("unavailable"):raise ValueError("no test")
            return dict(planet="fulgora",item="water",quality="normal",receiving="outlet",receipt_basis="trial_start",
                received_per_batch=None,covered=True,orders=[],start_earlier_s=0,additional_stock=0,experiments=[1],
                first_uncovered_s=None,source_sha256="hash",source_feed_per_min={},outlet_tank_count=0,notes=[])
        with patch.object(timed_delivery,"design",side_effect=dispatch):
            q=timed_delivery._compare(src,[dict(src,horizon_min=60,reserve_policy="conservative"),dict(src,unavailable=True)],orders,{})
            self.assertEqual(q["selected_source_index"],0)
            self.assertFalse(q["candidates"][2]["usable"])
            for change in (dict(area={}),dict(horizon_min=62),dict(productivity_pct=0),dict(reserve_policy="expected"),
                           dict(kind="extract"),dict(survey_options={"clearance":1})):
                with self.assertRaises(ValueError):timed_delivery._compare(src,[dict(src,**change)],orders,{})
