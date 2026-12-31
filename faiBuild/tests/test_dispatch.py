import unittest
from unittest.mock import patch

import projects
import project_web
import timed_delivery as delivery


class Timetables(unittest.TestCase):
    def field(self, **kw):
        return dict(kind="dispatch",source=dict(kind="measure",planet="nauvis",item="iron-plate",exclusive=True,
                    samples=[dict(tick=420+t,received=n)for t,n in [(0,50),(3600,70),(7200,100),(10800,125)]]),**kw)

    def test_repeat_and_coincident_deadlines_preserve_stock(self):
        q=projects.plan(self.field(orders=[dict(at_s=60,count=25,every_s=60,repeat=3),dict(at_s=60,count=3)],
                                   stock=8,reserve=2))
        self.assertEqual(q["orders"][0]["count"],28)
        self.assertEqual([o["balance"] for o in q["orders"]],[0,5,5])
        self.assertEqual(q["source_first_tick"],420)
        self.assertEqual(q["additional_stock"],2)
        self.assertFalse(q["covered"])
        self.assertEqual(q["first_uncovered_s"],60)
        self.assertEqual(q["start_earlier_s"],60)
        self.assertEqual(q["experiments"][0]["total_received"],75)
        self.assertFalse(q["execution"]["writes_to_game"])

    def test_transit_and_sampling(self):
        q=projects.plan(self.field(orders=[dict(at_s=1,count=5),dict(at_s=60,count=15),dict(at_s=125,count=30)],
                                   transit_s=5))
        a,b,c=q["orders"]
        self.assertEqual((a["status"],a["confirmed"],a["possible"]),("missed",0,0))
        self.assertEqual((b["status"],b["confirmed"],b["possible"]),("between_samples",0,20))
        self.assertEqual((c["status"],c["confirmed"]),("covered",50))
        self.assertEqual(q["additional_stock"],20)
        self.assertEqual(q["start_earlier_s"],64)
        self.assertEqual([p["ready_s"] for p in q["orders"]],[65,65,125])

    def test_never_extrapolate(self):
        q=projects.plan(self.field(orders=[dict(at_s=240,count=75),dict(at_s=600,count=10)]))
        self.assertTrue(q["orders"][0]["past_end"])
        self.assertEqual(q["orders"][0]["status"],"covered")
        self.assertEqual(q["orders"][-1]["status"],"beyond_trace")
        self.assertEqual(q["additional_stock"],10)
        self.assertIsNone(q["start_earlier_s"])
        self.assertIsNone(q["orders"][-1]["possible"])
        self.assertIn("past_end",{r["code"] for r in q["validation"]["issues"]})

    def test_late_and_stalled_trials_both_count(self):
        with patch.object(delivery,"_profiles",return_value=(
                {"planet":"fulgora","kind":"reclaim","item":"water"},
                [("first",[[0,0],[60,25.5],[180,50]]),("next",[[0,0],[120,0],[180,0]])])):
            q=projects.plan(kind="dispatch",source={},orders=[dict(at_s=2,count=21.75)])
            self.assertEqual(q["additional_stock"],21.75)
            self.assertIsNone(q["start_earlier_s"])
            self.assertEqual(q["orders"][0]["status"],"missed")

    def test_validate(self):
        for order in ([],[dict(at_s=-1,count=1)],[dict(at_s=0,count=0)],[dict(at_s=1,count=.5)],
                      [dict(at_s=.017,count=1)],[dict(at_s=60,count=10,every_s=0,repeat=2)],
                      [dict(at_s=60,count=1,repeat=1001,every_s=1)],[dict(at_s=1,count=1,item="water")]):
            self.assertEqual(projects.call(self.field(orders=order))["status"],"blocked")
        for edit in (dict(item="bioflux"),dict(exclusive=False),dict(kind="dispatch")):
            req=self.field(orders=[dict(at_s=1,count=1)])
            req["source"].update(edit)
            self.assertEqual(projects.call(req)["status"],"blocked")
        req=self.field(orders=[dict(at_s=1,count=1)])
        req['source']['samples'][1]["received"]=1
        self.assertEqual(projects.call(req)["status"],"blocked")

    def test_bound_to_actual_trace(self):
        examples={v["id"]:v["request"] for v in project_web.examples()}
        a=projects.plan(examples["dispatch-li"])
        self.assertEqual(a["experiments"][0]["case"],"restart-grid-polar")
        self.assertEqual(a["additional_stock"],190)
        self.assertTrue(2079<a["start_earlier_s"]<2081)
        self.assertEqual(a["orders"][0]["confirmed"],0)
        r=examples["dispatch-li"]
        self.assertTrue(projects.plan(dict(r,stock=r['stock']+a["additional_stock"]))["covered"])
        delayed=[dict(o,at_s=o["at_s"]+a["start_earlier_s"]) for o in r["orders"]]
        self.assertTrue(projects.plan(dict(r,orders=delayed))["covered"])
        self.assertTrue(projects.plan(examples["dispatch-em"])["covered"])
        self.assertEqual(projects.call(dict(r,source=dict(r["source"],per_min=11)))["status"],"blocked")

    def test_catalog_integrity(self):
        import project_evidence as E
        total=0
        for entry in E.library()["records"]:
            if key:=entry.get("receipt_sha256"):
                rows=delivery._series(key)
                self.assertEqual(rows[0],[0,0])
                self.assertGreaterEqual(rows[-1][1],0)
                total+=1
        self.assertGreaterEqual(total,30)
        with patch.object(delivery,"_counters",return_value={"changed":[[0,0],[100,7]]}):
            with self.assertRaises(ValueError):delivery._series("changed")
