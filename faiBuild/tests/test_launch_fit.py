"""Physical supply, capacity and time are simultaneous requirements."""
import unittest
from unittest.mock import patch
import project_web
import projects
import project_evidence


class Fit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples={r["id"]:r["request"] for r in project_web.examples()}
        cls.req=cls.samples["fit-balance"]

    def test_fits(self):
        for key,case in (("fit-balance","retest"),("fit-margin","jelly"),("fit-home","local")):
            q=projects.plan(self.samples[key])
            fit=q["launch_fit"]
            self.assertTrue(q["validation"]["ok"])
            self.assertEqual(fit["selected"],"metered-zones-"+case)
            self.assertEqual(q["rate_check"]["case"],fit["selected"])
            chosen=[v for v in fit["options"] if v["selected"]]
            self.assertEqual(len(chosen),1)
            self.assertTrue(chosen[0]["verified"])
            self.assertEqual(chosen[0]["metered_per_min"],q["feed_per_min"])
            self.assertEqual(chosen[0]["entity_count"],len(q["design"]["place"]))
            if key=="fit-home":self.assertFalse(chosen[0]["equipment_needed"])
        replay=projects.plan(kind="dispatch",source=self.req,cargo_item="iron-plate",orders=[{"at_s":680,"count":1000}])
        self.assertTrue(replay["covered"])

    def test_no_feasible_reasons(self):
        for change,reason in ((dict(equipment={"electromagnetic-plant":7}),"equipment"),
                              (dict(supply={"yumako":410}),"supply"),(dict(first_by_s=670),"late"),
                              (dict(margin_pct=30),"delivery")):
            req=dict(self.req,launch_fit={**self.req["launch_fit"],**change})
            q=projects.plan(req)
            self.assertEqual(q["status"],"blocked")
            self.assertFalse(q.get("design"))
            self.assertTrue(all(t["reason"] for t in q["launch_fit"]["options"]))
            v=next(t for t in q["launch_fit"]["options"]if t["case"]=="metered-zones-retest")
            self.assertIn(reason,[t["code"]for t in v["reason"]])

    def test_different_shape_or_technology(self):
        q=projects.plan(dict(self.req,area={"cleared":[0,0,20,20]}))
        self.assertEqual(q["status"],"blocked")
        self.assertFalse(q.get("design"))
        q=projects.plan(dict(self.req,researched=[]))
        self.assertEqual(q["status"],"blocked")
        for params in (dict(line_options={}),dict(goal=dict(kind="rocket",launches_per_min=.301)),
                       dict(launch_fit={"supply":{"iron-plate":2}}),dict(launch_fit={"equipment":{"electromagnetic-plant":8.1}}),
                       dict(launch_fit={"unknown":2})):
            self.assertEqual(projects.call({**self.req,**params})["status"],"blocked")

    def test_no_transfer_of_changed_receipts(self):
        lib=project_evidence.library()
        r=next(t for t in lib["records"]if t["case"]=="metered-zones-retest"and t["kind"]=="district")
        with patch.object(project_evidence,"library",return_value=dict(lib,records=[dict(r,sha256="outdated")])):
            q=projects.plan(self.req)
            self.assertEqual(q["status"],"blocked")
            self.assertEqual(q["launch_fit"]["options"][0]["reason"][0]["code"],"changed")
