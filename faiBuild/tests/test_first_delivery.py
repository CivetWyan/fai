"""Receipt timing and inventory must stay separate from steady output."""
import unittest

import measured_capacity
import projects
import project_web
import throughput


def example(name):
    return next(row["request"]for row in project_web.examples()if row["id"]==name)


class FirstDelivery(unittest.TestCase):
    def test_warmup_gap(self):
        q=projects.plan(example("tank-measure"))
        self.assertEqual(q["credited_per_min"],300)
        self.assertEqual(q["verified_units"],[71])
        self.assertEqual(q["windows"],[300,300])
        self.assertEqual(q["tanks"],[[7.5,9.5]])
        self.assertEqual(q["sinks"],[])
        self.assertAlmostEqual(q["startup_gap"]["full_per_min"],247.5)
        self.assertEqual(q["startup_gap"]["observed_deficit"],210)
        self.assertEqual(q["startup_gap"]["conservative_stock"],510)
        self.assertIsNone(projects.plan(dict(example('tank-measure'),exclusive=False))["startup_gap"])

    def test_reject_bad_tank(self):
        for change in [dict(unit_number=72), dict(summary=True),dict(fluids=[[1,'heavy-oil',390,15]]),
                       dict(fluids=[[1,'water',-1,15]]),dict(fluids=None),dict(force="enemy"),dict(ghost=True)]:
            p=example("tank-measure")
            p["samples"][2]["view"]["entities"][0].update(change)
            with self.assertRaises(ValueError):projects.plan(p)
        with self.assertRaises(ValueError):projects.plan(dict(example("tank-measure"),sinks=[[7.5,9.5]]))
        with self.assertRaises(ValueError):projects.plan(dict(example("tank-measure"),item='iron-ore'))

    def test_credit_no_initial_stock(self):
        measured=throughput.startup_gap([(0,200),(3600,200),(7200,400)],100)
        self.assertEqual(measured['conservative_stock'],200)
        self.assertEqual(measured['observed_deficit'],100)
        self.assertEqual(measured['first_observed_s'],120)
        self.assertEqual(measured['net_change'],0)
        self.assertEqual(measured['full_per_min'],100)
        fine=throughput.startup_gap([(0,200),(3600,200),(5400,300),(7200,400)],100)
        self.assertEqual(fine['conservative_stock'],150)

    def test_import_limit(self):
        def choices(n):
            rows,_=measured_capacity.candidates('processing-unit','gleba',40,4,None,
                                                  {"electromagnetic-plant":n})
            return next(r for r in rows if r["case"]=="balance-redHalf")
        small=choices(9)
        self.assertEqual(small["copies"],2)
        self.assertIn({'reason':'equipment','item':'electromagnetic-plant','required':10,'available':9},small['reasons'])
        self.assertFalse(choices(10)['reasons'])

    def test_rebalanced_fruit(self):
        row=dict(kind='line',planet='gleba',item='processing-unit',per_min=21,reserve_pct=24)
        q=projects.plan(row)
        more=projects.plan(dict(row,fruit_reserve_weight=3))
        self.assertEqual(q['feed_per_min'],more['feed_per_min'])
        self.assertEqual(q['blueprint_sha256'],more['blueprint_sha256'])
        for name in ('jellynut','yumako'):
            after=[p for p in more['port_feeds']if p['item']==name]
            self.assertAlmostEqual(sum(p["feed_per_min"] for p in after),q['feed_per_min'][name],5)
            self.assertTrue(all(p['feed_per_min']>=p['net_per_min'] for p in after))
            old=next(p for p in q['port_feeds']if p['item']==name and p['consumer']=='processing-unit')
            new=next(p for p in after if p['consumer']=='processing-unit')
            self.assertGreater(new["feed_per_min"],old["feed_per_min"])
