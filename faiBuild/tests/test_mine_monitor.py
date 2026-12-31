"""Observed mineral reserve on the original factory and its recorded handovers."""
import copy
import unittest

import mine_watch
import project_web
import projects
import reinforce


class MonitoredBranches(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases={s["id"]:s["request"]for s in project_web.examples()}
        cls.steam=projects.plan(cls.cases["monitor-steam"])
        cls.circuit=projects.plan(cls.cases["monitor-circuit"])

    def test_only_an_uncovered_input_reopens(self):
        r=self.steam
        self.assertEqual(r["stage"],"resources")
        self.assertEqual(r["expected"],268)
        self.assertEqual(r["present"],r["expected"])
        self.assertEqual(r["mine_review"]["review_tick"],r["last_tick"])
        table={s["item"]:s for s in r["mineral_readings"]}
        self.assertEqual(table["iron-ore"]["status"],"reserve")
        self.assertEqual(table["coal"]["status"],"ok")
        self.assertNotIn("branches",table["water"])
        request=r["reinforcement_request"]
        self.assertEqual(len(request["installed"]),1)
        q=projects.plan(dict(request,observed=self.cases["monitor-steam"]["observed"]))
        self.assertEqual(q["retained"]["count"],r["expected"])
        self.assertEqual([b["item"]for b in q["branches"]if b.get("merge")],["iron-ore"])

    def test_credit_the_best_independent_mine_only(self):
        r=self.circuit
        self.assertNotIn("reinforcement_request",r)
        self.assertEqual(r["checked_batches"],1)
        self.assertEqual(r["present"],212)
        self.assertNotIn("resources",{f["category"]for f in r["findings"]})
        self.assertEqual(len(r["mine_review"]["sources"]),2)
        for s in r["mineral_readings"]:
            self.assertEqual(s["status"],"ok")
            self.assertNotEqual(s["original_status"],"ok")
            self.assertAlmostEqual(s["demand_min"],max([s["original_demand_min"]]+[b["demand_min"]for b in s["branches"]]))
        earliest=min(s["demand_min"]-s["horizon_min"]for s in r["mineral_readings"])
        self.assertGreater(earliest,0)
        gap=r["mine_review"]["review_tick"]-r["last_tick"]
        self.assertGreater(gap,0)
        self.assertTrue(0<3600*earliest-gap<=2.01)

    def test_outdated_and_replaced_entities_cannot_cover_a_shortage(self):
        r=self.cases["monitor-circuit"]
        base=projects.plan(r["target"])
        q=reinforce.tracked(base,r["observed"],r["installed"],(0,0))
        old=dict(r["observed"],t=r["installed"][0]["completed_tick"]-1)
        with self.assertRaisesRegex(ValueError,"末次施工"):
            mine_watch.update(q,old,old["t"],{},set())
        changed=copy.deepcopy(r["observed"])
        pt=next(d for d in q["design"]["place"]if d.get("source_block")=="archived"and d["item"]=="electric-mining-drill")
        e=next(e for e in changed["entities"]if e["pos"]==[pt["x"],pt["y"]])
        e["unit"]+=1000000
        with self.assertRaisesRegex(ValueError,"设备编号"):
            mine_watch.update(q,changed,changed["t"],{},set())

    def test_second_generation(self):
        r=projects.plan(self.cases["monitor-restored"])
        self.assertEqual(r["checked_batches"],2)
        self.assertEqual(r["present"],285)
        iron=next(s for s in r["mineral_readings"]if s["item"]=="iron-ore")
        self.assertEqual([s["status"]for s in iron["branches"]],["depleted","ok"])
        self.assertGreater(iron["demand_min"],240)
        self.assertNotIn("reinforcement_request",r)

    def test_displaced_site(self):
        t=self.cases["monitor-water"]
        r=projects.plan(t)
        self.assertEqual(r["expected"],125)
        self.assertEqual(r["expected"],r["present"])
        m,=r["mineral_readings"]
        self.assertEqual((m["original_status"],m["status"]),("depleted","reserve"))
        self.assertEqual(r["reinforcement_request"]["shift"],t["shift"])
        self.assertEqual(r["reinforcement_request"]["installed"],t["installed"])

    def test_no_countdown_when_incomplete(self):
        self.assertIsNone(mine_watch.next_review([dict(type="shore",status="ok")],123))
        self.assertIsNone(mine_watch.next_review([dict(type="solid",status="unknown")],123))
        r=dict(type="solid",item="ore",at=[0,1],status="ok",demand_min=50,horizon_min=50)
        self.assertEqual(mine_watch.next_review([r],123)["review_tick"],123)


if __name__=="__main__":unittest.main()
