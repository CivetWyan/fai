"""Measured capacity must be independent from faster nominal rates."""
import unittest

import measured_capacity
import projects


class Steady(unittest.TestCase):
    def test_eligibility(self):
        row=dict(scope='port_metered',repeat_request={'kind':'line'},branches=[{'item':'x'}],requested=20,
                 delivered_rates=[22,18],window_s=[950,792],passed=False,sha256='fixture',case='foil')
        p=measured_capacity.profile(row,10)
        self.assertEqual(p["credited_per_min"],16.2)
        self.assertFalse(p["trial_passed"])
        self.assertEqual(measured_capacity.profile(dict(row,delivered_rates=[22,23]),0)["credited_per_min"],20)
        for case in (dict(unpowered=1),dict(frozen=2),dict(window_s=[100,500]),dict(branches=[]),
                     dict(delivered_rates=[0,21]),dict(scope='outlet')):
            self.assertIsNone(measured_capacity.profile(dict(row,**case),5))

    def test_budget_and_reproduction(self):
        case=dict(kind='steady',item='processing-unit',per_min=21,planet='gleba',block_per_min=15,margin_pct=5)
        q=projects.plan(case)
        self.assertTrue(q['validation']['ok'])
        self.assertEqual(q["copies"],2)
        self.assertEqual(q["nominal_per_min"],30)
        self.assertGreaterEqual(q["per_min"],21)
        self.assertLess(q["per_min"],q["nominal_per_min"])
        self.assertIn("replicate",q["requires"])
        each=projects.plan(q["sample_request"])
        self.assertEqual(each["blueprint_sha256"],q["sample_sha256"])
        for n,v in each["feed_per_min"].items():self.assertAlmostEqual(v*q["copies"],q["feed_per_min"][n],5)
        for n,v in each["total_materials"].items():self.assertEqual(v*q["copies"],q["total_materials"][n])
        slower=min(q["single_metered"]["observed_per_min"])
        self.assertLessEqual(q["per_min"],slower*.95*q["copies"]+1e-5)
        self.assertEqual(q["single_metered"]["case"],q['sample_case'])
        no=projects.plan(dict(case,supply={"jellynut":0}))
        self.assertEqual(no["status"],'blocked')
        self.assertEqual(projects.plan(dict(case,max_mw=.001))['status'],'blocked')
        self.assertEqual(projects.plan(dict(case,researched=[]))['status'],'blocked')
        self.assertEqual(projects.plan(dict(case,block_per_min=11.23456))['status'],'blocked')

    def test_no_substitution(self):
        q=projects.plan(kind='steady',item='processing-unit',per_min=20,planet='vulcanus')
        self.assertEqual(q['status'],'blocked')
        self.assertIsNone(q.get('design'))
        with self.assertRaises(ValueError):
            projects.plan(kind='steady',item='processing-unit',per_min=20,planet='gleba',margin_pct=100)

    def test_area(self):
        req=dict(kind="steady",item='low-density-structure',block_per_min=16,per_min=26,planet="gleba",
                 area=dict(origin=[121,-40],surface="gleba",rows=['.'*340]*230))
        q=projects.plan(req)
        self.assertTrue(q["validation"]["ok"],q['validation'])
        self.assertTrue(q['combined'])
        self.assertEqual(len(q["placements"]),2)
        self.assertEqual(len({a["block"]for a in q['port_feeds']}),2)
        self.assertNotIn("replicate",q["requires"])
        self.assertGreaterEqual(q["per_min"],26)
        q=projects.plan(dict(req,area=dict(origin=[0,0],rows=["."*50]*50)))
        self.assertFalse(q["validation"]["ok"])
